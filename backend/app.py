import base64
import hashlib
import hmac
import json
import os
import posixpath
import re
import sqlite3
import subprocess
import threading
import time
from binascii import Error as Base64Error
from contextlib import asynccontextmanager
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Optional

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import comic_agent
from backend.comic_publication import (
    ACTIVE_EDITION, EDITION_DIR, IMAGE_FILE, MANIFEST, POLICY, edition_asset_is_public, edition_names,
    file_digest, legacy_policy_allows_file, load_json, plain_path, validate_uploaded_image, verify_edition, write_json,
)
from backend.comic_timeline import ASSET_FILE, MAX_ASSET_BYTES, validate_asset
from backend.codex_creation import (
    cancel_draft, get_creation_state, get_review_bundle, get_review_draft,
    publish_reviewed_volume, reopen_draft, start_volume_creation,
)
from backend.antigravity_bridge import start_workspace_watcher, stop_workspace_watcher
from backend.cloud_db_sync import (
    SYNC_STATE,
    export_db_snapshot,
    invalidate_db_health_cache,
    is_local_db_healthy,
    merge_db_snapshot,
    proxy_to_cloud_api,
    start_cloud_sync_loop,
    stop_cloud_sync_loop,
    sync_with_cloud,
)
from backend.novel_bridge import (
    _read_text_cached,
    _verify_session_signature,
    decode_session_username,
    ensure_local_admin_password_initialized,
    require_admin,
    router as novel_router,
    validate_token_for_local,
)
from backend.config import (
    APP_ROOT,
    COMICS_DIR,
    DESIGN_REFS_DIR,
    IS_CLOUD,
    NOVEL_DATA_DIR,
    WORKSPACE_ROOT,
    assert_in_creation_workspace,
)
from backend.db import (
    LibraryItemNotFound,
    SCAN_ERRORS,
    create_new_series,
    delete_comic_series_safe,
    get_auth_state,
    get_db_summary,
    get_unified_user,
    get_user_novel_progress_map,
    get_volume_pages,
    init_db,
    is_session_revoked,
    list_all_series,
    list_notifications,
    list_novels_catalog,
    mark_notification_read,
    mark_notifications_read,
    remove_from_bookshelf,
    remove_from_novel_bookshelf,
    save_reading_progress,
    seed_user_default_bookshelf_once,
    sync_workspace_comics,
    toggle_bookshelf,
    toggle_novel_bookshelf,
    update_page_motion,
    update_series_thread_url,
)
from backend.redis_mgr import redis_mgr


def resolve_frontend_dist() -> Path:
    import sys

    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "frontend_dist"
        if candidate.exists():
            return candidate
    return APP_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis_mgr.ensure_started()
    init_db()
    if not IS_CLOUD:
        ensure_local_admin_password_initialized()
    sync_workspace_comics()
    start_workspace_watcher()
    if not IS_CLOUD:
        start_cloud_sync_loop()
    yield
    stop_cloud_sync_loop()
    stop_workspace_watcher()
    redis_mgr.shutdown()


app = FastAPI(title="唐漫阁 · 智笔云枢 统一平台", lifespan=lifespan)
app.include_router(novel_router, prefix="/api")

_CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("COMIC_HUB_CORS_ORIGINS", "").split(",")
    if origin.strip() and origin.strip() != "*"
]
if _CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-Novel-Token", "X-Logged-Out"],
    )

_JSON_FILE_CACHE_LOCK = threading.Lock()
_JSON_FILE_CACHE: dict[str, tuple[int, int, Any]] = {}
_MAX_FAILOVER_BODY_BYTES = 1024 * 1024
_PUBLIC_API_PATHS = frozenset({"/api/health", "/api/auth/login", "/api/auth/register", "/api/auth/logout"})
_COMIC_ALLOWED_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".mp3", ".ogg"})


def _read_json_cached(path: Path) -> Any:
    try:
        st = path.stat()
    except OSError:
        return None
    key = str(path)
    with _JSON_FILE_CACHE_LOCK:
        cached = _JSON_FILE_CACHE.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    with _JSON_FILE_CACHE_LOCK:
        _JSON_FILE_CACHE[key] = (st.st_mtime_ns, st.st_size, data)
    return data


def _read_novel_auth_token() -> str:
    token_file = NOVEL_DATA_DIR / "auth_token"
    if token_file.exists():
        return _read_text_cached(token_file)
    return ""


