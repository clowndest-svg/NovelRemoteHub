"""Offline integration fixtures for the unified hub (Python 3.11+).

Run from the project root, with FastAPI/Pydantic 2, redis-py and Pillow installed:
  python -m unittest tests.test_unified_hub.UnifiedHubIntegrationTests.test_03_unified_sso_switch_logout_change_password_and_user_isolation
Set NOVEL_HUB_TEST_LIB to a matching NovelRemoteHub source directory if it isn't a
sibling checkout. Only the four named library modules are copied, never its data.
"""
import asyncio
import importlib
import json
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from email.message import Message
from io import BytesIO
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch
from urllib.parse import unquote, urlsplit
from urllib.request import Request
from urllib.response import addinfourl


LIBRARIES = ("storage", "novel_manager", "auto_writer", "agent_workspace")
DEVICES = {"agent_client": ("rpc", "discover_workspace"), "desktop_agents": ("catalog",),
           "deepseek_client": ("discover",)}


@contextmanager
def fresh_modules():
    # Each import binds config constants by value. Swap the whole backend package,
    # rather than patching a growing list of consumers after import.
    def owned(name):
        return name == "backend" or name.startswith("backend.") or name in LIBRARIES or name in DEVICES

    previous = {k: sys.modules.pop(k) for k in list(sys.modules) if owned(k)}
    try:
        yield
    finally:
        for k in list(sys.modules):
            if owned(k):
                del sys.modules[k]
        sys.modules.update(previous)


def copy_libraries(target):
    source = Path(os.environ.get("NOVEL_HUB_TEST_LIB") or Path(__file__).resolve().parents[2] / "NovelRemoteHub")
    for name in LIBRARIES:
        src = source / f"{name}.py"
        if not src.is_file():
            raise RuntimeError(f"Missing {src.name}; point NOVEL_HUB_TEST_LIB at a matching NovelRemoteHub checkout")
        shutil.copyfile(src, target / src.name)


@contextmanager
def offline_hub():
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="tmg_test_"))).resolve()
        app_root, data = root / "app", root / "data"
        workspace, novel_data = app_root / "JuQingChuangZuo", root / "novel_data"
        books = novel_data / "books"
        books.mkdir(parents=True)
        lib = root / "tools"
        lib.mkdir()
        copy_libraries(lib)
        stack.enter_context(patch.dict(os.environ, {
            "COMIC_HUB_CLOUD": "0", "COMIC_HUB_APP_ROOT": str(app_root), "COMIC_HUB_DATA_DIR": str(data),
            "COMIC_HUB_WORKSPACE_ROOT": str(workspace), "NOVEL_HUB_DATA_DIR": str(novel_data),
            "NOVEL_HUB_BOOKS_DIR": str(books), "UNIFIED_DB_PATH": str(data / "unified_hub.db"),
            "COMIC_HUB_REDIS_EXE": str(lib / "no-redis.exe"), "NOVEL_HUB_PASSWORD": "admin888",
            "CLOUD_HUB_ORIGIN": "https://hub.invalid", "CLOUD_NOVEL_URL": "https://novel.invalid",
        }))
        stack.enter_context(fresh_modules())
        stack.enter_context(patch.object(sys, "path", [str(lib), *sys.path]))
        runner = stack.enter_context(asyncio.Runner())  # initialize the loop's private wakeup socket pair first
        blocked = []

        def forbid(name):
            guard = Mock(name=name, side_effect=AssertionError(f"Offline test attempted {name}"))
            blocked.append(guard)
            return guard

        def check_guards():
            for guard in blocked:
                guard.assert_not_called()  # also catch attempts swallowed by fallback handlers

        stack.callback(check_guards)
        for name in ("socket.socket.connect", "socket.socket.connect_ex", "socket.socket.bind", "socket.getaddrinfo",
                     "subprocess.Popen", "os.system", "urllib.request.urlopen", "webbrowser.open"):
            stack.enter_context(patch(name, forbid(name)))
        if hasattr(os, "startfile"):
            stack.enter_context(patch.object(os, "startfile", forbid("os.startfile")))
        for module, names in DEVICES.items():
            stub = sys.modules[module] = ModuleType(module)
            for name in names:
                setattr(stub, name, forbid(f"{module}.{name}"))

        # Older NovelRemoteHub releases mkdir(DEFAULT_ROOT) as an import side
        # effect, even when every subsequent API receives an explicit books path.
        mkdir = os.makedirs

        def sandbox_makedirs(path, *args, **kwargs):
            if Path(path) in (Path(r"D:\小说"), Path("/root/novel_hub_data/books")):
                path = books
            if not Path(path).resolve().is_relative_to(root):
                raise AssertionError(f"Unexpected mkdir during novel_manager import: {path}")
            return mkdir(path, *args, **kwargs)

        with patch.object(os, "makedirs", sandbox_makedirs):
            manager = importlib.import_module("novel_manager")
        manager.DEFAULT_ROOT = str(books)
        # Resolve lazy imports from our source-only copy as well, even on hosts
        # where novel_bridge finds an installation at /opt/novel_hub.
        for name in LIBRARIES:
            module = importlib.import_module(name)
            if Path(module.__file__).resolve().parent != lib:
                raise AssertionError(f"Unexpected library source for {name}: {module.__file__}")
        from backend import config as cfg
        for path in (cfg.APP_ROOT, cfg.DATA_DIR, cfg.DB_PATH, cfg.WORKSPACE_ROOT, cfg.COMICS_DIR, cfg.TASKS_DIR,
                     cfg.NOVELS_DIR, cfg.NOVEL_DATA_DIR, cfg.TMP_DIR, cfg.WEBVIEW_DATA_DIR, cfg.REDIS_DATA_DIR,
                     cfg.REDIS_EXE, cfg.DESIGN_REFS_DIR):
            if not path.resolve().is_relative_to(root):
                raise AssertionError(f"Unexpected hub path outside the fixture: {path}")
        stack.enter_context(patch.object(tempfile, "tempdir", str(cfg.TMP_DIR)))
        from backend import agent_lock, antigravity_bridge, cloud_db_sync, db, novel_bridge, redis_mgr
        # Block at the defining modules before the app imports startup callbacks.
        for module, name in ((redis_mgr.redis_mgr, "ensure_started"), (antigravity_bridge, "start_workspace_watcher"),
                             (cloud_db_sync, "start_cloud_sync_loop"), (cloud_db_sync, "_read_bridge_token"),
                             (cloud_db_sync, "proxy_to_cloud_api"), (novel_bridge, "_cloud_bridge_cfg")):
            stack.enter_context(patch.object(module, name, forbid(name)))
        stack.enter_context(patch.object(agent_lock, "LOCK_FILE", root / "locks" / "desktop_agent.lock"))
        from backend import app as app_mod

        db.init_db()
        novel_bridge.ensure_local_admin_password_initialized()
        yield root, cfg, db, app_mod, runner


