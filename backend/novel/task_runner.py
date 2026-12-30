"""进程内多书并发创作任务池（上限 4 本并行 + 单书互斥 + writer.lock + SSE 流 + 旧守护冲突探测）。"""
import gc
import json
import os
import queue
import re
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Sequence, Union

from backend.novel import bridge_store
from backend.novel import engines as engine_facade
from backend.novel import illustrations
from backend.novel import manager as novel_manager
from backend.novel import story_memory
from backend.novel.engines.workspace import canonical_engine
from backend.novel.storage import atomic_json, atomic_write, safe_component

MAX_CONCURRENT_BOOKS = 4
LEGACY_BRIDGE_PORT = 27960
LEGACY_SUPERVISOR_PORT = 27961


class TaskCancelled(RuntimeError):
    """任务收到取消信号时在安全检查点抛出。"""


class BookBusyError(RuntimeError):
    """当目标书籍已有进行中任务且调用方要求禁止入队时抛出（对应 HTTP 409）。"""


def _is_loopback_port_listening(port: int, timeout: float = 0.15) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex(("127.0.0.1", port)) == 0
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _probe_legacy_processes() -> list[dict[str, Any]]:
    """轻量探测本机存活的旧 local_bridge.py / launch_daemon.py 进程（严格限时防阻塞）。"""
    found: list[dict[str, Any]] = []
    if os.name == "nt":
        try:
            cmd = (
                "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue "
                "| Where-Object { $_.CommandLine -match 'local_bridge\\.py|launch_daemon\\.py' } "
                "| Select-Object ProcessId, Name, CommandLine | ConvertTo-Json -Compress"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            raw = proc.stdout.strip()
            if raw:
                parsed = json.loads(raw)
                items = parsed if isinstance(parsed, list) else [parsed]
                for item in items:
                    if isinstance(item, dict) and item.get("ProcessId"):
                        found.append(
                            {
                                "pid": int(item["ProcessId"]),
                                "name": str(item.get("Name") or ""),
                                "cmdline": str(item.get("CommandLine") or "")[:300],
                            }
                        )
        except Exception:
            pass
    else:
        try:
            proc = subprocess.run(
                ["ps", "-eo", "pid,args"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            for line in proc.stdout.splitlines():
                if "local_bridge.py" in line or "launch_daemon.py" in line:
                    parts = line.strip().split(None, 1)
                    if parts and parts[0].isdigit():
                        found.append({"pid": int(parts[0]), "name": "python", "cmdline": parts[1][:300]})
        except Exception:
            pass
    return found


def detect_legacy_bridge_conflicts(
    legacy_dirs: Optional[Sequence[Union[str, Path]]] = None,
    *,
    check_ports: bool = True,
    check_processes: bool = True,
    heartbeat_max_age_seconds: float = 60.0,
) -> dict[str, Any]:
    """探测本机是否仍有旧 NovelRemoteHub local_bridge.py / launch_daemon.py 存活以防双头改写。"""
    ports_status = {
        "local_bridge_27960": _is_loopback_port_listening(LEGACY_BRIDGE_PORT) if check_ports else False,
        "launch_daemon_27961": _is_loopback_port_listening(LEGACY_SUPERVISOR_PORT) if check_ports else False,
    }
    health_hits: list[dict[str, Any]] = []
    now = time.time()

    dirs_to_scan: list[Path] = []
    if legacy_dirs:
        dirs_to_scan.extend(Path(d) for d in legacy_dirs if d)
    env_legacy = os.environ.get("NOVEL_HUB_DATA_DIR", "").strip()
    if env_legacy:
        dirs_to_scan.append(Path(env_legacy))

    seen_dirs: set[str] = set()
    for directory in dirs_to_scan:
        try:
            resolved = str(directory.resolve())
        except OSError:
            continue
        if resolved in seen_dirs:
            continue
        seen_dirs.add(resolved)
        health_file = Path(resolved) / ".bridge-health.json"
        if not health_file.is_file():
            continue
        try:
            data = json.loads(health_file.read_text(encoding="utf-8"))
            hb = float(data.get("heartbeat_at") or 0)
            age = now - hb
            if hb > 0 and age <= heartbeat_max_age_seconds:
                health_hits.append(
                    {
                        "path": str(health_file),
                        "pid": data.get("pid"),
                        "phase": data.get("phase"),
                        "age_seconds": round(age, 1),
                    }
                )
        except (OSError, ValueError, TypeError):
            continue

    processes = _probe_legacy_processes() if check_processes else []
    warnings: list[str] = []
    if ports_status["local_bridge_27960"]:
        warnings.append(f"检测到旧版 local_bridge.py 端口 {LEGACY_BRIDGE_PORT} 正在监听")
    if ports_status["launch_daemon_27961"]:
        warnings.append(f"检测到旧版 launch_daemon.py 守护端口 {LEGACY_SUPERVISOR_PORT} 正在监听")
    if health_hits:
        warnings.append(f"检测到旧版 .bridge-health.json 在 {int(heartbeat_max_age_seconds)} 秒内仍有活跃心跳")
    if processes:
        pids = ", ".join(str(p["pid"]) for p in processes)
        warnings.append(f"检测到本机运行中的旧桥接/守护进程（PID: {pids}）")

    has_conflict = bool(warnings)
    message = (
        "；".join(warnings) + "。建议停用旧 NovelRemoteHub 守护进程，避免双头写入同一书库产生冲突。"
        if has_conflict
        else ""
    )
    return {
        "has_conflict": has_conflict,
        "detected": has_conflict,
        "warnings": warnings,
        "message": message,
        "ports": ports_status,
        "health_files": health_hits,
        "processes": processes,
    }


def _strip_markdown_fences(text: str) -> str:
    """剥离 DeepSeek/桌面模型偶发包裹正文的 Markdown 代码围栏。"""
    cleaned = (text or "").strip()
    m = re.match(r"^```[a-zA-Z0-9_-]*\s*\n([\s\S]*?)\n?```\s*$", cleaned)
    if m:
        return m.group(1).strip()
    return cleaned


def _reconcile_stage_filesystem_changes(
    root: Path,
    before_sources: dict[str, str],
    before_fp: str,
    progress: Optional[Callable[[str], None]] = None,
    *,
    allowed_modified_paths: Optional[set[str]] = None,
) -> bool:
    """检查桌面智能体阶段执行期间是否擅自修改历史正文或提前落盘草稿，必要时隔离并恢复干净指纹。"""
    after_sources = story_memory.sources(root)
    if story_memory.fingerprint(after_sources) == before_fp:
        return True
    allowed = allowed_modified_paths or set()
    for name, text in before_sources.items():
        if name in allowed and name in after_sources:
            continue
        if name not in after_sources or story_memory.digest(after_sources[name]) != story_memory.digest(text):
            raise RuntimeError("历史正文发生变化或设定被执行端修改，已停止任务")

    new_files = [name for name in after_sources if name not in before_sources]
    if not new_files:
        return True
    if new_files and all(name.startswith("01_正文/") for name in new_files):
        quarantine_dir = root / ".story-memory" / "quarantine"
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        gc.collect()
        for name in new_files:
            src_p = root / name
            dst_p = quarantine_dir / f"{src_p.name}.{uuid.uuid4().hex[:8]}.bak"
            for attempt in range(8):
                try:
                    src_p.rename(dst_p)
                    break
                except OSError:
                    time.sleep(0.15 * (attempt + 1))
                    try:
                        src_p.unlink()
                        break
                    except OSError:
                        pass
                    gc.collect()
        reconciled = story_memory.sources(root)
        if story_memory.fingerprint(reconciled) == before_fp or (
            allowed
            and set(reconciled.keys()) == set(before_sources.keys())
            and all(
                name in allowed or story_memory.digest(reconciled[name]) == story_memory.digest(before_sources[name])
                for name in before_sources
            )
        ):
            if progress:
                progress("检测到执行端提前创建了章节文件，已自动移入隔离区并由系统接管合规发布流程")
            return True
    raise RuntimeError("历史正文发生变化或设定被执行端修改，已停止任务")


class NovelTaskRunner:
    """进程内多书并发 AI 创作任务调度池（最多 4 本并行 + 单书排他锁 + SQLite 回调 + SSE 流）。"""

    def __init__(
        self,
        books_dir: Union[str, Path],
        data_dir: Union[str, Path],
        *,
        max_concurrent_books: int = MAX_CONCURRENT_BOOKS,
        is_cloud: bool = False,
        on_save_task: Optional[Callable[[dict[str, Any]], None]] = None,
        on_load_tasks: Optional[Callable[[], list[dict[str, Any]]]] = None,
        on_chapter_saved: Optional[Callable[[str, str], None]] = None,
        on_save_revision: Optional[Callable[..., Optional[int]]] = None,
        on_book_changed: Optional[Callable[[str], None]] = None,
        custom_executor: Optional[Callable[[dict[str, Any], Callable[[str], None], Callable[[], None]], dict[str, Any]]] = None,
    ) -> None:
        self.books_dir = Path(books_dir).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.max_concurrent_books = max(1, int(max_concurrent_books))
        self.is_cloud = bool(is_cloud)
        self.on_save_task = on_save_task
        self.on_load_tasks = on_load_tasks
        self.on_chapter_saved = on_chapter_saved
        self.on_save_revision = on_save_revision
        self.on_book_changed = on_book_changed
        self._custom_executor = custom_executor

        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._queue: list[str] = []
        self._active_by_book: dict[str, str] = {}
        self._worker_threads: dict[str, threading.Thread] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._request_index: dict[str, str] = {}

        self._sub_lock = threading.Lock()
        self._subscribers: dict[str, tuple[Optional[str], Optional[str], queue.Queue[dict[str, Any]]]] = {}
        self._engine_cache: dict[str, Any] = {"ts": 0.0, "data": None}
        self._shutdown = False

        if self.on_load_tasks:
            try:
                for row in self.on_load_tasks() or []:
                    tid = str(row.get("task_id") or row.get("id") or "")
                    if not tid:
                        continue
                    normalized = self._normalize_loaded_task(row)
                    self._tasks[tid] = normalized
            except Exception:
                pass

    def _normalize_loaded_task(self, row: dict[str, Any]) -> dict[str, Any]:
        tid = str(row.get("task_id") or row.get("id"))
        logs = list(row.get("logs") or row.get("progress_log") or [])
        params = dict(row.get("params") or row.get("extra_data") or {})
        extra_data = dict(row.get("extra_data") or params)
        exec_mode = str(
            row.get("execution_mode")
            or params.get("execution_mode")
            or extra_data.get("execution_mode")
            or "local"
        )
        if exec_mode not in ("local", "remote_desktop"):
            exec_mode = "local"
        action = str(row.get("action") or params.get("action") or "creative_instruction")
        return {
            "id": tid,
            "task_id": tid,
            "book_id": str(row.get("book_id") or ""),
            "action": action,
            "workflow": str(row.get("workflow") or "serial"),
            "engine": str(row.get("engine") or "deepseek"),
            "model": str(row.get("model") or ""),
            "effort": str(row.get("effort") or ""),
            "execution_mode": exec_mode,
            "status": str(row.get("status") or "failed"),
            "stage": str(row.get("stage") or ""),
            "progress": int(row.get("progress") or 0),
            "chapter_count": int(row.get("chapter_count") or 1),
            "prompt": str(row.get("prompt") or ""),
            "logs": logs,
            "progress_log": logs,
            "result": dict(row.get("result") or {}),
            "error": str(row.get("error") or ""),
            "cancel_requested": bool(row.get("cancel_requested", False)),
            "extra_data": extra_data,
            "params": params,
            "created_at": float(row.get("created_at") or time.time()),
            "updated_at": float(row.get("updated_at") or time.time()),
            "lease_updated_at": float(row.get("lease_updated_at") or row.get("updated_at") or time.time()),
            "completed_at": row.get("completed_at"),
        }

    def _snapshot_task(self, task: dict[str, Any]) -> dict[str, Any]:
        extra_copy = dict(task.get("extra_data") or {})
        params_copy = dict(task.get("params") or extra_copy)
        params_copy.setdefault("execution_mode", str(task.get("execution_mode") or "local"))
        params_copy.setdefault("action", str(task.get("action") or "creative_instruction"))
        return {
            **task,
            "logs": list(task.get("logs", [])),
            "progress_log": list(task.get("logs", [])),
            "result": dict(task.get("result") or {}),
            "extra_data": extra_copy,
            "params": params_copy,
        }

    def _persist_task(self, task: dict[str, Any]) -> None:
        if self.on_save_task:
            try:
                self.on_save_task(self._snapshot_task(task))
            except Exception:
                pass

    def _publish_event(self, event_type: str, data: dict[str, Any]) -> None:
        book_id = data.get("book_id")
        task_id = data.get("task_id") or data.get("id")
        payload = {"event": event_type, "data": data, "ts": time.time()}
        with self._sub_lock:
            subs = list(self._subscribers.values())
        for filter_book, filter_task, q in subs:
            if filter_book and book_id and filter_book != book_id:
                continue
            if filter_task and task_id and filter_task != task_id:
                continue
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def subscribe(
        self,
        book_id: Optional[str] = None,
        task_id: Optional[str] = None,
        *,
        maxsize: int = 256,
    ) -> tuple[str, queue.Queue[dict[str, Any]]]:
        """订阅任务状态与实时日志事件流。"""
        sub_id = uuid.uuid4().hex
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=maxsize)
        with self._sub_lock:
            self._subscribers[sub_id] = (book_id, task_id, q)
        return sub_id, q

    def unsubscribe(self, sub_id: str) -> None:
        with self._sub_lock:
            self._subscribers.pop(sub_id, None)

    def iter_sse_events(
        self,
        book_id: Optional[str] = None,
        task_id: Optional[str] = None,
        *,
        heartbeat_seconds: float = 15.0,
        stop_event: Optional[threading.Event] = None,
    ) -> Iterator[str]:
        """产出标准 SSE 文本帧（先推送 snapshot，再流式推送 task_update / task_log / chapter_written / ping）。"""
        sub_id, q = self.subscribe(book_id=book_id, task_id=task_id)
        try:
            initial = {
                "tasks": self.list_tasks(book_id=book_id, limit=50),
                "active_count": self.active_count(),
            }
            yield f"event: snapshot\ndata: {json.dumps(initial, ensure_ascii=False)}\n\n"
            while not self._shutdown and not (stop_event and stop_event.is_set()):
                try:
                    item = q.get(timeout=max(0.2, heartbeat_seconds))
                except queue.Empty:
                    yield f"event: ping\ndata: {json.dumps({'ts': time.time()}, ensure_ascii=False)}\n\n"
                    continue
                ev_name = item["event"]
                ev_json = json.dumps(item["data"], ensure_ascii=False)
                yield f"event: {ev_name}\ndata: {ev_json}\n\n"
        finally:
            self.unsubscribe(sub_id)

    def recover_on_startup(self) -> dict[str, Any]:
        """启动恢复：重放每本书未完成的 2PC 提交，并将进程重启中断的旧运行任务收敛为 failed。"""
        recovered_books: dict[str, list[str]] = {}
        recovery_errors: dict[str, str] = {}
        if self.books_dir.is_dir():
            for entry in sorted(self.books_dir.iterdir(), key=lambda p: p.name):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                try:
                    commits = story_memory.recover_commits(entry)
                    if commits:
                        recovered_books[entry.name] = commits
                except (OSError, ValueError, RuntimeError, KeyError) as exc:
                    recovery_errors[entry.name] = str(exc)

        interrupted: list[str] = []
        with self._lock:
            now = time.time()
            for task in self._tasks.values():
                if task["status"] in ("queued", "running"):
                    is_remote = task.get("execution_mode") == "remote_desktop"
                    task["status"] = "failed"
                    task["stage"] = "interrupted"
                    task["error"] = (
                        "云端服务重启导致远程创作会话中断，请检查电脑端结果后重试"
                        if is_remote
                        else "应用重启导致未完成任务中断，请核对已落盘章节或草稿后重试"
                    )
                    task["updated_at"] = now
                    task["completed_at"] = now
                    task["logs"].append(f"[{time.strftime('%H:%M:%S')}] {task['error']}")
                    self._persist_task(task)
                    interrupted.append(task["task_id"])
        return {
            "recovered_commits": recovered_books,
            "recovery_errors": recovery_errors,
            "interrupted_tasks": interrupted,
        }

    def invalidate_engine_cache(self) -> None:
        """立即清空三引擎探测缓存（保存全局设置或成功唤醒引擎后调用）。"""
        self._engine_cache = {"ts": 0.0, "data": None}

    def discover_engines(self, force_refresh: bool = False) -> dict[str, Any]:
        """探测本机或云端三引擎目录（30 秒内命中缓存，支持强制刷新）。"""
        now = time.time()
        cached = self._engine_cache.get("data")
        if not force_refresh and cached and (now - float(self._engine_cache.get("ts", 0.0))) < 30.0:
            return cached
        data = engine_facade.catalog(
            workspace_root=self.books_dir,
            config_dir=self.data_dir,
            is_cloud=self.is_cloud,
        )
        self._engine_cache = {"ts": now, "data": data}
        return data

    def active_count(self) -> int:
        with self._lock:
            return len(self._active_by_book)

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            task = self._tasks.get(task_id)
            return self._snapshot_task(task) if task else None

    def get_active_task_for_book(self, book_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            tid = self._active_by_book.get(book_id)
            if tid and tid in self._tasks:
                return self._snapshot_task(self._tasks[tid])
            for queued_id in self._queue:
                task = self._tasks.get(queued_id)
                if task and task["book_id"] == book_id and task["status"] == "queued":
                    return self._snapshot_task(task)
            return None

    def list_tasks(
        self,
        book_id: Optional[str] = None,
        *,
        active_only: bool = False,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._tasks.values())
            if book_id:
                items = [t for t in items if t["book_id"] == book_id]
            if active_only:
                items = [t for t in items if t["status"] in ("queued", "running")]
            if status:
                items = [t for t in items if t["status"] == status]
            items.sort(key=lambda t: t["created_at"], reverse=True)
            return [self._snapshot_task(t) for t in items[: max(1, limit)]]

    def submit_task(
        self,
        book_id: str,
        *,
        action: str = "creative_instruction",
        workflow: Optional[str] = None,
        prompt: str = "",
        engine: str = "deepseek",
        model: Optional[str] = None,
        effort: Optional[str] = None,
        chapter_count: int = 1,
        extra_data: Optional[dict[str, Any]] = None,
        preferences_snapshot: Optional[dict[str, Any]] = None,
        request_id: Optional[str] = None,
        reject_if_busy: bool = False,
        execution_mode: str = "local",
    ) -> dict[str, Any]:
        """提交创作任务进入进程内并发池，保证同书互斥与最多 4 本并行。"""
        clean_book = safe_component(str(book_id or "").strip())
        resolved_engine = canonical_engine(engine)
        resolved_exec_mode = "remote_desktop" if execution_mode == "remote_desktop" else "local"
        resolved_workflow = workflow or (
            "create_new_novel"
            if action == "create_new_novel"
            else "repair_chapter"
            if action == "repair_chapter"
            else "extras"
            if action in ("generate_chapter_illustrations", "generate_chapter_notes")
            else "serial"
        )
        if resolved_workflow == "serial":
            chapter_count = novel_manager.validate_chapter_count(int(chapter_count))
        else:
            chapter_count = max(1, int(chapter_count or 1))

        with self._lock:
            if request_id and request_id in self._request_index:
                existing = self._tasks.get(self._request_index[request_id])
                if existing is not None:
                    return self._snapshot_task(existing)

            busy = clean_book in self._active_by_book or any(
                self._tasks[qid]["book_id"] == clean_book and self._tasks[qid]["status"] == "queued"
                for qid in self._queue
                if qid in self._tasks
            )
            if busy and reject_if_busy:
                raise BookBusyError(f"作品《{clean_book}》当前已有进行中的创作任务，请等待完成后再提交")

            tid = uuid.uuid4().hex
            now = time.time()
            extra = dict(extra_data or {})
            extra.setdefault("workflow", resolved_workflow)
            extra.setdefault("chapter_count", chapter_count)
            extra["execution_mode"] = resolved_exec_mode
            extra["action"] = action
            if preferences_snapshot is not None:
                extra["preferences_snapshot"] = dict(preferences_snapshot)

            initial_stage = "waiting_desktop" if resolved_exec_mode == "remote_desktop" else "queued"
            initial_log = (
                f"[{time.strftime('%H:%M:%S')}] 远程任务已入队，等待 Windows 电脑桌面端领单执行（引擎：{resolved_engine}，工作流：{resolved_workflow}）"
                if resolved_exec_mode == "remote_desktop"
                else f"[{time.strftime('%H:%M:%S')}] 任务已入队（引擎：{resolved_engine}，工作流：{resolved_workflow}）"
            )
            task: dict[str, Any] = {
                "id": tid,
                "task_id": tid,
                "book_id": clean_book,
                "action": action,
                "workflow": resolved_workflow,
                "engine": resolved_engine,
                "model": str(model or ""),
                "effort": str(effort or ""),
                "execution_mode": resolved_exec_mode,
                "status": "queued",
                "stage": initial_stage,
                "progress": 0,
                "chapter_count": chapter_count,
                "prompt": str(prompt or ""),
                "logs": [initial_log],
                "progress_log": [initial_log],
                "result": {},
                "error": "",
                "cancel_requested": False,
                "extra_data": extra,
                "params": dict(extra),
                "created_at": now,
                "updated_at": now,
                "lease_updated_at": now,
                "completed_at": None,
            }
            self._tasks[tid] = task
            self._cancel_events[tid] = threading.Event()
            if request_id:
                self._request_index[request_id] = tid
            self._queue.append(tid)
            self._persist_task(task)
            snapshot = self._snapshot_task(task)

        self._publish_event("task_update", snapshot)
        if resolved_exec_mode == "remote_desktop":
            bridge_store.notify_poll_waiters()
        else:
            self._schedule()
        return self.get_task(tid) or snapshot

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        """取消排队中或执行中的任务；排队任务立即终止，执行中任务在下一检查点安全中断。"""
        notify_remote_cancel = False
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(f"任务不存在：{task_id}")
            if task["status"] in ("completed", "failed", "cancelled"):
                return self._snapshot_task(task)
            task["cancel_requested"] = True
            ev = self._cancel_events.get(task_id)
            if ev is not None:
                ev.set()
            now = time.time()
            if task["status"] == "queued":
                if task_id in self._queue:
                    self._queue.remove(task_id)
                task["status"] = "cancelled"
                task["stage"] = "cancelled"
                task["error"] = "用户已取消排队任务"
                task["updated_at"] = now
                task["completed_at"] = now
                task["logs"].append(f"[{time.strftime('%H:%M:%S')}] 任务在排队阶段已取消")
            else:
                task["stage"] = "cancelling"
                task["updated_at"] = now
                task["logs"].append(f"[{time.strftime('%H:%M:%S')}] 已收到取消请求，正在安全停止当前阶段...")
                if task.get("execution_mode") == "remote_desktop":
                    notify_remote_cancel = True
            self._persist_task(task)
            snapshot = self._snapshot_task(task)

        if notify_remote_cancel:
            bridge_store.enqueue_cancel(task_id)
        self._publish_event("task_update", snapshot)
        self._schedule()
        return snapshot

    def _schedule(self) -> None:
        with self._lock:
            if self._shutdown:
                return
            local_active_count = sum(
                1
                for tid in self._active_by_book.values()
                if self._tasks.get(tid, {}).get("execution_mode", "local") != "remote_desktop"
            )
            remaining: list[str] = []
            for tid in self._queue:
                task = self._tasks.get(tid)
                if not task or task["status"] != "queued":
                    continue
                if task.get("execution_mode") == "remote_desktop":
                    remaining.append(tid)
                    continue
                book_id = task["book_id"]
                if book_id in self._active_by_book or local_active_count >= self.max_concurrent_books:
                    remaining.append(tid)
                    continue
                task["status"] = "running"
                task["stage"] = "running"
                task["updated_at"] = time.time()
                self._active_by_book[book_id] = tid
                local_active_count += 1
                self._persist_task(task)
                thread = threading.Thread(
                    target=self._run_worker,
                    args=(tid,),
                    daemon=True,
                    name=f"NovelTask-{book_id[:16]}-{tid[:6]}",
                )
                self._worker_threads[tid] = thread
                self._publish_event("task_update", self._snapshot_task(task))
                thread.start()
            self._queue = remaining

    # ----------------- 云端-桌面端远程任务协同接口 -----------------

    def get_local_busy_state(self) -> dict[str, Any]:
        """返回本地执行器当前忙书单与剩余可用并发槽位（供桌面端 /api/bridge/poll 上报）。"""
        with self._lock:
            active_books = sorted(self._active_by_book.keys())
            active_tids = sorted(self._active_by_book.values())
            slots = max(0, self.max_concurrent_books - len(self._active_by_book))
            return {
                "active_book_ids": active_books,
                "active_task_ids": active_tids,
                "available_slots": slots,
            }

    def has_claimable_remote_tasks(self, desktop_active_books: Optional[Sequence[str]] = None) -> bool:
        """检查队列中是否存在可立即下发给桌面端的远程任务。"""
        busy_remote = {str(b) for b in (desktop_active_books or ()) if str(b)}
        with self._lock:
            for tid in self._queue:
                task = self._tasks.get(tid)
                if not task or task["status"] != "queued" or task.get("cancel_requested"):
                    continue
                if task.get("execution_mode") != "remote_desktop":
                    continue
                if task["book_id"] in self._active_by_book or task["book_id"] in busy_remote:
                    continue
                return True
            return False

    def list_running_remote_tasks(self) -> list[dict[str, Any]]:
        """列出云端所有处于 running 状态的远程桌面任务。"""
        with self._lock:
            return [
                self._snapshot_task(t)
                for t in self._tasks.values()
                if t.get("execution_mode") == "remote_desktop" and t["status"] == "running"
            ]

    def get_cancelling_remote_task_ids(self) -> list[str]:
        """列出云端已请求取消但仍在运行中的远程任务 ID。"""
        with self._lock:
            return [
                str(t["task_id"])
                for t in self._tasks.values()
                if t.get("execution_mode") == "remote_desktop"
                and t["status"] == "running"
                and bool(t.get("cancel_requested"))
            ]

    def claim_remote_tasks(
        self,
        *,
        active_book_ids: Optional[Sequence[str]] = None,
        available_slots: int = MAX_CONCURRENT_BOOKS,
    ) -> list[dict[str, Any]]:
        """为在线桌面端原子领单，严格保证单书串行与桌面可用槽位上限。"""
        desktop_busy = {str(b) for b in (active_book_ids or ()) if str(b)}
        slots = max(0, int(available_slots))
        if slots <= 0:
            return []

        claimed: list[dict[str, Any]] = []
        with self._lock:
            now = time.time()
            remaining: list[str] = []
            for tid in self._queue:
                task = self._tasks.get(tid)
                if not task or task["status"] != "queued":
                    continue
                if (
                    task.get("execution_mode") != "remote_desktop"
                    or task.get("cancel_requested")
                    or slots <= 0
                    or task["book_id"] in self._active_by_book
                    or task["book_id"] in desktop_busy
                ):
                    remaining.append(tid)
                    continue
                book_id = task["book_id"]
                task["status"] = "running"
                task["stage"] = "desktop_running"
                task["updated_at"] = now
                task["lease_updated_at"] = now
                task["logs"].append(f"[{time.strftime('%H:%M:%S')}] 已下发至 Windows 电脑桌面端执行")
                self._active_by_book[book_id] = tid
                desktop_busy.add(book_id)
                slots -= 1
                self._persist_task(task)
                claimed.append(self._snapshot_task(task))
            self._queue = remaining

        for snap in claimed:
            self._publish_event("task_update", snap)
        return claimed

    def update_remote_progress(
        self,
        task_id: str,
        *,
        stage: Optional[str] = None,
        progress: Optional[int] = None,
        logs: Optional[Sequence[str]] = None,
        heartbeat_only: bool = False,
    ) -> dict[str, Any]:
        """接收桌面端远程任务心跳、阶段、百分比与实时日志，并转发 SSE。"""
        log_events: list[dict[str, Any]] = []
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(f"任务不存在：{task_id}")
            if task["status"] in ("completed", "failed", "cancelled"):
                return {
                    "ok": False,
                    "terminal": True,
                    "status": task["status"],
                    "cancel_requested": bool(task.get("cancel_requested")),
                }
            now = time.time()
            task["lease_updated_at"] = now
            task["updated_at"] = now
            if not heartbeat_only:
                if stage is not None and not task.get("cancel_requested"):
                    task["stage"] = str(stage)[:64]
                if progress is not None:
                    task["progress"] = max(0, min(100, int(progress)))
                for raw_line in logs or ():
                    text = str(raw_line or "").strip()[:4000]
                    if not text:
                        continue
                    line = text if re.match(r"^\[\d{2}:\d{2}:\d{2}\]", text) else f"[{time.strftime('%H:%M:%S')}] {text}"
                    task["logs"].append(line)
                    log_events.append(
                        {
                            "task_id": task_id,
                            "book_id": task["book_id"],
                            "line": line,
                            "stage": task["stage"],
                            "progress": task["progress"],
                        }
                    )
                if len(task["logs"]) > 200:
                    task["logs"] = task["logs"][-200:]
                task["progress_log"] = task["logs"]
            self._persist_task(task)
            res = {
                "ok": True,
                "terminal": False,
                "status": task["status"],
                "cancel_requested": bool(task.get("cancel_requested")),
            }

        bridge_store.touch_task_lease(task_id)
        for ev in log_events:
            self._publish_event("task_log", ev)
        return res

    def complete_remote_task(
        self,
        task_id: str,
        *,
        result: Optional[dict[str, Any]] = None,
        summary: str = "",
        sync_revision: str = "",
    ) -> dict[str, Any]:
        """标记远程桌面任务顺利完成并释放单书排他锁。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(f"任务不存在：{task_id}")
            if task["status"] in ("completed", "failed", "cancelled"):
                raise bridge_store.BridgeStaleTaskError("任务已终止，拒绝延迟回写")
            now = time.time()
            res_obj = dict(result or {})
            if summary and not res_obj.get("summary"):
                res_obj["summary"] = str(summary)
            if sync_revision:
                res_obj["sync_revision"] = str(sync_revision)
            task["status"] = "completed"
            task["stage"] = "completed"
            task["progress"] = 100
            task["result"] = res_obj
            task["updated_at"] = now
            task["lease_updated_at"] = now
            task["completed_at"] = now
            summary_line = str(res_obj.get("summary") or summary or "远程桌面任务已完成")
            task["logs"].append(f"[{time.strftime('%H:%M:%S')}] {summary_line}")
            if len(task["logs"]) > 200:
                task["logs"] = task["logs"][-200:]
            task["progress_log"] = task["logs"]
            book_id = task["book_id"]
            if self._active_by_book.get(book_id) == task_id:
                self._active_by_book.pop(book_id, None)
            self._persist_task(task)
            snapshot = self._snapshot_task(task)

        bridge_store.clear_task_lease(task_id)
        self._publish_event("task_update", snapshot)
        self._schedule()
        return snapshot

    def fail_remote_task(
        self,
        task_id: str,
        *,
        error: str,
        conflict: bool = False,
        conflicts: Optional[list[dict[str, Any]]] = None,
        cancelled: bool = False,
        lease_expired: bool = False,
    ) -> dict[str, Any]:
        """标记远程桌面任务失败、冲突或已取消，并释放单书排他锁。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(f"任务不存在：{task_id}")
            if task["status"] in ("completed", "failed", "cancelled"):
                if lease_expired:
                    return self._snapshot_task(task)
                raise bridge_store.BridgeStaleTaskError("任务已终止，拒绝延迟回写")
            now = time.time()
            final_status = "cancelled" if (cancelled and not conflict and not lease_expired) else "failed"
            task["status"] = final_status
            task["stage"] = final_status
            task["error"] = str(error or "远程任务执行失败")[:2000]
            task["updated_at"] = now
            task["lease_updated_at"] = now
            task["completed_at"] = now
            if conflict or conflicts:
                merged_res = dict(task.get("result") or {})
                merged_res["conflict"] = bool(conflict)
                merged_res["conflicts"] = list(conflicts or [])
                task["result"] = merged_res
            prefix = "已取消" if final_status == "cancelled" else "执行失败"
            task["logs"].append(f"[{time.strftime('%H:%M:%S')}] {prefix}：{task['error']}")
            if len(task["logs"]) > 200:
                task["logs"] = task["logs"][-200:]
            task["progress_log"] = task["logs"]
            book_id = task["book_id"]
            if self._active_by_book.get(book_id) == task_id:
                self._active_by_book.pop(book_id, None)
            if task_id in self._queue:
                self._queue.remove(task_id)
            self._persist_task(task)
            snapshot = self._snapshot_task(task)

        bridge_store.clear_task_lease(task_id)
        self._publish_event("task_update", snapshot)
        self._schedule()
        return snapshot

    def publish_chapter_written(
        self,
        task_id: str,
        book_id: str,
        rel_path: str,
        filename: Optional[str] = None,
    ) -> None:
        """向 SSE 订阅者广播章节写入事件（供远程同步落盘后实时刷新阅读目录）。"""
        self._publish_event(
            "chapter_written",
            {
                "task_id": task_id,
                "book_id": book_id,
                "rel_path": rel_path,
                "filename": filename or Path(rel_path).name,
            },
        )

    def publish_bridge_status(self, status_payload: dict[str, Any]) -> None:
        """向 SSE 订阅者广播桌面端桥接在线/离线状态变化。"""
        self._publish_event("bridge_status", dict(status_payload or {}))

    def _append_log(self, task_id: str, message: str, *, stage: Optional[str] = None, progress: Optional[int] = None) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {str(message)[:4000]}"
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            task["logs"].append(line)
            if len(task["logs"]) > 200:
                task["logs"] = task["logs"][-200:]
            task["progress_log"] = task["logs"]
            if stage is not None:
                task["stage"] = stage
            if progress is not None:
                task["progress"] = max(0, min(100, int(progress)))
            task["updated_at"] = time.time()
            self._persist_task(task)
            book_id = task["book_id"]
            cur_progress = task["progress"]
            cur_stage = task["stage"]
        self._publish_event(
            "task_log",
            {"task_id": task_id, "book_id": book_id, "line": line, "stage": cur_stage, "progress": cur_progress},
        )

    def _run_worker(self, task_id: str) -> None:
        book_id = ""
        try:
            with self._lock:
                task = self._tasks[task_id]
                book_id = task["book_id"]
                cancel_event = self._cancel_events[task_id]

            def _cancel_check() -> None:
                if cancel_event.is_set() or self._shutdown:
                    raise TaskCancelled("任务已取消，安全停止创作流程")

            def _progress(msg: str) -> None:
                _cancel_check()
                # 自动从“续写进度 X/Y”推断百分比
                pct: Optional[int] = None
                m = re.search(r"续写进度\s*(\d+)/(\d+)", msg)
                if m and int(m.group(2)) > 0:
                    pct = int(round(int(m.group(1)) * 100 / int(m.group(2))))
                self._append_log(task_id, msg, progress=pct)

            _cancel_check()
            if self._custom_executor is not None:
                result = self._custom_executor(self.get_task(task_id) or {}, _progress, _cancel_check)
            else:
                result = self._execute_task(task_id, _progress, _cancel_check)

            _cancel_check()
            with self._lock:
                task = self._tasks[task_id]
                task["status"] = "completed"
                task["stage"] = "completed"
                task["progress"] = 100
                task["result"] = result if isinstance(result, dict) else {"summary": str(result)}
                task["updated_at"] = time.time()
                task["completed_at"] = task["updated_at"]
                summary = task["result"].get("summary") or "任务已完成"
                task["logs"].append(f"[{time.strftime('%H:%M:%S')}] {summary}")
                self._persist_task(task)
                snapshot = self._snapshot_task(task)
            self._publish_event("task_update", snapshot)
        except TaskCancelled as exc:
            with self._lock:
                task = self._tasks[task_id]
                task["status"] = "cancelled"
                task["stage"] = "cancelled"
                task["error"] = str(exc)
                task["updated_at"] = time.time()
                task["completed_at"] = task["updated_at"]
                task["logs"].append(f"[{time.strftime('%H:%M:%S')}] {exc}")
                self._persist_task(task)
                snapshot = self._snapshot_task(task)
            self._publish_event("task_update", snapshot)
        except Exception as exc:
            with self._lock:
                task = self._tasks[task_id]
                task["status"] = "failed"
                task["stage"] = "failed"
                task["error"] = str(exc)
                task["updated_at"] = time.time()
                task["completed_at"] = task["updated_at"]
                task["logs"].append(f"[{time.strftime('%H:%M:%S')}] 执行失败：{exc}")
                self._persist_task(task)
                snapshot = self._snapshot_task(task)
            self._publish_event("task_update", snapshot)
        finally:
            with self._lock:
                if book_id and self._active_by_book.get(book_id) == task_id:
                    self._active_by_book.pop(book_id, None)
                self._worker_threads.pop(task_id, None)
            self._schedule()

    def _desktop_stage(
        self,
        book_root: Path,
        book_id: str,
        prompt: str,
        engine: str,
        model: Optional[str],
        effort: Optional[str],
        progress: Callable[[str], None],
        cancel_check: Callable[[], None],
        session: Optional[dict[str, Any]] = None,
    ) -> str:
        stage_title = "审稿" if prompt.startswith(("【阶段 一致性审核】", "【阶段 修复审核格式】")) else "写作"
        curr_root_str = str(book_root.resolve())
        if session is not None:
            prev_root = session.get("book_root")
            if session.get("id") and prev_root and prev_root != curr_root_str:
                raise ValueError("批次会话属于其他作品，已停止续接")
            session["book_root"] = curr_root_str

        before_sources = story_memory.sources(book_root)
        before_fp = story_memory.fingerprint(before_sources)
        resolved_engine = canonical_engine(engine)

        if resolved_engine == "antigravity":
            ready, msg = engine_facade.antigravity.ensure_antigravity_running(progress)
            if not ready:
                raise RuntimeError(msg)
            marker = uuid.uuid4().hex
            response_contract = "完整章节正文" if prompt.startswith(("【阶段 生成草稿】", "【阶段 修订草稿】")) else "单个 JSON 对象"
            if "分章大纲自动推演与补全指令" in prompt:
                response_contract = "完整分章细纲 Markdown"
            instruction = (
                "【系统铁律：本阶段为纯文本生成，严禁调用任何工具】\n"
                f"本阶段最终回复输出{response_contract}，软件负责保存文件与校验来源。\n\n"
                f"{prompt}\n\n"
                f"【本次阶段编号 {marker}】\n"
                f"最终回复输出{response_contract}。"
            )
            if session is not None and session.get("id"):
                conv = engine_facade.continue_conversation(
                    session["id"],
                    instruction,
                    workspace_root=self.books_dir,
                    model=model or None,
                    engine="antigravity",
                    effort=effort or None,
                )
            else:
                conv = engine_facade.new_conversation(
                    instruction,
                    f"【{stage_title}】《{book_id}》",
                    workspace_root=self.books_dir,
                    model=model or None,
                    engine="antigravity",
                    effort=effort or None,
                )
                if session is not None:
                    session["id"] = conv
            result = engine_facade.antigravity.wait_for_response(
                conv, marker, progress, cancel_check=cancel_check
            )
            _reconcile_stage_filesystem_changes(book_root, before_sources, before_fp, progress)
            return result

        # Codex 阶段通过落盘文件 + 回执完成
        output = book_root / ".story-memory" / "agent-results" / f"{uuid.uuid4().hex}.txt"
        output.parent.mkdir(parents=True, exist_ok=True)
        receipt = self.books_dir / ".hub-results" / f"{uuid.uuid4().hex}.json"
        receipt.parent.mkdir(parents=True, exist_ok=True)
        instruction = (
            f"当前作品根目录 `{book_root}`。只将本阶段要求的 JSON 或正文写入 `{output}`，"
            f"完成后将 UTF-8 JSON 回执写入 `{receipt}`（结构 {{\"summary\":\"完成\",\"files\":[\"{output}\"]}}）。\n\n"
            f"{prompt}"
        )
        if session is not None and session.get("id"):
            conv = engine_facade.continue_conversation(
                session["id"],
                instruction,
                workspace_root=self.books_dir,
                model=model or None,
                engine="codex",
                effort=effort or None,
            )
        else:
            conv = engine_facade.new_conversation(
                instruction,
                f"【{stage_title}】《{book_id}》",
                workspace_root=self.books_dir,
                model=model or None,
                engine="codex",
                effort=effort or None,
            )
            if session is not None:
                session["id"] = conv
        engine_facade.wait_for_receipt(receipt, conv, progress, "codex", cancel_check=cancel_check)
        _reconcile_stage_filesystem_changes(book_root, before_sources, before_fp, progress)
        if not output.is_file():
            raise RuntimeError("Codex 执行端未保存本阶段结果文件")
        return output.read_text(encoding="utf-8-sig")

    def _run_desktop_receipt_task(
        self,
        prompt: str,
        title: str,
        engine: str,
        model: Optional[str],
        effort: Optional[str],
        progress: Callable[[str], None],
        cancel_check: Callable[[], None],
    ) -> dict[str, Any]:
        resolved_engine = canonical_engine(engine)
        if resolved_engine == "antigravity":
            ready, msg = engine_facade.antigravity.ensure_antigravity_running(progress)
            if not ready:
                raise RuntimeError(msg)
        receipt = self.books_dir / ".hub-results" / f"{uuid.uuid4().hex}.json"
        receipt.parent.mkdir(parents=True, exist_ok=True)
        full_prompt = (
            prompt
            + f"\n完成所有操作后，最后一步将 UTF-8 JSON 回执写入 {receipt}。\n"
            '结构为 {"summary":"实际完成内容","files":["实际写入文件的绝对路径"]}；失败写 {"error":"原因"}。\n'
        )
        conv = engine_facade.new_conversation(
            full_prompt,
            title,
            workspace_root=self.books_dir,
            model=model or None,
            engine=resolved_engine,
            effort=effort or None,
        )
        progress(f"已在本地工作区建立 {resolved_engine} 会话 {conv}")
        result = engine_facade.wait_for_receipt(
            receipt, conv, progress, resolved_engine, cancel_check=cancel_check
        )
        if not isinstance(result.get("summary"), str) or not isinstance(result.get("files"), list):
            raise ValueError("执行端回执缺少有效 summary 或 files 列表")
        for filename in result["files"]:
            target = Path(filename).resolve()
            if not target.is_relative_to(self.books_dir) or not target.is_file():
                raise ValueError(f"回执包含越界或不存在的文件路径：{filename}")
        return {"conversation_id": conv, "summary": result["summary"], "files": result["files"]}

    def _execute_task(
        self,
        task_id: str,
        progress: Callable[[str], None],
        cancel_check: Callable[[], None],
    ) -> dict[str, Any]:
        task = self.get_task(task_id)
        if not task:
            raise KeyError(task_id)
        book_id = task["book_id"]
        action = task["action"]
        workflow = task["workflow"]
        engine = canonical_engine(task["engine"])
        model = task["model"] or None
        effort = task["effort"] or None
        extra = task["extra_data"]
        user_prompt = task["prompt"]

        if action == "wake_engine":
            if engine == "codex":
                engine_facade.codex.CLIENT.wake(workspace_root=self.books_dir)
                return {"summary": "ChatGPT（Codex）本地工作区已连接"}
            if engine == "antigravity":
                ok, msg = engine_facade.antigravity.ensure_antigravity_running(progress)
                if not ok:
                    raise RuntimeError(msg)
                return {"summary": msg}
            cfg = engine_facade.deepseek.get_deepseek_config(self.data_dir)
            ok, msg = engine_facade.deepseek.test_api_key(
                cfg["api_key"], cfg["base_url"], saved_base_url=cfg["base_url"], using_saved_key=True
            )
            if not ok:
                raise RuntimeError(msg)
            return {"summary": msg}

        if action == "create_new_novel" or workflow == "create_new_novel":
            novel_type = str(extra.get("novel_type") or extra.get("scale_type") or "million_long")
            genre = str(extra.get("genre") or "科幻修真 / 网文")
            author = str(extra.get("author") or "作者")
            description = str(extra.get("description") or extra.get("concept") or user_prompt)
            try:
                bpath_str, _ = novel_manager.get_book_path(book_id, self.books_dir, fuzzy=False)
                book_root = Path(bpath_str)
            except FileNotFoundError:
                created = novel_manager.create_book(
                    book_id,
                    self.books_dir,
                    author=author,
                    genre=genre,
                    novel_type=novel_type,
                    description=description,
                    create_starter_setting=False,
                )
                book_root = Path(created["path"])

            with story_memory.writer_lock(book_root, timeout=1.0):
                progress(f"正在为《{book_id}》初始化全套设定集...")
                settings_dir = book_root / "00_设定集"
                if engine == "deepseek":
                    prompt = (
                        f"请为小说《{book_id}》（题材：{genre}，体量：{novel_type}）撰写四份设定文档，"
                        f"作者构思：\n{description}\n\n"
                        '请严格返回 JSON 对象：{"01_世界观与题材规则.md":"...","02_核心人物与关系阵营.md":"...",'
                        '"03_全书主线与首卷分章细纲.md":"...","00_全书前情剧情与伏笔线索总账本.md":"..."}。'
                    )
                    raw, _ = engine_facade.deepseek.generate_content(
                        prompt,
                        model=model or "deepseek-flash",
                        effort=effort or "high",
                        config_dir=self.data_dir,
                        progress_cb=progress,
                    )
                    docs = story_memory.parse_object(raw)
                    written: list[str] = []
                    for fname, content in docs.items():
                        if isinstance(fname, str) and isinstance(content, str) and content.strip():
                            safe_name = safe_component(fname if fname.endswith(".md") else fname + ".md")
                            atomic_write(settings_dir / safe_name, content)
                            written.append(safe_name)
                    if self.on_book_changed:
                        self.on_book_changed(book_id)
                    return {"summary": f"已为《{book_id}》生成 {len(written)} 份设定文档", "files": written}

                prompt = (
                    f"【新书设定集工程初始化 · 《{book_id}》】\n"
                    f"目标设定集目录：`{settings_dir}`\n"
                    f"题材：{genre}；体量：{novel_type}\n"
                    f"作者核心构思：\n{description}\n\n"
                    f"请在 `{settings_dir}` 写入四件套设定文档（世界观规则、核心人物、主线与分章细纲、前情伏笔总账本）。"
                )
                res = self._run_desktop_receipt_task(
                    prompt, f"【新建设定】《{book_id}》", engine, model, effort, progress, cancel_check
                )
                if self.on_book_changed:
                    self.on_book_changed(book_id)
                return res

        bpath_str, _ = novel_manager.get_book_path(book_id, self.books_dir, fuzzy=False)
        book_root = Path(bpath_str)

        def _notify_chapter(abs_file: str) -> None:
            rel_path = Path(abs_file).resolve().relative_to(book_root / "01_正文").as_posix()
            if self.on_chapter_saved:
                try:
                    self.on_chapter_saved(book_id, rel_path)
                except Exception:
                    pass
            self._publish_event(
                "chapter_written",
                {"task_id": task_id, "book_id": book_id, "rel_path": rel_path, "filename": Path(abs_file).name},
            )

        if action in ("generate_chapter_illustrations", "generate_chapter_notes") or workflow == "extras":
            chapter_ref = str(
                extra.get("rel_path")
                or extra.get("target_rel_path")
                or extra.get("chapter_file")
                or extra.get("target_chapter")
                or ""
            )
            if not chapter_ref:
                raise ValueError("生成随章素材必须指定章节 rel_path 或 filename")
            notes_only = action == "generate_chapter_notes" or bool(extra.get("notes_only"))
            count = max(1, min(4, int(extra.get("image_count", 4) or 4)))
            if engine == "deepseek":
                if not notes_only:
                    raise ValueError("DeepSeek 为纯文本引擎，不支持生成章节插图，请切换为 Antigravity 或 Codex 引擎。")
                with story_memory.writer_lock(book_root, timeout=1.0):
                    chapter_text = novel_manager.read_chapter(book_id, chapter_ref, self.books_dir)
                    extra_hint = str(extra.get("custom_prompt") or user_prompt or "").strip()
                    notes_prompt = (
                        f"请仅依据《{book_id}》章节（{chapter_ref}）的真实正文内容，生成随章发布的作者有话说与互动章评：\n"
                        "1. author_note：80-200 字，围绕本章真实情节自然交流，不剧透后续未发生章节；\n"
                        "2. chapter_comments：2-3 条围绕本章高光或悬念的读者互动短评问题。\n"
                        + (f"作者补充要求：{extra_hint}\n" if extra_hint else "")
                        + f"\n【目标章节正文】\n{chapter_text}\n\n"
                        + '请严格输出单个 JSON 对象，格式：{"author_note":"...","chapter_comments":["...","..."]}'
                    )
                    ok_n, raw_notes = engine_facade.deepseek.execute_instruction(
                        book_root=book_root,
                        book_id=book_id,
                        user_prompt=notes_prompt,
                        model=model or "deepseek-flash",
                        effort=effort or "high",
                        config_dir=self.data_dir,
                        progress_cb=progress,
                    )
                    if not ok_n:
                        raise RuntimeError(raw_notes)
                    parsed = story_memory.parse_object(raw_notes)
                    note_text = str(parsed.get("author_note") or "").strip()
                    raw_comments = parsed.get("chapter_comments")
                    if raw_comments is None:
                        raw_comments = parsed.get("comments")
                    comments_list = (
                        [str(c).strip() for c in raw_comments if str(c).strip()]
                        if isinstance(raw_comments, list)
                        else []
                    )
                    if not note_text or not comments_list:
                        raise ValueError("DeepSeek 未返回有效的 author_note 或 chapter_comments")
                    saved_notes = illustrations.save_chapter_notes(
                        book_id,
                        chapter_ref,
                        self.books_dir,
                        author_note=note_text,
                        chapter_comments=comments_list,
                    )
                if self.on_book_changed:
                    self.on_book_changed(book_id)
                return {
                    "summary": "随章互动文案已生成",
                    "meta": saved_notes.get("meta", {}),
                }

            with story_memory.writer_lock(book_root, timeout=1.0):
                chapter_text = novel_manager.read_chapter(book_id, chapter_ref, self.books_dir)
                meta = illustrations.generate_chapter_visual_bundle(
                    book_root,
                    chapter_ref,
                    chapter_text,
                    workspace_root=self.books_dir,
                    count=count,
                    custom_prompt=str(extra.get("custom_prompt") or user_prompt),
                    progress=progress,
                    notes_only=notes_only,
                    model=model,
                    engine=engine,
                    reasoning_effort=effort,
                    save_meta=True,
                    cancel_check=cancel_check,
                )
            if self.on_book_changed:
                self.on_book_changed(book_id)
            return {
                "summary": "随章互动文案已生成" if notes_only else f"已生成 {len(meta['illustrations'])} 张水墨插画与互动文案",
                "meta": meta,
            }

        if workflow == "serial" and action in ("creative_instruction", "write_chapters"):
            prefs = dict(
                extra.get("preferences_snapshot") or novel_manager.get_user_settings(self.data_dir)
            )
            if extra.get("default_chapter_words"):
                prefs["default_chapter_words"] = extra["default_chapter_words"]
            if "auto_ensure_outline" in extra or "auto_fill_outline" in extra:
                prefs["auto_ensure_outline"] = bool(
                    extra.get("auto_ensure_outline", extra.get("auto_fill_outline", False))
                )
            chapter_count = int(task["chapter_count"])
            if engine == "deepseek":
                ok, msg, last_file = engine_facade.deepseek.write_serial_chapters(
                    book_root=book_root,
                    book_id=book_id,
                    count=chapter_count,
                    user_prompt=user_prompt,
                    model=model or "deepseek-flash",
                    effort=effort or "high",
                    config_dir=self.data_dir,
                    progress_cb=progress,
                    on_chapter=_notify_chapter,
                    preferences_snapshot=prefs,
                    cancel_check=cancel_check,
                )
                if not ok:
                    raise RuntimeError(msg)
                return {"summary": msg, "last_file": last_file}

            sessions: dict[str, dict[str, Any]] = {"writer": {}, "reviewer": {}}

            def _stage_gen(stage_prompt: str) -> str:
                cancel_check()
                role = "reviewer" if stage_prompt.startswith(("【阶段 一致性审核】", "【阶段 修复审核格式】")) else "writer"
                return self._desktop_stage(
                    book_root, book_id, stage_prompt, engine, model, effort, progress, cancel_check, sessions[role]
                )

            ok, msg, last_file = story_memory.write_chapters(
                book_root,
                chapter_count,
                user_prompt,
                prefs,
                _stage_gen,
                progress,
                on_chapter=_notify_chapter,
                cancel_check=cancel_check,
            )
            if not ok:
                raise RuntimeError(msg)
            return {"summary": msg, "last_file": last_file}

        # 其余工作流：polish / outline / freeform / settings_expand / conflict_check / repair_chapter
        with story_memory.writer_lock(book_root, timeout=1.0):
            # 若为自动补纲指令，直接调用 auto_writer.generate_and_append_outlines 原子写回设定集
            if workflow == "outline" and extra.get("auto_fill_outline"):
                from backend.novel import auto_writer

                c_files = novel_manager.chapter_files(book_root)
                cur_max = max(
                    (int(m.group(1)) for cf in c_files if (m := re.search(r"第(\d+)章", Path(cf).name))),
                    default=0,
                )
                start_chap = cur_max + 1
                chk = auto_writer.inspect_book_outlines(book_root, start_chap, int(task["chapter_count"]))
                if chk["ready"]:
                    return {"summary": chk["summary"], "outline_check": chk}

                def _gen_outline(outline_prompt: str) -> str:
                    cancel_check()
                    if engine == "deepseek":
                        text, _ = engine_facade.deepseek.generate_content(
                            outline_prompt,
                            model=model or "deepseek-flash",
                            effort=effort or "high",
                            config_dir=self.data_dir,
                            progress_cb=progress,
                        )
                        return text
                    return self._desktop_stage(
                        book_root, book_id, outline_prompt, engine, model, effort, progress, cancel_check
                    )

                ok_o, msg_o = auto_writer.generate_and_append_outlines(
                    book_root, book_id, chk["missing_chapters"], _gen_outline
                )
                if not ok_o:
                    raise RuntimeError(msg_o)
                if self.on_book_changed:
                    self.on_book_changed(book_id)
                return {"summary": msg_o, "missing_filled": chk["missing_chapters"]}

            target_rel = str(extra.get("target_rel_path") or extra.get("rel_path") or extra.get("chapter_file") or "").strip()
            if workflow in ("polish", "repair_chapter") or action == "repair_chapter":
                is_repair = workflow == "repair_chapter" or action == "repair_chapter"
                if not target_rel and not is_repair:
                    c_files_all = novel_manager.chapter_files(book_root)
                    if c_files_all:
                        target_rel = Path(c_files_all[-1]).resolve().relative_to(book_root / "01_正文").as_posix()
                if not target_rel:
                    raise ValueError("章节精修或驳回重构必须指定目标章节 target_rel_path")

                target_path, norm_rel = novel_manager.resolve_chapter_path(book_root, target_rel)
                orig_content = target_path.read_text(encoding="utf-8-sig", errors="ignore")

                # 在写锁内强制备份原章节至 01_正文/.backup/ 并同步留档至 chapter_revisions
                backup_dir = book_root / "01_正文" / ".backup"
                backup_dir.mkdir(parents=True, exist_ok=True)
                backup_name = f"{target_path.name}.bak_{int(time.time())}_{uuid.uuid4().hex[:6]}"
                backup_path = backup_dir / backup_name
                atomic_write(backup_path, orig_content)
                progress(f"原章节已安全备份至：01_正文/.backup/{backup_name}")

                if self.on_save_revision:
                    try:
                        self.on_save_revision(
                            book_id,
                            norm_rel,
                            orig_content,
                            source="repair" if is_repair else "polish",
                            note=f"AI {'重构修复' if is_repair else '润色精修'}前自动快照",
                        )
                    except Exception:
                        pass

                all_c_files = novel_manager.chapter_files(book_root)
                target_resolved = target_path.resolve()
                target_idx = next((i for i, cf in enumerate(all_c_files) if Path(cf).resolve() == target_resolved), -1)
                prev_chapter_path = Path(all_c_files[target_idx - 1]) if target_idx > 0 else None
                next_chapter_path = Path(all_c_files[target_idx + 1]) if 0 <= target_idx < len(all_c_files) - 1 else None

                repair_mode = str(extra.get("repair_mode") or "polish").strip().lower()
                rejection_reason = str(extra.get("rejection_reason") or user_prompt or "").strip()
                audit_issues = extra.get("audit_issues") if isinstance(extra.get("audit_issues"), list) else []
                issues_lines: list[str] = []
                for iss in audit_issues[:20]:
                    if isinstance(iss, dict):
                        cat = str(iss.get("category_name") or iss.get("category") or iss.get("type") or "机审项")
                        msg_txt = str(iss.get("msg") or iss.get("word") or iss.get("wrong") or "")
                        sug = str(iss.get("suggestion") or (f"建议替换为「{iss.get('correct')}」" if iss.get("correct") else ""))
                        issues_lines.append(f"- [{cat}] {msg_txt}" + (f"（{sug}）" if sug else ""))
                issues_summary = "\n".join(issues_lines) if issues_lines else "（无具体机审清单，按作者精修指令执行）"

                book_meta = novel_manager.read_book_meta(book_root, book_id)
                rep_type = str(extra.get("novel_type") or extra.get("scale_type") or book_meta.get("novel_type") or "million_long")
                type_note = (
                    "中短篇快节奏精修：剔除注水旁白，紧盯单主线推进与情绪爽感"
                    if rep_type == "mid_short"
                    else (
                        "爆款短故事精修：拉满情绪压迫感，强化反转钥匙与证据链"
                        if rep_type == "short_story"
                        else "长篇连载精修：兼顾世界观深度、伏笔呼应与短段落黄金阅读节奏"
                    )
                )
                mode_desc = (
                    "【合规脱敏精修】：保持原章节剧情主干与关键爽点不变，精准替换涉敏违规词句、错别字与生硬对白。"
                    if repair_mode != "remake"
                    else "【深度剧情重构】：结合前后章脉络与设定集，全盘重写本章核心冲突、节奏与章末断章钩子。"
                )

                if engine == "deepseek":
                    ds_prompt = (
                        f"【《{book_id}》章节精修与重构任务 · {norm_rel}】\n"
                        f"作品体量：{rep_type}（{type_note}）\n"
                        f"{mode_desc}\n\n"
                        f"【驳回原因 / 作者精修指令】\n{rejection_reason or '优化文笔、对白节奏与断章悬念'}\n\n"
                        f"【机审检出问题清单】\n{issues_summary}\n\n"
                        f"【目标章节 {norm_rel} 原文】\n{orig_content}\n\n"
                        "【输出硬性规范】：请直接输出精修/重构后的完整章节 Markdown 正文（含章节标题行），"
                        "严禁使用 ```markdown 代码围栏包裹，也不要附加任何解释性开场白或总结。"
                    )
                    ok, raw_out = engine_facade.deepseek.execute_instruction(
                        book_root=book_root,
                        book_id=book_id,
                        user_prompt=ds_prompt,
                        model=model or "deepseek-flash",
                        effort=effort or "high",
                        config_dir=self.data_dir,
                        progress_cb=progress,
                    )
                    if not ok:
                        raise RuntimeError(raw_out)
                    revised = _strip_markdown_fences(raw_out)
                    if not revised.strip():
                        raise RuntimeError("DeepSeek 返回空正文，已中止覆盖原章节")
                    saved_info = novel_manager.save_chapter(book_id, norm_rel, revised, self.books_dir)
                    saved_path, saved_rel = novel_manager.resolve_chapter_path(book_root, str(saved_info.get("rel_path") or norm_rel))
                    _notify_chapter(str(saved_path))
                    return {
                        "summary": f"已完成章节{'重构修复' if is_repair else '润色精修'}并落盘：{saved_rel}",
                        "rel_path": saved_rel,
                        "backup_path": str(backup_path),
                        "content": revised,
                    }

                before_sources = story_memory.sources(book_root)
                before_fp = story_memory.fingerprint(before_sources)
                before_digest = story_memory.digest(orig_content)
                settings_dir = book_root / "00_设定集"
                setting_files_str = "\n".join(
                    f"  * `{p.name}`" for p in sorted(settings_dir.glob("*.md"))
                ) if settings_dir.is_dir() else "  （暂无设定文件）"
                desktop_prompt = (
                    f"【《{book_id}》章节{'重构修复' if is_repair else '润色精修'}指令 · {target_path.name}】\n"
                    f"作品根目录：`{book_root}`\n"
                    f"作品体量：{rep_type}（{type_note}）\n"
                    f"目标章节路径：`{target_path}`\n"
                    f"前置章节参考：`{prev_chapter_path if prev_chapter_path else '（第一章，无前置）'}`\n"
                    f"后置章节参考：`{next_chapter_path if next_chapter_path else '（当前最新章，无后置）'}`\n"
                    f"原稿安全备份：`{backup_path}`\n\n"
                    f"{mode_desc}\n\n"
                    f"【驳回原因 / 作者要求】\n{rejection_reason or '优化文笔、标点与断章钩子'}\n\n"
                    f"【机审检出问题清单】\n{issues_summary}\n\n"
                    f"【可用设定集文档（`{settings_dir}`）】\n{setting_files_str}\n\n"
                    f"【必须执行】：请阅读上述目标章节与前后章参考后，直接将修改后的完整章节正文覆盖写入 `{target_path}`，不要修改其他历史章节或设定文档。"
                )
                res = self._run_desktop_receipt_task(
                    desktop_prompt,
                    f"【{'重构修复' if is_repair else '润色精修'}】《{book_id}》{target_path.name}",
                    engine,
                    model,
                    effort,
                    progress,
                    cancel_check,
                )
                _reconcile_stage_filesystem_changes(
                    book_root,
                    before_sources,
                    before_fp,
                    progress,
                    allowed_modified_paths={f"01_正文/{norm_rel}"},
                )
                after_content = target_path.read_text(encoding="utf-8-sig", errors="ignore") if target_path.is_file() else ""
                if story_memory.digest(after_content) != before_digest and after_content.strip():
                    _notify_chapter(str(target_path))
                else:
                    for fp in res.get("files") or []:
                        cand = Path(fp).resolve()
                        if cand != target_path.resolve() and cand.is_file() and cand.is_relative_to(book_root):
                            cand_text = _strip_markdown_fences(cand.read_text(encoding="utf-8-sig", errors="ignore"))
                            if cand_text.strip():
                                novel_manager.save_chapter(book_id, norm_rel, cand_text, self.books_dir)
                                _notify_chapter(str(target_path))
                                break
                res["rel_path"] = norm_rel
                res["backup_path"] = str(backup_path)
                return res

            target_doc = str(extra.get("target_doc") or "").strip()
            enriched_prompt = user_prompt
            if target_rel:
                try:
                    target_text = novel_manager.read_chapter(book_id, target_rel, self.books_dir)
                    enriched_prompt = (
                        f"【目标章节 {target_rel} 原文】\n{target_text}\n\n"
                        f"【修改/推演要求】\n{user_prompt}"
                    )
                except FileNotFoundError:
                    pass

            if engine == "deepseek":
                ok, content = engine_facade.deepseek.execute_instruction(
                    book_root=book_root,
                    book_id=book_id,
                    user_prompt=enriched_prompt,
                    model=model or "deepseek-flash",
                    effort=effort or "high",
                    config_dir=self.data_dir,
                    progress_cb=progress,
                )
                if not ok:
                    raise RuntimeError(content)
                return {
                    "summary": "DeepSeek 推演/指令执行完成",
                    "content": content,
                    "target_doc": target_doc,
                }

            prefs = novel_manager.get_user_settings(self.data_dir)
            material = story_memory.instruction_material(
                book_root,
                enriched_prompt,
                prefs,
                lambda p: self._desktop_stage(book_root, book_id, p, engine, model, effort, progress, cancel_check),
                progress,
            )
            full_prompt = (
                f"【《{book_id}》创作任务 · {workflow}】\n"
                f"当前作品目录：`{book_root}`\n"
                + (f"目标设定文档：`{book_root / '00_设定集' / target_doc}`\n" if target_doc else "")
                + f"作者要求：\n{enriched_prompt}\n\n"
                f"【当前作品记忆及历史溯源资料】\n{material}"
            )
            res = self._run_desktop_receipt_task(
                full_prompt, f"【{workflow}】《{book_id}》", engine, model, effort, progress, cancel_check
            )
            res.setdefault("content", res.get("summary", ""))
            res["target_doc"] = target_doc
            if self.on_book_changed:
                self.on_book_changed(book_id)
            return res

    def shutdown(self, wait: bool = False) -> None:
        """优雅关闭任务池，通知所有活跃任务与 SSE 订阅退出。"""
        self._shutdown = True
        with self._lock:
            for ev in self._cancel_events.values():
                ev.set()
            threads = list(self._worker_threads.values())
        if wait:
            for thread in threads:
                thread.join(timeout=5.0)
