"""云端与 Windows 桌面端安全桥接状态注册表、一次配对、长轮询唤醒与租约看门狗。"""
import asyncio
import hashlib
import hmac
import json
import secrets
import threading
import time
import uuid
from typing import Any, Callable, Optional, Sequence, Union

from backend import config as app_config

BRIDGE_AUTH_META_KEY = "bridge_auth_record"
BRIDGE_PAIR_CODE_META_KEY = "bridge_pair_code_record"
BRIDGE_PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
BRIDGE_PAIR_TTL_SECONDS = 300.0
BRIDGE_PAIR_MAX_FAILURES = 5
BRIDGE_PAIR_WINDOW_SECONDS = 300.0
BRIDGE_HEARTBEAT_TTL_SECONDS = 45.0
BRIDGE_LEASE_TIMEOUT_SECONDS = 60.0
BRIDGE_MAX_WAIT_SECONDS = 20.0

_SAFE_ENGINE_KEYS = (
    "id",
    "name",
    "available",
    "models",
    "default_model",
    "capabilities",
    "permission_mode",
    "error",
    "reason",
    "effort_levels",
    "supports_effort",
    "default_effort",
)


class BridgeRateLimitError(RuntimeError):
    """配对失败次数触发频控限制时抛出（对应 HTTP 429）。"""


class BridgePairError(ValueError):
    """配对码无效或已过期时抛出。"""

    def __init__(self, message: str, *, code: str = "invalid_code") -> None:
        super().__init__(message)
        self.code = code


class BridgeUnauthorizedError(PermissionError):
    """桥接令牌校验未通过时抛出（对应 HTTP 401）。"""


class BridgeStaleTaskError(RuntimeError):
    """对已终结的远程任务执行延迟进度或完成上报时抛出（对应 HTTP 409）。"""


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sanitize_model_entry(entry: Any) -> Optional[dict[str, Any]]:
    """清洗单个模型元数据条目，保留默认/禁用状态与思考等级变体映射并过滤敏感或路径字段。"""
    if isinstance(entry, str):
        text = entry.strip()[:256]
        return {"id": text, "name": text, "label": text} if text else None
    if not isinstance(entry, dict):
        return None
    cleaned: dict[str, Any] = {}
    for key in ("id", "name", "label", "default_effort"):
        if key in entry and entry[key] is not None:
            cleaned[key] = str(entry[key]).strip()[:256]
    if "description" in entry and entry["description"] is not None:
        cleaned["description"] = str(entry["description"]).strip()[:512]
    for key in ("default", "is_default", "disabled", "supports_effort"):
        if key in entry:
            cleaned[key] = bool(entry[key])
    if "effort_models" in entry and isinstance(entry["effort_models"], dict):
        cleaned["effort_models"] = {
            str(k).strip()[:64]: str(v).strip()[:256]
            for k, v in entry["effort_models"].items()
            if str(k).strip() and str(v).strip()
        }
    if "efforts" in entry and isinstance(entry["efforts"], list):
        efforts_clean: list[Any] = []
        for eff in entry["efforts"]:
            if isinstance(eff, str) and eff.strip():
                efforts_clean.append(eff.strip()[:64])
            elif isinstance(eff, dict) and eff.get("id"):
                eff_obj: dict[str, str] = {"id": str(eff["id"]).strip()[:64]}
                if eff.get("name") is not None:
                    eff_obj["name"] = str(eff["name"]).strip()[:128]
                if eff.get("label") is not None:
                    eff_obj["label"] = str(eff["label"]).strip()[:128]
                efforts_clean.append(eff_obj)
        cleaned["efforts"] = efforts_clean
    if "effort_levels" in entry and isinstance(entry["effort_levels"], list):
        cleaned["effort_levels"] = [
            str(lv).strip()[:64] for lv in entry["effort_levels"] if str(lv).strip()
        ]
    if not cleaned.get("id") and cleaned.get("name"):
        cleaned["id"] = cleaned["name"]
    return cleaned if cleaned else None