def _validate_cloud_token(token: str) -> tuple[bool, str, str]:
    auth_token = _read_novel_auth_token()
    if not auth_token or not isinstance(token, str) or not token or len(token) > 1024:
        return False, "", "reader"
    if hmac.compare_digest(token.encode(), auth_token.encode()):
        return True, "admin", "admin"
    verified = _verify_session_signature(token, auth_token)
    if verified is None:
        return False, "", "reader"
    username, nonce, _ = verified

    token_hash = hashlib.sha256(token.encode()).hexdigest()
    user, db_revoked = get_auth_state(username, token_hash)
    if db_revoked:
        return False, "", "reader"

    ver = 0
    if nonce and re.match(r"^v\d+~", nonce):
        ver = int(nonce[1:].split("~", 1)[0])

    role = "admin" if username == "admin" else "reader"
    if user:
        if ver != int(user.get("session_version", 0) or 0):
            return False, "", "reader"
        role = "admin" if username == "admin" else user.get("role", role)
    else:
        users_file = NOVEL_DATA_DIR / "auth_users.json"
        doc = _read_json_cached(users_file) if users_file.exists() else None
        users = doc.get("users") if isinstance(doc, dict) else None
        u_json = users.get(username) if isinstance(users, dict) else None
        if not isinstance(u_json, dict):
            # Fail closed: unknown/deleted user must never be accepted even if auth_users.json is absent.
            return False, "", "reader"
        if ver != int(u_json.get("session_version", 0) or 0):
            return False, "", "reader"
        role = "admin" if username == "admin" else u_json.get("role", role)

    revoked_file = NOVEL_DATA_DIR / "revoked_sessions.json"
    if revoked_file.exists():
        revoked = _read_json_cached(revoked_file)
        if isinstance(revoked, dict) and token_hash in revoked:
            return False, "", "reader"
    return True, username, role


