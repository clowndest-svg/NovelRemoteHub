"""墨枢书阁（MoShu ShuGe）纯小说阅读与 AI 创作统一后端（FastAPI + ASGI 双端安全护栏）。

架构特性：
1. 零漫画、零多用户账号密码、零登录 Token；桌面端开箱即用直进个人书库；
2. 桌面端三道隐形安全护栏：Loopback-only Host 白名单 + 默认零泛 CORS + 写接口同源校验；
3. 云端方案 A（NOVEL_HUB_CLOUD_MODE=1 且配置 PERSONAL_DEVICE_KEY）：
   - 专属书签 ?k=<KEY> 种 365 天 HttpOnly; Secure; SameSite=Lax Cookie 并 302 隐去参数；
   - 未绑定 HTML 返回极简单框设备绑定页（兼容无地址栏 Android APK 2.5.1）；
   - 油猴脚本下载动态注入 HMAC-SHA256(PERSONAL_DEVICE_KEY, "fanqie-publish-ro-v1") 只读令牌，
     且仅放行 4 个只读发书 GET 接口；
4. 自适应剥离 /novel 前缀，实现桌面根 / 与云端 /novel 路由零分叉。
"""
import asyncio
import hashlib
import hmac
from email.parser import BytesParser
from email.policy import default as email_default_policy
from html import escape
from http.cookies import SimpleCookie
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import sys
import threading
import time
from typing import Any, Optional
import urllib.error
import urllib.parse
import urllib.request

from contextlib import asynccontextmanager
import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import AliasChoices, BaseModel, Field

from backend import db
from backend import updater as app_updater
from backend.config import (
    APK_COMPAT_VERSION,
    APP_NAME,
    APP_ROOT,
    APP_VERSION,
    APP_VERSION_CODE,
    BRIDGE_TOKEN_HEADER,
    DATA_DIR,
    DEVICE_COOKIE_MAX_AGE,
    DEVICE_COOKIE_NAME,
    FANQIE_RO_SCOPE,
    IS_CLOUD,
    NOVEL_DATA_DIR,
    NOVELS_DIR,
    RELEASES_DIR,
    get_allowed_hosts,
    get_personal_device_key,
)
from backend.novel import auto_writer as novel_auto_writer
from backend.novel import bridge_client as novel_bridge_client
from backend.novel import bridge_store as novel_bridge_store
from backend.novel import bridge_sync as novel_bridge_sync
from backend.novel import engines as novel_engines
from backend.novel import illustrations as novel_illustrations
from backend.novel import manager as novel_manager
from backend.novel import storage as novel_storage
from backend.novel import story_memory as novel_story_memory
from backend.novel import task_runner as novel_task_runner
from backend.novel import tomato as novel_tomato
from backend.redis_mgr import redis_mgr

_DEVICE_COOKIE_SCOPE = "moshu-device-cookie-v1"
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DEEPSEEK_DEFAULT_HOSTS = frozenset({"api.deepseek.com"})
_MAX_COVER_UPLOAD_BYTES = 10 * 1024 * 1024

# 云端方案 A 允许免 Cookie 放行的公开最小路径（含只读安装包版本检查与桌面配对换票接口）
_CLOUD_PUBLIC_PATHS = frozenset({
    "/api/health",
    "/api/version",
    "/api/device/bind",
    "/api/updates/latest",
    "/api/bridge/pair",
})
# 云端方案 A 油猴只读 HMAC 令牌仅允许访问这 4 个只读发书 GET 接口（含 /api/* 与 /api/novel/* 别名）
_FANQIE_RO_GET_PATHS = frozenset({
    "/api/fanqie_books",
    "/api/novel/fanqie_books",
    "/api/fanqie_publish_list",
    "/api/novel/fanqie_publish_list",
    "/api/fanqie_publish_package",
    "/api/novel/fanqie_publish_package",
    "/api/novel_synopsis",
    "/api/novel/novel_synopsis",
})

_RUNNER_LOCK = threading.Lock()
_TASK_RUNNER: Optional[Any] = None
_AUTO_WRITER: Optional[Any] = None
_DESKTOP_UPDATER: Optional[app_updater.DesktopUpdater] = None
_DESKTOP_BRIDGE: Optional[novel_bridge_client.DesktopCloudBridge] = None
_LEGACY_BRIDGE_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