def sanitize_engine_payload(engines: Sequence[Any]) -> list[dict[str, Any]]:
    """剥离桌面端本地路径、project_id、凭据等敏感字段，仅保留安全展示元数据。"""
    sanitized: list[dict[str, Any]] = []
    for item in engines or ():
        if not isinstance(item, dict):
            continue
        eid = str(item.get("id") or "").strip().lower()
        if eid not in ("antigravity", "codex", "deepseek"):
            continue
        cleaned: dict[str, Any] = {}
        for key in _SAFE_ENGINE_KEYS:
            if key not in item:
                continue
            if key == "models" and isinstance(item["models"], list):
                models: list[dict[str, Any]] = []
                for m in item["models"]:
                    m_clean = _sanitize_model_entry(m)
                    if m_clean is not None:
                        models.append(m_clean)
                cleaned["models"] = models
            elif key in ("error", "reason"):
                cleaned[key] = str(item.get(key) or "")[:500]
            else:
                cleaned[key] = item[key]
        cleaned["id"] = eid
        cleaned.setdefault("name", "Antigravity" if eid == "antigravity" else ("ChatGPT（Codex）" if eid == "codex" else "DeepSeek"))
        cleaned.setdefault("available", False)
        cleaned.setdefault("models", [])
        cleaned.setdefault("default_model", "")
        sanitized.append(cleaned)
    return sanitized


def _default_get_meta(key: str, default: str = "") -> str:
    from backend import db

    return db.get_meta(key, default)


def _default_set_meta(key: str, value: str) -> None:
    from backend import db

    db.set_meta(key, value)


