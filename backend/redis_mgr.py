import json
import socket
import subprocess
import time
from typing import Any, Optional

import redis

from backend.config import REDIS_DATA_DIR, REDIS_EXE


class RedisManager:
    def __init__(self, host: str = "127.0.0.1", port: int = 6379) -> None:
        self.host = host
        self.port = port
        self._client: Optional[redis.Redis] = None
        self._proc: Optional[subprocess.Popen] = None
        self._mem_fallback: dict[str, str] = {}
        self.mode = "memory"

    def _is_port_open(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            return s.connect_ex((self.host, self.port)) == 0

    def ensure_started(self) -> str:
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
                return self.mode
        except Exception:
            self._client = None
        self.mode = "memory"
        return self.mode

    def get_json(self, key: str, default: Any = None) -> Any:
        raw: Optional[str] = None
        if self._client is not None:
            try:
                raw = self._client.get(key)
            except Exception:
                raw = self._mem_fallback.get(key)
        else:
            raw = self._mem_fallback.get(key)
        if not raw:
            return default
        try:
            return json.loads(raw)
        except Exception:
            return default

    def set_json(self, key: str, value: Any, ex: Optional[int] = None) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        self._mem_fallback[key] = raw
        if self._client is not None:
            try:
                self._client.set(key, raw, ex=ex)
            except Exception:
                pass

    def delete(self, key: str) -> None:
        self._mem_fallback.pop(key, None)
        if self._client is not None:
            try:
                self._client.delete(key)
            except Exception:
                pass

    def delete_prefix(self, prefix: str) -> None:
        for k in [k for k in self._mem_fallback if k.startswith(prefix)]:
            self._mem_fallback.pop(k, None)
        if self._client is not None:
            try:
                matched = self._client.keys(f"{prefix}*")
                if matched:
                    self._client.delete(*matched)
            except Exception:
                pass

    def shutdown(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                pass


redis_mgr = RedisManager()