def derive_device_cookie_value(device_key: str) -> str:
    """从 PERSONAL_DEVICE_KEY 派生设备 Cookie 摘要，永不在 Cookie 中明文存放密钥。"""
    return hmac.new(
        device_key.encode("utf-8"),
        _DEVICE_COOKIE_SCOPE.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_device_cookie(cookie_value: str, device_key: str) -> bool:
    if not cookie_value or not device_key:
        return False
    expected = derive_device_cookie_value(device_key)
    return hmac.compare_digest(cookie_value.strip().encode("utf-8"), expected.encode("utf-8"))


def _build_device_cookie_header(device_key: str) -> str:
    val = derive_device_cookie_value(device_key)
    return (
        f"{DEVICE_COOKIE_NAME}={val}; Max-Age={DEVICE_COOKIE_MAX_AGE}; "
        "Path=/; HttpOnly; Secure; SameSite=Lax"
    )


def _extract_hostname(raw_host: str) -> str:
    host = (raw_host or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 1 else ""
    return host.split(":", 1)[0]


def _parse_cookie_value(cookie_header: str, name: str) -> str:
    if not cookie_header:
        return ""
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        return ""
    morsel = jar.get(name)
    return morsel.value.strip() if morsel is not None else ""


def _render_device_bind_html(mount_prefix: str = "") -> str:
    """云端方案 A 未绑定设备时返回的极简单框绑定页（兼容无地址栏 Android APK 2.5.1）。"""
    prefix = mount_prefix.rstrip("/")
    bind_url = f"{prefix}/api/device/bind"
    home_url = f"{prefix}/" if prefix else "/"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover" />
<title>{APP_NAME} · 绑定本机设备</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    padding: 24px; background: #F6F4EF; color: #1F1B16;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  }}
  .card {{
    width: 100%; max-width: 408px; padding: 32px 26px; border-radius: 16px;
    background: #FFFFFF; border: 1px solid #E5DFD3;
    box-shadow: 0 12px 32px rgba(31, 27, 22, 0.06);
  }}
  .brand {{ font-size: 22px; font-weight: 700; color: #1F1B16; letter-spacing: 2px; margin: 0 0 8px; }}
  .desc {{ font-size: 13px; color: #544D44; line-height: 1.65; margin: 0 0 24px; }}
  label {{ display: block; font-size: 12px; font-weight: 600; color: #544D44; margin-bottom: 8px; }}
  input {{
    width: 100%; height: 46px; padding: 0 14px; border-radius: 10px; font-size: 15px;
    background: #FBF9F5; color: #1F1B16; border: 1px solid #DDD5C7; outline: none;
  }}
  input:focus {{ border-color: #D64B32; background: #FFFFFF; }}
  button {{
    width: 100%; height: 46px; margin-top: 16px; border: 0; border-radius: 10px;
    background: #D64B32; color: #FFFFFF; font-size: 15px; font-weight: 600; cursor: pointer;
  }}
  button:hover {{ background: #BE3E27; }}
  button:disabled {{ opacity: 0.6; cursor: not-allowed; }}
  .err {{ margin-top: 12px; min-height: 20px; font-size: 13px; color: #C0392B; }}
</style>
</head>
<body>
  <main class="card">
    <h1 class="brand">{APP_NAME}</h1>
    <p class="desc">个人云端书库 · 绑定本机设备一次，即可享受 365 天免密直进阅读与创作。</p>
    <form id="bindForm" method="post" action="{escape(bind_url)}">
      <label for="deviceKey">私人设备通行密钥</label>
      <input id="deviceKey" name="key" type="password" autocomplete="current-password" placeholder="请输入私人设备通行密钥" required />
      <button id="submitBtn" type="submit">绑定本机设备一次</button>
      <div id="errBox" class="err" role="alert"></div>
    </form>
  </main>
  <script>
    const form = document.getElementById('bindForm');
    const keyInput = document.getElementById('deviceKey');
    const btn = document.getElementById('submitBtn');
    const errBox = document.getElementById('errBox');
    form.addEventListener('submit', async (ev) => {{
      ev.preventDefault();
      const key = (keyInput.value || '').trim();
      if (!key) {{ errBox.textContent = '请输入设备通行密钥'; return; }}
      btn.disabled = true; errBox.textContent = '';
      try {{
        const res = await fetch({json.dumps(bind_url)}, {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          credentials: 'same-origin',
          body: JSON.stringify({{ key }})
        }});
        const data = await res.json().catch(() => ({{}}));
        if (!res.ok || !data.ok) {{
          errBox.textContent = data.detail || '密钥不正确，请重试';
          btn.disabled = false;
          return;
        }}
        window.location.replace({json.dumps(home_url)});
      }} catch (e) {{
        errBox.textContent = '网络请求失败，请稍后重试';
        btn.disabled = false;
      }}
    }});
  </script>
</body>
</html>"""


def _settings_dir() -> Path:
    return NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR


def _on_chapter_saved_hook(*_args: Any, **_kwargs: Any) -> None:
    try:
        db.sync_novels_from_disk(force=True)
    except Exception:
        pass


def get_task_runner() -> Any:
    """懒加载进程内多书并发任务池，避免模块导入时启动后台线程。"""
    global _TASK_RUNNER
    with _RUNNER_LOCK:
        if _TASK_RUNNER is None:
            _TASK_RUNNER = novel_task_runner.NovelTaskRunner(
                books_dir=str(NOVELS_DIR),
                data_dir=str(_settings_dir()),
                max_concurrent_books=4,
                is_cloud=IS_CLOUD,
                on_save_task=db.upsert_writing_task,
                on_load_tasks=lambda: db.list_writing_tasks(limit=200),
                on_chapter_saved=_on_chapter_saved_hook,
                on_save_revision=db.save_chapter_revision,
                on_book_changed=_on_chapter_saved_hook,
            )
        return _TASK_RUNNER


def get_auto_writer() -> Any:
    global _AUTO_WRITER
    with _RUNNER_LOCK:
        if _AUTO_WRITER is None:
            _AUTO_WRITER = novel_auto_writer.AutoWriterManager(
                data_dir=str(_settings_dir()),
                books_dir=str(NOVELS_DIR),
                task_runner=get_task_runner(),
            )
        return _AUTO_WRITER


def get_desktop_updater() -> app_updater.DesktopUpdater:
    """懒加载桌面端自动检查/下载更新管理器。"""
    global _DESKTOP_UPDATER
    with _RUNNER_LOCK:
        if _DESKTOP_UPDATER is None:
            _DESKTOP_UPDATER = app_updater.DesktopUpdater(
                state_dir=DATA_DIR,
                releases_dir=RELEASES_DIR,
                is_cloud=IS_CLOUD,
            )
        return _DESKTOP_UPDATER


def get_desktop_bridge() -> novel_bridge_client.DesktopCloudBridge:
    """懒加载桌面端出站 HTTPS 云端桥接客户端。"""
    global _DESKTOP_BRIDGE
    with _RUNNER_LOCK:
        if _DESKTOP_BRIDGE is None:
            _DESKTOP_BRIDGE = novel_bridge_client.DesktopCloudBridge(
                data_dir=_settings_dir(),
                books_dir=NOVELS_DIR,
                task_runner=get_task_runner(),
                db_module=db,
                is_cloud=IS_CLOUD,
            )
        return _DESKTOP_BRIDGE


def _detect_legacy_bridge_warning(force: bool = False) -> dict[str, Any]:
    """在桌面端探测旧 local_bridge.py / launch_daemon.py 存活冲突，供 /api/health 告警。"""
    if IS_CLOUD:
        return {"detected": False, "processes": [], "message": ""}
    if os.environ.get("NOVEL_HUB_TESTING") == "1":
        return {"detected": False, "processes": [], "message": ""}
    now = time.monotonic()
    if not force and _LEGACY_BRIDGE_CACHE["data"] is not None and (now - float(_LEGACY_BRIDGE_CACHE["ts"])) < 15.0:
        return _LEGACY_BRIDGE_CACHE["data"]
    try:
        raw = novel_task_runner.detect_legacy_bridge_conflicts(check_ports=True, check_processes=True)
        detected = bool(raw.get("has_conflict"))
        procs = list(raw.get("processes") or [])
        warnings = list(raw.get("warnings") or [])
        result = {
            "detected": detected,
            "processes": procs,
            "message": "；".join(str(w) for w in warnings) if warnings else "",
        }
    except Exception:
        result = {"detected": False, "processes": [], "message": ""}
    _LEGACY_BRIDGE_CACHE["ts"] = now
    _LEGACY_BRIDGE_CACHE["data"] = result
    return result


def resolve_frontend_dist() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "frontend_dist"
        if candidate.exists():
            return candidate
    return APP_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    redis_mgr.ensure_started()
    db.init_db()
    db.sync_novels_from_disk(force=True)
    db.migrate_from_unified_db_once()
    runner = get_task_runner()
    novel_bridge_store.set_status_listener(runner.publish_bridge_status)
    try:
        runner.recover_on_startup()
    except Exception:
        pass
    try:
        get_desktop_updater().start_background_polling()
    except Exception:
        pass

    lease_task: Optional[asyncio.Task[Any]] = None
    if IS_CLOUD:
        async def _bridge_lease_watchdog() -> None:
            while True:
                await asyncio.sleep(10.0)
                try:
                    await anyio.to_thread.run_sync(novel_bridge_store.check_stale_leases, runner)
                except Exception:
                    pass

        lease_task = asyncio.create_task(_bridge_lease_watchdog())
    else:
        try:
            get_desktop_bridge().start_if_configured()
        except Exception:
            pass

    yield
    if lease_task is not None:
        lease_task.cancel()
        try:
            await lease_task
        except asyncio.CancelledError:
            pass
    try:
        if _DESKTOP_BRIDGE is not None:
            _DESKTOP_BRIDGE.stop()
    except Exception:
        pass
    try:
        if _DESKTOP_UPDATER is not None:
            _DESKTOP_UPDATER.stop_background_polling()
    except Exception:
        pass
    try:
        if _AUTO_WRITER is not None:
            _AUTO_WRITER.stop_scheduler()
    except Exception:
        pass
    try:
        if _TASK_RUNNER is not None:
            _TASK_RUNNER.shutdown(wait=False)
    except Exception:
        pass
    novel_bridge_store.set_status_listener(None)
    redis_mgr.shutdown()


app = FastAPI(title=f"{APP_NAME} · 纯小说阅读与创作工作台", version=APP_VERSION, lifespan=lifespan)

# 默认零泛 CORS：仅当显式配置非 * 白名单源时才启用 CORS
_CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("NOVEL_HUB_CORS_ORIGINS", os.environ.get("COMIC_HUB_CORS_ORIGINS", "")).split(",")
    if origin.strip() and origin.strip() != "*"
]
if _CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Novel-Token"],
    )


async def _send_json(send: Any, status: int, content: dict[str, Any], extra_headers: Optional[dict[str, str]] = None) -> None:
    resp = JSONResponse(status_code=status, content=content, headers=extra_headers)
    await resp({"type": "http"}, None, send)


async def _send_html(send: Any, status: int, html_body: str, extra_headers: Optional[dict[str, str]] = None) -> None:
    resp = HTMLResponse(content=html_body, status_code=status, headers=extra_headers)
    await resp({"type": "http"}, None, send)


async def _send_redirect(send: Any, location: str, extra_headers: Optional[dict[str, str]] = None) -> None:
    headers = {"Location": location, "Cache-Control": "no-store"}
    if extra_headers:
        headers.update(extra_headers)
    resp = Response(content=b"", status_code=302, headers=headers)
    await resp({"type": "http"}, None, send)


class NovelStudioSecurityMiddleware:
    """纯 ASGI 安全与路由适配中间件：
    1. 自适应剥离 /novel 前缀（实现桌面 `/` 与云端 `/novel` 零分叉）；
    2. Host 白名单校验（防 DNS Rebinding）；
    3. 写接口同源校验（防恶意网页跨站 CSRF 盲打本机删稿或调 AI 扣费）；
    4. 云端方案 A 设备通行证（?k= 绑定、365 天 HttpOnly Cookie、APK 单框页、4 个油猴 HMAC 只读接口）。
    """

    def __init__(self, asgi_app: Any) -> None:
        self.asgi_app = asgi_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.asgi_app(scope, receive, send)
            return

        headers: dict[str, str] = {}
        raw_host: Optional[str] = None
        for k, v in scope.get("headers") or ():
            kl = k.decode("latin1").lower()
            val = v.decode("latin1")
            if kl == "host":
                raw_host = val
            if kl == "cookie" and "cookie" in headers:
                headers["cookie"] = headers["cookie"] + "; " + val
            else:
                headers[kl] = val

        # 1. Host 白名单校验
        allowed_hosts = get_allowed_hosts()
        req_hostname = ""
        if raw_host is not None:
            req_hostname = _extract_hostname(raw_host)
            if not req_hostname or req_hostname not in allowed_hosts:
                await _send_json(send, 400, {"detail": "Invalid Host header"})
                return

        # 2. 自适应剥离 /novel 前缀
        orig_path = scope.get("path") or "/"
        raw_path_bytes = scope.get("raw_path")
        mount_prefix = ""
        effective_path = orig_path
        if orig_path == "/novel" or orig_path.startswith("/novel/"):
            mount_prefix = "/novel"
            effective_path = orig_path[len("/novel"):] or "/"
            scope = dict(scope)
            scope["path"] = effective_path
            if isinstance(raw_path_bytes, (bytes, bytearray)):
                rp_text = raw_path_bytes.decode("latin1")
                if rp_text == "/novel" or rp_text.startswith("/novel/"):
                    scope["raw_path"] = (rp_text[len("/novel"):] or "/").encode("latin1")
        state = dict(scope.get("state") or {})
        state["mount_prefix"] = mount_prefix
        state["orig_path"] = orig_path
        scope = dict(scope)
        scope["state"] = state

        method = (scope.get("method") or "GET").upper()
        query_str = (scope.get("query_string") or b"").decode("latin1")
        is_cloud = IS_CLOUD

        # 3. 写接口同源校验护栏（POST / PUT / PATCH / DELETE）
        if method in _WRITE_METHODS:
            sec_fetch_site = headers.get("sec-fetch-site", "").strip().lower()
            if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
                await _send_json(send, 403, {"detail": "安全拦截：禁止跨站写操作"})
                return

            origin = headers.get("origin", "").strip()
            if origin:
                if origin.lower() == "null":
                    await _send_json(send, 403, {"detail": "安全拦截：禁止空源写操作"})
                    return
                parsed_origin = urllib.parse.urlparse(origin)
                origin_host = (parsed_origin.hostname or "").lower()
                if not is_cloud:
                    desktop_origin_hosts = set(_LOOPBACK_HOSTS)
                    if "testserver" in allowed_hosts:
                        desktop_origin_hosts.add("testserver")
                    if not origin_host or origin_host not in desktop_origin_hosts:
                        await _send_json(send, 403, {"detail": "安全拦截：写接口仅允许本机同源访问"})
                        return
                else:
                    if not origin_host or origin_host not in allowed_hosts:
                        await _send_json(send, 403, {"detail": "安全拦截：写接口仅允许受信任域名同源访问"})
                        return

            content_type_raw = headers.get("content-type", "").strip()
            media_type = content_type_raw.split(";", 1)[0].strip().lower() if content_type_raw else ""
            content_len = headers.get("content-length", "").strip()
            has_transfer_encoding = bool(headers.get("transfer-encoding", "").strip())
            is_empty_trigger = (not media_type) and (not has_transfer_encoding) and (content_len in ("", "0"))
            allowed_media = media_type in ("application/json", "multipart/form-data") or (
                effective_path == "/api/device/bind" and media_type == "application/x-www-form-urlencoded"
            )
            if not is_empty_trigger and not allowed_media:
                await _send_json(send, 403, {"detail": "安全拦截：写接口仅允许 JSON、multipart/form-data 或无体触发请求"})
                return

        # 4a-bridge. 云端桌面桥接协议接口（/api/bridge/*，除 /pair 外一律强校验 X-Bridge-Token，即使未配置 PERSONAL_DEVICE_KEY）
        is_bridge_path = effective_path.startswith("/api/bridge/")
        if is_cloud and is_bridge_path and effective_path != "/api/bridge/pair":
            bridge_tok = headers.get(BRIDGE_TOKEN_HEADER.lower(), "").strip()
            if not novel_bridge_store.verify_bridge_token(bridge_tok):
                await _send_json(
                    send,
                    401,
                    {"ok": False, "code": "BRIDGE_UNAUTHORIZED", "detail": "桌面桥接令牌无效或已断开"},
                )
                return

        # 4. 云端方案 A 设备通行证门禁（仅在 NOVEL_HUB_CLOUD_MODE=1 且配置 PERSONAL_DEVICE_KEY 时启用）
        device_key = get_personal_device_key() if is_cloud else ""
        if is_cloud and device_key:
            # 4a. 专属书签 ?k=<KEY> 首次访问自动种 365 天 HttpOnly; Secure; SameSite=Lax Cookie 并 302 隐去参数
            if method == "GET" and query_str:
                qpairs = urllib.parse.parse_qsl(query_str, keep_blank_values=True)
                k_values = [v for k, v in qpairs if k == "k"]
                if k_values and hmac.compare_digest(k_values[-1].strip().encode("utf-8"), device_key.encode("utf-8")):
                    remaining = [(k, v) for k, v in qpairs if k != "k"]
                    clean_path = (mount_prefix + effective_path) if mount_prefix else effective_path
                    if clean_path == "/novel":
                        clean_path = "/novel/"
                    clean_qs = urllib.parse.urlencode(remaining)
                    location = f"{clean_path}?{clean_qs}" if clean_qs else clean_path
                    await _send_redirect(
                        send,
                        location,
                        extra_headers={"Set-Cookie": _build_device_cookie_header(device_key)},
                    )
                    return

            # 4b. /novel 裸路径补尾斜杠
            if orig_path == "/novel" and method == "GET":
                await _send_redirect(send, "/novel/")
                return

            # 4c. 公开最小路径放行（含只读安装包版本检查、二进制流下载与已验签的桥接路由）
            is_public = effective_path in _CLOUD_PUBLIC_PATHS or is_bridge_path or (
                method in ("GET", "HEAD") and effective_path.startswith("/api/updates/download/")
            )
            if not is_public:
                cookie_val = _parse_cookie_value(headers.get("cookie", ""), DEVICE_COOKIE_NAME)
                authed = verify_device_cookie(cookie_val, device_key)

                # 4d. 油猴只读 HMAC 派生令牌：仅放行 4 个只读发书 GET 接口
                if not authed and method == "GET" and effective_path in _FANQIE_RO_GET_PATHS:
                    ro_token = headers.get("x-novel-token", "").strip()
                    if not ro_token and query_str:
                        ro_token = urllib.parse.parse_qs(query_str).get("token", [""])[0].strip()
                    if ro_token and novel_tomato.verify_publish_ro_token(ro_token, device_key, purpose=FANQIE_RO_SCOPE):
                        authed = True

                if not authed:
                    if effective_path.startswith("/api/"):
                        await _send_json(
                            send,
                            401,
                            {"ok": False, "code": "DEVICE_NOT_BOUND", "detail": "请先绑定本机设备通行证"},
                        )
                        return
                    if effective_path.startswith("/assets/") or effective_path == "/favicon.ico":
                        # 静态资产也拒绝未绑定访问，避免泄漏前端结构；绑定页自包含零外部依赖
                        await _send_json(send, 401, {"ok": False, "code": "DEVICE_NOT_BOUND", "detail": "设备未绑定"})
                        return
                    await _send_html(
                        send,
                        200,
                        _render_device_bind_html(mount_prefix),
                        extra_headers={"Cache-Control": "no-store"},
                    )
                    return

        elif orig_path == "/novel" and method == "GET":
            await _send_redirect(send, "/novel/")
            return

        await self.asgi_app(scope, receive, send)


# ================= 请求体模型（严格兼容 Python 3.11 立即求值注解） =================


class DeviceBindReq(BaseModel):
    key: str = ""


class UpdateConfigReq(BaseModel):
    auto_check: bool = True


class CreateBookReq(BaseModel):
    title: str = Field(min_length=1)
    author: str = "作者"
    genre: str = "网文连载"
    novel_type: str = Field(default="million_long", validation_alias=AliasChoices("novel_type", "scale_type"))
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    status: str = "serial"
    initial_volume: Optional[str] = None
    init_ai_settings: bool = False
    engine: str = "deepseek"
    model: Optional[str] = None
    effort: Optional[str] = None


class BookshelfUpdateReq(BaseModel):
    book_id: str = Field(min_length=1, validation_alias=AliasChoices("book_id", "book"))
    action: Optional[str] = None
    in_bookshelf: Optional[bool] = None
    is_pinned: Optional[bool] = None
    read_status: Optional[str] = None
    touch_opened: bool = False


class CreateVolumeReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    volume: str = Field(min_length=1, validation_alias=AliasChoices("volume", "volume_name"))


class RenameChapterReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    rel_path: str = Field(min_length=1, validation_alias=AliasChoices("rel_path", "old_rel_path", "file"))
    new_filename: str = Field(min_length=1)
    new_volume: Optional[str] = Field(default=None, validation_alias=AliasChoices("new_volume", "target_volume"))


class ReorderChaptersReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    volume: Optional[str] = None
    order: list[str] = Field(default_factory=list, validation_alias=AliasChoices("order", "ordered_rel_paths"))


class SaveChapterReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    rel_path: Optional[str] = None
    file: Optional[str] = None
    volume: Optional[str] = None
    content: str = ""
    source: str = "manual"
    note: str = ""
    discard_pending_draft: bool = False
    draft_id: Optional[str] = None


class DeleteChapterReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    rel_path: Optional[str] = None
    file: Optional[str] = None


class RestoreTrashReq(BaseModel):
    trash_id: str = Field(min_length=1)
    overwrite: bool = False


class NovelProgressReq(BaseModel):
    book_id: str = Field(min_length=1, validation_alias=AliasChoices("book_id", "book"))
    rel_path: Optional[str] = None
    chapter_file: Optional[str] = Field(default=None, validation_alias=AliasChoices("chapter_file", "file"))
    read_percent: int = Field(default=0, ge=0, le=100)
    char_offset: int = Field(default=0, ge=0, le=2147483647)
    scroll_ratio: float = Field(default=0.0, ge=0.0, le=1.0)


class SaveSettingReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    file: str = Field(min_length=1, validation_alias=AliasChoices("file", "filename"))
    content: str = ""


class SubmitTaskReq(BaseModel):
    book_id: str = Field(min_length=1, validation_alias=AliasChoices("book_id", "book"))
    workflow: str = "serial"
    engine: str = "deepseek"
    model: Optional[str] = None
    effort: Optional[str] = None
    count: int = Field(default=1, ge=1, le=100, validation_alias=AliasChoices("count", "chapter_count"))
    target_rel_path: str = ""
    prompt: str = ""
    auto_fill_outline: bool = False
    params: dict[str, Any] = Field(default_factory=dict)


class WakeEngineReq(BaseModel):
    engine: str = "deepseek"


class TomatoFixReq(BaseModel):
    book: str = ""
    rel_path: Optional[str] = None
    file: str = ""
    content: str = ""
    wrong_word: Optional[str] = None
    correct_word: Optional[str] = None
    save: bool = False


class SaveChapterNotesReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    rel_path: Optional[str] = None
    file: Optional[str] = None
    author_note: str = ""
    chapter_comments: list[str] = Field(default_factory=list)


class ConfirmChapterExtrasReq(BaseModel):
    book: str = Field(min_length=1, validation_alias=AliasChoices("book", "book_id"))
    rel_path: Optional[str] = None
    file: Optional[str] = None
    confirm_notes: bool = True
    confirm_illustrations: bool = True


class BridgeConnectReq(BaseModel):
    code_or_key: str = ""
    cloud_url: str = ""
    auth_mode: str = "auto"


class BridgePairReq(BaseModel):
    code: str = ""
    desktop_id: str = ""
    desktop_name: str = ""
    app_version: str = ""


class BridgePollReq(BaseModel):
    desktop_id: str = ""
    desktop_name: str = ""
    app_version: str = ""
    engines: Optional[list[dict[str, Any]]] = None
    engines_updated_at: float = 0.0
    active_task_ids: list[str] = Field(default_factory=list)
    active_book_ids: list[str] = Field(default_factory=list)
    available_slots: int = 4
    refresh_ack: bool = False
    wait_seconds: float = 20.0


class BridgeWakeResultReq(BaseModel):
    wake_id: str = ""
    engine: str = ""
    ok: bool = False
    message: str = ""
    engines: Optional[list[dict[str, Any]]] = None


class BridgeProgressReq(BaseModel):
    stage: Optional[str] = None
    progress: Optional[int] = None
    logs: list[str] = Field(default_factory=list)
    heartbeat_only: bool = False


class BridgeCompleteReq(BaseModel):
    result: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    sync_revision: str = ""


class BridgeFailReq(BaseModel):
    error: str = ""
    conflict: bool = False
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    cancelled: bool = False


# ================= SSRF 校验辅助（保护 DeepSeek 密钥与内网） =================


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, "禁止重定向至其他地址", headers, fp)


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _normalize_base_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"


def _deepseek_allowed_hosts() -> set[str]:
    allowed = set(_DEEPSEEK_DEFAULT_HOSTS)
    extra = os.environ.get("DEEPSEEK_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        val = item.strip().lower()
        if val:
            allowed.add(val)
    return allowed


def _validate_deepseek_base_url(
    raw_url: str,
    *,
    saved_base_url: str = "",
    using_saved_key: bool = False,
    resolve_dns: bool = True,
    skip_dns_for_allowed: bool = False,
) -> str:
    candidate = (raw_url or saved_base_url or "https://api.deepseek.com").strip().rstrip("/")
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="DeepSeek 服务地址必须为合法的 HTTPS URL")
    host = parsed.hostname.lower()
    allowed_hosts = _deepseek_allowed_hosts()

    if using_saved_key:
        norm_cand = _normalize_base_url(candidate)
        norm_saved = _normalize_base_url(saved_base_url) if saved_base_url.strip() else ""
        if host not in allowed_hosts and (not norm_saved or norm_cand != norm_saved):
            raise HTTPException(status_code=400, detail="使用已保存密钥时禁止将请求发送至未授权服务地址")

    if host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        raise HTTPException(status_code=400, detail="禁止向内网或本机地址发起探测请求")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        is_ip_literal = False
    else:
        is_ip_literal = True
        if not _is_public_ip(host):
            raise HTTPException(status_code=400, detail="禁止向私网、回环或链路本地 IP 发起探测请求")

    if resolve_dns and not is_ip_literal and not (skip_dns_for_allowed and host in allowed_hosts):
        port = parsed.port or 443
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise HTTPException(status_code=400, detail="无法解析服务地址域名") from exc
        if not infos:
            raise HTTPException(status_code=400, detail="无法解析服务地址域名")
        for info in infos:
            if not _is_public_ip(str(info[4][0])):
                raise HTTPException(status_code=400, detail="服务地址解析到内网或保留 IP，已拦截")

    return candidate


def _book_path(book: str) -> tuple[str, str]:
    try:
        return novel_manager.get_book_path(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到小说：{book}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _resolve_chapter_ref(book_path: str, rel_path: Optional[str], file: Optional[str]) -> tuple[Path, str]:
    ref = (rel_path or file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识 rel_path 或 file")
    try:
        return novel_manager.resolve_chapter_path(book_path, ref)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到章节：{ref}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _classify_setting_category(filename: str) -> str:
    cat = novel_manager._categorize_setting_name(filename)
    if cat != "other":
        return cat
    stem = Path(filename).stem.lower()
    if any(k in stem for k in ("character", "role")):
        return "characters"
    if any(k in stem for k in ("outline", "plot")):
        return "outline"
    if any(k in stem for k in ("ledger", "thread", "foreshadow")):
        return "ledger"
    if any(k in stem for k in ("synopsis", "blurb")):
        return "synopsis"
    if any(k in stem for k in ("world", "setting")):
        return "world"
    return "other"


_CATEGORY_LABELS = {
    "danger": "高危风控",
    "warn": "违规警告",
    "typo": "错别字",
    "punct": "标点规范",
    "length": "篇幅字数",
    "title": "七猫标题校验",
}


def _normalize_audit_issue(hit: dict[str, Any], default_type: str = "warn", default_category: str = "warn") -> dict[str, Any]:
    raw_type = str(hit.get("type") or default_type)
    raw_cat = str(hit.get("category") or "")
    if not raw_cat:
        if raw_type == "typo":
            raw_cat = "typo"
        elif raw_type == "sensitive_red" or (raw_type == "sensitive" and str(hit.get("severity") or "") in ("high", "danger")):
            raw_cat = "danger"
        elif raw_type in ("sensitive_yellow", "sensitive"):
            raw_cat = "warn"
        elif raw_type in ("punctuation", "layout"):
            raw_cat = "punct"
        elif raw_type == "word_count":
            raw_cat = "length"
        elif raw_type in ("qimao_title", "title"):
            raw_cat = "title"
        else:
            raw_cat = default_category

    word = str(hit.get("word") or hit.get("wrong") or "")
    replacement = str(hit.get("replacement") or hit.get("correct") or "")
    wrong = str(hit.get("wrong") or word)
    correct = str(hit.get("correct") or replacement)
    level = str(hit.get("level") or hit.get("severity") or ("danger" if raw_cat == "danger" else "warn"))
    severity = str(hit.get("severity") or level)
    msg = str(hit.get("msg") or hit.get("message") or hit.get("suggestion") or "")
    suggestion = str(hit.get("suggestion") or (f"建议替换为「{correct}」" if correct else ""))
    start_val = hit.get("start")
    end_val = hit.get("end")
    context = str(hit.get("context") or hit.get("snippet") or "")
    return {
        "type": raw_type,
        "category": raw_cat,
        "category_name": str(hit.get("category_name") or _CATEGORY_LABELS.get(raw_cat, "机审提示")),
        "severity": severity,
        "level": level,
        "word": word,
        "wrong": wrong,
        "correct": correct,
        "replacement": replacement or correct,
        "msg": msg,
        "suggestion": suggestion,
        "start": int(start_val) if start_val is not None else 0,
        "end": int(end_val) if end_val is not None else 0,
        "context": context,
    }


def _normalize_audit_response(
    cleaned: dict[str, Any],
    audit: dict[str, Any],
    *,
    platform: str = "tomato",
    rel_path: str = "",
    filename: str = "",
) -> dict[str, Any]:
    """将引擎审稿字段收敛为前端 PublishAuditPanel / ChapterEditorView 统一结构。"""
    issues: list[dict[str, Any]] = []
    raw_issues = audit.get("issues")
    if isinstance(raw_issues, list) and raw_issues:
        for hit in raw_issues:
            if isinstance(hit, dict):
                issues.append(_normalize_audit_issue(hit))
    else:
        for hit in audit.get("typo_hits") or []:
            if isinstance(hit, dict):
                issues.append(_normalize_audit_issue(hit, default_type="typo", default_category="typo"))
        for hit in audit.get("sensitive_hits") or []:
            if isinstance(hit, dict):
                sev = str(hit.get("severity") or hit.get("level") or "high")
                cat = "danger" if sev in ("high", "danger") else "warn"
                issues.append(_normalize_audit_issue(hit, default_type="sensitive", default_category=cat))
        for warn in audit.get("layout_warnings") or []:
            if isinstance(warn, dict):
                issues.append(_normalize_audit_issue(warn, default_type="punctuation", default_category="punct"))
            else:
                issues.append(
                    _normalize_audit_issue(
                        {"type": "punctuation", "severity": "low", "level": "info", "msg": str(warn), "suggestion": str(warn)},
                        default_type="punctuation",
                        default_category="punct",
                    )
                )

    platforms_info = audit.get("platforms") or {}
    qimao_info = platforms_info.get("qimao") or {}
    title = str(cleaned.get("title") or "")
    pure_title = str(
        qimao_info.get("pure_title")
        or cleaned.get("pure_title")
        or re.sub(r"^第\s*\d+\s*章[\s_：:.-]*", "", title).strip()
        or title
    )
    if "pure_title_len" in qimao_info:
        qimao_len = int(qimao_info["pure_title_len"])
    elif "title_length" in qimao_info:
        qimao_len = int(qimao_info["title_length"])
    else:
        qimao_len = len(pure_title)

    if "title_valid" in qimao_info:
        qimao_ok = bool(qimao_info["title_valid"])
    elif "title_ok" in qimao_info:
        qimao_ok = bool(qimao_info["title_ok"])
    else:
        qimao_ok = 0 < qimao_len <= 20

    has_title_issue = any(
        iss.get("category") == "title" or iss.get("type") in ("title", "qimao_title") for iss in issues
    )
    if platform == "qimao" and not qimao_ok and not has_title_issue:
        issues.insert(
            0,
            _normalize_audit_issue(
                {
                    "type": "qimao_title",
                    "category": "title",
                    "category_name": "七猫标题校验",
                    "severity": "warn",
                    "level": "warn",
                    "word": pure_title or "空标题",
                    "msg": f"七猫纯章节名需在 20 字以内（当前 {qimao_len} 字）",
                    "suggestion": f"七猫纯章节名需在 20 字以内（当前 {qimao_len} 字）",
                    "start": 0,
                    "end": len(pure_title),
                    "context": title,
                }
            ),
        )

    content = str(cleaned.get("content") or "")
    paragraphs = [ln for ln in content.splitlines() if ln.strip()]
    wcount = int(cleaned.get("word_count") or len(re.sub(r"\s+", "", content)))
    read_minutes = float(audit.get("read_minutes") or max(1, round(wcount / 400, 1)))
    return {
        "ok": True,
        "platform": platform,
        "rel_path": rel_path,
        "filename": filename or Path(rel_path).name,
        "title": title,
        "pure_title": pure_title,
        "qimao_title_ok": qimao_ok,
        "qimao_title_len": qimao_len,
        "platforms": platforms_info,
        "content": content,
        "word_count": wcount,
        "paragraph_count": len(paragraphs),
        "dialogue_ratio": float(audit.get("dialogue_ratio") or 0.0),
        "read_minutes": read_minutes,
        "issues": issues,
        "audit": audit,
    }


def _active_tasks_map() -> dict[str, dict[str, Any]]:
    runner = get_task_runner()
    tasks = runner.list_tasks(active_only=True, limit=50)
    out: dict[str, dict[str, Any]] = {}
    for t in tasks:
        bid = str(t.get("book_id") or "")
        if bid and bid not in out:
            out[bid] = {
                "task_id": str(t.get("task_id") or ""),
                "workflow": str(t.get("workflow") or ""),
                "status": str(t.get("status") or ""),
                "progress": int(t.get("progress") or 0),
                "stage": str(t.get("stage") or ""),
            }
    return out


# ================= 1. 健康检查、版本与云端方案 A 设备绑定 =================


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    healthy = db.is_local_db_healthy()
    summary = db.get_db_summary() if healthy else {"tables": {}}
    books_count = int((summary.get("tables") or {}).get("novels", 0))
    active_cnt = len(get_task_runner().list_tasks(active_only=True, limit=50))
    return {
        "ok": bool(healthy),
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "version_code": APP_VERSION_CODE,
        "is_cloud": IS_CLOUD,
        "local_db_healthy": bool(healthy),
        "redis_mode": redis_mgr.mode,
        "books_count": books_count,
        "active_tasks_count": active_cnt,
        "legacy_bridge_warning": _detect_legacy_bridge_warning(),
    }


@app.get("/api/version")
def api_version(request: Request) -> dict[str, Any]:
    """保留 Android APK 2.5.1 /api/version 及 /novel/api/version 兼容版本接口，并附带桌面端与安卓端最新安装包摘要。"""
    mount_prefix = str(getattr(request.state, "mount_prefix", "") or "")
    scanned = app_updater.scan_releases_dir(RELEASES_DIR, mount_prefix=mount_prefix)
    android_pkg = scanned.get("android")
    return {
        "ok": True,
        "version": APP_VERSION,
        "version_code": APP_VERSION_CODE,
        "app_name": APP_NAME,
        "apk_version": APK_COMPAT_VERSION,
        "versionCode": 28,
        "versionName": APK_COMPAT_VERSION,
        "desktop_latest": scanned.get("windows"),
        "android_latest": android_pkg,
    }


@app.get("/api/updates/latest")
def api_updates_latest(request: Request) -> JSONResponse:
    """服务端自动解析发布目录内全部安装包（无需手写 manifest），返回各端最新版本与下载路径。"""
    mount_prefix = str(getattr(request.state, "mount_prefix", "") or "")
    payload = app_updater.scan_releases_dir(RELEASES_DIR, mount_prefix=mount_prefix)
    return JSONResponse(
        content=payload,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/updates/download/{platform}/{filename}")
def api_updates_download(platform: str, filename: str) -> FileResponse:
    """安全流式下载服务端发布目录中的安装包（支持 Range 断点续传与 SHA-256 响应头）。"""
    resolved = app_updater.resolve_release_file(platform, filename, RELEASES_DIR)
    if resolved is None:
        raise HTTPException(status_code=404, detail="未找到指定安装包")
    meta = app_updater.inspect_installer_file(resolved, platform.strip().lower())
    encoded_name = urllib.parse.quote(resolved.name, safe="")
    media_type = (
        "application/vnd.android.package-archive"
        if resolved.suffix.lower() == ".apk"
        else "application/octet-stream"
    )
    return FileResponse(
        path=str(resolved),
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"installer{resolved.suffix.lower()}\"; filename*=UTF-8''{encoded_name}",
            "Cache-Control": "no-cache",
            "X-Content-Sha256": str(meta.get("sha256") or ""),
            "X-App-Version": str(meta.get("version") or ""),
        },
    )


@app.get("/api/update/status")
def api_update_status(request: Request) -> dict[str, Any]:
    """返回当前桌面端更新状态机进度（云端模式同步返回最新可下载桌面端安装包信息）。"""
    mount_prefix = str(getattr(request.state, "mount_prefix", "") or "")
    return get_desktop_updater().get_status(mount_prefix=mount_prefix)


@app.post("/api/update/check")
async def api_update_check(request: Request) -> dict[str, Any]:
    """手动触发连接云端服务器检查最新版本。"""
    mount_prefix = str(getattr(request.state, "mount_prefix", "") or "")
    if IS_CLOUD:
        return get_desktop_updater().get_status(mount_prefix=mount_prefix)
    return await anyio.to_thread.run_sync(lambda: get_desktop_updater().check_for_update(manual=True))


@app.post("/api/update/download")
def api_update_download() -> dict[str, Any]:
    """启动桌面端流式下载并实时校验 SHA-256。"""
    try:
        return get_desktop_updater().start_download()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/update/cancel")
def api_update_cancel() -> dict[str, Any]:
    """取消正在进行中的更新包下载。"""
    return get_desktop_updater().cancel_download()


@app.post("/api/update/apply")
def api_update_apply() -> dict[str, Any]:
    """应用已通过 SHA-256 校验的新版安装包（冻结 EXE 自动备份替换重启，源码态定位安装包）。"""
    try:
        return get_desktop_updater().apply_update()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/update/config")
def api_update_config(req: UpdateConfigReq) -> dict[str, Any]:
    """保存桌面端自动检查更新开关。"""
    return get_desktop_updater().set_auto_check(req.auto_check)


@app.post("/api/device/bind")
async def api_device_bind(request: Request) -> Response:
    """云端方案 A 单框设备绑定接口（支持 JSON 或 HTML Form 提交）。"""
    device_key = get_personal_device_key()
    if not IS_CLOUD or not device_key:
        return JSONResponse(content={"ok": True, "message": "当前模式无需绑定设备"})

    supplied = ""
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    raw_body = await request.body()
    if ctype == "application/json" and raw_body:
        try:
            doc = json.loads(raw_body.decode("utf-8"))
            if isinstance(doc, dict):
                supplied = str(doc.get("key") or "").strip()
        except ValueError:
            supplied = ""
    elif ctype == "application/x-www-form-urlencoded" and raw_body:
        parsed = urllib.parse.parse_qs(raw_body.decode("utf-8", errors="ignore"))
        supplied = str((parsed.get("key") or [""])[0]).strip()

    if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), device_key.encode("utf-8")):
        return JSONResponse(status_code=403, content={"ok": False, "detail": "设备通行密钥不正确"})

    resp = JSONResponse(content={"ok": True, "message": "设备绑定成功（365 天免密）"})
    resp.headers["Set-Cookie"] = _build_device_cookie_header(device_key)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ================= 2. 书库、书架与封面 =================


@app.get("/api/novel/books")
def api_novel_books() -> dict[str, Any]:
    db.sync_novels_from_disk(force=False)
    books = db.get_books_catalog(active_tasks_by_book=_active_tasks_map())
    read_candidates = [b for b in books if float(b.get("last_read_at") or 0.0) > 0 and b.get("last_read_rel_path")]
    read_candidates.sort(key=lambda b: float(b.get("last_read_at") or 0.0), reverse=True)
    last_read_book = read_candidates[0] if read_candidates else None
    return {"ok": True, "books": books, "last_read_book": last_read_book}


@app.post("/api/novel/books")
@app.post("/api/novel/books/create")
def api_novel_create_book(req: CreateBookReq) -> dict[str, Any]:
    init_exec_mode = "local"
    if req.init_ai_settings:
        init_eng = novel_engines.canonical_engine(req.engine or "deepseek")
        if IS_CLOUD and init_eng in ("antigravity", "codex"):
            if not novel_bridge_store.is_online():
                raise HTTPException(
                    status_code=400,
                    detail="Windows 电脑桌面端当前离线，无法使用 Antigravity / ChatGPT (Codex)。请先打开电脑端「墨枢书阁」保持在线，或切换 DeepSeek API。",
                )
            init_exec_mode = "remote_desktop"
    try:
        created = novel_manager.create_book(
            req.title.strip(),
            str(NOVELS_DIR),
            author=req.author.strip() or "作者",
            genre=req.genre.strip() or "网文连载",
            novel_type=req.novel_type.strip() or "million_long",
            description=req.description.strip(),
            tags=req.tags,
            status=req.status if req.status in ("serial", "completed", "paused") else "serial",
            initial_volume=req.initial_volume,
            create_starter_setting=True,
        )
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    book_id = str(created.get("book_id") or created.get("id") or req.title.strip())
    db.sync_novels_from_disk(force=True)
    db.update_bookshelf(book_id, action="add", read_status="unread", touch_opened=True)

    init_task_id: Optional[str] = None
    if req.init_ai_settings:
        try:
            n_type = req.novel_type.strip() or "million_long"
            n_genre = req.genre.strip() or "网文连载"
            n_author = req.author.strip() or "作者"
            n_desc = req.description.strip()
            task = get_task_runner().submit_task(
                book_id,
                action="create_new_novel",
                workflow="create_new_novel",
                prompt=n_desc or f"请为新书《{req.title.strip()}》（题材：{n_genre}，体量：{n_type}）初始化四件套设定文档。",
                engine=req.engine or "deepseek",
                model=req.model,
                effort=req.effort,
                chapter_count=1,
                extra_data={
                    "novel_type": n_type,
                    "scale_type": n_type,
                    "genre": n_genre,
                    "author": n_author,
                    "description": n_desc,
                },
                execution_mode=init_exec_mode,
            )
            init_task_id = str(task.get("task_id") or "")
        except Exception:
            init_task_id = None

    books = db.get_books_catalog(active_tasks_by_book=_active_tasks_map())
    book_obj = next((b for b in books if b["book_id"] == book_id), None)
    return {
        "ok": True,
        "book_id": book_id,
        "book": book_obj,
        "meta": created.get("meta", {}),
        "init_task_id": init_task_id,
    }


def _update_book_meta_impl(book_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    meta_update: dict[str, Any] = {}
    for key in ("title", "author", "genre", "description", "tags", "novel_type", "scale_type", "status"):
        if key in payload and payload[key] is not None:
            meta_update[key] = payload[key]
    try:
        save_res = novel_manager.save_book_meta(book_id, meta_update, str(NOVELS_DIR), rename=False)
        target_id = str(save_res.get("book_id") or book_id)
        if payload.get("cover_base64"):
            novel_manager.save_book_cover(target_id, str(payload["cover_base64"]), root_dir=str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到作品：{book_id}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.sync_novels_from_disk(force=True)
    books = db.get_books_catalog(active_tasks_by_book=_active_tasks_map())
    book_obj = next((b for b in books if b["book_id"] == target_id), None)
    return {"ok": True, "book_id": target_id, "meta": save_res.get("meta", {}), "book": book_obj}


@app.patch("/api/novel/books/{book_id}")
def api_novel_patch_book(book_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return _update_book_meta_impl(book_id, payload)


@app.post("/api/novel/book_meta")
def api_novel_book_meta(payload: dict[str, Any]) -> dict[str, Any]:
    book_id = str(payload.get("book_id") or payload.get("book") or "").strip()
    if not book_id:
        raise HTTPException(status_code=400, detail="缺少作品编号")
    return _update_book_meta_impl(book_id, payload)


def _extract_uploaded_bytes(content_type: str, raw_body: bytes) -> bytes:
    """使用标准库 email.parser 解析 multipart/form-data 文件字段，避免引入 python-multipart 额外依赖。"""
    if not raw_body:
        return b""
    ctype = (content_type or "").strip()
    if ctype.lower().startswith("multipart/form-data"):
        header_blob = f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin1", errors="ignore")
        msg = BytesParser(policy=email_default_policy).parsebytes(header_blob + raw_body)
        if msg.is_multipart():
            for part in msg.iter_parts():
                if part.get_filename() or part.get_param("name", header="content-disposition") in ("file", "cover"):
                    payload = part.get_payload(decode=True)
                    if payload:
                        return bytes(payload)
        return b""
    return raw_body


@app.post("/api/novel/books/{book_id}/cover")
async def api_novel_upload_cover(book_id: str, request: Request) -> dict[str, Any]:
    raw_body = await request.body()
    if not raw_body or len(raw_body) > _MAX_COVER_UPLOAD_BYTES + 65536:
        raise HTTPException(status_code=400, detail="封面图片不能为空且不能超过 10MB")
    raw = _extract_uploaded_bytes(request.headers.get("content-type", ""), raw_body)
    if not raw or len(raw) > _MAX_COVER_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="封面图片不能为空且不能超过 10MB")
    try:
        saved_path = novel_manager.save_book_cover(book_id, raw, root_dir=str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到作品：{book_id}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.sync_novels_from_disk(force=True)
    books = db.get_books_catalog(active_tasks_by_book=_active_tasks_map())
    book_obj = next((b for b in books if b["book_id"] == book_id), None)
    return {"ok": True, "book_id": book_id, "cover_path": saved_path, "book": book_obj}


def _delete_book_impl(raw_book_id: str, confirm_title: str) -> dict[str, Any]:
    try:
        book_id = novel_storage.safe_component(raw_book_id.strip())
        exact_dir = novel_storage.within(str(NOVELS_DIR), book_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not os.path.isdir(exact_dir):
        raise HTTPException(status_code=404, detail=f"未找到作品：{book_id}")
    meta = novel_manager.read_book_meta(exact_dir, book_id)
    btitle = str(meta.get("title") or book_id)
    clean_confirm = re.sub(r"^[《【\s]+|[》】\s]+$", "", (confirm_title or "").strip())
    clean_title = re.sub(r"^[《【\s]+|[》】\s]+$", "", btitle)
    clean_id = re.sub(r"^[《【\s]+|[》】\s]+$", "", book_id)
    if not clean_confirm or (clean_confirm != clean_title and clean_confirm != clean_id):
        raise HTTPException(status_code=400, detail=f"确认失败：请输入完整书名「{btitle}」")

    res = novel_manager.delete_book_safe(book_id, str(NOVELS_DIR))
    trash_id = str(res.get("trash_id") or f"book_{book_id}_{int(time.time())}")
    db.record_trash_item(
        trash_id,
        "book",
        book_id=book_id,
        rel_path="",
        title=btitle,
        trash_path=str(res.get("trash_path") or ""),
        meta={"title": btitle},
    )
    db.sync_novels_from_disk(force=True)
    return {"ok": True, "book_id": book_id, "trash_id": trash_id, "message": f"作品《{btitle}》已安全移入回收站"}


@app.delete("/api/novel/books/{book_id}")
async def api_novel_delete_book_rest(book_id: str, request: Request, confirm_title: str = "") -> dict[str, Any]:
    confirm = confirm_title
    if not confirm:
        raw_body = await request.body()
        if raw_body:
            try:
                body_doc = json.loads(raw_body.decode("utf-8"))
                if isinstance(body_doc, dict):
                    confirm = str(body_doc.get("confirm_title") or "")
            except ValueError:
                pass
    return _delete_book_impl(book_id, confirm)


@app.post("/api/novel/delete_book")
def api_novel_delete_book_legacy(payload: dict[str, Any]) -> dict[str, Any]:
    raw_book_id = str(payload.get("book_id") or payload.get("book") or "").strip()
    if not raw_book_id:
        raise HTTPException(status_code=400, detail="缺少作品编号")
    return _delete_book_impl(raw_book_id, str(payload.get("confirm_title") or ""))


@app.post("/api/novel/bookshelf")
def api_novel_bookshelf(req: BookshelfUpdateReq) -> dict[str, Any]:
    db.sync_novels_from_disk(force=False)
    updated = db.update_bookshelf(
        req.book_id,
        action=req.action,
        in_bookshelf=req.in_bookshelf,
        is_pinned=req.is_pinned,
        read_status=req.read_status,
        touch_opened=req.touch_opened,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"未找到小说：{req.book_id}")
    return {"ok": True, **updated}


@app.get("/api/novel/cover")
def api_novel_cover(book: str) -> Response:
    btitle = book
    try:
        cover_path = novel_manager.get_book_cover_path(book, str(NOVELS_DIR))
        _, btitle = novel_manager.get_book_path(book, str(NOVELS_DIR))
    except FileNotFoundError:
        cover_path = None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if cover_path is not None and cover_path.is_file():
        content = cover_path.read_bytes()
        if len(content) > 100:
            ext = cover_path.suffix.lower().lstrip(".")
            mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
            return Response(content=content, media_type=mime, headers={"Cache-Control": "private, max-age=300"})

    clean_t = escape(re.sub(r"^[《【\s]+|[》】\s]+$", "", btitle)[:18])
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 480">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#211810"/><stop offset="100%" stop-color="#0e0b09"/>
    </linearGradient>
  </defs>
  <rect width="360" height="480" fill="url(#g)"/>
  <rect x="16" y="16" width="328" height="448" rx="14" fill="none" stroke="#d8b16e" stroke-opacity="0.45" stroke-width="2"/>
  <circle cx="180" cy="200" r="88" fill="none" stroke="#d8b16e" stroke-opacity="0.22" stroke-width="1.5" stroke-dasharray="6 4"/>
  <text x="180" y="210" font-size="22" font-weight="800" fill="#f6e6c2" text-anchor="middle" font-family="serif">{clean_t}</text>
  <text x="180" y="405" font-size="11" fill="#b89f78" text-anchor="middle" letter-spacing="3">{APP_NAME} · MOSHU SHUGE</text>
</svg>"""
    return Response(content=svg.encode("utf-8"), media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=300"})


# ================= 3. 分卷、章节、进度、历史快照与回收站 =================


@app.get("/api/novel/chapters")
def api_novel_chapters(book: str) -> dict[str, Any]:
    bpath, _ = _book_path(book)
    book_id = Path(bpath).name
    db.sync_novels_from_disk(force=False)
    data = db.get_book_chapters_from_db(book_id)
    if data is None:
        db.sync_novels_from_disk(force=True)
        data = db.get_book_chapters_from_db(book_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"未找到小说：{book}")
    # 合并磁盘上新建的空分卷，确保新建分卷后在目录面板立即可见
    body_root = Path(bpath) / "01_正文"
    if body_root.is_dir():
        existing_vols = {v["volume"] for v in data["volumes"]}
        next_ord = len(data["volumes"]) + 1
        for entry in sorted(body_root.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and not entry.name.startswith(".") and entry.name not in existing_vols:
                data["volumes"].append({
                    "volume": entry.name,
                    "volume_order": next_ord,
                    "chapter_count": 0,
                    "word_count": 0,
                    "chapters": [],
                })
                next_ord += 1
    return {"ok": True, **data}


@app.post("/api/novel/volumes")
def api_novel_create_volume(req: CreateVolumeReq) -> dict[str, Any]:
    try:
        res = novel_manager.create_volume(req.book, req.volume.strip(), str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到小说：{req.book}") from None
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.sync_novels_from_disk(force=True)
    return {"ok": True, "volume": res.get("volume") or req.volume.strip(), **res}


@app.post("/api/novel/chapters/rename")
def api_novel_rename_chapter(req: RenameChapterReq) -> dict[str, Any]:
    bpath, _ = _book_path(req.book)
    book_id = Path(bpath).name
    try:
        res = novel_manager.rename_chapter(
            book_id,
            req.rel_path,
            req.new_filename.strip(),
            str(NOVELS_DIR),
            target_volume=req.new_volume,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到目标章节") from None
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    old_rel = str(res.get("old_rel_path") or req.rel_path)
    new_rel = str(res.get("rel_path") or "")
    db.sync_novels_from_disk(force=True)
    if old_rel and new_rel and old_rel != new_rel:
        db.remap_chapter_rel_path(book_id, old_rel, new_rel)
    return {
        "ok": True,
        "old_rel_path": old_rel,
        "rel_path": new_rel,
        "filename": str(res.get("filename") or Path(new_rel).name),
        "volume": str(res.get("volume_name") or res.get("volume") or "第一卷"),
    }


@app.post("/api/novel/chapters/reorder")
def api_novel_reorder_chapters(req: ReorderChaptersReq) -> dict[str, Any]:
    bpath, _ = _book_path(req.book)
    book_id = Path(bpath).name
    try:
        res = novel_manager.reorder_chapters(book_id, req.order, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到小说：{req.book}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.sync_novels_from_disk(force=True)
    return {"ok": True, "volume": req.volume or "", "count": len(req.order), **res}


@app.get("/api/novel/chapter")
def api_novel_chapter(book: str, rel_path: str = "", file: str = "") -> dict[str, Any]:
    bpath, _ = _book_path(book)
    book_id = Path(bpath).name
    target_path, norm_rel = _resolve_chapter_ref(bpath, rel_path, file)
    try:
        content = target_path.read_text(encoding="utf-8", errors="ignore")
        st = target_path.stat()
    except OSError as exc:
        raise HTTPException(status_code=404, detail=f"读取章节失败：{exc}") from exc

    # 查找上一章末尾 800 字，供双栏写作台右栏速览
    prev_tail = ""
    catalog = db.get_book_chapters_from_db(book_id)
    if catalog:
        chaps = catalog.get("chapters") or []
        idx = next((i for i, c in enumerate(chaps) if c["rel_path"] == norm_rel), -1)
        if idx > 0:
            prev_rel = chaps[idx - 1]["rel_path"]
            try:
                prev_path, _ = novel_manager.resolve_chapter_path(bpath, prev_rel)
                prev_text = prev_path.read_text(encoding="utf-8", errors="ignore").strip()
                prev_tail = prev_text[-800:] if len(prev_text) > 800 else prev_text
            except Exception:
                prev_tail = ""

    pending_draft = None
    try:
        pending_draft = novel_story_memory.get_pending_draft(bpath, norm_rel)
    except Exception:
        pending_draft = None

    cleaned = novel_tomato.clean_for_tomato(content, target_path.name, auto_fix_typos=False)
    audit = novel_tomato.audit_for_tomato(cleaned)
    vol = Path(norm_rel).parts[0] if len(Path(norm_rel).parts) > 1 else "第一卷"
    wcount = len(re.sub(r"\s+", "", content))
    return {
        "ok": True,
        "book_id": book_id,
        "rel_path": norm_rel,
        "filename": target_path.name,
        "volume": vol,
        "title": cleaned.get("title") or target_path.stem.replace("_", " "),
        "content": content,
        "word_count": wcount,
        "content_sha256": novel_storage.sha256_text(content),
        "updated_at": float(st.st_mtime),
        "prev_chapter_tail": prev_tail,
        "pending_draft": pending_draft,
        "audit": audit,
    }


@app.post("/api/novel/save_chapter")
def api_novel_save_chapter(req: SaveChapterReq) -> dict[str, Any]:
    bpath, _ = _book_path(req.book)
    book_id = Path(bpath).name
    ref = (req.rel_path or req.file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识 rel_path 或 file")

    # 保存覆盖前自动落盘上一版快照至 chapter_revisions
    revision_id: Optional[int] = None
    try:
        existing_path, existing_rel = novel_manager.resolve_chapter_path(bpath, ref)
        if existing_path.is_file():
            old_content = existing_path.read_text(encoding="utf-8", errors="ignore")
            if old_content != req.content:
                revision_id = db.save_chapter_revision(
                    book_id,
                    existing_rel,
                    old_content,
                    source=req.source or "manual",
                    note=req.note or "",
                )
    except FileNotFoundError:
        pass
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        saved = novel_manager.save_chapter(
            book_id,
            ref,
            req.content,
            str(NOVELS_DIR),
            volume=req.volume,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if req.discard_pending_draft and req.draft_id:
        try:
            novel_story_memory.discard_pending_draft(bpath, req.draft_id)
        except Exception:
            pass

    db.sync_novels_from_disk(force=True)
    rel_path = str(saved.get("rel_path") or ref)
    filename = str(saved.get("filename") or Path(rel_path).name)
    cleaned = novel_tomato.clean_for_tomato(req.content, filename, auto_fix_typos=False)
    audit = novel_tomato.audit_for_tomato(cleaned)
    return {
        "ok": True,
        "rel_path": rel_path,
        "filename": filename,
        "volume": str(saved.get("volume_name") or req.volume or "第一卷"),
        "word_count": int(saved.get("word_count") or len(re.sub(r"\s+", "", req.content))),
        "revision_id": revision_id,
        "audit": audit,
    }


@app.post("/api/novel/delete_chapter")
def api_novel_delete_chapter(req: DeleteChapterReq) -> dict[str, Any]:
    bpath, _ = _book_path(req.book)
    book_id = Path(bpath).name
    ref = (req.rel_path or req.file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识 rel_path 或 file")
    try:
        res = novel_manager.delete_chapter_safe(book_id, ref, str(NOVELS_DIR))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    rel_path = str(res.get("rel_path") or ref)
    trash_id = str(res.get("trash_id") or f"chapter_{book_id}_{int(time.time())}")
    db.record_trash_item(
        trash_id,
        "chapter",
        book_id=book_id,
        rel_path=rel_path,
        title=Path(rel_path).stem.replace("_", " "),
        trash_path=str(res.get("trash_path") or ""),
        meta={"rel_path": rel_path},
    )
    db.sync_novels_from_disk(force=True)
    return {
        "ok": True,
        "book_id": book_id,
        "rel_path": rel_path,
        "trash_id": trash_id,
        "message": str(res.get("message") or f"章节 {Path(rel_path).name} 已安全移入回收站"),
    }


@app.get("/api/novel/revisions")
def api_novel_revisions(book: str, rel_path: str = "", file: str = "", limit: int = 30) -> dict[str, Any]:
    bpath, _ = _book_path(book)
    book_id = Path(bpath).name
    ref = (rel_path or file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识")
    revs = db.list_chapter_revisions(book_id, ref, limit=limit)
    return {"ok": True, "revisions": revs}


@app.get("/api/novel/revisions/{revision_id}")
def api_novel_revision_detail(revision_id: int) -> dict[str, Any]:
    rev = db.get_chapter_revision(revision_id)
    if not rev:
        raise HTTPException(status_code=404, detail="未找到该历史快照")
    current_content = ""
    try:
        bpath, _ = novel_manager.get_book_path(rev["book_id"], str(NOVELS_DIR))
        cur_path, _ = novel_manager.resolve_chapter_path(bpath, rev["rel_path"])
        current_content = cur_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        current_content = ""
    diff_lines = db.compute_line_diff(str(rev.get("content") or ""), current_content)
    return {
        "ok": True,
        "revision": {
            **rev,
            "current_content": current_content,
            "diff_lines": diff_lines,
        },
    }


@app.post("/api/novel/revisions/{revision_id}/restore")
def api_novel_revision_restore(revision_id: int) -> dict[str, Any]:
    rev = db.get_chapter_revision(revision_id)
    if not rev:
        raise HTTPException(status_code=404, detail="未找到该历史快照")
    book_id = str(rev["book_id"])
    rel_path = str(rev["rel_path"])
    bpath, _ = _book_path(book_id)

    backup_rev_id: Optional[int] = None
    try:
        cur_path, _ = novel_manager.resolve_chapter_path(bpath, rel_path)
        if cur_path.is_file():
            cur_text = cur_path.read_text(encoding="utf-8", errors="ignore")
            backup_rev_id = db.save_chapter_revision(
                book_id, rel_path, cur_text, source="before_restore", note=f"恢复快照 #{revision_id} 前自动备份"
            )
    except Exception:
        pass

    restored_text = str(rev.get("content") or "")
    saved = novel_manager.save_chapter(book_id, rel_path, restored_text, str(NOVELS_DIR))
    db.sync_novels_from_disk(force=True)
    return {
        "ok": True,
        "rel_path": str(saved.get("rel_path") or rel_path),
        "content": restored_text,
        "backup_revision_id": backup_rev_id,
        "word_count": int(saved.get("word_count") or len(re.sub(r"\s+", "", restored_text))),
    }


@app.get("/api/novel/trash")
def api_novel_trash(book: str = "") -> dict[str, Any]:
    disk_items = novel_manager.list_trash(str(NOVELS_DIR), book_id=book.strip() or None)
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for item in disk_items:
        tid = str(item.get("trash_id") or "")
        if tid:
            seen.add(tid)
        items.append({
            "trash_id": tid,
            "entity_type": str(item.get("entity_type") or item.get("kind") or "chapter"),
            "book_id": str(item.get("book_id") or ""),
            "rel_path": str(item.get("rel_path") or item.get("original_rel_path") or ""),
            "title": str(item.get("title") or item.get("name") or tid),
            "deleted_at": float(item.get("deleted_at") or 0.0),
        })
    # 若磁盘扫描未返回但 tombstones 有有效存在路径的条目，补充返回
    for rec in db.list_trash_records(book.strip()):
        tid = rec["trash_id"]
        if tid in seen:
            continue
        tpath = rec.get("trash_path") or ""
        if tpath and Path(tpath).exists():
            items.append({
                "trash_id": tid,
                "entity_type": rec["entity_type"],
                "book_id": rec["book_id"],
                "rel_path": rec["rel_path"],
                "title": rec["title"],
                "deleted_at": rec["deleted_at"],
            })
    items.sort(key=lambda x: float(x.get("deleted_at") or 0.0), reverse=True)
    return {"ok": True, "items": items}


@app.post("/api/novel/trash/restore")
def api_novel_trash_restore(req: RestoreTrashReq) -> dict[str, Any]:
    try:
        res = novel_manager.restore_trash_item(req.trash_id, str(NOVELS_DIR), overwrite=req.overwrite)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.remove_trash_record(req.trash_id)
    db.sync_novels_from_disk(force=True)
    return {
        "ok": True,
        "trash_id": req.trash_id,
        "restored_path": str(res.get("restored_path") or res.get("rel_path") or ""),
        "entity_type": str(res.get("entity_type") or res.get("kind") or ""),
        "book_id": str(res.get("book_id") or ""),
    }


@app.get("/api/novel/progress")
def api_novel_get_progress(book: str = "") -> dict[str, Any]:
    return {"ok": True, "progress": db.get_progress_map(book.strip())}


@app.post("/api/novel/progress")
def api_novel_save_progress(req: NovelProgressReq) -> dict[str, Any]:
    ref = (req.rel_path or req.chapter_file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识 rel_path 或 chapter_file")
    saved_rel = db.save_reading_progress(
        req.book_id,
        ref,
        read_percent=req.read_percent,
        char_offset=req.char_offset,
        scroll_ratio=req.scroll_ratio,
    )
    if saved_rel is None:
        db.sync_novels_from_disk(force=True)
        saved_rel = db.save_reading_progress(
            req.book_id,
            ref,
            read_percent=req.read_percent,
            char_offset=req.char_offset,
            scroll_ratio=req.scroll_ratio,
        )
    if saved_rel is None:
        raise HTTPException(status_code=404, detail="章节不存在")
    return {"ok": True, "rel_path": saved_rel}


# ================= 4. 设定集、创作记忆与细纲预检 =================


@app.get("/api/novel/settings")
def api_novel_settings(book: str) -> dict[str, Any]:
    try:
        docs = novel_manager.list_settings(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到小说：{book}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    out: list[dict[str, Any]] = []
    for d in docs:
        fname = str(d.get("filename") or "")
        out.append({
            "filename": fname,
            "title": str(d.get("title") or Path(fname).stem),
            "category": str(d.get("category") or _classify_setting_category(fname)),
            "size": int(d.get("size") or 0),
            "updated_at": float(d.get("updated_at") or d.get("mtime") or 0.0),
        })
    return {"ok": True, "settings": out}


@app.get("/api/novel/setting")
def api_novel_setting(book: str, file: str) -> dict[str, Any]:
    try:
        content = novel_manager.read_setting(book, file, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="设定文档不存在") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "filename": file,
        "title": Path(file).stem,
        "category": _classify_setting_category(file),
        "content": content,
    }


@app.post("/api/novel/setting")
@app.post("/api/novel/save_setting")
def api_novel_save_setting(req: SaveSettingReq) -> dict[str, Any]:
    try:
        res = novel_manager.save_setting(req.book, req.file, req.content, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"未找到小说：{req.book}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "filename": str(res.get("filename") or req.file)}


@app.delete("/api/novel/setting")
def api_novel_delete_setting(book: str, file: str) -> dict[str, Any]:
    try:
        res = novel_manager.delete_setting_safe(book, file, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="设定文档不存在") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    trash_id = str(res.get("trash_id") or "")
    if trash_id:
        db.record_trash_item(
            trash_id,
            "setting",
            book_id=book,
            rel_path=file,
            title=Path(file).stem,
            trash_path=str(res.get("trash_path") or ""),
        )
    return {"ok": True, "filename": file, "trash_id": trash_id}


@app.get("/api/novel/writing_memory")
def api_novel_writing_memory(book: str) -> dict[str, Any]:
    bpath, _ = _book_path(book)
    book_id = Path(bpath).name
    st = novel_story_memory.status(bpath)
    raw_chars = st.get("characters")
    chars_list = st.get("characters_list")
    if isinstance(chars_list, list):
        characters = list(chars_list)
    elif isinstance(raw_chars, dict):
        characters = [
            {
                "name": str(name),
                "detail": info.get("detail", "") if isinstance(info, dict) else str(info),
                "source": info.get("source", "") if isinstance(info, dict) else "",
                "offset": int(info.get("offset", 0) or 0) if isinstance(info, dict) else 0,
            }
            for name, info in raw_chars.items()
        ]
    elif isinstance(raw_chars, list):
        characters = list(raw_chars)
    else:
        characters = []
    characters_map = raw_chars if isinstance(raw_chars, dict) else {}

    raw_threads = st.get("open_threads_list")
    if isinstance(raw_threads, list):
        open_threads = list(raw_threads)
    elif isinstance(st.get("open_threads"), list):
        open_threads = list(st.get("open_threads"))
    else:
        open_threads = []
    raw_reviews = st.get("reviews")
    reviews = list(raw_reviews)[-50:] if isinstance(raw_reviews, list) else []
    state_obj = st.get("state") if isinstance(st.get("state"), dict) else {}
    last_hook = str(state_obj.get("last_hook") or st.get("last_hook") or "")
    raw_pending = st.get("pending_drafts")
    pending_drafts = list(raw_pending) if isinstance(raw_pending, list) else []
    stats = dict(st.get("summary_stats") or {})
    stats.setdefault("indexed_chapters", int(st.get("indexed_sources") or 0))
    stats["open_threads_count"] = len(open_threads)
    stats["characters_count"] = len(characters)
    return {
        "ok": True,
        "book_id": book_id,
        "ready": bool(st.get("ready")),
        "characters": characters,
        "characters_map": characters_map,
        "synopsis": str(st.get("synopsis") or state_obj.get("synopsis") or ""),
        "open_threads": open_threads,
        "review_history": reviews,
        "last_hook": last_hook,
        "pending_drafts": pending_drafts,
        "summary_stats": stats,
    }


@app.delete("/api/novel/pending_draft")
async def api_novel_discard_pending_draft(
    request: Request,
    book: str = "",
    draft_id: str = "",
) -> dict[str, Any]:
    """显式丢弃指定未合入 AI 草稿（兼容无体 Query 请求与可选 JSON Body）。"""
    target_book = book.strip()
    target_draft = draft_id.strip()
    if not target_book or not target_draft:
        raw_body = await request.body()
        if raw_body:
            try:
                doc = json.loads(raw_body.decode("utf-8"))
                if isinstance(doc, dict):
                    target_book = target_book or str(doc.get("book") or doc.get("book_id") or "").strip()
                    target_draft = target_draft or str(doc.get("draft_id") or "").strip()
            except ValueError:
                pass
    if not target_book or not target_draft:
        raise HTTPException(status_code=400, detail="缺少 book 或 draft_id 参数")
    bpath, _ = _book_path(target_book)
    book_id = Path(bpath).name
    try:
        discarded = novel_story_memory.discard_pending_draft(bpath, target_draft)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "book_id": book_id, "draft_id": target_draft, "discarded": bool(discarded)}


@app.get("/api/novel/outline_check")
def api_novel_outline_check(book: str, count: int = 1) -> dict[str, Any]:
    bpath, _ = _book_path(book)
    book_id = Path(bpath).name
    c_files = novel_manager.chapter_files(bpath)
    current_max = 0
    for cf in c_files:
        m = re.search(r"第(\d+)章", Path(cf).name)
        if m:
            current_max = max(current_max, int(m.group(1)))
    start_chap = current_max + 1
    try:
        validated_count = novel_manager.validate_chapter_count(count)
        check = novel_auto_writer.inspect_book_outlines(bpath, start_chap, validated_count)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到作品大纲") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    check_out = dict(check)
    check_out.update(
        book_id=book_id,
        start_chapter=start_chap,
        current_max=current_max,
        target_count=validated_count,
        ready=bool(check_out.get("ready", not check_out.get("missing_chapters"))),
    )
    return {"ok": True, "check": check_out}


# ================= 5. AI 引擎、任务队列、SSE 实时流与自动连更 =================


@app.get("/api/novel/engines")
async def api_novel_engines() -> dict[str, Any]:
    data = await anyio.to_thread.run_sync(get_task_runner().discover_engines, False)
    out: dict[str, Any] = {
        "ok": True,
        "engines": list(data.get("engines") or []),
        "updated_at": float(data.get("updated_at") or time.time()),
        "is_cloud": bool(IS_CLOUD),
    }
    if "bridge" in data:
        out["bridge"] = data["bridge"]
    return out


@app.post("/api/novel/engines/refresh")
async def api_novel_engines_refresh() -> dict[str, Any]:
    runner = get_task_runner()
    if IS_CLOUD and novel_bridge_store.is_online():
        await novel_bridge_store.async_request_refresh_and_wait(timeout=3.0)
        runner.invalidate_engine_cache()
    data = await anyio.to_thread.run_sync(runner.discover_engines, True)
    out: dict[str, Any] = {
        "ok": True,
        "engines": list(data.get("engines") or []),
        "updated_at": float(data.get("updated_at") or time.time()),
        "is_cloud": bool(IS_CLOUD),
    }
    if "bridge" in data:
        out["bridge"] = data["bridge"]
    return out


@app.post("/api/novel/engines/wake")
async def api_novel_engines_wake(req: WakeEngineReq) -> dict[str, Any]:
    """异步唤醒或探测指定 AI 创作引擎连通性（云端模式经桌面桥接透传执行）。"""
    eng = novel_engines.canonical_engine(req.engine)

    if IS_CLOUD and eng in ("antigravity", "codex"):
        if not novel_bridge_store.is_online():
            return {
                "ok": False,
                "engine": eng,
                "bridge_offline": True,
                "message": "Windows 电脑桌面端当前离线，无法唤醒本地引擎。请先启动电脑端「墨枢书阁」并确认桥接在线。",
            }
        res = await novel_bridge_store.async_request_wake(eng, timeout=20.0)
        if res.get("ok") and not res.get("pending"):
            get_task_runner().invalidate_engine_cache()
        return {**res, "remote_desktop": True}

    def _do_wake() -> tuple[bool, str]:
        if eng == "codex":
            try:
                novel_engines.codex.CLIENT.wake(workspace_root=NOVELS_DIR)
                return True, "ChatGPT（Codex）本地工作区已连接就绪"
            except Exception as exc:
                return False, str(exc)[:300]
        if eng == "antigravity":
            return novel_engines.antigravity.ensure_antigravity_running(timeout=8)
        ok_probe, msg_probe, _ = novel_auto_writer.probe_engine_health(
            eng, config_dir=_settings_dir(), workspace_root=NOVELS_DIR
        )
        return ok_probe, msg_probe

    ok, msg = await anyio.to_thread.run_sync(_do_wake)
    if ok:
        get_task_runner().invalidate_engine_cache()
    return {"ok": bool(ok), "engine": eng, "message": str(msg or "")}


@app.get("/api/novel/tasks")
def api_novel_list_tasks(book: str = "", status: str = "", limit: int = 50) -> dict[str, Any]:
    runner = get_task_runner()
    tasks = runner.list_tasks(book_id=book.strip() or None, limit=limit)
    if status.strip():
        st_filter = status.strip().lower()
        tasks = [t for t in tasks if str(t.get("status") or "").lower() == st_filter]
    active_count = sum(1 for t in runner.list_tasks(limit=200) if str(t.get("status") or "") in ("queued", "running"))
    return {"ok": True, "tasks": tasks, "active_count": active_count}


@app.post("/api/novel/tasks")
def api_novel_submit_task(req: SubmitTaskReq) -> dict[str, Any]:
    bpath, _ = _book_path(req.book_id)
    book_id = Path(bpath).name
    resolved_eng = novel_engines.canonical_engine(req.engine)
    execution_mode = "local"
    if IS_CLOUD and resolved_eng in ("antigravity", "codex"):
        if not novel_bridge_store.is_online():
            raise HTTPException(
                status_code=400,
                detail="Windows 电脑桌面端当前离线，无法使用 Antigravity / ChatGPT (Codex)。请先打开电脑端「墨枢书阁」保持在线，或切换 DeepSeek API。",
            )
        execution_mode = "remote_desktop"
    if resolved_eng == "deepseek":
        ds_cfg = novel_engines.deepseek.get_deepseek_config(_settings_dir())
        if not ds_cfg.get("enabled"):
            raise HTTPException(
                status_code=400,
                detail="DeepSeek 官方 API 尚未启用或未配置 API Key，请先在「全局设置」中填入 API Key 并保存。",
            )
    runner = get_task_runner()
    extra_data = dict(req.params or {})
    if req.target_rel_path:
        extra_data["target_rel_path"] = req.target_rel_path
    if req.auto_fill_outline:
        extra_data["auto_fill_outline"] = True

    action_map = {
        "serial": "write_chapters",
        "polish": "polish_chapter",
        "repair_chapter": "repair_chapter",
        "create_new_novel": "create_new_novel",
        "outline": "generate_outline",
        "freeform": "creative_instruction",
        "settings_expand": "creative_instruction",
        "conflict_check": "creative_instruction",
        "extras": "generate_extras",
    }
    action = action_map.get(req.workflow, "creative_instruction")
    try:
        task = runner.submit_task(
            book_id,
            action=action,
            workflow=req.workflow,
            prompt=req.prompt,
            engine=req.engine,
            model=req.model,
            effort=req.effort,
            chapter_count=req.count,
            extra_data=extra_data,
            reject_if_busy=True,
            execution_mode=execution_mode,
        )
    except (novel_story_memory.BookLockedError, novel_task_runner.BookBusyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        if "正在执行" in str(exc) or "busy" in str(exc).lower() or "lock" in str(exc).lower():
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "task_id": str(task.get("task_id") or ""), "task": task}


@app.post("/api/novel/tasks/{task_id}/cancel")
def api_novel_cancel_task(task_id: str) -> dict[str, Any]:
    try:
        res = get_task_runner().cancel_task(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="未找到该任务") from None
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if IS_CLOUD or res.get("execution_mode") == "remote_desktop":
        novel_bridge_store.enqueue_cancel(task_id)
    return {"ok": True, "task_id": task_id, "status": str(res.get("status") or "cancelled"), **res}


@app.get("/api/novel/tasks/stream")
async def api_novel_tasks_stream(request: Request, book: str = "", task_id: str = "", once: int = 0) -> StreamingResponse:
    """SSE 实时任务事件流（snapshot / task_update / task_log / chapter_written / ping）。"""
    runner = get_task_runner()
    book_filter = book.strip() or None
    task_filter = task_id.strip() or None

    async def event_generator():
        tasks = runner.list_tasks(book_id=book_filter, limit=50)
        active_count = sum(1 for t in tasks if str(t.get("status") or "") in ("queued", "running"))
        snapshot = json.dumps({"tasks": tasks, "active_count": active_count}, ensure_ascii=False)
        yield f"event: snapshot\ndata: {snapshot}\n\n"
        if once:
            return

        stop_event = threading.Event()
        q: asyncio.Queue[Optional[str]] = asyncio.Queue(maxsize=256)
        loop = asyncio.get_running_loop()

        def _pump() -> None:
            try:
                for chunk in runner.iter_sse_events(
                    book_id=book_filter,
                    task_id=task_filter,
                    heartbeat_seconds=15.0,
                    stop_event=stop_event,
                ):
                    if stop_event.is_set():
                        break
                    try:
                        loop.call_soon_threadsafe(q.put_nowait, chunk)
                    except Exception:
                        break
            finally:
                try:
                    loop.call_soon_threadsafe(q.put_nowait, None)
                except Exception:
                    pass

        pump_thread = threading.Thread(target=_pump, daemon=True, name="moshu-sse-pump")
        pump_thread.start()
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(q.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                if item is None:
                    break
                yield item
        finally:
            stop_event.set()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/novel/auto_write/status")
def api_novel_auto_write_status() -> dict[str, Any]:
    mgr = get_auto_writer()
    st = mgr.get_status(tasks=get_task_runner().list_tasks(limit=200))
    return {"ok": True, **st}


@app.post("/api/novel/auto_write/trigger")
async def api_novel_auto_write_trigger(payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    body = payload or {}
    mgr = get_auto_writer()
    book_id = str(body.get("book_id") or body.get("book") or "").strip()
    book_ids = [book_id] if book_id else None
    ok, message, status_obj = await anyio.to_thread.run_sync(
        lambda: mgr.run_pipeline(
            trigger_type="manual",
            force=True,
            book_ids=book_ids,
        )
    )
    return {"ok": bool(ok), "message": message, "status": status_obj}


# ================= 6. 三平台智审、插图、真实 HTTP ZIP 导出、油猴兼容与全局设置 =================


@app.get("/api/novel/tomato_clean")
def api_novel_tomato_clean(book: str, rel_path: str = "", file: str = "", platform: str = "tomato") -> dict[str, Any]:
    bpath, _ = _book_path(book)
    target_path, norm_rel = _resolve_chapter_ref(bpath, rel_path, file)
    raw = target_path.read_text(encoding="utf-8", errors="ignore")
    plat = platform.strip().lower() if platform else "tomato"
    engine_plat = "fanqie" if plat in ("tomato", "fanqie") else plat
    cleaned = novel_tomato.clean_for_tomato(raw, target_path.name, auto_fix_typos=False)
    audit = novel_tomato.audit_for_tomato(cleaned, platform=engine_plat)
    return _normalize_audit_response(cleaned, audit, platform=plat, rel_path=norm_rel, filename=target_path.name)


@app.post("/api/novel/tomato_autofix")
def api_novel_tomato_autofix(req: TomatoFixReq) -> dict[str, Any]:
    raw = req.content
    norm_rel = (req.rel_path or req.file or "").strip()
    fname = Path(norm_rel).name if norm_rel else ""
    if not raw and req.book and norm_rel:
        bpath, _ = _book_path(req.book)
        target_path, norm_rel = _resolve_chapter_ref(bpath, req.rel_path, req.file)
        fname = target_path.name
        raw = target_path.read_text(encoding="utf-8", errors="ignore")

    cleaned = novel_tomato.clean_for_tomato(raw, fname, auto_fix_typos=False)
    fix_res = novel_tomato.auto_fix_tomato_content(
        cleaned["content"],
        wrong_word=req.wrong_word,
        correct_word=req.correct_word,
    )
    fixed = str(fix_res.get("fixed_content") or cleaned["content"])
    replaced = int(fix_res.get("replaced_count") or 0)
    new_cleaned = novel_tomato.clean_for_tomato(fixed, fname, auto_fix_typos=False)
    audit = novel_tomato.audit_for_tomato(new_cleaned)

    if req.save and req.book and norm_rel:
        api_novel_save_chapter(
            SaveChapterReq(book=req.book, rel_path=norm_rel, content=fixed, source="autofix", note="机审一键纠错")
        )
    out = _normalize_audit_response(new_cleaned, audit, rel_path=norm_rel, filename=fname)
    out["replaced_count"] = replaced
    return out


@app.get("/api/novel/export_tomato_zip")
def api_novel_export_tomato_zip(book: str) -> Response:
    """真实 HTTP GET ZIP 导出，兼容 Android APK 2.5.1 DownloadManager。"""
    try:
        zip_bytes, zip_name = novel_tomato.export_tomato_zip(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    encoded = urllib.parse.quote(zip_name)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{encoded}"; filename*=UTF-8\'\'{encoded}'},
    )


@app.get("/api/novel/chapter_extras")
def api_novel_chapter_extras(book: str, rel_path: str = "", file: str = "") -> dict[str, Any]:
    ref = (rel_path or file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识")
    try:
        extras = novel_illustrations.get_chapter_extras(book, ref, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说或章节") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **extras}


@app.post("/api/novel/save_chapter_notes")
def api_novel_save_chapter_notes(req: SaveChapterNotesReq) -> dict[str, Any]:
    ref = (req.rel_path or req.file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识")
    try:
        res = novel_illustrations.save_chapter_notes(
            req.book,
            ref,
            str(NOVELS_DIR),
            author_note=req.author_note,
            chapter_comments=req.chapter_comments,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说或章节") from None
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "meta": res.get("meta", {})}


@app.post("/api/novel/confirm_chapter_extras")
def api_novel_confirm_chapter_extras(req: ConfirmChapterExtrasReq) -> dict[str, Any]:
    ref = (req.rel_path or req.file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识")
    try:
        res = novel_illustrations.confirm_chapter_extras(
            req.book,
            ref,
            str(NOVELS_DIR),
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说或章节") from None
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "meta": res.get("meta", {})}


@app.get("/api/novel/illustration")
def api_novel_illustration(book: str, name: str, rel_path: str = "", file: str = "") -> Response:
    ref = (rel_path or file or "").strip()
    if not ref or not name:
        raise HTTPException(status_code=400, detail="缺少章节或插图名称")
    try:
        target = novel_illustrations.get_illustration_path(book, ref, name, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="插图文件不存在") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="插图文件不存在")
    ext = target.suffix.lower()
    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/webp" if ext == ".webp" else "image/png")
    return Response(content=target.read_bytes(), media_type=mime)


@app.get("/api/novel/export_chapter_illustrations_zip")
def api_novel_export_illustrations_zip(book: str, rel_path: str = "", file: str = "") -> Response:
    ref = (rel_path or file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识")
    try:
        zip_bytes, zip_name = novel_illustrations.export_chapter_illustrations_zip(book, ref, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到章节插图") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    encoded = urllib.parse.quote(zip_name)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{encoded}"; filename*=UTF-8\'\'{encoded}'},
    )


# ---- 油猴发书 4 个只读 GET 接口 + 脚本下载（同时挂载 /api/* 与 /api/novel/* 兼容别名） ----


@app.get("/api/fanqie_books")
@app.get("/api/novel/fanqie_books")
def api_fanqie_books() -> dict[str, Any]:
    books = novel_manager.list_books(str(NOVELS_DIR))
    return {
        "ok": True,
        "books": [{"id": b.get("id") or b.get("title"), "title": b.get("title") or b.get("id")} for b in books],
    }


@app.get("/api/fanqie_publish_list")
@app.get("/api/novel/fanqie_publish_list")
def api_fanqie_publish_list(book: str) -> dict[str, Any]:
    try:
        data = novel_tomato.get_fanqie_publish_list(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **data}


@app.get("/api/fanqie_publish_package")
@app.get("/api/novel/fanqie_publish_package")
def api_fanqie_publish_package(book: str, file: str = "", rel_path: str = "") -> dict[str, Any]:
    ref = (rel_path or file or "").strip()
    if not ref:
        raise HTTPException(status_code=400, detail="缺少章节标识")
    try:
        data = novel_tomato.get_fanqie_publish_payload(book, ref, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说或章节") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **data}


@app.get("/api/novel_synopsis")
@app.get("/api/novel/novel_synopsis")
def api_novel_synopsis(book: str) -> dict[str, Any]:
    try:
        data = novel_tomato.get_novel_creation_metadata(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到小说") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **data}


@app.get("/api/fanqie_publisher.user.js")
@app.get("/api/novel/fanqie_publisher.user.js")
def api_fanqie_userscript(request: Request, book: str = "") -> Response:
    """动态渲染油猴自动发书脚本：云端方案 A 自动注入只读 HMAC 派生令牌，桌面端留空直连本机端口。"""
    mount_prefix = str(getattr(request.state, "mount_prefix", "") or "")
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "127.0.0.1:18666"
    scheme = "https" if IS_CLOUD else (request.headers.get("x-forwarded-proto") or request.url.scheme or "http")
    hub_url = f"{scheme}://{host}{mount_prefix}".rstrip("/")
    token = ""
    if IS_CLOUD:
        device_key = get_personal_device_key()
        if device_key:
            token = novel_tomato.derive_publish_ro_token(device_key, purpose=FANQIE_RO_SCOPE)
    script = novel_tomato.render_fanqie_userscript(
        hub_url=hub_url,
        token=token,
        default_book=book.strip(),
    )
    return Response(
        content=script.encode("utf-8"),
        media_type="application/javascript; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="fanqie_publisher.user.js"',
            "Cache-Control": "no-store",
        },
    )


# ---- 全局设置与 DeepSeek 连通测试 ----


@app.get("/api/novel/app_settings")
def api_novel_get_app_settings() -> dict[str, Any]:
    settings = novel_manager.get_user_settings(str(_settings_dir()))
    return {"ok": True, "settings": novel_manager.public_settings(settings)}


@app.post("/api/novel/app_settings")
def api_novel_save_app_settings(payload: dict[str, Any]) -> dict[str, Any]:
    cfg_dir = str(_settings_dir())
    current = novel_manager.get_user_settings(cfg_dir)
    if "deepseek_base_url" in payload and str(payload.get("deepseek_base_url") or "").strip():
        new_base_raw = str(payload["deepseek_base_url"]).strip()
        old_key = str(current.get("deepseek_api_key") or "").strip()
        old_base = str(current.get("deepseek_base_url") or "").strip()
        incoming_key = payload.get("deepseek_api_key")
        supplied_new_key = bool(
            isinstance(incoming_key, str) and incoming_key.strip() and incoming_key.strip() != "********"
        )
        parsed_new = urllib.parse.urlparse(new_base_raw)
        new_host = (parsed_new.hostname or "").lower()
        norm_new = _normalize_base_url(new_base_raw) if parsed_new.scheme and parsed_new.netloc else ""
        norm_old = _normalize_base_url(old_base) if old_base else ""
        # 防止两步窃取：复用已保存 API Key 时禁止改写为非白名单自定义域名
        if (
            old_key
            and not supplied_new_key
            and new_host not in _deepseek_allowed_hosts()
            and (not norm_old or norm_new != norm_old)
        ):
            raise HTTPException(status_code=400, detail="更改自定义服务地址时必须重新输入完整的 API Key")
        _validate_deepseek_base_url(
            new_base_raw,
            saved_base_url=old_base,
            using_saved_key=False,
            resolve_dns=True,
            skip_dns_for_allowed=True,
        )
    merged = {**current, **payload}
    if payload.get("deepseek_api_key") == "********":
        merged["deepseek_api_key"] = current.get("deepseek_api_key", "")
    if payload.get("cloud_bridge_token") == "********":
        merged["cloud_bridge_token"] = current.get("cloud_bridge_token", "")
    try:
        saved = novel_manager.save_user_settings(merged, cfg_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 设置变更（如开启/更新 DeepSeek API Key）后立即失效引擎探测缓存，避免 30s 延迟
    get_task_runner().invalidate_engine_cache()
    if not IS_CLOUD and any(k.startswith("cloud_bridge_") for k in payload):
        try:
            get_desktop_bridge().on_settings_updated()
        except Exception:
            pass
    return {"ok": True, "settings": novel_manager.public_settings(saved)}


# ================= 6b. 云端-桌面端安全桥接管理与同步协议接口 =================


@app.get("/api/novel/bridge/status")
def api_novel_bridge_status() -> dict[str, Any]:
    if IS_CLOUD:
        return {**novel_bridge_store.get_status(task_runner=get_task_runner()), "is_cloud": True}
    return {**get_desktop_bridge().get_status(), "is_cloud": False}


@app.post("/api/novel/bridge/pair_code")
def api_novel_bridge_pair_code() -> dict[str, Any]:
    if not IS_CLOUD:
        raise HTTPException(status_code=400, detail="仅云端模式可生成电脑配对码")
    return novel_bridge_store.create_pair_code()


@app.post("/api/novel/bridge/connect")
async def api_novel_bridge_connect(req: BridgeConnectReq) -> dict[str, Any]:
    if IS_CLOUD:
        raise HTTPException(status_code=400, detail="云端模式无需主动发起桌面连接")
    try:
        status = await anyio.to_thread.run_sync(
            lambda: get_desktop_bridge().connect(
                req.code_or_key,
                cloud_url=req.cloud_url,
                auth_mode=req.auth_mode,
            )
        )
        return status
    except novel_bridge_store.BridgeRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except novel_bridge_store.BridgeUnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except novel_bridge_store.BridgePairError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "code": exc.code, "detail": str(exc)})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接云端失败：{exc}") from exc


@app.post("/api/novel/bridge/reconnect")
async def api_novel_bridge_reconnect() -> dict[str, Any]:
    if IS_CLOUD:
        raise HTTPException(status_code=400, detail="云端模式不支持此操作")
    try:
        return await anyio.to_thread.run_sync(get_desktop_bridge().reconnect)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/novel/bridge/disconnect")
async def api_novel_bridge_disconnect() -> dict[str, Any]:
    if IS_CLOUD:
        return novel_bridge_store.disconnect(task_runner=get_task_runner())
    return await anyio.to_thread.run_sync(get_desktop_bridge().disconnect)


@app.post("/api/bridge/pair")
def api_bridge_pair(req: BridgePairReq) -> Any:
    try:
        return novel_bridge_store.exchange_pair_code(
            req.code,
            desktop_id=req.desktop_id,
            desktop_name=req.desktop_name,
            app_version=req.app_version,
        )
    except novel_bridge_store.BridgeRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except novel_bridge_store.BridgePairError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "code": exc.code, "detail": str(exc)})


@app.post("/api/bridge/poll")
async def api_bridge_poll(req: BridgePollReq) -> dict[str, Any]:
    runner = get_task_runner()
    first = novel_bridge_store.record_poll(
        desktop_id=req.desktop_id,
        desktop_name=req.desktop_name,
        app_version=req.app_version,
        engines=req.engines,
        engines_updated_at=req.engines_updated_at,
        active_task_ids=req.active_task_ids,
        active_book_ids=req.active_book_ids,
        available_slots=req.available_slots,
        refresh_ack=req.refresh_ack,
        task_runner=runner,
    )
    if (
        req.wait_seconds <= 0
        or first.get("tasks")
        or first.get("wake_requests")
        or first.get("cancel_task_ids")
        or first.get("refresh_engines")
    ):
        return first

    await novel_bridge_store.wait_for_work(timeout=req.wait_seconds, task_runner=runner)
    return novel_bridge_store.record_poll(
        desktop_id=req.desktop_id,
        desktop_name=req.desktop_name,
        app_version=req.app_version,
        active_task_ids=req.active_task_ids,
        active_book_ids=req.active_book_ids,
        available_slots=req.available_slots,
        task_runner=runner,
    )


@app.post("/api/bridge/wake_result")
def api_bridge_wake_result(req: BridgeWakeResultReq) -> dict[str, Any]:
    res = novel_bridge_store.resolve_wake(
        req.wake_id,
        ok=req.ok,
        message=req.message,
        engines=req.engines,
    )
    if req.engines is not None:
        get_task_runner().invalidate_engine_cache()
    return {"ok": True, **res}


@app.post("/api/bridge/tasks/{task_id}/progress")
def api_bridge_task_progress(task_id: str, req: BridgeProgressReq) -> dict[str, Any]:
    try:
        return get_task_runner().update_remote_progress(
            task_id,
            stage=req.stage,
            progress=req.progress,
            logs=req.logs,
            heartbeat_only=req.heartbeat_only,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="未找到远程任务") from None
    except novel_bridge_store.BridgeStaleTaskError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/bridge/tasks/{task_id}/complete")
def api_bridge_task_complete(task_id: str, req: BridgeCompleteReq) -> dict[str, Any]:
    try:
        snap = get_task_runner().complete_remote_task(
            task_id,
            result=req.result,
            summary=req.summary,
            sync_revision=req.sync_revision,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="未找到远程任务") from None
    except novel_bridge_store.BridgeStaleTaskError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "task": snap}


@app.post("/api/bridge/tasks/{task_id}/fail")
def api_bridge_task_fail(task_id: str, req: BridgeFailReq) -> dict[str, Any]:
    try:
        snap = get_task_runner().fail_remote_task(
            task_id,
            error=req.error,
            conflict=req.conflict,
            conflicts=req.conflicts,
            cancelled=req.cancelled,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="未找到远程任务") from None
    except novel_bridge_store.BridgeStaleTaskError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "task": snap}


@app.get("/api/bridge/books/{book_id}/manifest")
def api_bridge_book_manifest(book_id: str) -> dict[str, Any]:
    try:
        clean_book = novel_storage.safe_component(book_id.strip())
        bpath = Path(novel_storage.within(NOVELS_DIR, clean_book))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not bpath.is_dir():
        return {"ok": True, "exists": False, "book_id": clean_book, "snapshot": None}
    snap = novel_bridge_sync.full_book_snapshot(bpath)
    return {"ok": True, "exists": True, "book_id": clean_book, "snapshot": snap}


@app.get("/api/bridge/books/{book_id}/document")
def api_bridge_book_document(book_id: str, kind: str, file: str = "") -> dict[str, Any]:
    try:
        clean_book = novel_storage.safe_component(book_id.strip())
        bpath = Path(novel_storage.within(NOVELS_DIR, clean_book))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not bpath.is_dir():
        raise HTTPException(status_code=404, detail="作品不存在")
    try:
        return novel_bridge_sync.read_document(bpath, kind, file)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/bridge/books/{book_id}/push")
def api_bridge_book_push(book_id: str, payload: dict[str, Any]) -> Any:
    runner = get_task_runner()
    task_id = str(payload.get("task_id") or "remote_sync")
    try:
        res = novel_bridge_sync.apply_remote_push(
            NOVELS_DIR,
            book_id,
            task_id,
            payload,
            db_module=db,
            sse_publisher=runner.publish_chapter_written,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except novel_story_memory.BookLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if res.get("conflict"):
        return JSONResponse(status_code=409, content=res)
    return res


@app.post("/api/novel/test_deepseek")
def api_novel_test_deepseek(payload: dict[str, Any]) -> dict[str, Any]:
    cfg_dir = str(_settings_dir())
    saved_settings = novel_manager.get_user_settings(cfg_dir)
    api_key = str(payload.get("api_key") or "").strip()
    using_saved_key = bool(payload.get("use_saved_key") or api_key == "********" or not api_key)
    if using_saved_key:
        api_key = str(saved_settings.get("deepseek_api_key") or "").strip()
    if not api_key:
        return {"ok": False, "message": "API Key 不能为空"}
    saved_base = str(saved_settings.get("deepseek_base_url") or "").strip()
    raw_base = str(payload.get("base_url") or "").strip()
    validated_base = _validate_deepseek_base_url(raw_base, saved_base_url=saved_base, using_saved_key=using_saved_key)

    req = urllib.request.Request(
        f"{validated_base}/user/balance",
        headers={"Authorization": "Bearer " + api_key},
    )
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _NoRedirectHandler(),
    )
    try:
        with opener.open(req, timeout=12) as response:
            result = json.load(response)
        balances = result.get("balance_infos", [])
        detail = "；".join(f"{item.get('currency', '')} {item.get('total_balance', '0')}" for item in balances)
        available = result.get("is_available") is True
        msg = ("DeepSeek 认证成功，账户正常可用" if available else "DeepSeek 认证成功，账户余额不足") + (
            "，总余额 " + detail if detail else ""
        )
        return {"ok": available, "message": msg}
    except urllib.error.HTTPError as error:
        with error:
            return {"ok": False, "message": f"余额查询失败，HTTP {error.code}，请检查密钥与服务地址"}
    except (OSError, ValueError):
        return {"ok": False, "message": "余额查询失败，请检查网络与服务地址"}


# ================= 7. 前端静态资产与防穿越 SPA 回退门禁 =================


FRONTEND_DIST = resolve_frontend_dist()
_SPA_INDEX_LOCK = threading.Lock()
_SPA_INDEX_CACHE: dict[str, tuple[int, Path, frozenset[str]]] = {}


def _get_spa_index(dist_dir: Path) -> tuple[Optional[Path], frozenset[str]]:
    if not dist_dir.exists() or not dist_dir.is_dir():
        return None, frozenset()
    dist_resolved = dist_dir.resolve()
    key = str(dist_resolved)
    try:
        dir_mtime = dist_resolved.stat().st_mtime_ns
    except OSError:
        return None, frozenset()
    with _SPA_INDEX_LOCK:
        cached = _SPA_INDEX_CACHE.get(key)
        if cached is not None and cached[0] == dir_mtime:
            return cached[1], cached[2]
    allowed: set[str] = set()
    for p in dist_resolved.rglob("*"):
        if not p.is_file():
            continue
        try:
            rp = p.resolve()
            rel = rp.relative_to(dist_resolved)
        except (OSError, ValueError):
            continue
        if any(part.startswith(".") for part in rel.parts):
            continue
        allowed.add(rel.as_posix())
    frozen = frozenset(allowed)
    with _SPA_INDEX_LOCK:
        _SPA_INDEX_CACHE[key] = (dir_mtime, dist_resolved, frozen)
    return dist_resolved, frozen


if FRONTEND_DIST.exists():
    _get_spa_index(FRONTEND_DIST)


@app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def serve_spa(full_path: str) -> FileResponse:
    dist_resolved, spa_files = _get_spa_index(FRONTEND_DIST)
    if dist_resolved is None:
        raise HTTPException(status_code=404, detail="Not Found")

    index_file = dist_resolved / "index.html"
    if full_path in ("", "index.html"):
        if not index_file.is_file():
            raise HTTPException(status_code=404, detail="Not Found")
        return FileResponse(str(index_file), headers={"Cache-Control": "no-cache"})

    if (
        ".." in full_path
        or "\\" in full_path
        or ":" in full_path
        or full_path.startswith("/")
        or any(part.startswith(".") for part in full_path.split("/"))
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    if full_path in spa_files:
        target = (dist_resolved / full_path).resolve()
        if target.is_relative_to(dist_resolved) and target.is_file():
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if full_path.startswith("assets/") else {}
            return FileResponse(str(target), headers=headers)
        raise HTTPException(status_code=404, detail="Not Found")

    if (
        full_path.startswith(("api/", "assets/"))
        or full_path in ("api", "assets")
        or "." in full_path.rsplit("/", 1)[-1]
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(index_file), headers={"Cache-Control": "no-cache"})


# 最外层包裹纯 ASGI 安全与前缀适配中间件
app.add_middleware(NovelStudioSecurityMiddleware)