def _allowed_hosts() -> set[str]:
    if IS_CLOUD:
        allowed = {
            "scientificexploration.art",
            "www.scientificexploration.art",
            "127.0.0.1",
            "172.17.0.1",
            "::1",
        }
    else:
        allowed = {"127.0.0.1", "localhost", "::1"}
    extra = os.environ.get("COMIC_HUB_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        host = item.strip().lower()
        if host:
            allowed.add(host)
    return allowed


def _extract_hostname(raw_host: str) -> str:
    host = raw_host.strip().lower()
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


def _is_failover_allowed(method: str, path: str) -> bool:
    if not path.startswith("/api/"):
        return False
    if path in ("/api/health",) or path.startswith(("/api/sync/", "/api/creation/", "/api/auth/")):
        return False
    if method in ("GET", "HEAD"):
        return True
    if method == "POST" and path in ("/api/progress", "/api/novel/progress", "/api/novels/progress"):
        return True
    if method == "DELETE" and (
        path.startswith("/api/bookshelf/")
        or (path.startswith("/api/novels/") and path.endswith("/bookshelf"))
    ):
        return True
    return False


async def _send_json(send, status: int, content: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
    resp = JSONResponse(status_code=status, content=content, headers=extra_headers)
    await resp({"type": "http"}, None, send)


async def _send_raw(send, status: int, headers: dict[str, str], body: bytes) -> None:
    resp = Response(content=body, status_code=status, headers=headers)
    await resp({"type": "http"}, None, send)


async def _read_bounded_body(receive, max_bytes: int) -> tuple[Optional[bytes], list[dict[str, Any]]]:
    """Read request body up to max_bytes. Returns (bytes_or_None_if_overflow, raw_chunks_for_replay)."""
    chunks: list[dict[str, Any]] = []
    buf = bytearray()
    total = 0
    while True:
        message = await receive()
        chunks.append(message)
        if message["type"] == "http.request":
            part = message.get("body", b"")
            total += len(part)
            if total > max_bytes:
                return None, chunks
            buf.extend(part)
            if not message.get("more_body", False):
                return bytes(buf), chunks
        elif message["type"] == "http.disconnect":
            return bytes(buf), chunks


class UnifiedSecurityAndFailoverMiddleware:
    """Pure ASGI middleware: Host validation, non-blocking auth, X-Logged-Out, and safe buffered failover."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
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

        # 1. Host header check (allow missing Host for offline ASGI tests; block arbitrary Host / DNS rebinding)
        if raw_host is not None:
            hostname = _extract_hostname(raw_host)
            if not hostname or hostname not in _allowed_hosts():
                await _send_json(send, 400, {"detail": "Invalid Host header"})
                return

        path = scope.get("path") or "/"
        method = (scope.get("method") or "GET").upper()
        query_str = (scope.get("query_string") or b"").decode("latin1")
        is_cloud = IS_CLOUD

        header_token = headers.get("x-novel-token", "").strip()
        logged_out_hdr = headers.get("x-logged-out", "").strip() == "1"
        cookie_token = _parse_cookie_value(headers.get("cookie", ""), "novel_token")
        if header_token:
            token = header_token
        elif logged_out_hdr:
            token = ""
        else:
            token = cookie_token

        # 2. Desktop local DB pre-check & strict allowlist cloud failover (off event loop)
        if not is_cloud and path.startswith("/api/") and path not in {"/api/health", "/api/sync/db-now"}:
            healthy = await anyio.to_thread.run_sync(is_local_db_healthy)
            if not healthy:
                if path.startswith("/api/creation/"):
                    await _send_json(
                        send,
                        503,
                        {"code": "LOCAL_DB_UNAVAILABLE", "detail": "本机数据库不可用，桌面创作不会转发至云端"},
                    )
                    return
                if not _is_failover_allowed(method, path):
                    await _send_json(
                        send,
                        503,
                        {"code": "LOCAL_DB_UNAVAILABLE", "detail": "本机数据库不可用，为防数据不一致，当前写操作未转发至云端"},
                    )
                    return
                SYNC_STATE["db_mode"] = "cloud_failover"
                body_bytes: Optional[bytes] = None
                if method in ("POST", "PUT", "DELETE"):
                    body_bytes, _ = await _read_bounded_body(receive, _MAX_FAILOVER_BODY_BYTES)
                    if body_bytes is None:
                        await _send_json(send, 413, {"detail": "请求体超过故障转移转发大小限制"})
                        return
                try:
                    status, hdrs, raw = await anyio.to_thread.run_sync(
                        proxy_to_cloud_api, path, method, query_str, headers, body_bytes
                    )
                    await _send_raw(send, status, hdrs, raw)
                except Exception:
                    await _send_json(send, 503, {"code": "LOCAL_DB_UNAVAILABLE", "detail": "本地与云端数据库均不可用"})
                return

        # 3. Unified authentication (dynamically resolves app.* to preserve test mocks, runs in worker thread)
        if (path.startswith("/api/") and path not in _PUBLIC_API_PATHS) or path.startswith("/comics/"):
            validate = _validate_cloud_token if is_cloud else validate_token_for_local
            ok, username, _ = await anyio.to_thread.run_sync(validate, token)
            if not ok:
                await _send_json(send, 401, {"detail": "请先登录统一通行证"})
                return
            state = scope.setdefault("state", {})
            state["username"] = username
            state["role"] = "admin" if username == "admin" else "reader"

        # 4. Pre-buffer body ONLY for allowlisted desktop failover writes so sqlite3.Error replay never raises Stream consumed
        failover_eligible = (not is_cloud) and _is_failover_allowed(method, path)
        buffered_body: Optional[bytes] = None
        inner_receive = receive
        if failover_eligible and method in ("POST", "PUT", "DELETE"):
            buffered_body, pre_chunks = await _read_bounded_body(receive, _MAX_FAILOVER_BODY_BYTES)
            chunk_idx = 0

            async def replay_receive():
                nonlocal chunk_idx
                if chunk_idx < len(pre_chunks):
                    msg = pre_chunks[chunk_idx]
                    chunk_idx += 1
                    return msg
                return await receive()

            inner_receive = replay_receive

        response_started = False

        async def send_wrapper(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.asgi_app(scope, inner_receive, send_wrapper)
        except sqlite3.Error as exc:
            invalidate_db_health_cache()
            if response_started:
                raise
            if not is_cloud and path.startswith("/api/creation/"):
                await _send_json(
                    send,
                    503,
                    {"code": "LOCAL_DB_UNAVAILABLE", "detail": "本地数据库异常，请刷新确认候选状态；桌面操作不会在云端重放"},
                )
                return
            if not is_cloud and path.startswith("/api/"):
                if failover_eligible and (method not in ("POST", "PUT", "DELETE") or buffered_body is not None):
                    SYNC_STATE["db_mode"] = "cloud_failover"
                    try:
                        st, hdrs, raw = await anyio.to_thread.run_sync(
                            proxy_to_cloud_api, path, method, query_str, headers, buffered_body
                        )
                        await _send_raw(send, st, hdrs, raw)
                    except Exception as proxy_exc:
                        await _send_json(
                            send,
                            503,
                            {"code": "LOCAL_DB_UNAVAILABLE", "detail": f"数据库异常且云端兜底失败: {proxy_exc}"},
                        )
                    return
                await _send_json(
                    send,
                    503,
                    {"code": "LOCAL_DB_UNAVAILABLE", "detail": "本地数据库异常，为防数据不一致，当前写操作未转发至云端"},
                )
                return
            raise


app.add_middleware(UnifiedSecurityAndFailoverMiddleware)


@app.exception_handler(LibraryItemNotFound)
async def library_item_not_found(request: Request, exc: LibraryItemNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


class ProgressReq(BaseModel):
    series_id: str
    volume_number: int = Field(gt=0, le=2**63 - 1)
    page_number: int = Field(gt=0, le=2**63 - 1)
    read_mode: str = "dynamic"


class MotionUpdateReq(BaseModel):
    motion_config: dict[str, Any]


class CreateVolumeReq(BaseModel):
    series_id: str = "changan_fox"
    volume_number: int = Field(gt=0, le=2**63 - 1)
    remake: bool = False


class DraftTaskReq(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)


class PublishReq(BaseModel):
    review_token: str = Field(pattern=r"^[a-f0-9]{64}$")


class CreateSeriesReq(BaseModel):
    series_id: str
    title: str
    subtitle: str = ""
    era: str = "大唐"
    tags: list[str] = ["古风", "手绘", "动态漫"]
    first_vol_title: str = "第一卷：序章"
    first_vol_summary: str = ""
    planned_pages: int = 22
    source_book_id: str = ""
    chapter_file: str = ""


class ThreadUpdateReq(BaseModel):
    chatgpt_thread_url: str


class SyncUploadFileReq(BaseModel):
    rel_path: str = Field(max_length=320)
    content_b64: str = Field(max_length=48 * 1024 * 1024)


_SYNC_UPLOAD_LOCK = threading.Lock()


def _sync_destination(rel_path: str) -> tuple[Path, str]:
    parts = rel_path.replace("\\", "/").split("/")
    if not 2 <= len(parts) <= 4 or not re.fullmatch(r"[\w-]+", parts[0]):
        raise ValueError("非法同步路径")
    name = parts[-1]
    if len(parts) == 2:
        legal = name in {"master_outline.json", "cover.png", "cover.webp"}
    elif not re.fullmatch(r"[\w-]+", parts[1]):
        legal = False
    elif len(parts) == 3:
        legal = bool(IMAGE_FILE.fullmatch(name) or name in {POLICY, MANIFEST, ACTIVE_EDITION, "status.json",
                                                           "story.md", "script.json"})
    else:
        legal = bool(EDITION_DIR.fullmatch(parts[2]) and (IMAGE_FILE.fullmatch(name) or ASSET_FILE.fullmatch(name)
                                                        or name in {MANIFEST, "story.md", "script.json"}))
    if not legal:
        raise ValueError("非法同步文件名")
    return assert_in_creation_workspace(plain_path(COMICS_DIR.joinpath(*parts))), "/".join(parts)


def _accept_sync_file(target: Path, raw: bytes) -> bool:
    """Return whether the public library index should be refreshed."""
    edition = bool(EDITION_DIR.fullmatch(target.parent.name))
    if target.name == ACTIVE_EDITION:
        data = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("动态卷指针必须为 JSON 对象")
        name, supplied_previous = edition_names(data)
        outline = load_json(target.parent.parent / "master_outline.json")
        meta = next((v for v in outline["volumes"] if (v.get("vol_dir") or f"vol_{int(v['volume']):02d}") ==
                     target.parent.name), None)
        if not meta:
            raise ValueError("动态卷没有对应的大纲")
        expected = int(meta.get("planned_pages", 22))
        verify_edition(target.parent / name, expected)
        if target.is_file():
            current, previous = edition_names(load_json(target))
            if current != name:
                previous = current
        else:
            previous = supplied_previous if supplied_previous and (target.parent / supplied_previous / MANIFEST).is_file() else None
        write_json(target, {"version": 1, "edition": name, "previous": previous})
        return True

    if edition and (target.parent / MANIFEST).is_file():
        if not target.is_file() or file_digest(target) != hashlib.sha256(raw).hexdigest():
            raise ValueError("已封存动态版本不可覆盖")
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    is_asset = bool(ASSET_FILE.fullmatch(target.name))
    is_image = bool(IMAGE_FILE.fullmatch(target.name) or target.name in {"cover.png", "cover.webp"})
    if is_asset and len(raw) > MAX_ASSET_BYTES:
        raise ValueError("动态素材超过上传大小限制")
    if is_image and len(raw) > 16 * 1024 * 1024:
        raise ValueError("图片文件超过 16 MiB 上传大小限制")
    if not is_asset and not is_image and len(raw) > 2 * 1024 * 1024:
        raise ValueError("元数据文件超过 2 MiB 上传大小限制")
    with NamedTemporaryFile(dir=target.parent, prefix=".upload-", suffix=target.suffix, delete=False) as out:
        temp = Path(out.name)
        out.write(raw)
    try:
        if is_asset:
            validate_asset(temp)
        elif is_image:
            validate_uploaded_image(temp)
        temp.replace(target)
        if edition and target.name == MANIFEST:
            try:
                manifest = load_json(target)
                verify_edition(target.parent, len(manifest["files"]))
            except (OSError, ValueError, KeyError, TypeError):
                target.unlink(missing_ok=True)
                raise
    finally:
        temp.unlink(missing_ok=True)
    return not edition


def _is_request_admin(request: Request) -> bool:
    header_token = request.headers.get("X-Novel-Token", "").strip()
    logged_out_hdr = request.headers.get("X-Logged-Out", "").strip() == "1"
    cookie_token = request.cookies.get("novel_token", "").strip()
    token = header_token if header_token else ("" if logged_out_hdr else cookie_token)
    if not token:
        return False
    validate = _validate_cloud_token if IS_CLOUD else validate_token_for_local
    try:
        ok, username, _ = validate(token)
        return bool(ok and username == "admin")
    except Exception:
        return False


@app.get("/api/health")
def api_health(request: Request) -> dict[str, Any]:
    healthy = is_local_db_healthy()
    base = {
        "ok": True,
        "redis_mode": redis_mgr.mode,
        "is_cloud": IS_CLOUD,
        "local_db_healthy": healthy,
        "db_mode": SYNC_STATE.get("db_mode", "cloud_primary" if IS_CLOUD else "local_primary"),
    }
    if not _is_request_admin(request):
        return base
    try:
        db_info = get_db_summary()
        healthy = True
    except Exception as exc:
        db_info = {"error": str(exc)}
        healthy = False
    base["local_db_healthy"] = healthy
    base.update(
        {
            "db_sync": dict(SYNC_STATE),
            "workspace_root": str(WORKSPACE_ROOT),
            "app_root": str(APP_ROOT),
            "db": db_info,
            "scan_errors": dict(SCAN_ERRORS),
        }
    )
    return base


@app.get("/api/sync/db-snapshot")
def api_sync_db_snapshot(request: Request) -> dict[str, Any]:
    require_admin(request)
    return export_db_snapshot()


@app.post("/api/sync/db-push")
def api_sync_db_push(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    merged = merge_db_snapshot(payload)
    return {"ok": True, "merged": merged}


@app.post("/api/sync/db-now")
def api_sync_db_now(request: Request) -> dict[str, Any]:
    require_admin(request)
    if not IS_CLOUD and is_local_db_healthy():
        from backend.comic_sync_bridge import sync_all_series_to_cloud
        try:
            if not sync_all_series_to_cloud():
                return {"ok": False, "busy": True, "error": "已有同步任务正在进行中"}
        except (OSError, ValueError, RuntimeError) as exc:
            return {"ok": False, "error": f"漫画版本尚未同步：{exc}"}
    tok = request.headers.get("X-Novel-Token", "").strip() or request.cookies.get("novel_token", "").strip()
    return sync_with_cloud(tok or None)


@app.get("/api/auth/me")
def api_auth_me(request: Request) -> dict[str, Any]:
    uname = getattr(request.state, "username", "admin")
    role = getattr(request.state, "role", "admin")
    if uname and uname != "admin":
        try:
            seed_user_default_bookshelf_once(uname)
        except Exception:
            pass
    return {
        "ok": True,
        "authenticated": True,
        "username": uname,
        "role": role,
        "is_admin": uname == "admin",
        "is_cloud": IS_CLOUD,
    }


@app.get("/api/novels/{book_id}/progress")
def api_get_novel_progress(book_id: str, request: Request) -> dict[str, Any]:
    uname = getattr(request.state, "username", "admin")
    return {"ok": True, "book_id": book_id, **get_user_novel_progress_map(uname, book_id)}


@app.get("/api/novels")
def api_novels(request: Request) -> dict[str, Any]:
    uname = getattr(request.state, "username", "admin")
    return {"ok": True, "novels": list_novels_catalog(uname)}


@app.post("/api/novels/{book_id}/bookshelf/toggle")
def api_toggle_novel_bookshelf(book_id: str, request: Request) -> dict[str, Any]:
    added = toggle_novel_bookshelf(book_id, username=getattr(request.state, "username", "admin"))
    return {"ok": True, "in_bookshelf": added}


@app.delete("/api/novels/{book_id}/bookshelf")
def api_remove_novel_bookshelf(book_id: str, request: Request) -> dict[str, Any]:
    return {"ok": True, "in_bookshelf": remove_from_novel_bookshelf(book_id, request.state.username)}


@app.post("/api/sync/upload-file")
def api_sync_upload_file(req: SyncUploadFileReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    if IS_CLOUD:
        auth_token = _read_novel_auth_token()
        req_token = request.headers.get("X-Novel-Token", "").strip()
        if not auth_token or not hmac.compare_digest(req_token.encode(), auth_token.encode()):
            raise HTTPException(status_code=401, detail="同步桥接令牌无效")

    try:
        target, clean_rel = _sync_destination(req.rel_path)
        raw_bytes = base64.b64decode(req.content_b64, validate=True)
    except (ValueError, Base64Error, PermissionError) as exc:
        raise HTTPException(status_code=400, detail="同步路径或编码无效") from exc
    try:
        with _SYNC_UPLOAD_LOCK:
            if _accept_sync_file(target, raw_bytes):
                sync_workspace_comics(force=True)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "rel_path": clean_rel, "bytes": len(raw_bytes)}


@app.get("/api/sync/status")
def api_sync_status(request: Request) -> dict[str, Any]:
    require_admin(request)
    series = list_all_series()
    return {
        "ok": True,
        "is_cloud": IS_CLOUD,
        "series_count": len(series),
        "series": [
            {
                "series_id": s["series_id"],
                "title": s["title"],
                "has_cover": s.get("has_cover", False),
                "volumes": [
                    {
                        "volume_number": v["volume_number"],
                        "completed_pages": v["completed_pages"],
                        "status": v["status"],
                    }
                    for v in s.get("volumes", [])
                ],
            }
            for s in series
        ],
    }


@app.get("/api/series")
def api_series(request: Request) -> list[dict[str, Any]]:
    return list_all_series(getattr(request.state, "username", "admin"))


@app.post("/api/series/create")
def api_create_series(req: CreateSeriesReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    try:
        outline = create_new_series(
            series_id=req.series_id,
            title=req.title,
            subtitle=req.subtitle,
            era=req.era,
            tags=req.tags,
            first_vol_title=req.first_vol_title,
            first_vol_summary=req.first_vol_summary,
            planned_pages=req.planned_pages,
            source_book_id=req.source_book_id,
            chapter_file=req.chapter_file,
            owner_username=getattr(request.state, "username", "admin"),
        )
        return {"ok": True, "series": outline}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/series/{series_id}/delete")
def api_delete_series(series_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    try:
        return delete_comic_series_safe(series_id, payload.get("confirm_title", ""))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.Error as exc:
        # Do not replay a failed destructive operation on the failover server.
        raise HTTPException(status_code=503, detail="数据库未能完成删除，原漫画目录未被移除") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail="无法将漫画目录移入回收站，请检查目录权限或文件占用") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.put("/api/series/{series_id}/thread")
def api_update_thread(series_id: str, req: ThreadUpdateReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    try:
        update_series_thread_url(series_id, req.chatgpt_thread_url)
        return {"ok": True}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/creation/open-chatgpt")
def api_open_chatgpt(request: Request) -> dict[str, Any]:
    require_admin(request)
    raise HTTPException(status_code=410, detail="浏览器创作已停用，请打开 Codex 桌面端创作")


@app.get("/api/series/{series_id}/volumes/{volume_number}")
def api_volume_pages(series_id: str, volume_number: int, request: Request, response: Response) -> dict[str, Any]:
    is_admin = getattr(request.state, "username", "") == "admin"
    data = get_volume_pages(series_id, volume_number, is_admin=is_admin)
    if not data["volume"]:
        raise HTTPException(status_code=404, detail="未找到该卷漫画")
    response.headers["Cache-Control"] = "private, no-store"
    return data


@app.post("/api/progress")
def api_save_progress(req: ProgressReq, request: Request) -> dict[str, Any]:
    if not save_reading_progress(
        req.series_id, req.volume_number, req.page_number, req.read_mode, username=request.state.username,
    ):
        raise HTTPException(status_code=404, detail="未找到该卷的漫画页，未保存进度")
    return {"ok": True}


@app.delete("/api/bookshelf/{series_id}")
def api_remove_bookshelf(series_id: str, request: Request) -> dict[str, Any]:
    return {"ok": True, "in_bookshelf": remove_from_bookshelf(series_id, request.state.username)}


@app.post("/api/bookshelf/{series_id}/toggle")
def api_toggle_bookshelf(series_id: str, request: Request) -> dict[str, Any]:
    added = toggle_bookshelf(series_id, username=getattr(request.state, "username", "admin"))
    return {"ok": True, "in_bookshelf": added}


@app.put("/api/series/{series_id}/volumes/{volume_number}/pages/{page_number}/motion")
def api_update_motion(
    series_id: str, volume_number: int, page_number: int, req: MotionUpdateReq, request: Request
) -> dict[str, Any]:
    require_admin(request)
    try:
        update_page_motion(series_id, volume_number, page_number, req.motion_config)
        return {"ok": True}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="无法写入分镜脚本，请检查工作区") from exc


def _local_creation(request: Request) -> None:
    require_admin(request)
    if IS_CLOUD:
        raise HTTPException(status_code=409, detail="云端不能启动或验收桌面创作，请在本机唐漫阁使用 Codex 桌面端")


@app.get("/api/creation/state")
def api_creation_state(request: Request, series_id: str = "changan_fox") -> dict[str, Any]:
    require_admin(request)
    try:
        return get_creation_state(series_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/creation/models")
def api_creation_models(request: Request) -> dict[str, Any]:
    _local_creation(request)
    try:
        return comic_agent.get_model_catalog()
    except (RuntimeError, OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/creation/start")
def api_creation_start(req: CreateVolumeReq, request: Request) -> dict[str, Any]:
    _local_creation(request)
    try:
        return start_volume_creation(req.series_id, req.volume_number, remake=req.remake)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/creation/reopen/{series_id}/{volume}")
def api_creation_reopen(series_id: str, volume: int, req: DraftTaskReq, request: Request) -> dict[str, Any]:
    _local_creation(request)
    try:
        return reopen_draft(series_id, volume, req.task_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/creation/cancel/{series_id}/{volume}")
def api_creation_cancel(series_id: str, volume: int, req: DraftTaskReq, request: Request) -> dict[str, Any]:
    _local_creation(request)
    try:
        return cancel_draft(series_id, volume, req.task_id)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/creation/draft/{series_id}/{volume}")
def api_creation_draft(series_id: str, volume: int, request: Request) -> dict[str, Any]:
    _local_creation(request)
    try:
        return get_review_bundle(series_id, volume)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/creation/draft/{series_id}/{volume}/{name}")
def api_creation_draft_image(series_id: str, volume: int, name: str, request: Request) -> Response:
    _local_creation(request)
    if name == "cover.png" or IMAGE_FILE.fullmatch(name) or ASSET_FILE.fullmatch(name):
        try:
            path = plain_path(get_review_draft(series_id, volume) / name)
            if path.is_file():
                return FileResponse(path, headers={"Cache-Control": "no-store"})
        except (OSError, ValueError):
            pass
    raise HTTPException(status_code=404, detail="候选页不存在")


@app.post("/api/creation/publish/{series_id}/{volume}")
def api_creation_publish(series_id: str, volume: int, req: PublishReq, request: Request) -> dict[str, Any]:
    _local_creation(request)
    try:
        return publish_reviewed_volume(series_id, volume, req.review_token)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/creation/sync")
def api_creation_sync(request: Request) -> dict[str, Any]:
    require_admin(request)
    sync_workspace_comics(force=True)
    return {"ok": True}


@app.post("/api/creation/open-workspace")
def api_open_workspace(request: Request) -> dict[str, Any]:
    _local_creation(request)
    try:
        subprocess.Popen(["explorer", str(WORKSPACE_ROOT)])
        return {"ok": True, "path": str(WORKSPACE_ROOT)}
    except OSError as exc:
        raise HTTPException(status_code=503, detail="无法打开本地工作区") from exc


@app.post("/api/creation/copy-prompt")
def api_copy_prompt(request: Request) -> dict[str, Any]:
    require_admin(request)
    raise HTTPException(status_code=410, detail="新任务直接预填到 Codex 桌面端，无需复制提示词")


@app.get("/api/notifications")
def api_notifications(request: Request) -> list[dict[str, Any]]:
    uname = getattr(request.state, "username", "admin")
    if uname != "admin":
        return []
    return list_notifications()


@app.post("/api/notifications/read-all")
def api_read_notifications(request: Request) -> dict[str, Any]:
    require_admin(request)
    mark_notifications_read()
    return {"ok": True}


@app.post("/api/notifications/{notification_id}/read")
def api_read_notification(notification_id: int, request: Request) -> dict[str, Any]:
    require_admin(request)
    if not (0 < notification_id <= 2**63 - 1) or not mark_notification_read(notification_id):
        raise HTTPException(status_code=404, detail="未找到该通知")
    return {"ok": True}


class ComicStaticFiles(StaticFiles):
    """Serve comic artwork strictly after normalizing paths and enforcing edition/policy/extension gates."""

    async def get_response(self, path: str, scope) -> Response:
        norm = posixpath.normpath("/" + path.replace("\\", "/")).lstrip("/")
        if not norm or norm == ".":
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        parts = [p for p in norm.split("/") if p]
        if not parts or any(p.startswith(".") or p == ".." for p in parts):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        ext = Path(parts[-1]).suffix.lower()
        if ext not in _COMIC_ALLOWED_EXTS:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        if not re.fullmatch(r"[\w-]+", parts[0]):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})

        base_dir = Path(self.directory).resolve()
        try:
            candidate = (base_dir / norm).resolve()
            if not candidate.is_relative_to(base_dir):
                return JSONResponse(status_code=404, content={"detail": "Not Found"})
        except OSError:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        if len(parts) == 2:
            resp = await super().get_response(norm, scope)
            if resp.status_code == 200:
                resp.headers["Cache-Control"] = "private, no-cache"
            return resp

        if not re.fullmatch(r"[\w-]+", parts[1]):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        vol_dir = base_dir / parts[0] / parts[1]

        if len(parts) >= 3 and parts[2].lower().startswith("rev_"):
            if (
                len(parts) != 4
                or not EDITION_DIR.fullmatch(parts[2])
                or not await anyio.to_thread.run_sync(edition_asset_is_public, vol_dir, parts[2], parts[3])
            ):
                return JSONResponse(status_code=404, content={"detail": "动态素材尚未发布"})
            resp = await super().get_response(norm, scope)
            if resp.status_code == 200:
                resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"
            return resp

        if len(parts) == 3:
            allowed = await anyio.to_thread.run_sync(legacy_policy_allows_file, vol_dir, parts[2])
            if not allowed:
                return JSONResponse(status_code=404, content={"detail": "漫画尚未发布"})
            resp = await super().get_response(norm, scope)
            if resp.status_code == 200:
                resp.headers["Cache-Control"] = "private, no-cache"
            return resp

        return JSONResponse(status_code=404, content={"detail": "Not Found"})


# Serve comic pages strictly from JuQingChuangZuo/comics through the normalized gate
app.mount("/comics", ComicStaticFiles(directory=str(COMICS_DIR)), name="comics")
if DESIGN_REFS_DIR.exists():
    app.mount("/design-refs", StaticFiles(directory=str(DESIGN_REFS_DIR)), name="design_refs")

FRONTEND_DIST = resolve_frontend_dist()
_SPA_INDEX_LOCK = threading.Lock()
_SPA_INDEX_CACHE: dict[str, tuple[int, Path, frozenset[str]]] = {}


def _get_spa_index(dist_dir: Path) -> tuple[Path | None, frozenset[str]]:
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
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
    _get_spa_index(FRONTEND_DIST)


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa(full_path: str):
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
            return FileResponse(str(target))
        raise HTTPException(status_code=404, detail="Not Found")

    if (
        full_path.startswith(("api/", "comics/", "design-refs/"))
        or full_path in ("api", "comics", "design-refs")
        or "." in full_path.rsplit("/", 1)[-1]
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(index_file), headers={"Cache-Control": "no-cache"})
