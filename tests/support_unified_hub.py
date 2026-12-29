"""离线单测隔离夹具（零外部仓库依赖、零外网、零真实数据库访问）。"""
import asyncio
import json
import os
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from email.message import Message
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Optional
from unittest.mock import Mock, patch
from urllib.parse import unquote, urlsplit
from urllib.request import Request
from urllib.response import addinfourl


@contextmanager
def fresh_backend_modules():
    """隔离重载 backend 包，避免配置常量跨用例串味。"""
    def owned(name: str) -> bool:
        return name == "backend" or name.startswith("backend.")

    previous = {k: sys.modules.pop(k) for k in list(sys.modules) if owned(k)}
    try:
        yield
    finally:
        for k in list(sys.modules):
            if owned(k):
                del sys.modules[k]
        sys.modules.update(previous)


@contextmanager
def offline_hub(
    *,
    cloud_mode: bool = False,
    device_key: str = "",
    testing_flag: str = "1",
    extra_env: Optional[dict[str, str]] = None,
    legacy_db_setup: Optional[Callable[[Path], None]] = None,
):
    """构造完全隔离的离线测试环境：独立 novel_studio.db、临时书库、封锁网络/子进程。"""
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="moshu_test_"))).resolve()
        app_root = root / "app"
        data_dir = root / "data"
        novel_data = root / "novel_data"
        books_dir = novel_data / "books"
        books_dir.mkdir(parents=True)
        data_dir.mkdir(parents=True)
        legacy_db = data_dir / "unified_hub.db"
        if legacy_db_setup is not None:
            legacy_db_setup(legacy_db)

        env_vars = {
            "NOVEL_HUB_CLOUD_MODE": "1" if cloud_mode else "0",
            "COMIC_HUB_CLOUD": "1" if cloud_mode else "0",
            "NOVEL_STUDIO_APP_ROOT": str(app_root),
            "NOVEL_STUDIO_DATA_DIR": str(data_dir),
            "NOVEL_HUB_DATA_DIR": str(novel_data),
            "NOVEL_HUB_BOOKS_DIR": str(books_dir),
            "NOVEL_STUDIO_DB_PATH": str(data_dir / "novel_studio.db"),
            "NOVEL_RELEASES_DIR": str(root / "releases"),
            "LEGACY_UNIFIED_DB_PATH": str(legacy_db),
            "NOVEL_HUB_REDIS": "0",
            "NOVEL_HUB_REDIS_EXE": str(root / "no-redis.exe"),
            "NOVEL_HUB_TESTING": testing_flag,
            "PERSONAL_DEVICE_KEY": device_key,
            "NOVEL_HUB_ALLOWED_HOSTS": "",
            "COMIC_HUB_ALLOWED_HOSTS": "",
            "NOVEL_HUB_CORS_ORIGINS": "",
            "COMIC_HUB_CORS_ORIGINS": "",
        }
        if extra_env:
            env_vars.update(extra_env)

        stack.enter_context(patch.dict(os.environ, env_vars, clear=False))
        stack.enter_context(fresh_backend_modules())
        runner = stack.enter_context(asyncio.Runner())

        blocked: list[Mock] = []

        def forbid(name: str) -> Mock:
            guard = Mock(name=name, side_effect=AssertionError(f"Offline test attempted {name}"))
            blocked.append(guard)
            return guard

        def check_guards() -> None:
            for guard in blocked:
                guard.assert_not_called()

        stack.callback(check_guards)
        for name in (
            "socket.socket.connect",
            "socket.socket.connect_ex",
            "socket.socket.bind",
            "socket.getaddrinfo",
            "subprocess.Popen",
            "os.system",
            "urllib.request.urlopen",
            "webbrowser.open",
        ):
            stack.enter_context(patch(name, forbid(name)))
        if hasattr(os, "startfile"):
            stack.enter_context(patch.object(os, "startfile", forbid("os.startfile")))

        from backend import config as cfg
        for p in (cfg.APP_ROOT, cfg.DATA_DIR, cfg.DB_PATH, cfg.NOVELS_DIR, cfg.NOVEL_DATA_DIR, cfg.TMP_DIR, cfg.WEBVIEW_DATA_DIR):
            if not p.resolve().is_relative_to(root):
                raise AssertionError(f"Unexpected path outside test sandbox: {p}")

        stack.enter_context(patch.object(tempfile, "tempdir", str(cfg.TMP_DIR)))
        from backend import app as app_mod
        from backend import db
        from backend import redis_mgr as redis_mod

        stack.enter_context(patch.object(redis_mod.redis_mgr, "ensure_started", forbid("ensure_started")))
        db.init_db()
        db.sync_novels_from_disk(force=True)
        if legacy_db_setup is not None:
            db.migrate_from_unified_db_once(legacy_db)

        try:
            yield root, cfg, db, app_mod, runner
        finally:
            if app_mod._TASK_RUNNER is not None:
                app_mod._TASK_RUNNER.shutdown(wait=False)
                app_mod._TASK_RUNNER = None
            if app_mod._DESKTOP_UPDATER is not None:
                app_mod._DESKTOP_UPDATER.stop_background_polling()
                app_mod._DESKTOP_UPDATER = None
            app_mod._AUTO_WRITER = None


