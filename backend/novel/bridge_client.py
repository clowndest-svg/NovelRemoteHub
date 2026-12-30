"""Windows 桌面端出站 HTTPS 云端桥接守护与双向增量同步执行器。"""
import base64
import http.client
import json
import os
import queue
import random
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, Union

from backend import config as app_config
from backend.novel import bridge_store, bridge_sync, engines as engine_facade, manager as novel_manager, story_memory, sync
from backend.novel.storage import safe_component, safe_rel_path, within, within_rel

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_PAIR_CODE_RE = re.compile(r"^[A-Za-z0-9]{4,12}$")
_DESKTOP_ID_FILE = "bridge_desktop_id"
_POLL_WAIT_SECONDS = 20.0
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024


def _is_loopback_host(host: str) -> bool:
    return (host or "").strip().lower() in _LOOPBACK_HOSTS


def validate_bridge_url(raw_url: str, *, allow_http_loopback: bool = True) -> str:
    """校验云端桥接目标 URL：仅允许 HTTPS，本地回环地址允许 HTTP 用于开发测试。"""
    url = (raw_url or "").strip().rstrip("/")
    if not url or any(ch in url for ch in ("\r", "\n", "\t", "\x00")):
        raise ValueError("云端桥接地址格式无效")
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host or parsed.username or parsed.password:
        raise ValueError("云端桥接地址主机格式受限")
    if scheme == "https":
        return url
    if scheme == "http" and allow_http_loopback and _is_loopback_host(host):
        return url
    raise ValueError("云端桥接仅允许 HTTPS 安全协议（仅 localhost/127.0.0.1 允许 HTTP 测试）")