async def request_raw(app, path, body=None, headers=None, jar=None, *, method=None, host=None, raw_path_override=None):
    """Drive the ASGI HTTP protocol directly and return (status, response_headers, raw_bytes)."""
    method = method or ("GET" if body is None else "POST")
    if isinstance(body, (bytes, bytearray)):
        raw = bytes(body)
    elif body is None:
        raw = b""
    else:
        raw = json.dumps(body).encode("utf-8")
    req = Request("http://hub.test" + path, headers=dict(headers or {}), method=method)
    if jar is not None:
        jar.add_cookie_header(req)
    if body is not None and not isinstance(body, (bytes, bytearray)):
        req.add_header("Content-Type", "application/json")
    url = urlsplit(req.full_url)
    asgi_headers = [(k.lower().encode("ascii"), v.encode("latin1")) for k, v in req.header_items()]
    if host is not None:
        asgi_headers = [(k, v) for k, v in asgi_headers if k != b"host"]
        asgi_headers.append((b"host", host.encode("latin1")))
    decoded_path = unquote(raw_path_override) if raw_path_override is not None else unquote(url.path)
    raw_path_bytes = (raw_path_override if raw_path_override is not None else url.path).encode("ascii")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "server": ("hub.test", 80),
        "client": ("testclient", 1),
        "path": decoded_path,
        "raw_path": raw_path_bytes,
        "query_string": url.query.encode("ascii"),
        "headers": asgi_headers,
    }
    sent = False
    response = bytearray()
    response_headers = Message()
    status = None

    async def receive():
        nonlocal sent
        if sent:
            await asyncio.Event().wait()
        sent = True
        return {"type": "http.request", "body": raw}

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            for k, v in message["headers"]:
                response_headers[k.decode("ascii")] = v.decode("latin1")
        elif message["type"] == "http.response.body":
            response.extend(message.get("body", b""))

    await asyncio.wait_for(app(scope, receive, send), timeout=10)
    if jar is not None:
        with addinfourl(BytesIO(), response_headers, req.full_url, status) as result:
            jar.extract_cookies(result, req)
    return status, response_headers, bytes(response)


async def request_json(app, path, body, headers, jar=None, *, method=None):
    """Only the ASGI HTTP scope is driven: no server socket, lifespan, or proxy."""
    status, _hdrs, response = await request_raw(app, path, body, headers, jar=jar, method=method)
    return status, json.loads(response) if response else {}