async def request_raw(
    app: Any,
    path: str,
    body: Any = None,
    headers: Optional[dict[str, str]] = None,
    jar: Any = None,
    *,
    method: Optional[str] = None,
    host: Optional[str] = None,
    scheme: str = "http",
    raw_path_override: Optional[str] = None,
) -> tuple[int, Message, bytes]:
    """直接驱动 ASGI HTTP 协议，返回 (status, response_headers, raw_bytes)。"""
    method = method or ("GET" if body is None else "POST")
    if isinstance(body, (bytes, bytearray)):
        raw = bytes(body)
    elif body is None:
        raw = b""
    else:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")

    default_host = host or "127.0.0.1"
    req_headers = dict(headers or {})
    has_ct = any(k.lower() == "content-type" for k in req_headers)
    if body is not None and not isinstance(body, (bytes, bytearray)) and not has_ct:
        req_headers["Content-Type"] = "application/json"

    req = Request(f"{scheme}://{default_host}" + path, headers=req_headers, method=method)
    if jar is not None:
        jar.add_cookie_header(req)

    url = urlsplit(req.full_url)
    asgi_headers = [(k.lower().encode("ascii"), v.encode("latin1")) for k, v in req.header_items()]
    if host is not None:
        asgi_headers = [(k, v) for k, v in asgi_headers if k != b"host"]
        asgi_headers.append((b"host", host.encode("latin1")))
    elif raw_path_override is None and not any(k == b"host" for k, _ in asgi_headers):
        asgi_headers.append((b"host", default_host.encode("latin1")))

    decoded_path = unquote(raw_path_override) if raw_path_override is not None else unquote(url.path)
    raw_path_bytes = (raw_path_override if raw_path_override is not None else url.path).encode("ascii")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method,
        "scheme": scheme,
        "server": (default_host.split(":")[0], 443 if scheme == "https" else 80),
        "client": ("127.0.0.1", 12345),
        "path": decoded_path,
        "raw_path": raw_path_bytes,
        "query_string": url.query.encode("ascii"),
        "headers": asgi_headers,
    }
    sent = False
    response = bytearray()
    response_headers = Message()
    status = 0

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            await asyncio.Event().wait()
        sent = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = int(message["status"])
            for k, v in message["headers"]:
                response_headers[k.decode("ascii")] = v.decode("latin1")
        elif message["type"] == "http.response.body":
            response.extend(message.get("body", b""))

    await asyncio.wait_for(app(scope, receive, send), timeout=10)
    if jar is not None:
        with addinfourl(BytesIO(), response_headers, req.full_url, status) as result:
            jar.extract_cookies(result, req)
    return status, response_headers, bytes(response)


async def request_json(
    app: Any,
    path: str,
    body: Any = None,
    headers: Optional[dict[str, str]] = None,
    jar: Any = None,
    *,
    method: Optional[str] = None,
    host: Optional[str] = None,
    scheme: str = "http",
) -> tuple[int, Any]:
    st, _hdrs, raw = await request_raw(app, path, body, headers, jar, method=method, host=host, scheme=scheme)
    return st, (json.loads(raw.decode("utf-8")) if raw else {})