class _SafeBridgeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止桥接请求发生 HTTPS 降级或跳转到受信任主机白名单之外。"""

    def __init__(self, allowed_hosts: set[str]) -> None:
        super().__init__()
        self.allowed_hosts = {h.lower() for h in allowed_hosts if h}

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        old_url = req.full_url
        resolved = urllib.parse.urljoin(old_url, newurl)
        if old_url.lower().startswith("https://") and not resolved.lower().startswith("https://"):
            raise ValueError("拒绝不安全的 HTTPS 降级重定向")
        validate_bridge_url(resolved)
        parsed = urllib.parse.urlparse(resolved)
        target_host = (parsed.hostname or "").lower()
        if target_host not in self.allowed_hosts and not _is_loopback_host(target_host):
            raise ValueError(f"桥接重定向目标主机不在允许白名单中：{target_host}")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _close_raw_socket(sock: Any) -> None:
    """强制关闭底层操作系统 socket 句柄（绕过 makefile _io_refs 延迟），立即打断阻塞中的 recv()。"""
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass
    # 当 HTTPResponse.fp 持有 makefile 引用时，sock.close() 仅递减 _io_refs 不会真正 closesocket()
    real_close = getattr(sock, "_real_close", None)
    if callable(real_close):
        try:
            real_close()
        except OSError:
            pass


def _force_close_http_conn(conn: Any) -> None:
    """协作快速退出：立即关闭底层 HTTPConnection socket，打断阻塞中的 getresponse()。"""
    if conn is None:
        return
    sock = getattr(conn, "sock", None)
    _close_raw_socket(sock)
    try:
        conn.close()
    except Exception:
        pass


def _force_close_http_response(resp: Any) -> None:
    """协作快速退出：立即关闭底层 socket 与响应流，避免卡住 20 秒长轮询。"""
    if resp is None:
        return
    try:
        fp = getattr(resp, "fp", None)
        raw = getattr(fp, "raw", None)
        sock = getattr(raw, "_sock", None)
        _close_raw_socket(sock)
    except Exception:
        pass
    try:
        resp.close()
    except Exception:
        pass


class _TrackedHTTPHandler(urllib.request.HTTPHandler):
    """捕获长轮询 HTTPConnection，在 getresponse() 阻塞期间允许 stop() 立即中断。"""

    def __init__(self, on_conn: Callable[[Any], None]) -> None:
        super().__init__()
        self._on_conn = on_conn

    def http_open(self, req: Any) -> Any:
        on_conn = self._on_conn

        class _TrackedHTTPConnection(http.client.HTTPConnection):
            def connect(self) -> None:
                super().connect()
                on_conn(self)

        return self.do_open(_TrackedHTTPConnection, req)


class _TrackedHTTPSHandler(urllib.request.HTTPSHandler):
    """捕获长轮询 HTTPSConnection，在 getresponse() 阻塞期间允许 stop() 立即中断。"""

    def __init__(self, context: ssl.SSLContext, on_conn: Callable[[Any], None]) -> None:
        super().__init__(context=context)
        self._on_conn = on_conn

    def https_open(self, req: Any) -> Any:
        on_conn = self._on_conn

        class _TrackedHTTPSConnection(http.client.HTTPSConnection):
            def connect(self) -> None:
                super().connect()
                on_conn(self)

        return self.do_open(_TrackedHTTPSConnection, req, context=self._context)


class _BridgeHTTPError(RuntimeError):
    """封装云端桥接 HTTP 状态码与结构化错误体。"""

    def __init__(self, status: int, detail: str, payload: Optional[dict[str, Any]] = None) -> None:
        super().__init__(detail)
        self.status = int(status)
        self.detail = str(detail)
        self.payload = dict(payload or {})


class DesktopCloudBridge:
    """Windows 桌面端出站 HTTPS 云端桥接客户端。"""

    def __init__(
        self,
        *,
        data_dir: Union[str, Path],
        books_dir: Union[str, Path],
        task_runner: Any,
        db_module: Optional[Any] = None,
        is_cloud: bool = app_config.IS_CLOUD,
        opener_factory: Optional[Callable[[str], urllib.request.OpenerDirector]] = None,
        poll_wait_seconds: float = _POLL_WAIT_SECONDS,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.books_dir = Path(books_dir).resolve()
        self.task_runner = task_runner
        self.db_module = db_module
        self.is_cloud = bool(is_cloud)
        self._opener_factory = opener_factory
        self.poll_wait_seconds = max(0.0, min(20.0, float(poll_wait_seconds)))

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._wake_sleep_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None

        self._resp_lock = threading.Lock()
        self._active_poll_conn: Optional[Any] = None
        self._active_poll_resp: Optional[Any] = None

        self._desktop_id = self._load_or_create_desktop_id()
        self._desktop_name = (socket.gethostname() or "Windows 桌面端")[:128]

        self._status: str = "unconfigured"
        self._connected: bool = False
        self._paused: bool = False
        self._last_seen_at: float = 0.0
        self._last_error: str = ""
        self._backoff_seconds: float = 0.0
        self._refresh_pending_ack: bool = False

        # 正在执行中的远程任务句柄：remote_task_id -> {"book_id": str, "cancel_event": threading.Event, "thread": Thread}
        self._active_remote_tasks: dict[str, dict[str, Any]] = {}
        self._executor_threads: set[threading.Thread] = set()

    def _load_or_create_desktop_id(self) -> str:
        id_file = self.data_dir / _DESKTOP_ID_FILE
        if id_file.is_file():
            try:
                existing = id_file.read_text(encoding="utf-8").strip()
                if existing:
                    return existing[:128]
            except OSError:
                pass
        new_id = uuid.uuid4().hex
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            id_file.write_text(new_id, encoding="utf-8")
        except OSError:
            pass
        return new_id

    def _resolve_config(self) -> dict[str, Any]:
        settings = novel_manager.get_user_settings(self.data_dir)
        enabled = bool(settings.get("cloud_bridge_enabled", False))
        env_token = (
            os.environ.get("MOSHU_BRIDGE_TOKEN") or os.environ.get("MOSHU_CLOUD_DEVICE_KEY") or ""
        ).strip()
        token = str(settings.get("cloud_bridge_token") or "").strip() or env_token
        raw_url = (
            str(settings.get("cloud_bridge_url") or "").strip()
            or os.environ.get("MOSHU_CLOUD_BRIDGE_URL", "").strip()
            or app_config.DEFAULT_CLOUD_BRIDGE_URL
        )
        return {
            "enabled": enabled,
            "token": token,
            "url": raw_url.rstrip("/"),
        }

    def _on_poll_connection(self, conn: Any) -> None:
        with self._resp_lock:
            if self._stop_event.is_set():
                _force_close_http_conn(conn)
                raise OSError("桌面云端桥接已停止")
            self._active_poll_conn = conn

    def _build_opener(self, base_url: str, *, track_as_poll: bool = False) -> urllib.request.OpenerDirector:
        if self._opener_factory is not None:
            return self._opener_factory(base_url)
        allowed = set(app_config.get_allowed_update_hosts())
        parsed = urllib.parse.urlparse(base_url)
        if parsed.hostname:
            allowed.add(parsed.hostname.lower())
        use_system_proxy = os.environ.get("MOSHU_BRIDGE_USE_SYSTEM_PROXY", "").strip() in ("1", "true", "yes")
        handlers: list[Any] = []
        if not use_system_proxy:
            # 隔离系统代理，防止本机代理软件劫持直连 TLS 通道
            handlers.append(urllib.request.ProxyHandler({}))
        ssl_ctx = ssl.create_default_context()
        if track_as_poll:
            handlers.append(_TrackedHTTPHandler(self._on_poll_connection))
            handlers.append(_TrackedHTTPSHandler(ssl_ctx, self._on_poll_connection))
        else:
            handlers.append(urllib.request.HTTPSHandler(context=ssl_ctx))
        handlers.append(_SafeBridgeRedirectHandler(allowed))
        return urllib.request.build_opener(*handlers)

    def _request_json(
        self,
        base_url: str,
        path: str,
        *,
        method: str = "GET",
        token: str = "",
        payload: Optional[dict[str, Any]] = None,
        timeout: float = 30.0,
        track_as_poll: bool = False,
    ) -> dict[str, Any]:
        clean_base = validate_bridge_url(base_url)
        full_url = f"{clean_base}{path}"
        headers = {
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "User-Agent": f"MoShuShuGe-Desktop/{app_config.APP_VERSION}",
        }
        if token:
            headers[app_config.BRIDGE_TOKEN_HEADER] = token
        body_bytes: Optional[bytes] = None
        if payload is not None:
            body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(full_url, data=body_bytes, headers=headers, method=method.upper())
        opener = self._build_opener(clean_base, track_as_poll=track_as_poll)
        resp = None
        try:
            resp = opener.open(req, timeout=timeout)
            if track_as_poll:
                with self._resp_lock:
                    self._active_poll_resp = resp
            raw = resp.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                raise ValueError("云端响应体积超出安全限制")
            doc = json.loads(raw.decode("utf-8")) if raw else {}
            return doc if isinstance(doc, dict) else {"ok": True, "data": doc}
        except urllib.error.HTTPError as exc:
            err_body: dict[str, Any] = {}
            detail = f"HTTP {exc.code}"
            try:
                raw_err = exc.read(65536)
                if raw_err:
                    parsed_err = json.loads(raw_err.decode("utf-8", errors="ignore"))
                    if isinstance(parsed_err, dict):
                        err_body = parsed_err
                        detail = str(parsed_err.get("detail") or parsed_err.get("message") or detail)
            except Exception:
                pass
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            raise _BridgeHTTPError(exc.code, detail, err_body) from exc
        finally:
            if track_as_poll:
                with self._resp_lock:
                    self._active_poll_conn = None
                    if self._active_poll_resp is resp:
                        self._active_poll_resp = None
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass

    def _collect_sanitized_engines(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """收集桌面端可用引擎并剥离任何本地路径、project_id 或凭据。"""
        catalog = self.task_runner.discover_engines(force_refresh=force_refresh)
        raw_engines = catalog.get("engines") or []
        filtered = [e for e in raw_engines if isinstance(e, dict) and str(e.get("id") or "").lower() in ("antigravity", "codex")]
        return bridge_store.sanitize_engine_payload(filtered)

    def get_status(self) -> dict[str, Any]:
        cfg = self._resolve_config()
        with self._lock:
            paired = bool(cfg["token"])
            if not cfg["enabled"] or not paired:
                status = "unconfigured"
            elif self._paused:
                status = "paused"
            else:
                status = self._status
            return {
                "ok": True,
                "is_cloud": False,
                "enabled": bool(cfg["enabled"]),
                "connected": bool(self._connected and cfg["enabled"] and paired and not self._paused),
                "cloud_url": cfg["url"],
                "paired": paired,
                "desktop_id": self._desktop_id,
                "desktop_name": self._desktop_name,
                "status": status,
                "last_seen_at": self._last_seen_at,
                "last_error": self._last_error,
                "active_remote_tasks": len(self._active_remote_tasks),
            }

    def start_if_configured(self) -> bool:
        """桌面端启动时若已配置启用且有令牌，则自动启动后台长轮询线程。"""
        if self.is_cloud:
            return False
        cfg = self._resolve_config()
        if not cfg["enabled"] or not cfg["token"]:
            with self._lock:
                self._status = "unconfigured"
                self._connected = False
            return False
        self._ensure_worker_started()
        return True

    def on_settings_updated(self) -> None:
        """用户保存全局设置后按最新桥接配置启停或唤醒工作线程。"""
        if self.is_cloud:
            return
        cfg = self._resolve_config()
        if not cfg["enabled"] or not cfg["token"]:
            self._stop_worker()
            with self._lock:
                self._status = "unconfigured"
                self._connected = False
                self._paused = False
                self._last_error = ""
            return
        with self._lock:
            self._paused = False
            self._backoff_seconds = 0.0
            self._last_error = ""
            if not self._connected:
                self._status = "connecting"
        self._ensure_worker_started()
        self._wake_sleep_event.set()

    def _ensure_worker_started(self) -> None:
        with self._lock:
            if self._poll_thread is not None and self._poll_thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_sleep_event.clear()
            if self._status == "unconfigured":
                self._status = "connecting"
            t = threading.Thread(target=self._poll_loop, daemon=True, name="moshu-cloud-bridge-poll")
            self._poll_thread = t
            t.start()

    def _stop_worker(self) -> None:
        self._stop_event.set()
        self._wake_sleep_event.set()
        with self._resp_lock:
            conn = self._active_poll_conn
            resp = self._active_poll_resp
        _force_close_http_conn(conn)
        _force_close_http_response(resp)
        with self._lock:
            t = self._poll_thread
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout=2.0)
        with self._lock:
            if self._poll_thread is t and (t is None or not t.is_alive()):
                self._poll_thread = None

    def stop(self) -> None:
        """安全停止云端桥接线程及未完成传输连接（保证桌面端秒级退出）。"""
        self._stop_worker()
        with self._lock:
            for info in self._active_remote_tasks.values():
                ev = info.get("cancel_event")
                if isinstance(ev, threading.Event):
                    ev.set()
            exec_threads = list(self._executor_threads)
        for th in exec_threads:
            if th.is_alive() and threading.current_thread() is not th:
                th.join(timeout=1.5)

    def _verify_direct_bridge_token(self, target_url: str, token: str) -> None:
        """直连验证 X-Bridge-Token（如 PERSONAL_DEVICE_KEY）是否被云端接受。"""
        engines_snap = self._collect_sanitized_engines(force_refresh=False)
        self._request_json(
            target_url,
            "/api/bridge/poll",
            method="POST",
            token=token,
            payload={
                "desktop_id": self._desktop_id,
                "desktop_name": self._desktop_name,
                "app_version": app_config.APP_VERSION,
                "engines": engines_snap,
                "engines_updated_at": time.time(),
                "active_task_ids": [],
                "active_book_ids": [],
                "available_slots": self.task_runner.get_local_busy_state()["available_slots"],
                "wait_seconds": 0,
            },
            timeout=15.0,
        )

    def connect(
        self,
        code_or_key: str,
        *,
        cloud_url: str = "",
        auth_mode: str = "auto",
    ) -> dict[str, Any]:
        """用一次性 8 位配对码或个人设备密钥配对云端并立即上线。"""
        if self.is_cloud:
            raise ValueError("云端环境不支持桌面出站连接")
        cleaned = str(code_or_key or "").strip()
        if not cleaned:
            raise ValueError("请输入 8 位电脑配对码或设备通行密钥")

        cfg = self._resolve_config()
        target_url = validate_bridge_url((cloud_url or "").strip() or cfg["url"] or app_config.DEFAULT_CLOUD_BRIDGE_URL)
        mode = (auth_mode or "auto").strip().lower()
        if mode not in ("auto", "pair_code", "device_key"):
            raise ValueError("不支持的认证模式")

        use_pair_code = mode == "pair_code" or (mode == "auto" and bool(_PAIR_CODE_RE.fullmatch(cleaned)))
        if use_pair_code:
            try:
                pair_resp = self._request_json(
                    target_url,
                    "/api/bridge/pair",
                    method="POST",
                    payload={
                        "code": cleaned.upper(),
                        "desktop_id": self._desktop_id,
                        "desktop_name": self._desktop_name,
                        "app_version": app_config.APP_VERSION,
                    },
                    timeout=15.0,
                )
                token = str(pair_resp.get("bridge_token") or "").strip()
                if not token:
                    raise bridge_store.BridgePairError("云端未返回有效的桥接令牌", code="invalid_code")
            except _BridgeHTTPError as exc:
                if exc.status == 429:
                    raise bridge_store.BridgeRateLimitError(exc.detail) from exc
                err_code = str(exc.payload.get("code") or "invalid_code")
                # auto 模式下若配对码校验返回 invalid_code（非 429 / 非 expired_code），回退直连 device_key 校验
                if mode == "auto" and err_code == "invalid_code":
                    try:
                        self._verify_direct_bridge_token(target_url, cleaned)
                        token = cleaned
                    except _BridgeHTTPError as verify_exc:
                        if verify_exc.status in (401, 403):
                            raise bridge_store.BridgePairError(exc.detail, code=err_code) from exc
                        raise RuntimeError(verify_exc.detail) from verify_exc
                else:
                    raise bridge_store.BridgePairError(exc.detail, code=err_code) from exc
        else:
            token = cleaned
            try:
                self._verify_direct_bridge_token(target_url, token)
            except _BridgeHTTPError as exc:
                if exc.status in (401, 403):
                    raise bridge_store.BridgeUnauthorizedError(exc.detail or "设备通行密钥无效") from exc
                raise RuntimeError(exc.detail) from exc

        novel_manager.save_user_settings(
            {
                "cloud_bridge_enabled": True,
                "cloud_bridge_url": target_url,
                "cloud_bridge_token": token,
            },
            self.data_dir,
        )
        with self._lock:
            self._paused = False
            self._connected = True
            self._status = "connected"
            self._last_error = ""
            self._last_seen_at = time.time()
            self._backoff_seconds = 0.0
        self._ensure_worker_started()
        self._wake_sleep_event.set()
        return self.get_status()

    def reconnect(self) -> dict[str, Any]:
        """手动清除暂停/退避状态并立即重连云端。"""
        cfg = self._resolve_config()
        if not cfg["token"]:
            raise ValueError("尚未保存云端配对令牌，请先输入配对码或密钥连接")
        if not cfg["enabled"]:
            novel_manager.save_user_settings({"cloud_bridge_enabled": True}, self.data_dir)
        with self._lock:
            self._paused = False
            self._backoff_seconds = 0.0
            self._last_error = ""
            self._status = "connecting"
        self._ensure_worker_started()
        self._wake_sleep_event.set()
        return self.get_status()

    def disconnect(self) -> dict[str, Any]:
        """本地清除云端桥接令牌并停用后台长轮询。"""
        self._stop_worker()
        novel_manager.save_user_settings(
            {
                "cloud_bridge_enabled": False,
                "cloud_bridge_token": "",
            },
            self.data_dir,
        )
        with self._lock:
            self._connected = False
            self._paused = False
            self._status = "unconfigured"
            self._last_error = ""
            self._backoff_seconds = 0.0
        return self.get_status()

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self._resolve_config()
            if not cfg["enabled"] or not cfg["token"]:
                with self._lock:
                    self._connected = False
                    self._status = "unconfigured"
                return
            if self._paused:
                self._wake_sleep_event.wait(timeout=2.0)
                self._wake_sleep_event.clear()
                continue

            base_url = cfg["url"]
            token = cfg["token"]
            try:
                force_refresh = False
                with self._lock:
                    force_refresh = self._refresh_pending_ack
                    self._refresh_pending_ack = False
                engines_snap = self._collect_sanitized_engines(force_refresh=force_refresh)
                busy = self.task_runner.get_local_busy_state()
                with self._lock:
                    active_tids = list(dict.fromkeys([*busy["active_task_ids"], *self._active_remote_tasks.keys()]))
                    active_books = list(
                        dict.fromkeys(
                            [
                                *busy["active_book_ids"],
                                *(info["book_id"] for info in self._active_remote_tasks.values()),
                            ]
                        )
                    )
                    slots = max(0, self.task_runner.max_concurrent_books - len(active_books))

                resp = self._request_json(
                    base_url,
                    "/api/bridge/poll",
                    method="POST",
                    token=token,
                    payload={
                        "desktop_id": self._desktop_id,
                        "desktop_name": self._desktop_name,
                        "app_version": app_config.APP_VERSION,
                        "engines": engines_snap,
                        "engines_updated_at": time.time(),
                        "active_task_ids": active_tids,
                        "active_book_ids": active_books,
                        "available_slots": slots,
                        "refresh_ack": force_refresh,
                        "wait_seconds": self.poll_wait_seconds,
                    },
                    timeout=max(10.0, self.poll_wait_seconds + 15.0),
                    track_as_poll=True,
                )

                if self._stop_event.is_set():
                    break

                with self._lock:
                    self._connected = True
                    self._status = "connected"
                    self._last_seen_at = time.time()
                    self._last_error = ""
                    self._backoff_seconds = 0.0

                self._handle_poll_directives(base_url, token, resp)

                # 正常长轮询附带 0.5-2.5 秒随机抖动，防止规律共振
                if not (resp.get("tasks") or resp.get("wake_requests") or resp.get("refresh_engines")):
                    jitter = random.uniform(0.5, 2.5) if self.poll_wait_seconds >= 5.0 else 0.05
                    if jitter > 0:
                        self._wake_sleep_event.wait(timeout=jitter)
                        self._wake_sleep_event.clear()

            except _BridgeHTTPError as exc:
                if self._stop_event.is_set():
                    break
                if exc.status in (401, 403):
                    with self._lock:
                        self._connected = False
                        self._paused = True
                        self._status = "paused"
                        self._last_error = "云端已断开配对或桥接令牌无效，请在设置中重新配对连接"
                    continue
                self._apply_error_backoff(f"云端返回异常 ({exc.status})：{exc.detail}")
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                self._apply_error_backoff(f"连接云端失败：{exc}")

    def _apply_error_backoff(self, err_msg: str) -> None:
        with self._lock:
            self._connected = False
            self._status = "error"
            self._last_error = str(err_msg)[:500]
            base_delay = 5.0 if self._backoff_seconds <= 0.0 else min(60.0, self._backoff_seconds * 2.0)
            self._backoff_seconds = base_delay
        jitter_delay = max(1.0, base_delay * random.uniform(0.8, 1.2))
        self._wake_sleep_event.wait(timeout=jitter_delay)
        self._wake_sleep_event.clear()

    def _handle_poll_directives(self, base_url: str, token: str, resp: dict[str, Any]) -> None:
        if resp.get("refresh_engines"):
            with self._lock:
                self._refresh_pending_ack = True
            self._wake_sleep_event.set()

        for tid in resp.get("cancel_task_ids") or []:
            clean_tid = str(tid or "").strip()
            if not clean_tid:
                continue
            with self._lock:
                info = self._active_remote_tasks.get(clean_tid)
                if info and isinstance(info.get("cancel_event"), threading.Event):
                    info["cancel_event"].set()
            try:
                self.task_runner.cancel_task(clean_tid)
            except Exception:
                pass

        for wake_req in resp.get("wake_requests") or []:
            if not isinstance(wake_req, dict):
                continue
            wake_id = str(wake_req.get("wake_id") or "").strip()
            engine = str(wake_req.get("engine") or "").strip().lower()
            if wake_id and engine:
                t = threading.Thread(
                    target=self._run_wake_request,
                    args=(base_url, token, wake_id, engine),
                    daemon=True,
                    name=f"moshu-bridge-wake-{engine}",
                )
                t.start()

        for task_obj in resp.get("tasks") or []:
            if not isinstance(task_obj, dict) or not task_obj.get("task_id"):
                continue
            tid = str(task_obj["task_id"])
            book_id = str(task_obj.get("book_id") or "")
            with self._lock:
                if tid in self._active_remote_tasks:
                    continue
                cancel_ev = threading.Event()
                worker = threading.Thread(
                    target=self._run_remote_task_thread,
                    args=(base_url, token, task_obj, cancel_ev),
                    daemon=True,
                    name=f"moshu-remote-task-{tid[:8]}",
                )
                self._active_remote_tasks[tid] = {
                    "book_id": book_id,
                    "cancel_event": cancel_ev,
                    "thread": worker,
                }
                self._executor_threads.add(worker)
            worker.start()

    def _run_wake_request(self, base_url: str, token: str, wake_id: str, engine: str) -> None:
        ok = False
        message = ""
        try:
            if engine == "antigravity":
                ok, message = engine_facade.antigravity.ensure_antigravity_running(timeout=12)
            elif engine == "codex":
                engine_facade.codex.CLIENT.wake(workspace_root=self.books_dir)
                ok = True
                message = "ChatGPT（Codex）桌面工作区已连接就绪"
            else:
                message = f"不支持的远程唤醒引擎：{engine}"
        except Exception as exc:
            ok = False
            message = str(exc)[:500]

        engines_snap: list[dict[str, Any]] = []
        try:
            self.task_runner.invalidate_engine_cache()
            engines_snap = self._collect_sanitized_engines(force_refresh=True)
        except Exception:
            pass

        try:
            self._request_json(
                base_url,
                "/api/bridge/wake_result",
                method="POST",
                token=token,
                payload={
                    "wake_id": wake_id,
                    "engine": engine,
                    "ok": bool(ok),
                    "message": message,
                    "engines": engines_snap,
                },
                timeout=15.0,
            )
        except Exception:
            pass

    def _run_remote_task_thread(
        self,
        base_url: str,
        token: str,
        remote_task: dict[str, Any],
        cancel_event: threading.Event,
    ) -> None:
        tid = str(remote_task["task_id"])
        try:
            self._execute_remote_task(base_url, token, remote_task, cancel_event)
        except Exception as exc:
            try:
                self._request_json(
                    base_url,
                    f"/api/bridge/tasks/{urllib.parse.quote(tid, safe='')}/fail",
                    method="POST",
                    token=token,
                    payload={"error": str(exc)[:1500]},
                    timeout=15.0,
                )
            except Exception:
                pass
        finally:
            with self._lock:
                self._active_remote_tasks.pop(tid, None)
                self._executor_threads.discard(threading.current_thread())

    def _fetch_remote_manifest(self, base_url: str, token: str, book_id: str) -> dict[str, Any]:
        q_book = urllib.parse.quote(book_id, safe="")
        return self._request_json(
            base_url,
            f"/api/bridge/books/{q_book}/manifest",
            method="GET",
            token=token,
            timeout=20.0,
        )

    def _fetch_remote_document(self, base_url: str, token: str, book_id: str, kind: str, file_ref: str = "") -> dict[str, Any]:
        q_book = urllib.parse.quote(book_id, safe="")
        qs = urllib.parse.urlencode({"kind": kind, "file": file_ref})
        return self._request_json(
            base_url,
            f"/api/bridge/books/{q_book}/document?{qs}",
            method="GET",
            token=token,
            timeout=30.0,
        )

    def _pre_task_pull(
        self,
        base_url: str,
        token: str,
        book_id: str,
        book_root: Path,
        task_id: str,
        remote_snapshot: dict[str, Any],
        *,
        fresh_book: bool = False,
    ) -> tuple[Optional[list[dict[str, Any]]], dict[str, Any]]:
        """执行前拉取云端最新章节、设定、记忆与随章素材；若发生并发冲突保留双端原稿并终止。"""
        baseline = bridge_sync.load_sync_baseline(self.data_dir, book_id)
        local = bridge_sync.full_book_snapshot(book_root)
        conflicts: list[dict[str, Any]] = []
        pull_items: list[tuple[str, str, Optional[str]]] = []
        delete_items: list[tuple[str, str]] = []

        # 1. 对账 chapters / settings / memory / extras
        kind_specs = (
            ("chapters", "chapters"),
            ("settings", "settings"),
            ("memory", "memory"),
            ("extras", "extras_bundle"),
        )
        for snap_key, doc_kind in kind_specs:
            local_map: dict[str, str] = local.get(snap_key) or {}
            remote_map: dict[str, str] = remote_snapshot.get(snap_key) or {}
            prior_map: dict[str, str] = baseline.get(snap_key) or {}
            for item_key in sorted(set(local_map) | set(remote_map)):
                l_val = local_map.get(item_key)
                r_val = remote_map.get(item_key)
                b_val = prior_map.get(item_key)
                direction = sync.sync_direction(l_val, r_val, b_val, initial="conflict")
                if direction == "conflict":
                    conflicts.append(
                        {
                            "kind": snap_key,
                            "file": item_key,
                            "cloud_sha256": r_val or "",
                            "desktop_sha256": l_val or "",
                        }
                    )
                    self._archive_pull_conflict_item(
                        base_url, token, book_id, book_root, task_id, snap_key, doc_kind, item_key, r_val is not None
                    )
                elif direction == "remote":
                    if r_val is None:
                        delete_items.append((snap_key, item_key))
                    else:
                        pull_items.append((doc_kind, item_key, r_val))

        # 2. 对账 book.json 元数据
        l_meta = bridge_sync._normalize_meta_for_sync(local.get("meta") or {})
        r_meta_raw = remote_snapshot.get("meta") if isinstance(remote_snapshot.get("meta"), dict) else {}
        r_meta = bridge_sync._normalize_meta_for_sync(r_meta_raw)
        b_meta_raw = baseline.get("meta") if isinstance(baseline.get("meta"), dict) and baseline.get("meta") else None
        b_meta = bridge_sync._normalize_meta_for_sync(b_meta_raw) if b_meta_raw else None
        meta_dir = sync.sync_direction(
            l_meta or None,
            r_meta or None,
            b_meta or None,
            initial="remote" if fresh_book else "conflict",
        )
        if meta_dir == "conflict":
            conflicts.append(
                {
                    "kind": "meta",
                    "file": "book.json",
                    "cloud_sha256": sync.digest(r_meta),
                    "desktop_sha256": sync.digest(l_meta),
                }
            )
            bridge_sync.save_pull_conflict(
                book_root,
                book_id,
                task_id,
                "meta",
                "book.json",
                json.dumps(l_meta, ensure_ascii=False, indent=2),
                json.dumps(r_meta, ensure_ascii=False, indent=2),
                db_module=self.db_module,
            )

        # 3. 对账封面
        l_cov = local.get("cover_hash") or None
        r_cov = remote_snapshot.get("cover_hash") or None
        b_cov = baseline.get("cover_hash") or None
        cov_dir = sync.sync_direction(l_cov, r_cov, b_cov, initial="conflict")
        if cov_dir == "conflict":
            conflicts.append(
                {
                    "kind": "cover",
                    "file": "cover.png",
                    "cloud_sha256": r_cov or "",
                    "desktop_sha256": l_cov or "",
                }
            )
            local_cov_path = novel_manager.get_book_cover_path(book_id, self.books_dir)
            local_cov_bytes = local_cov_path.read_bytes() if local_cov_path and local_cov_path.is_file() else None
            remote_cov_bytes: Optional[bytes] = None
            if r_cov:
                try:
                    cov_doc = self._fetch_remote_document(base_url, token, book_id, "cover", "")
                    if cov_doc.get("cover_base64"):
                        remote_cov_bytes = novel_manager.decode_cover(cov_doc["cover_base64"])
                except Exception:
                    pass
            bridge_sync.save_pull_conflict(
                book_root,
                book_id,
                task_id,
                "cover",
                "cover.png",
                local_cov_bytes,
                remote_cov_bytes,
                db_module=self.db_module,
            )

        if conflicts:
            return conflicts, dict(remote_snapshot)

        # 无冲突：先执行远端删除归档，再下载并校验 SHA-256 落盘
        for snap_key, item_key in delete_items:
            if snap_key == "chapters":
                target = within_rel(book_root / "01_正文", safe_rel_path(item_key))
                if target.is_file():
                    bridge_sync.archive_deleted_local(target, book_root)
            elif snap_key == "settings":
                target = Path(within(book_root, "00_设定集", safe_component(item_key)))
                if target.is_file():
                    bridge_sync.archive_deleted_local(target, book_root)
            elif snap_key == "memory":
                target = Path(within(book_root, ".story-memory", safe_component(item_key)))
                if target.is_file():
                    bridge_sync.archive_deleted_local(target, book_root)
            elif snap_key == "extras":
                from backend.novel import illustrations

                chap_dir = illustrations.chapter_directory(safe_rel_path(item_key))
                target_dir = Path(within(book_root, "02_插图", chap_dir))
                if target_dir.is_dir():
                    bridge_sync.archive_deleted_local(target_dir, book_root)

        for doc_kind, item_key, expected_sha in pull_items:
            doc = self._fetch_remote_document(base_url, token, book_id, doc_kind, item_key)
            if doc_kind in ("chapters", "settings", "memory"):
                content = str(doc.get("content") or "")
                actual_sha = sync.digest(content.encode("utf-8"))
                if expected_sha and actual_sha != expected_sha:
                    raise RuntimeError(f"拉取云端文档校验摘要不一致：{item_key}")
            elif doc_kind == "extras_bundle":
                if expected_sha and str(doc.get("sha256") or "") != expected_sha:
                    raise RuntimeError(f"拉取云端随章素材摘要不一致：{item_key}")
            bridge_sync.apply_pulled_document(
                self.books_dir,
                book_id,
                doc_kind,
                item_key,
                doc,
                db_module=self.db_module,
            )

        if meta_dir == "remote" and r_meta_raw:
            novel_manager.save_book_meta(book_id, r_meta_raw, self.books_dir, rename=False)

        if cov_dir == "remote":
            if r_cov is None:
                bridge_sync.apply_pulled_document(
                    self.books_dir, book_id, "cover", "", {"cover_base64": ""}, db_module=self.db_module
                )
            else:
                cov_doc = self._fetch_remote_document(base_url, token, book_id, "cover", "")
                if not cov_doc.get("cover_base64") or sync.cover_fingerprint(cov_doc["cover_base64"]) != r_cov:
                    raise RuntimeError("拉取云端封面校验摘要不一致")
                bridge_sync.apply_pulled_document(
                    self.books_dir, book_id, "cover", "", cov_doc, db_module=self.db_module
                )

        # 更新本地同步基线（已对齐远端的键写入远端摘要，仅本地修改的键保留其原基线）
        post_pull = bridge_sync.full_book_snapshot(book_root)
        new_baseline = dict(baseline)
        for snap_key in ("chapters", "settings", "memory", "extras"):
            cur_local = post_pull.get(snap_key) or {}
            cur_remote = remote_snapshot.get(snap_key) or {}
            cur_prior = baseline.get(snap_key) or {}
            merged_map: dict[str, str] = {}
            for k in set(cur_local) | set(cur_remote):
                if cur_local.get(k) == cur_remote.get(k):
                    if k in cur_remote:
                        merged_map[k] = cur_remote[k]
                elif k in cur_prior:
                    merged_map[k] = cur_prior[k]
            new_baseline[snap_key] = merged_map
        if bridge_sync._normalize_meta_for_sync(post_pull.get("meta") or {}) == r_meta:
            new_baseline["meta"] = r_meta
        if (post_pull.get("cover_hash") or "") == (remote_snapshot.get("cover_hash") or ""):
            new_baseline["cover_hash"] = remote_snapshot.get("cover_hash") or ""
        new_baseline["revision"] = sync.digest(new_baseline)
        bridge_sync.save_sync_baseline(self.data_dir, book_id, new_baseline)

        if self.db_module is not None:
            try:
                self.db_module.sync_novels_from_disk(force=True)
            except Exception:
                pass

        return None, dict(remote_snapshot)

    def _archive_pull_conflict_item(
        self,
        base_url: str,
        token: str,
        book_id: str,
        book_root: Path,
        task_id: str,
        snap_key: str,
        doc_kind: str,
        item_key: str,
        remote_exists: bool,
    ) -> None:
        local_content: Optional[Union[str, bytes]] = None
        remote_content: Optional[Union[str, bytes]] = None
        try:
            if snap_key == "chapters":
                p = within_rel(book_root / "01_正文", safe_rel_path(item_key))
                if p.is_file():
                    local_content = p.read_text(encoding="utf-8-sig")
            elif snap_key == "settings":
                p = Path(within(book_root, "00_设定集", safe_component(item_key)))
                if p.is_file():
                    local_content = p.read_text(encoding="utf-8-sig")
            elif snap_key == "memory":
                p = Path(within(book_root, ".story-memory", safe_component(item_key)))
                if p.is_file():
                    local_content = p.read_text(encoding="utf-8-sig")
            elif snap_key == "extras":
                bundle = bridge_sync.read_document(book_root, "extras_bundle", item_key)
                local_content = json.dumps(bundle, ensure_ascii=False, indent=2)
        except Exception:
            pass

        if remote_exists:
            try:
                doc = self._fetch_remote_document(base_url, token, book_id, doc_kind, item_key)
                if snap_key in ("chapters", "settings", "memory"):
                    remote_content = str(doc.get("content") or "")
                elif snap_key == "extras":
                    remote_content = json.dumps(doc, ensure_ascii=False, indent=2)
            except Exception:
                pass

        bridge_sync.save_pull_conflict(
            book_root,
            book_id,
            task_id,
            snap_key,
            item_key if snap_key != "extras" else f"{item_key}.bundle.json",
            local_content,
            remote_content,
            db_module=self.db_module,
        )

    def _build_incremental_chapter_payload(
        self,
        book_root: Path,
        task_id: str,
        rel_path: str,
        expected_remote: dict[str, Any],
    ) -> dict[str, Any]:
        clean_rel = safe_rel_path(rel_path)
        chap_doc = bridge_sync.read_document(book_root, "chapters", clean_rel)
        writes: dict[str, Any] = {
            "chapters": [
                {
                    "rel_path": clean_rel,
                    "content": chap_doc["content"],
                    "sha256": chap_doc["sha256"],
                }
            ]
        }
        exp_payload: dict[str, Any] = {
            "chapters": {clean_rel: (expected_remote.get("chapters") or {}).get(clean_rel)},
            "memory": {},
        }
        mem_writes: dict[str, str] = {}
        exp_mem = expected_remote.get("memory") or {}
        for fname in bridge_sync.MEMORY_FILES:
            fpath = book_root / ".story-memory" / fname
            if fpath.is_file():
                text = fpath.read_text(encoding="utf-8-sig")
                sha = sync.digest(text.encode("utf-8"))
                if sha != exp_mem.get(fname):
                    mem_writes[fname] = text
                    exp_payload["memory"][fname] = exp_mem.get(fname)
        if mem_writes:
            writes["memory"] = mem_writes
        return {
            "task_id": task_id,
            "incremental": True,
            "allow_create_book": False,
            "expected_remote": exp_payload,
            "writes": writes,
        }

    def _build_final_push_payload(
        self,
        book_root: Path,
        task_id: str,
        expected_remote: dict[str, Any],
        *,
        allow_create_book: bool,
    ) -> Optional[dict[str, Any]]:
        current = bridge_sync.full_book_snapshot(book_root)
        writes: dict[str, Any] = {}
        exp_out: dict[str, Any] = {}

        # 1. chapters
        cur_chaps = current.get("chapters") or {}
        exp_chaps = expected_remote.get("chapters") or {}
        changed_chaps: list[dict[str, Any]] = []
        exp_chap_map: dict[str, Optional[str]] = {}
        for rel_path, sha in cur_chaps.items():
            if sha != exp_chaps.get(rel_path):
                doc = bridge_sync.read_document(book_root, "chapters", rel_path)
                changed_chaps.append({"rel_path": rel_path, "content": doc["content"], "sha256": doc["sha256"]})
                exp_chap_map[rel_path] = exp_chaps.get(rel_path)
        if changed_chaps:
            writes["chapters"] = changed_chaps
            exp_out["chapters"] = exp_chap_map

        # 2. settings
        cur_sets = current.get("settings") or {}
        exp_sets = expected_remote.get("settings") or {}
        changed_sets: list[dict[str, Any]] = []
        exp_set_map: dict[str, Optional[str]] = {}
        for fname, sha in cur_sets.items():
            if sha != exp_sets.get(fname):
                doc = bridge_sync.read_document(book_root, "settings", fname)
                changed_sets.append({"filename": fname, "content": doc["content"], "sha256": doc["sha256"]})
                exp_set_map[fname] = exp_sets.get(fname)
        if changed_sets:
            writes["settings"] = changed_sets
            exp_out["settings"] = exp_set_map

        # 3. memory
        cur_mem = current.get("memory") or {}
        exp_mem = expected_remote.get("memory") or {}
        changed_mem: dict[str, str] = {}
        exp_mem_map: dict[str, Optional[str]] = {}
        for fname, sha in cur_mem.items():
            if sha != exp_mem.get(fname):
                doc = bridge_sync.read_document(book_root, "memory", fname)
                changed_mem[fname] = doc["content"]
                exp_mem_map[fname] = exp_mem.get(fname)
        if changed_mem:
            writes["memory"] = changed_mem
            exp_out["memory"] = exp_mem_map

        # 4. extras
        cur_ext = current.get("extras") or {}
        exp_ext = expected_remote.get("extras") or {}
        changed_ext: list[dict[str, Any]] = []
        exp_ext_map: dict[str, Optional[str]] = {}
        for rel_path, sha in cur_ext.items():
            if sha != exp_ext.get(rel_path):
                doc = bridge_sync.read_document(book_root, "extras_bundle", rel_path)
                changed_ext.append(
                    {
                        "rel_path": doc["rel_path"],
                        "chap_dir": doc["chap_dir"],
                        "meta_json": doc["meta_json"],
                        "author_note": doc["author_note"],
                        "chapter_comments": doc["chapter_comments"],
                        "comments_md": doc["comments_md"],
                        "images": doc["images"],
                    }
                )
                exp_ext_map[rel_path] = exp_ext.get(rel_path)
        if changed_ext:
            writes["extras"] = changed_ext
            exp_out["extras"] = exp_ext_map

        # 5. meta
        cur_meta = bridge_sync._normalize_meta_for_sync(current.get("meta") or {})
        exp_meta_raw = expected_remote.get("meta") if isinstance(expected_remote.get("meta"), dict) else {}
        exp_meta = bridge_sync._normalize_meta_for_sync(exp_meta_raw)
        if cur_meta and cur_meta != exp_meta:
            writes["meta"] = novel_manager.read_book_meta(book_root, book_root.name)
            if exp_meta_raw:
                exp_out["meta"] = exp_meta_raw

        # 6. cover
        cur_cov = current.get("cover_hash") or ""
        exp_cov = str(expected_remote.get("cover_hash") or "")
        if cur_cov and cur_cov != exp_cov:
            cov_doc = bridge_sync.read_document(book_root, "cover", "")
            writes["cover_base64"] = cov_doc["cover_base64"]
            exp_out["cover_hash"] = exp_cov

        if not writes and not allow_create_book:
            return None

        return {
            "task_id": task_id,
            "incremental": False,
            "allow_create_book": bool(allow_create_book),
            "expected_remote": exp_out,
            "writes": writes,
        }

    def _push_to_cloud(self, base_url: str, token: str, book_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        q_book = urllib.parse.quote(book_id, safe="")
        try:
            return self._request_json(
                base_url,
                f"/api/bridge/books/{q_book}/push",
                method="POST",
                token=token,
                payload=payload,
                timeout=30.0,
            )
        except _BridgeHTTPError as exc:
            if exc.status == 409:
                return {
                    "ok": False,
                    "conflict": True,
                    "conflicts": exc.payload.get("conflicts") or [],
                    "detail": exc.detail or "检测到云端与桌面端并发修改冲突，已保留双端原稿",
                }
            raise

    def _register_local_runner_task(
        self,
        remote_task: dict[str, Any],
        cancel_event: threading.Event,
    ) -> str:
        """在桌面端 NovelTaskRunner 注册受控任务槽，复用全部本地执行管线与取消状态。"""
        remote_tid = str(remote_task["task_id"])
        book_id = safe_component(str(remote_task["book_id"]).strip())
        with self.task_runner._lock:
            local_tid = f"desk_{remote_tid}" if remote_tid in self.task_runner._tasks else remote_tid
            if book_id in self.task_runner._active_by_book:
                raise RuntimeError(f"桌面端作品《{book_id}》当前已有本地任务正在执行")
            now = time.time()
            extra = dict(remote_task.get("extra_data") or remote_task.get("params") or {})
            extra["execution_mode"] = "local"
            local_task = {
                "id": local_tid,
                "task_id": local_tid,
                "book_id": book_id,
                "action": str(remote_task.get("action") or "creative_instruction"),
                "workflow": str(remote_task.get("workflow") or "serial"),
                "engine": str(remote_task.get("engine") or "antigravity"),
                "model": str(remote_task.get("model") or ""),
                "effort": str(remote_task.get("effort") or ""),
                "execution_mode": "local",
                "status": "running",
                "stage": "running",
                "progress": 0,
                "chapter_count": int(remote_task.get("chapter_count") or 1),
                "prompt": str(remote_task.get("prompt") or ""),
                "logs": [f"[{time.strftime('%H:%M:%S')}] 已接管云端远程创作任务（本地执行）"],
                "progress_log": [],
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
            local_task["progress_log"] = list(local_task["logs"])
            self.task_runner._tasks[local_tid] = local_task
            self.task_runner._cancel_events[local_tid] = cancel_event
            self.task_runner._active_by_book[book_id] = local_tid
            return local_tid

    def _release_local_runner_task(
        self,
        local_tid: str,
        book_id: str,
        *,
        status: str,
        result: Optional[dict[str, Any]] = None,
        error: str = "",
    ) -> None:
        with self.task_runner._lock:
            task = self.task_runner._tasks.get(local_tid)
            if task is not None:
                now = time.time()
                task["status"] = status
                task["stage"] = status
                if status == "completed":
                    task["progress"] = 100
                if result is not None:
                    task["result"] = dict(result)
                if error:
                    task["error"] = error
                task["updated_at"] = now
                task["completed_at"] = now
                self.task_runner._persist_task(task)
            if self.task_runner._active_by_book.get(book_id) == local_tid:
                self.task_runner._active_by_book.pop(book_id, None)

    def _execute_remote_task(
        self,
        base_url: str,
        token: str,
        remote_task: dict[str, Any],
        cancel_event: threading.Event,
    ) -> None:
        tid = str(remote_task["task_id"])
        book_id = safe_component(str(remote_task["book_id"]).strip())
        workflow = str(remote_task.get("workflow") or "serial")
        extra = dict(remote_task.get("extra_data") or remote_task.get("params") or {})
        q_tid = urllib.parse.quote(tid, safe="")

        # 1. 拉取远端书目清单，确保本地目录结构就绪
        manifest = self._fetch_remote_manifest(base_url, token, book_id)
        remote_exists = bool(manifest.get("exists"))
        remote_snapshot: dict[str, Any] = dict(manifest.get("snapshot") or {}) if remote_exists else {
            "chapters": {},
            "settings": {},
            "meta": {},
            "cover_hash": "",
            "memory": {},
            "extras": {},
            "revision": "",
        }
        book_root = Path(within(self.books_dir, book_id))

        if not remote_exists and workflow != "create_new_novel":
            self._request_json(
                base_url,
                f"/api/bridge/tasks/{q_tid}/fail",
                method="POST",
                token=token,
                payload={"error": f"云端未找到作品《{book_id}》，请先刷新书库"},
                timeout=15.0,
            )
            return

        fresh_book = not book_root.is_dir()
        if fresh_book:
            r_meta = remote_snapshot.get("meta") if isinstance(remote_snapshot.get("meta"), dict) else {}
            novel_manager.create_book(
                book_id,
                self.books_dir,
                author=str(r_meta.get("author") or extra.get("author") or "作者"),
                genre=str(r_meta.get("genre") or extra.get("genre") or "网文连载"),
                novel_type=str(r_meta.get("novel_type") or extra.get("novel_type") or "million_long"),
                description=str(r_meta.get("description") or extra.get("description") or ""),
                tags=r_meta.get("tags") if isinstance(r_meta.get("tags"), list) else None,
                status=str(r_meta.get("status") or "serial"),
                create_starter_setting=False,
            )
            if remote_exists and r_meta:
                novel_manager.save_book_meta(book_id, r_meta, self.books_dir, rename=False)

        # 2. 在单书排他写锁下完成 Pre-Task Pull、本地执行与最终回推
        with story_memory.writer_lock(book_root, timeout=5.0):
            if remote_exists:
                pull_conflicts, expected_remote = self._pre_task_pull(
                    base_url, token, book_id, book_root, tid, remote_snapshot, fresh_book=fresh_book
                )
                if pull_conflicts:
                    conflict_files = "、".join(str(c.get("file") or "") for c in pull_conflicts[:5])
                    self._request_json(
                        base_url,
                        f"/api/bridge/tasks/{q_tid}/fail",
                        method="POST",
                        token=token,
                        payload={
                            "error": f"拉取同步检测到双端并发修改冲突（{conflict_files}），已保留双端原稿（未运行 AI 引擎），请核对后再试",
                            "conflict": True,
                            "conflicts": pull_conflicts,
                        },
                        timeout=15.0,
                    )
                    return
            else:
                expected_remote = dict(remote_snapshot)

            local_tid = self._register_local_runner_task(remote_task, cancel_event)
            sub_id, ev_q = self.task_runner.subscribe(task_id=local_tid)
            log_q: queue.Queue[tuple[str, Optional[int]]] = queue.Queue(maxsize=512)
            stop_relay = threading.Event()
            push_lock = threading.Lock()
            state_box: dict[str, Any] = {
                "expected_remote": expected_remote,
                "push_conflict": None,
                "progress": 5,
            }

            def _handle_chapter_written(rel_path: str) -> None:
                with push_lock:
                    if state_box["push_conflict"] is not None:
                        return
                    try:
                        inc_payload = self._build_incremental_chapter_payload(
                            book_root, tid, rel_path, state_box["expected_remote"]
                        )
                        push_res = self._push_to_cloud(base_url, token, book_id, inc_payload)
                        if push_res.get("conflict"):
                            state_box["push_conflict"] = push_res
                            cancel_event.set()
                        elif isinstance(push_res.get("snapshot"), dict):
                            state_box["expected_remote"] = dict(push_res["snapshot"])
                            bridge_sync.save_sync_baseline(self.data_dir, book_id, push_res["snapshot"])
                    except Exception as exc:
                        try:
                            log_q.put_nowait((f"增量同步章节 {rel_path} 异常：{exc}", None))
                        except queue.Full:
                            pass

            def _relay_loop() -> None:
                last_hb = time.monotonic()
                while not stop_relay.is_set() or not log_q.empty() or not ev_q.empty():
                    # 1. 优先处理章节落盘实时回推
                    while True:
                        try:
                            ev = ev_q.get_nowait()
                        except queue.Empty:
                            break
                        if isinstance(ev, dict) and ev.get("event") == "chapter_written":
                            rel_p = str((ev.get("data") or {}).get("rel_path") or "")
                            if rel_p:
                                _handle_chapter_written(rel_p)

                    # 2. 批量收集日志并上报 /progress（兼作心跳与取消轮询）
                    pending_logs: list[str] = []
                    latest_pct: Optional[int] = None
                    while len(pending_logs) < 20:
                        try:
                            line, pct = log_q.get_nowait()
                            pending_logs.append(line)
                            if pct is not None:
                                latest_pct = pct
                        except queue.Empty:
                            break

                    now_m = time.monotonic()
                    if pending_logs or (now_m - last_hb >= 15.0):
                        last_hb = now_m
                        if latest_pct is not None:
                            state_box["progress"] = latest_pct
                        try:
                            prog_resp = self._request_json(
                                base_url,
                                f"/api/bridge/tasks/{q_tid}/progress",
                                method="POST",
                                token=token,
                                payload={
                                    "stage": "desktop_running",
                                    "progress": state_box["progress"],
                                    "logs": pending_logs,
                                    "heartbeat_only": not bool(pending_logs),
                                },
                                timeout=12.0,
                            )
                            if prog_resp.get("cancel_requested") or prog_resp.get("terminal"):
                                cancel_event.set()
                        except Exception:
                            pass

                    if not stop_relay.is_set() and log_q.empty() and ev_q.empty():
                        stop_relay.wait(timeout=0.3)

            relay_thread = threading.Thread(target=_relay_loop, daemon=True, name=f"moshu-task-relay-{tid[:8]}")
            relay_thread.start()

            def _cancel_check() -> None:
                if cancel_event.is_set() or self._stop_event.is_set():
                    from backend.novel.task_runner import TaskCancelled

                    raise TaskCancelled("任务已取消，安全停止桌面端创作流程")

            def _progress(msg: str) -> None:
                _cancel_check()
                pct: Optional[int] = None
                m = re.search(r"续写进度\s*(\d+)/(\d+)", str(msg))
                if m and int(m.group(2)) > 0:
                    pct = int(round(int(m.group(1)) * 100 / int(m.group(2))))
                self.task_runner._append_log(local_tid, str(msg), progress=pct)
                try:
                    log_q.put_nowait((str(msg), pct))
                except queue.Full:
                    pass

            final_status = "failed"
            final_result: Optional[dict[str, Any]] = None
            final_error = ""
            try:
                _cancel_check()
                if getattr(self.task_runner, "_custom_executor", None) is not None:
                    result = self.task_runner._custom_executor(
                        self.task_runner.get_task(local_tid) or {}, _progress, _cancel_check
                    )
                else:
                    result = self.task_runner._execute_task(local_tid, _progress, _cancel_check)
                _cancel_check()

                stop_relay.set()
                relay_thread.join(timeout=15.0)
                self.task_runner.unsubscribe(sub_id)

                if state_box["push_conflict"] is not None:
                    c_res = state_box["push_conflict"]
                    final_error = str(c_res.get("detail") or "章节回推检测到双端并发修改冲突，已保留双端原稿")
                    self._request_json(
                        base_url,
                        f"/api/bridge/tasks/{q_tid}/fail",
                        method="POST",
                        token=token,
                        payload={
                            "error": final_error,
                            "conflict": True,
                            "conflicts": c_res.get("conflicts") or [],
                        },
                        timeout=15.0,
                    )
                    return

                # 3. 最终全量增量差集回推（章节/设定/元信息/封面/记忆/随章素材）
                with push_lock:
                    final_payload = self._build_final_push_payload(
                        book_root,
                        tid,
                        state_box["expected_remote"],
                        allow_create_book=(workflow == "create_new_novel" and not remote_exists),
                    )
                    if final_payload is not None:
                        push_res = self._push_to_cloud(base_url, token, book_id, final_payload)
                        if push_res.get("conflict"):
                            final_error = str(push_res.get("detail") or "回推同步检测到并发修改冲突，已保留双端原稿")
                            self._request_json(
                                base_url,
                                f"/api/bridge/tasks/{q_tid}/fail",
                                method="POST",
                                token=token,
                                payload={
                                    "error": final_error,
                                    "conflict": True,
                                    "conflicts": push_res.get("conflicts") or [],
                                },
                                timeout=15.0,
                            )
                            return
                        if isinstance(push_res.get("snapshot"), dict):
                            state_box["expected_remote"] = dict(push_res["snapshot"])
                            bridge_sync.save_sync_baseline(self.data_dir, book_id, push_res["snapshot"])

                res_dict = result if isinstance(result, dict) else {"summary": str(result)}
                summary = str(res_dict.get("summary") or "远程桌面端创作任务已完成")
                self._request_json(
                    base_url,
                    f"/api/bridge/tasks/{q_tid}/complete",
                    method="POST",
                    token=token,
                    payload={
                        "result": res_dict,
                        "summary": summary,
                        "sync_revision": str((state_box["expected_remote"] or {}).get("revision") or ""),
                    },
                    timeout=15.0,
                )
                final_status = "completed"
                final_result = res_dict
            except Exception as exc:
                stop_relay.set()
                relay_thread.join(timeout=10.0)
                self.task_runner.unsubscribe(sub_id)
                from backend.novel.task_runner import TaskCancelled

                if state_box["push_conflict"] is not None:
                    c_res = state_box["push_conflict"]
                    final_error = str(c_res.get("detail") or "回推同步检测到并发修改冲突，已保留双端原稿")
                    self._request_json(
                        base_url,
                        f"/api/bridge/tasks/{q_tid}/fail",
                        method="POST",
                        token=token,
                        payload={
                            "error": final_error,
                            "conflict": True,
                            "conflicts": c_res.get("conflicts") or [],
                        },
                        timeout=15.0,
                    )
                elif isinstance(exc, TaskCancelled):
                    final_status = "cancelled"
                    final_error = str(exc) or "用户已取消任务"
                    self._request_json(
                        base_url,
                        f"/api/bridge/tasks/{q_tid}/fail",
                        method="POST",
                        token=token,
                        payload={"error": final_error, "cancelled": True},
                        timeout=15.0,
                    )
                else:
                    final_status = "failed"
                    final_error = str(exc)[:1500]
                    self._request_json(
                        base_url,
                        f"/api/bridge/tasks/{q_tid}/fail",
                        method="POST",
                        token=token,
                        payload={"error": final_error},
                        timeout=15.0,
                    )
            finally:
                self._release_local_runner_task(
                    local_tid,
                    book_id,
                    status=final_status,
                    result=final_result,
                    error=final_error,
                )