class CloudBridgeStore:
    """云端桥接状态注册中心（配对认证、在线心跳、长轮询唤醒、远程觉醒与租约超时看门狗）。"""

    def __init__(
        self,
        *,
        get_meta_fn: Optional[Callable[[str, str], str]] = None,
        set_meta_fn: Optional[Callable[[str, str], None]] = None,
        heartbeat_ttl_seconds: float = BRIDGE_HEARTBEAT_TTL_SECONDS,
        lease_timeout_seconds: float = BRIDGE_LEASE_TIMEOUT_SECONDS,
        pair_ttl_seconds: float = BRIDGE_PAIR_TTL_SECONDS,
    ) -> None:
        self._lock = threading.RLock()
        self._get_meta = get_meta_fn or _default_get_meta
        self._set_meta = set_meta_fn or _default_set_meta
        self.heartbeat_ttl_seconds = float(heartbeat_ttl_seconds)
        self.lease_timeout_seconds = float(lease_timeout_seconds)
        self.pair_ttl_seconds = float(pair_ttl_seconds)

        # 一次性配对码与失败频控滑窗
        self._pair_code_record: Optional[dict[str, Any]] = None
        self._pair_failures: list[float] = []

        # 桌面端实时状态缓存
        self._desktop_id: str = ""
        self._desktop_name: str = ""
        self._app_version: str = ""
        self._last_seen_at: float = 0.0
        self._engines: list[dict[str, Any]] = []
        self._engines_updated_at: float = 0.0
        self._last_error: str = ""
        self._active_task_ids: list[str] = []
        self._active_book_ids: list[str] = []
        self._available_slots: int = 4

        # 调度唤醒与取消/刷新队列
        self._refresh_requested: bool = False
        self._pending_wakes: list[dict[str, Any]] = []
        self._wake_states: dict[str, dict[str, Any]] = {}
        self._pending_cancels: list[str] = []
        self._task_leases: dict[str, float] = {}

        # 跨线程 / 异步长轮询唤醒等待器
        self._sync_waiters: list[threading.Event] = []
        self._async_waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        self._refresh_waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        self._status_listener: Optional[Callable[[dict[str, Any]], None]] = None

    def set_status_listener(self, callback: Optional[Callable[[dict[str, Any]], None]]) -> None:
        """注册桥接状态变化回调（用于向 SSE 订阅者实时广播 bridge_status）。"""
        with self._lock:
            self._status_listener = callback

    def _emit_status_change(self, task_runner: Optional[Any] = None) -> None:
        with self._lock:
            cb = self._status_listener
        if cb is None:
            return
        try:
            cb(self.get_status(task_runner=task_runner))
        except Exception:
            pass

    def _load_auth_record(self) -> Optional[dict[str, Any]]:
        try:
            raw = self._get_meta(BRIDGE_AUTH_META_KEY, "")
        except Exception:
            raw = ""
        if not raw:
            return None
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("token_hash"):
                return data
        except ValueError:
            pass
        return None

    def _save_auth_record(self, record: Optional[dict[str, Any]]) -> None:
        payload = json.dumps(record, ensure_ascii=False) if record else ""
        self._set_meta(BRIDGE_AUTH_META_KEY, payload)

    def get_auth_record(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return self._load_auth_record()

    def is_paired(self) -> bool:
        with self._lock:
            if self._load_auth_record() is not None:
                return True
            return self._last_seen_at > 0.0

    def create_pair_code(self, *, now: Optional[float] = None) -> dict[str, Any]:
        """生成 8 位无歧义大写字母数字一次性配对码（有效期 300 秒，仅存 SHA-256 哈希）。"""
        ts = float(now if now is not None else time.time())
        code = "".join(secrets.choice(BRIDGE_PAIR_ALPHABET) for _ in range(8))
        expires_at = ts + self.pair_ttl_seconds
        record = {
            "code_hash": _sha256_hex(code),
            "created_at": ts,
            "expires_at": expires_at,
        }
        with self._lock:
            self._pair_code_record = record
            try:
                self._set_meta(BRIDGE_PAIR_CODE_META_KEY, json.dumps(record, ensure_ascii=False))
            except Exception:
                pass
        return {
            "ok": True,
            "code": code,
            "expires_at": expires_at,
            "ttl_seconds": int(self.pair_ttl_seconds),
        }

    def exchange_pair_code(
        self,
        code: str,
        *,
        desktop_id: str = "",
        desktop_name: str = "",
        app_version: str = "",
        now: Optional[float] = None,
    ) -> dict[str, Any]:
        """校验单次配对码并签发 256-bit 桥接令牌（5 分钟内最多允许 5 次失败）。"""
        ts = float(now if now is not None else time.time())
        cleaned = (code or "").strip().upper()
        with self._lock:
            cutoff = ts - BRIDGE_PAIR_WINDOW_SECONDS
            self._pair_failures = [t for t in self._pair_failures if t >= cutoff]
            if len(self._pair_failures) >= BRIDGE_PAIR_MAX_FAILURES:
                raise BridgeRateLimitError("配对尝试失败次数过多，请 5 分钟后再试")

            record = self._pair_code_record
            if record is None:
                try:
                    raw = self._get_meta(BRIDGE_PAIR_CODE_META_KEY, "")
                    if raw:
                        loaded = json.loads(raw)
                        if isinstance(loaded, dict) and loaded.get("code_hash"):
                            record = loaded
                except Exception:
                    record = None

            if not record or not cleaned:
                self._pair_failures.append(ts)
                raise BridgePairError("配对码无效或未生成，请先在手机端生成新配对码", code="invalid_code")

            expected_hash = str(record.get("code_hash") or "")
            provided_hash = _sha256_hex(cleaned)
            if not hmac.compare_digest(provided_hash, expected_hash):
                self._pair_failures.append(ts)
                raise BridgePairError("配对码不正确，请核对后重试", code="invalid_code")

            # 配对码一次性消费：无论是否过期均立即作废
            self._pair_code_record = None
            try:
                self._set_meta(BRIDGE_PAIR_CODE_META_KEY, "")
            except Exception:
                pass

            if ts > float(record.get("expires_at") or 0.0):
                self._pair_failures.append(ts)
                raise BridgePairError("配对码已过期，请在手机端重新生成", code="expired_code")

            self._pair_failures.clear()
            bridge_token = secrets.token_urlsafe(32)
            clean_id = str(desktop_id or uuid.uuid4().hex).strip()[:128]
            clean_name = str(desktop_name or "Windows 桌面端").strip()[:128]
            clean_ver = str(app_version or "").strip()[:64]
            auth_record = {
                "token_hash": _sha256_hex(bridge_token),
                "desktop_id": clean_id,
                "desktop_name": clean_name,
                "app_version": clean_ver,
                "paired_at": ts,
            }
            self._save_auth_record(auth_record)
            self._desktop_id = clean_id
            self._desktop_name = clean_name
            self._app_version = clean_ver
            self._last_error = ""

        return {
            "ok": True,
            "bridge_token": bridge_token,
            "desktop_id": clean_id,
            "desktop_name": clean_name,
        }

    def verify_bridge_token(self, token: Optional[str]) -> bool:
        """校验请求头 X-Bridge-Token：支持已配对 bridge_token 或 PERSONAL_DEVICE_KEY。"""
        cand = (token or "").strip()
        if not cand:
            return False
        cand_hash = _sha256_hex(cand)
        with self._lock:
            record = self._load_auth_record()
            if record and record.get("token_hash"):
                if hmac.compare_digest(cand_hash, str(record["token_hash"])):
                    return True
        device_key = app_config.get_personal_device_key()
        if device_key and hmac.compare_digest(cand, device_key):
            return True
        return False

    def disconnect(self, task_runner: Optional[Any] = None) -> dict[str, Any]:
        """撤销电脑端配对并立即标记为离线，唤醒等待中的长轮询。"""
        with self._lock:
            self._save_auth_record(None)
            self._pair_code_record = None
            try:
                self._set_meta(BRIDGE_PAIR_CODE_META_KEY, "")
            except Exception:
                pass
            self._last_seen_at = 0.0
            self._engines = []
            self._engines_updated_at = 0.0
            self._active_task_ids = []
            self._active_book_ids = []
            self._refresh_requested = False
            self._pending_cancels.clear()
            self._last_error = "云端已主动断开当前电脑配对"
            # 立即终止所有悬空等待中的远程唤醒请求
            pending_wakes = list(self._pending_wakes)
            self._pending_wakes.clear()
            for w in pending_wakes:
                wid = w["wake_id"]
                st = self._wake_states.get(wid)
                if st:
                    st["result"] = {
                        "ok": False,
                        "wake_id": wid,
                        "engine": w["engine"],
                        "message": "电脑端桥接已断开配对",
                    }
                    self._signal_wake_state(st)
        self.notify_poll_waiters()
        self._emit_status_change(task_runner=task_runner)
        return {"ok": True, "disconnected": True}

    def is_online(self, *, now: Optional[float] = None) -> bool:
        """判断桌面端是否在心跳 TTL（默认 45 秒）内在线。"""
        ts = float(now if now is not None else time.time())
        with self._lock:
            if self._last_seen_at <= 0.0:
                return False
            return (ts - self._last_seen_at) <= self.heartbeat_ttl_seconds

    def get_engines(self) -> list[dict[str, Any]]:
        """返回最近一次上报的脱敏桌面端引擎目录副本。"""
        with self._lock:
            return [dict(item) for item in self._engines]

    def get_status(self, task_runner: Optional[Any] = None, *, now: Optional[float] = None) -> dict[str, Any]:
        """聚合云端视角下的电脑端在线、配对与引擎状态。"""
        ts = float(now if now is not None else time.time())
        with self._lock:
            auth = self._load_auth_record()
            paired = auth is not None or self._last_seen_at > 0.0
            online = self._last_seen_at > 0.0 and (ts - self._last_seen_at) <= self.heartbeat_ttl_seconds
            stale = paired and self._last_seen_at > 0.0 and not online
            desktop_name = self._desktop_name or (auth.get("desktop_name", "") if auth else "")
            desktop_id = self._desktop_id or (auth.get("desktop_id", "") if auth else "")
            app_version = self._app_version or (auth.get("app_version", "") if auth else "")
            engines = [dict(item) for item in self._engines]
            active_remote = 0
            if task_runner is not None and hasattr(task_runner, "list_running_remote_tasks"):
                try:
                    active_remote = len(task_runner.list_running_remote_tasks())
                except Exception:
                    active_remote = len(self._active_task_ids)
            else:
                active_remote = len(self._active_task_ids)
            return {
                "ok": True,
                "online": online,
                "stale": stale,
                "paired": paired,
                "desktop_id": desktop_id,
                "desktop_name": desktop_name,
                "app_version": app_version,
                "last_seen_at": self._last_seen_at,
                "engines": engines,
                "engines_updated_at": self._engines_updated_at,
                "active_remote_tasks": active_remote,
                "last_error": self._last_error,
            }

    def notify_poll_waiters(self) -> None:
        """立即唤醒所有正在长轮询等待的桌面端请求。"""
        with self._lock:
            sync_evs = list(self._sync_waiters)
            async_evs = list(self._async_waiters)
        for ev in sync_evs:
            ev.set()
        for loop, aev in async_evs:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(aev.set)
            except RuntimeError:
                pass

    def _signal_refresh_waiters(self) -> None:
        with self._lock:
            waiters = list(self._refresh_waiters)
        for loop, aev in waiters:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(aev.set)
            except RuntimeError:
                pass

    def _signal_wake_state(self, state: dict[str, Any]) -> None:
        sync_ev = state.get("sync_event")
        if sync_ev is not None:
            sync_ev.set()
        async_ev = state.get("async_event")
        loop = state.get("loop")
        if async_ev is not None and loop is not None:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(async_ev.set)
            except RuntimeError:
                pass

    def request_refresh(self) -> None:
        """标记要求桌面端下次轮询立即刷新引擎目录，并唤醒长轮询。"""
        with self._lock:
            self._refresh_requested = True
        self.notify_poll_waiters()

    async def async_request_refresh_and_wait(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        """异步请求桌面端刷新引擎目录并短时等待最新结果返回。"""
        loop = asyncio.get_running_loop()
        aev = asyncio.Event()
        with self._lock:
            self._refresh_requested = True
            waiter = (loop, aev)
            self._refresh_waiters.append(waiter)
        self.notify_poll_waiters()
        try:
            await asyncio.wait_for(aev.wait(), timeout=max(0.1, float(timeout)))
        except asyncio.TimeoutError:
            pass
        finally:
            with self._lock:
                if waiter in self._refresh_waiters:
                    self._refresh_waiters.remove(waiter)
        return self.get_engines()

    def enqueue_cancel(self, task_id: str) -> None:
        """入队需要立即通知桌面端取消的任务 ID，并唤醒长轮询。"""
        tid = str(task_id or "").strip()
        if not tid:
            return
        with self._lock:
            if tid not in self._pending_cancels:
                self._pending_cancels.append(tid)
        self.notify_poll_waiters()

    def enqueue_wake(self, engine: str) -> dict[str, Any]:
        """创建远程唤醒任务并立即唤醒长轮询。"""
        wake_id = uuid.uuid4().hex
        req = {"wake_id": wake_id, "engine": str(engine or "").strip().lower()}
        sync_ev = threading.Event()
        with self._lock:
            self._pending_wakes.append(req)
            self._wake_states[wake_id] = {
                "wake_id": wake_id,
                "engine": req["engine"],
                "created_at": time.time(),
                "sync_event": sync_ev,
                "async_event": None,
                "loop": None,
                "result": None,
            }
        self.notify_poll_waiters()
        return {"wake_id": wake_id, "engine": req["engine"]}

    def resolve_wake(
        self,
        wake_id: str,
        *,
        ok: bool,
        message: str,
        engines: Optional[Sequence[Any]] = None,
    ) -> dict[str, Any]:
        """接收桌面端唤醒回执，更新引擎目录并立即通知等待中的前端/接口。"""
        wid = str(wake_id or "").strip()
        with self._lock:
            if engines is not None:
                self._engines = sanitize_engine_payload(engines)
                self._engines_updated_at = time.time()
            st = self._wake_states.get(wid)
            res = {
                "ok": bool(ok),
                "wake_id": wid,
                "engine": st["engine"] if st else "",
                "message": str(message or "")[:1000],
            }
            if engines is not None:
                res["engines"] = [dict(e) for e in self._engines]
            if st is not None:
                st["result"] = res
                self._signal_wake_state(st)
        self._emit_status_change()
        return res

    def request_wake(self, engine: str, *, timeout: float = 20.0) -> dict[str, Any]:
        """同步发起远程唤醒并等待回执（超时返回 pending=True）。"""
        info = self.enqueue_wake(engine)
        wid = info["wake_id"]
        with self._lock:
            st = self._wake_states[wid]
            sync_ev: threading.Event = st["sync_event"]
        sync_ev.wait(timeout=max(0.1, float(timeout)))
        with self._lock:
            result = st.get("result")
            if result is not None:
                self._wake_states.pop(wid, None)
                return dict(result)
        return {
            "ok": True,
            "pending": True,
            "wake_id": wid,
            "engine": info["engine"],
            "remote_desktop": True,
            "message": "已向电脑端发送唤醒指令，客户端正在启动中，稍后将自动刷新在线状态",
        }

    async def async_request_wake(self, engine: str, *, timeout: float = 20.0) -> dict[str, Any]:
        """异步发起远程唤醒并等待至多 timeout 秒，超时不阻塞手机 WebView。"""
        info = self.enqueue_wake(engine)
        wid = info["wake_id"]
        loop = asyncio.get_running_loop()
        aev = asyncio.Event()
        with self._lock:
            st = self._wake_states[wid]
            if st.get("result") is not None:
                result = dict(st["result"])
                self._wake_states.pop(wid, None)
                return result
            st["async_event"] = aev
            st["loop"] = loop
        try:
            await asyncio.wait_for(aev.wait(), timeout=max(0.1, float(timeout)))
        except asyncio.TimeoutError:
            pass
        with self._lock:
            result = st.get("result")
            if result is not None:
                self._wake_states.pop(wid, None)
                return dict(result)
        return {
            "ok": True,
            "pending": True,
            "wake_id": wid,
            "engine": info["engine"],
            "remote_desktop": True,
            "message": "已向电脑端发送唤醒指令，客户端正在启动中，稍后将自动刷新在线状态",
        }

    def has_pending_work(self, task_runner: Optional[Any] = None) -> bool:
        """检查当前是否存在可立即下发给桌面端的任务、唤醒、取消或刷新指令。"""
        with self._lock:
            if self._refresh_requested or self._pending_wakes or self._pending_cancels:
                return True
        if task_runner is not None and hasattr(task_runner, "has_claimable_remote_tasks"):
            try:
                return bool(task_runner.has_claimable_remote_tasks(self._active_book_ids))
            except Exception:
                return False
        return False

    async def wait_for_work(
        self,
        *,
        timeout: float = BRIDGE_MAX_WAIT_SECONDS,
        task_runner: Optional[Any] = None,
    ) -> bool:
        """长轮询挂起等待，一旦有新任务/唤醒/取消/刷新请求立即唤醒返回。"""
        wait_sec = max(0.0, min(BRIDGE_MAX_WAIT_SECONDS, float(timeout)))
        if wait_sec <= 0.0 or self.has_pending_work(task_runner=task_runner):
            return True
        loop = asyncio.get_running_loop()
        aev = asyncio.Event()
        waiter = (loop, aev)
        with self._lock:
            if self.has_pending_work(task_runner=task_runner):
                return True
            self._async_waiters.append(waiter)
        try:
            await asyncio.wait_for(aev.wait(), timeout=wait_sec)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            with self._lock:
                if waiter in self._async_waiters:
                    self._async_waiters.remove(waiter)

    def touch_task_lease(self, task_id: str, *, now: Optional[float] = None) -> None:
        ts = float(now if now is not None else time.time())
        with self._lock:
            self._task_leases[str(task_id)] = ts

    def clear_task_lease(self, task_id: str) -> None:
        with self._lock:
            self._task_leases.pop(str(task_id), None)

    def record_poll(
        self,
        *,
        desktop_id: str = "",
        desktop_name: str = "",
        app_version: str = "",
        engines: Optional[Sequence[Any]] = None,
        engines_updated_at: float = 0.0,
        active_task_ids: Optional[Sequence[str]] = None,
        active_book_ids: Optional[Sequence[str]] = None,
        available_slots: int = 4,
        refresh_ack: bool = False,
        task_runner: Optional[Any] = None,
        now: Optional[float] = None,
    ) -> dict[str, Any]:
        """登记桌面端心跳并原子提取待执行的唤醒、刷新、取消与新创作任务。"""
        ts = float(now if now is not None else time.time())
        was_online = self.is_online(now=ts)
        engines_changed = False

        with self._lock:
            if desktop_id:
                self._desktop_id = str(desktop_id).strip()[:128]
            if desktop_name:
                self._desktop_name = str(desktop_name).strip()[:128]
            if app_version:
                self._app_version = str(app_version).strip()[:64]
            self._last_seen_at = ts
            self._last_error = ""
            self._active_task_ids = [str(t) for t in (active_task_ids or ()) if str(t).strip()]
            self._active_book_ids = [str(b) for b in (active_book_ids or ()) if str(b).strip()]
            self._available_slots = max(0, int(available_slots))

            if engines is not None:
                clean_engines = sanitize_engine_payload(engines)
                if clean_engines != self._engines:
                    engines_changed = True
                self._engines = clean_engines
                self._engines_updated_at = float(engines_updated_at or ts)
            if refresh_ack:
                self._refresh_requested = False

            for tid in self._active_task_ids:
                self._task_leases[tid] = ts

            refresh_flag = self._refresh_requested
            self._refresh_requested = False
            wake_requests = list(self._pending_wakes)
            self._pending_wakes.clear()
            cancel_ids = list(self._pending_cancels)
            self._pending_cancels.clear()
            active_books_copy = list(self._active_book_ids)
            available_slots_copy = int(self._available_slots)

        if task_runner is not None and hasattr(task_runner, "get_cancelling_remote_task_ids"):
            try:
                for tid in task_runner.get_cancelling_remote_task_ids():
                    if tid not in cancel_ids:
                        cancel_ids.append(tid)
            except Exception:
                pass

        claimed_tasks: list[dict[str, Any]] = []
        if task_runner is not None and hasattr(task_runner, "claim_remote_tasks"):
            claimed_tasks = task_runner.claim_remote_tasks(
                active_book_ids=active_books_copy,
                available_slots=available_slots_copy,
            )
            for t in claimed_tasks:
                self.touch_task_lease(str(t["task_id"]), now=ts)

        if refresh_ack or (engines is not None):
            self._signal_refresh_waiters()
        if not was_online or engines_changed:
            if task_runner is not None and hasattr(task_runner, "invalidate_engine_cache"):
                task_runner.invalidate_engine_cache()
            self._emit_status_change(task_runner=task_runner)

        return {
            "ok": True,
            "server_time": ts,
            "refresh_engines": bool(refresh_flag),
            "wake_requests": wake_requests,
            "cancel_task_ids": cancel_ids,
            "tasks": claimed_tasks,
        }

    def check_stale_leases(
        self,
        task_runner: Any,
        *,
        lease_timeout: Optional[float] = None,
        now: Optional[float] = None,
    ) -> list[str]:
        """巡检运行中的远程任务租约；超时失联超过 60 秒自动失败并释放单书锁。"""
        if task_runner is None or not hasattr(task_runner, "list_running_remote_tasks"):
            return []
        ts = float(now if now is not None else time.time())
        timeout_sec = float(lease_timeout if lease_timeout is not None else self.lease_timeout_seconds)
        expired_ids: list[str] = []
        running = task_runner.list_running_remote_tasks()
        with self._lock:
            bridge_last_seen = self._last_seen_at
        bridge_offline_too_long = bridge_last_seen > 0.0 and (ts - bridge_last_seen) > timeout_sec

        for task in running:
            tid = str(task.get("task_id") or "")
            if not tid:
                continue
            with self._lock:
                lease_ts = self._task_leases.get(tid, 0.0)
            last_hb = max(lease_ts, float(task.get("lease_updated_at") or task.get("updated_at") or 0.0))
            task_stale = last_hb > 0.0 and (ts - last_hb) > timeout_sec
            if task_stale or bridge_offline_too_long:
                try:
                    task_runner.fail_remote_task(
                        tid,
                        error="电脑桌面端连接超时失联，请检查桌面客户端运行状态与本地生成结果后重试",
                        lease_expired=True,
                    )
                    expired_ids.append(tid)
                except Exception:
                    pass
                finally:
                    self.clear_task_lease(tid)
        return expired_ids


# 全局默认云端桥接状态实例
BRIDGE_STORE = CloudBridgeStore()


def __getattr__(name: str) -> Any:
    if hasattr(BRIDGE_STORE, name):
        return getattr(BRIDGE_STORE, name)
    raise AttributeError(name)
