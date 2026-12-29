from collections import OrderedDict
import ctypes
import json
import os
import socket
import subprocess
import threading
import time
from typing import Any, Optional

import redis

from backend.config import IS_CLOUD, REDIS_DATA_DIR, REDIS_EXE, USE_REDIS

MAX_MEM_KEYS = 2048


def _attach_kill_on_close_job(pid: int) -> Optional[int]:
    """Bind a child process on Windows to a Job Object with KILL_ON_JOB_CLOSE."""
    if os.name != "nt":
        return None
    try:
        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount",
                                                       "OtherOperationCount", "ReadTransferCount",
                                                       "WriteTransferCount", "OtherTransferCount")]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JobObjectExtendedLimitInformation = 9
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)
        )
        if not ok:
            kernel32.CloseHandle(job)
            return None
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_TERMINATE = 0x0001
        proc_handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not proc_handle:
            kernel32.CloseHandle(job)
            return None
        try:
            if not kernel32.AssignProcessToJobObject(job, proc_handle):
                kernel32.CloseHandle(job)
                return None
        finally:
            kernel32.CloseHandle(proc_handle)
        return int(job)
    except Exception:
        return None


class RedisManager:
    def __init__(self, host: str = "127.0.0.1", port: int = 6379, max_mem_keys: int = MAX_MEM_KEYS) -> None:
        self.host = host
        self.port = port
        self.max_mem_keys = max(16, int(max_mem_keys))
        self._client: Optional[redis.Redis] = None
        self._proc: Optional[subprocess.Popen] = None
        self._job_handle: Optional[int] = None
        # Memory fallback stores key -> (expires_at_monotonic_or_None, raw_json_str)
        self._mem_fallback: OrderedDict[str, tuple[Optional[float], str]] = OrderedDict()
        # Separate counter store for rate limits in memory mode: key -> (expires_at, count)
        self._rate_counters: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self._lock = threading.RLock()
        self.mode = "memory"

    def _is_port_open(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            return s.connect_ex((self.host, self.port)) == 0

    def _prune_mem_locked(self, now: float) -> None:
        expired = [k for k, (exp, _) in self._mem_fallback.items() if exp is not None and exp <= now]
        for k in expired:
            self._mem_fallback.pop(k, None)
        while len(self._mem_fallback) > self.max_mem_keys:
            self._mem_fallback.popitem(last=False)

    def _prune_rates_locked(self, now: float) -> None:
        expired = [k for k, (exp, _) in self._rate_counters.items() if exp <= now]
        for k in expired:
            self._rate_counters.pop(k, None)
        while len(self._rate_counters) > self.max_mem_keys:
            self._rate_counters.popitem(last=False)

    def ensure_started(self) -> str:
        # Desktop defaults to memory mode unless COMIC_HUB_REDIS=1 is explicitly enabled.
        enabled = os.environ.get("COMIC_HUB_REDIS", "1" if (IS_CLOUD or USE_REDIS) else "0").strip().lower() in (
            "1", "true", "yes", "on"
        )
        if not IS_CLOUD and not enabled:
            self._client = None
            self.mode = "memory"
            return self.mode

        if not self._is_port_open() and REDIS_EXE.exists():
            try:
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self._proc = subprocess.Popen(
                    [
                        str(REDIS_EXE),
                        "--bind",
                        self.host,
                        "--port",
                        str(self.port),
                        "--dir",
                        str(REDIS_DATA_DIR),
                        "--dbfilename",
                        "tangmange.rdb",
                    ],
                    cwd=str(REDIS_DATA_DIR),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
                self._job_handle = _attach_kill_on_close_job(self._proc.pid)
                for _ in range(15):
                    if self._is_port_open():
                        break
                    time.sleep(0.15)
            except Exception:
                self._proc = None

        try:
            client = redis.Redis(host=self.host, port=self.port, decode_responses=True, socket_timeout=1.0)
            if client.ping():
                self._client = client
                self.mode = "redis"
                with self._lock:
                    self._mem_fallback.clear()
                return self.mode
        except Exception:
            self._client = None
        self.mode = "memory"
        return self.mode

    def get_json(self, key: str, default: Any = None) -> Any:
        raw: Optional[str] = None
        if self.mode == "redis" and self._client is not None:
            try:
                raw = self._client.get(key)
            except Exception:
                return default
        else:
            now = time.monotonic()
            with self._lock:
                entry = self._mem_fallback.get(key)
                if entry is not None:
                    exp, val = entry
                    if exp is not None and exp <= now:
                        self._mem_fallback.pop(key, None)
                    else:
                        self._mem_fallback.move_to_end(key)
                        raw = val
        if not raw:
            return default
        try:
            return json.loads(raw)
        except Exception:
            return default

    def set_json(self, key: str, value: Any, ex: Optional[int] = None) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        if self.mode == "redis" and self._client is not None:
            try:
                self._client.set(key, raw, ex=ex)
            except Exception:
                pass
            return
        now = time.monotonic()
        expires_at = (now + float(ex)) if ex is not None and ex > 0 else None
        with self._lock:
            self._mem_fallback[key] = (expires_at, raw)
            self._mem_fallback.move_to_end(key)
            self._prune_mem_locked(now)

    def delete(self, key: str) -> None:
        if self.mode == "redis" and self._client is not None:
            try:
                self._client.delete(key)
            except Exception:
                pass
            return
        with self._lock:
            self._mem_fallback.pop(key, None)

    def delete_prefix(self, prefix: str) -> None:
        if self.mode == "redis" and self._client is not None:
            try:
                batch: list[str] = []
                for k in self._client.scan_iter(match=f"{prefix}*", count=200):
                    batch.append(k)
                    if len(batch) >= 200:
                        self._client.delete(*batch)
                        batch.clear()
                if batch:
                    self._client.delete(*batch)
            except Exception:
                pass
            return
        with self._lock:
            for k in [k for k in self._mem_fallback if k.startswith(prefix)]:
                self._mem_fallback.pop(k, None)

    def rate_limit_get(self, key: str) -> tuple[int, int]:
        """Return (current_count, ttl_seconds_remaining) without incrementing."""
        if self.mode == "redis" and self._client is not None:
            try:
                pipe = self._client.pipeline()
                pipe.get(key)
                pipe.ttl(key)
                val, ttl = pipe.execute()
                return (int(val) if val else 0), max(0, int(ttl or 0))
            except Exception:
                pass
        now = time.monotonic()
        with self._lock:
            entry = self._rate_counters.get(key)
            if entry is None:
                return 0, 0
            exp, cnt = entry
            if exp <= now:
                self._rate_counters.pop(key, None)
                return 0, 0
            return cnt, max(1, int(exp - now + 0.999))

    def rate_limit_hit(self, key: str, window_seconds: int) -> tuple[int, int]:
        """Increment a rate-limit counter and return (new_count, ttl_seconds_remaining)."""
        win = max(1, int(window_seconds))
        if self.mode == "redis" and self._client is not None:
            try:
                count = int(self._client.incr(key))
                if count == 1:
                    self._client.expire(key, win)
                    return count, win
                ttl = int(self._client.ttl(key) or 0)
                if ttl < 0:
                    self._client.expire(key, win)
                    ttl = win
                return count, max(1, ttl)
            except Exception:
                pass
        now = time.monotonic()
        with self._lock:
            self._prune_rates_locked(now)
            entry = self._rate_counters.get(key)
            if entry is None or entry[0] <= now:
                exp = now + win
                self._rate_counters[key] = (exp, 1)
                self._rate_counters.move_to_end(key)
                return 1, win
            exp, cnt = entry
            new_cnt = cnt + 1
            self._rate_counters[key] = (exp, new_cnt)
            self._rate_counters.move_to_end(key)
            return new_cnt, max(1, int(exp - now + 0.999))

    def shutdown(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
                except Exception:
                    pass
        self._proc = None
        if self._job_handle is not None and os.name == "nt":
            try:
                ctypes.windll.kernel32.CloseHandle(self._job_handle)
            except Exception:
                pass
            self._job_handle = None


redis_mgr = RedisManager()
