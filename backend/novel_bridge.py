"""Unified Auth + Novel Hub Router for Desktop EXE & Standalone FastAPI."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from html import escape
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import AliasChoices, BaseModel, Field

from backend.config import DATA_DIR, IS_CLOUD, NOVEL_DATA_DIR, NOVELS_DIR
from backend.db import (
    _ensure_default_admin,
    delete_novel_chapter_safe,
    get_conn,
    get_unified_user,
    get_user_novel_progress_map,
    is_session_revoked,
    list_novels_catalog,
    save_novel_reading_progress,
    seed_user_default_bookshelf,
    sync_novels_from_disk,
)

# Make NovelRemoteHub reusable modules importable in source run, cloud (/opt/novel_hub), & PyInstaller bundle
for _candidate_dir in (NOVEL_DATA_DIR, Path("/opt/novel_hub")):
    if _candidate_dir.exists() and str(_candidate_dir) not in sys.path:
        sys.path.insert(0, str(_candidate_dir))

import novel_manager  # type: ignore  # noqa: E402
from storage import atomic_json, atomic_write, safe_component, within  # type: ignore  # noqa: E402

router = APIRouter()
SESSION_SECONDS = 7 * 24 * 60 * 60
CLOUD_NOVEL_BASE = os.environ.get("CLOUD_NOVEL_URL", "https://scientificexploration.art/novel")


def _auth_secret() -> str:
    shared_key = NOVEL_DATA_DIR / "auth_token"
    if shared_key.exists():
        value = shared_key.read_text(encoding="utf-8").strip()
        if value:
            return value
    if not IS_CLOUD:
        config = NOVEL_DATA_DIR / ".bridge-config.json"
        if config.exists():
            try:
                token = str(json.loads(config.read_text(encoding="utf-8")).get("token") or "").strip()
                if token:
                    return token
            except (ValueError, OSError):
                pass
    tf = DATA_DIR / "auth_token"
    try:
        with tf.open("x", encoding="utf-8") as stream:
            stream.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    return tf.read_text(encoding="utf-8").strip()


def _fallback_admin_password() -> str:
    env_pwd = os.environ.get("NOVEL_HUB_PASSWORD", "").strip()
    if env_pwd:
        return env_pwd
    for base in (NOVEL_DATA_DIR, DATA_DIR):
        pf = base / "access_password"
        if pf.exists():
            val = pf.read_text(encoding="utf-8").strip()
            if val:
                return val
    # A fresh installation must not share a published bootstrap password.
    initial = DATA_DIR / "access_password"
    password = secrets.token_urlsafe(24)
    try:
        fd = os.open(initial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        value = initial.read_text(encoding="utf-8").strip()
        if not value:
            raise RuntimeError("初始密码文件为空，请由管理员配置 NOVEL_HUB_PASSWORD")
        return value
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(password + "\n")
    return password


def hash_password(password: str, salt: Optional[str] = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return f"pbkdf2_sha256${salt}${h}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        if not stored_hash or not isinstance(stored_hash, str):
            return False
        algo, salt, h = stored_hash.split("$")
        if algo != "pbkdf2_sha256":
            return False
        computed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
        return hmac.compare_digest(h, computed)
    except Exception:
        return False


def _sync_auth_users_json() -> None:
    """Keep NOVEL_DATA_DIR/auth_users.json synchronized if directory exists cleanly."""
    if not NOVEL_DATA_DIR.exists():
        return
    try:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
            users = {}
            for r in rows:
                if not r["password_hash"]:
                    continue
                entry = {
                    "password_hash": r["password_hash"],
                    "role": r["role"],
                    "session_version": int(r["session_version"] or 0),
                    "created_at": r["created_at"] or time.time(),
                }
                if r["created_by"]:
                    entry["created_by"] = r["created_by"]
                if r["updated_at"] is not None:
                    entry["updated_at"] = r["updated_at"]
                users[r["username"]] = entry
            if users:
                atomic_json(str(NOVEL_DATA_DIR / "auth_users.json"), {"users": users})
        finally:
            conn.close()
    except Exception:
        pass


def decode_session_username(value: str) -> str:
    if not value.startswith("~"):
        return value
    try:
        return base64.urlsafe_b64decode(value[1:] + "=" * (-len(value[1:]) % 4)).decode("utf-8")
    except ValueError:
        return ""


def issue_unified_session(username: str) -> dict[str, Any]:
    conn = get_conn()
    try:
        _ensure_default_admin(conn)
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        version = int(row["session_version"] or 0) if row else 0
        role = "admin" if username == "admin" else "reader"
    finally:
        conn.close()

    expires_at = int(time.time()) + SESSION_SECONDS
    username_field = username if username.isascii() else "~" + base64.urlsafe_b64encode(username.encode()).decode().rstrip("=")
    payload = f"session.{expires_at}.{username_field}.v{version}~{secrets.token_urlsafe(24)}"
    secret = _auth_secret()
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return {
        "ok": True,
        "token": f"{payload}.{sig}",
        "username": username,
        "role": role,
        "expires_at": expires_at,
        "expires_in": SESSION_SECONDS,
    }


def validate_token_for_local(token: str) -> tuple[bool, str, str]:
    secret = _auth_secret()
    if not token or len(token) > 1024:
        return False, "", "reader"
    if hmac.compare_digest(token.encode(), secret.encode()):
        return True, "admin", "admin"
    parts = token.split(".")
    if len(parts) not in (4, 5) or parts[0] != "session":
        return False, "", "reader"
    try:
        if int(parts[1]) <= time.time():
            return False, "", "reader"
    except ValueError:
        return False, "", "reader"
    payload = ".".join(parts[:-1])
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(parts[-1].encode(), expected.encode()):
        return False, "", "reader"

    username = "admin" if len(parts) == 4 else decode_session_username(parts[2])
    nonce = None if len(parts) == 4 else parts[3]
    user = get_unified_user(username)
    if not user:
        return False, "", "reader"
    ver = 0
    if nonce and re.match(r"^v\d+~", nonce):
        ver = int(nonce[1:].split("~", 1)[0])
    if ver != int(user.get("session_version", 0) or 0):
        return False, "", "reader"
    if is_session_revoked(token):
        return False, "", "reader"
    return True, username, user.get("role", "admin" if username == "admin" else "reader")


def ensure_local_admin_password_initialized() -> None:
    conn = get_conn()
    try:
        _ensure_default_admin(conn)
        admin = conn.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
        if admin and not admin["password_hash"]:
            pwd = _fallback_admin_password()
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE username = 'admin'",
                (hash_password(pwd),),
            )
        conn.commit()
    finally:
        conn.close()


class LoginReq(BaseModel):
    username: str = "admin"
    password: str = ""


class ChangePasswordReq(BaseModel):
    old_password: str = ""
    new_password: str = ""


class RegisterUserReq(BaseModel):
    username: str
    password: str


class CreateBookReq(BaseModel):
    title: str
    author: str = "作者"
    genre: str = "科幻修真 / 网文"
    novel_type: str = "million_long"
    description: str = ""


class SaveChapterReq(BaseModel):
    book: str
    file: str
    content: str
    volume: str = "第一卷"


class SaveSettingReq(BaseModel):
    book: str
    file: str
    content: str


class TomatoFixReq(BaseModel):
    book: str = ""
    file: str = ""
    content: str = ""
    wrong_word: Optional[str] = None
    correct_word: Optional[str] = None
    save: bool = False


def require_admin(request: Request) -> None:
    if getattr(request.state, "username", "") != "admin":
        raise HTTPException(status_code=403, detail="权限不足：仅管理员 admin 可使用创作与管理功能，当前账号仅限阅读")


@router.post("/auth/login")
def api_auth_login(req: LoginReq) -> Response:
    ensure_local_admin_password_initialized()
    username = (req.username or "admin").strip() or "admin"
    pwd = req.password or ""
    user = get_unified_user(username)

    authenticated = False
    if user and user.get("password_hash") and verify_password(pwd, user["password_hash"]):
        authenticated = True
    elif username == "admin" and (not user or user.get("updated_at") is None):
        fallback = _fallback_admin_password()
        if hmac.compare_digest(pwd.encode(), fallback.encode()):
            authenticated = True

    if not authenticated:
        return JSONResponse(status_code=401, content={"ok": False, "error": "账号或密码错误"})

    session = issue_unified_session(username)
    resp = JSONResponse(content=session)
    resp.set_cookie("novel_token", session["token"], path="/", max_age=SESSION_SECONDS, samesite="lax")
    resp.delete_cookie("tmg_logged_out", path="/")
    return resp


@router.post("/auth/logout")
def api_auth_logout(request: Request) -> Response:
    token = request.headers.get("X-Novel-Token", "").strip() or request.cookies.get("novel_token", "").strip()
    if token and token.startswith("session."):
        try:
            parts = token.split(".")
            exp = int(parts[1])
            uname = decode_session_username(parts[2]) if len(parts) == 5 else "admin"
            thash = hashlib.sha256(token.encode()).hexdigest()
            conn = get_conn()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO revoked_sessions(token_hash, username, expires_at, revoked_at) VALUES (?, ?, ?, ?)",
                    (thash, uname, exp, time.time()),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass
    resp = JSONResponse(content={"ok": True, "message": "已安全退出登录"})
    resp.delete_cookie("novel_token", path="/")
    resp.set_cookie("tmg_logged_out", "1", path="/", max_age=SESSION_SECONDS, samesite="lax")
    return resp


@router.post("/auth/change_password")
def api_auth_change_password(req: ChangePasswordReq, request: Request) -> dict[str, Any]:
    ensure_local_admin_password_initialized()
    uname = getattr(request.state, "username", "admin")
    if not req.new_password or len(req.new_password) < 4:
        raise HTTPException(status_code=400, detail="新密码至少需要 4 位字符")
    user = get_unified_user(uname)
    if not user:
        raise HTTPException(status_code=404, detail="当前账号不存在")

    ok_old = bool(user.get("password_hash") and verify_password(req.old_password, user["password_hash"]))
    if not ok_old and uname == "admin" and user.get("updated_at") is None:
        ok_old = hmac.compare_digest(req.old_password.encode(), _fallback_admin_password().encode())
    if not ok_old:
        raise HTTPException(status_code=400, detail="原密码不正确")

    new_ver = int(user.get("session_version", 0) or 0) + 1
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ?, session_version = ? WHERE username = ?",
            (hash_password(req.new_password), time.time(), new_ver, uname),
        )
        conn.commit()
    finally:
        conn.close()
    _sync_auth_users_json()
    return {"ok": True, "message": "密码已修改，请使用新密码重新登录"}


@router.post("/auth/register")
def api_auth_public_register(req: RegisterUserReq) -> Response:
    uname = (req.username or "").strip()
    if len(uname) < 2 or len(uname) > 32 or not re.match(r"^[a-zA-Z0-9_\u4e00-\u9fa5]+$", uname):
        raise HTTPException(status_code=400, detail="用户名需为 2-32 位中文、字母、数字或下划线")
    if uname.lower() == "admin":
        raise HTTPException(status_code=400, detail="保留用户名不可注册")
    if not req.password or len(req.password) < 4:
        raise HTTPException(status_code=400, detail="密码至少需要 4 位字符")

    now = time.time()
    conn = get_conn()
    try:
        cursor = conn.execute(
            """
            INSERT INTO users(username, password_hash, role, session_version, created_by, created_at)
            VALUES (?, ?, 'reader', 0, 'self_register', ?)
            ON CONFLICT(username) DO NOTHING
            """,
            (uname, hash_password(req.password), now),
        )
        if cursor.rowcount != 1:
            raise HTTPException(status_code=409, detail="账号已存在，请直接登录或更换用户名")
        conn.commit()
    finally:
        conn.close()
    seed_user_default_bookshelf(uname)
    _sync_auth_users_json()
    session = issue_unified_session(uname)
    resp = JSONResponse(content=session)
    resp.set_cookie("novel_token", session["token"], path="/", max_age=SESSION_SECONDS, samesite="lax")
    resp.delete_cookie("tmg_logged_out", path="/")
    return resp


@router.post("/auth/register_user")
def api_auth_register(req: RegisterUserReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    actor = getattr(request.state, "username", "admin")
    uname = req.username.strip()
    if len(uname) < 2 or len(uname) > 32 or not re.match(r"^[a-zA-Z0-9_\u4e00-\u9fa5]+$", uname):
        raise HTTPException(status_code=400, detail="用户名需为 2-32 位中文、字母、数字或下划线")
    if uname.lower() == "admin":
        raise HTTPException(status_code=400, detail="保留用户名不可注册")
    if len(req.password) < 4:
        raise HTTPException(status_code=400, detail="密码至少需要 4 位字符")
    if get_unified_user(uname):
        raise HTTPException(status_code=400, detail=f"账号「{uname}」已存在")

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO users(username, password_hash, role, session_version, created_by, created_at)
            VALUES (?, ?, 'reader', 0, ?, ?)
            """,
            (uname, hash_password(req.password), actor, time.time()),
        )
        conn.commit()
    finally:
        conn.close()
    seed_user_default_bookshelf(uname)
    _sync_auth_users_json()
    return {"ok": True, "user": {"username": uname, "role": "reader"}}


@router.get("/auth/users")
def api_auth_users(request: Request) -> dict[str, Any]:
    require_admin(request)
    conn = get_conn()
    try:
        rows = conn.execute("SELECT username, role, created_at FROM users ORDER BY created_at ASC").fetchall()
        return {"ok": True, "users": [dict(r) for r in rows]}
    finally:
        conn.close()


# ---- Unified Novel Hub Endpoints (Local EXE uses D:\小说 + unified_hub.db directly) ----


@router.get("/novel/books")
def api_novel_books(request: Request) -> dict[str, Any]:
    sync_novels_from_disk()
    uname = getattr(request.state, "username", "admin")
    books = novel_manager.list_books(str(NOVELS_DIR))
    catalog = {n["book_id"]: n for n in list_novels_catalog(uname)}
    for b in books:
        bid = b.get("id") or b.get("title")
        if bid in catalog:
            b["linked_comics"] = catalog[bid].get("linked_comics", [])
            b["in_bookshelf"] = catalog[bid].get("in_bookshelf", True)
            b["last_read_chapter"] = catalog[bid].get("last_read_chapter", "")
            b["last_read_percent"] = catalog[bid].get("last_read_percent", 0)
            b["last_char_offset"] = catalog[bid].get("last_char_offset", 0)
            b["last_scroll_ratio"] = catalog[bid].get("last_scroll_ratio", 0.0)
            b["chapter_progress_map"] = catalog[bid].get("chapter_progress_map", {})
            b["chapter_comic_map"] = catalog[bid].get("chapter_comic_map", {})
        else:
            b["linked_comics"] = []
            b["in_bookshelf"] = True
            b["last_read_chapter"] = ""
            b["last_read_percent"] = 0
            b["last_char_offset"] = 0
            b["last_scroll_ratio"] = 0.0
            b["chapter_progress_map"] = {}
            b["chapter_comic_map"] = {}
    return {"ok": True, "books": books}


@router.post("/novel/books/create")
def api_novel_create_book(req: CreateBookReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    title = safe_component(req.title.strip())
    bdir = within(str(NOVELS_DIR), title)
    if os.path.exists(bdir):
        raise HTTPException(status_code=400, detail=f"作品《{title}》已存在")
    os.makedirs(within(bdir, "00_设定集"), exist_ok=True)
    os.makedirs(within(bdir, "01_正文", "第一卷"), exist_ok=True)
    meta = {
        "title": title,
        "author": req.author.strip() or "作者",
        "genre": req.genre.strip() or "科幻修真 / 网文",
        "novel_type": req.novel_type.strip() or "million_long",
        "description": req.description.strip(),
    }
    atomic_json(within(bdir, "00_设定集", "book.json"), meta)
    atomic_write(
        within(bdir, "00_设定集", "01_核心设定.md"),
        f"# 《{title}》世界观与大纲设定\n\n- 题材：{meta['genre']}\n- 简介：{meta['description'] or '待补充'}\n",
    )
    sync_novels_from_disk()
    conn = get_conn()
    try:
        conn.execute("DELETE FROM deleted_tombstones WHERE entity_type = 'novel' AND entity_id = ?", (title,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "book_id": title, "meta": meta}


def _novel_book_path(book: str) -> tuple[str, str]:
    try:
        return novel_manager.get_book_path(book, str(NOVELS_DIR))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="本端暂无该小说的正文") from None


@router.get("/novel/chapters")
def api_novel_chapters(book: str, request: Request) -> dict[str, Any]:
    bpath, btitle = _novel_book_path(book)
    files = novel_manager.chapter_files(bpath)
    uname = getattr(request.state, "username", "admin")
    cat = {n["book_id"]: n for n in list_novels_catalog(uname)}.get(book, {})
    comic_map = cat.get("chapter_comic_map", {})
    prog_info = get_user_novel_progress_map(uname, book)
    prog_map = prog_info.get("chapters", {})
    last_read_file = prog_info.get("last_read_chapter") or cat.get("last_read_chapter", "")
    volumes_map: dict[str, list[dict[str, Any]]] = {}
    flat: list[dict[str, Any]] = []
    seen: set[str] = set()
    for fpath in files:
        p = Path(fpath)
        if p.name in seen:
            continue
        seen.add(p.name)
        vol = p.parent.name if p.parent.name != "01_正文" else "第一卷"
        try:
            chars = len(p.read_text(encoding="utf-8", errors="ignore").strip())
        except Exception:
            chars = 0
        title = p.stem.replace("_", " ")
        cp = prog_map.get(p.name) or {}
        item = {
            "filename": p.name,
            "title": title,
            "volume": vol,
            "char_count": chars,
            "read_percent": int(cp.get("read_percent") or 0),
            "char_offset": int(cp.get("char_offset") or 0),
            "scroll_ratio": float(cp.get("scroll_ratio") or 0.0),
            "is_last_read": bool(last_read_file and last_read_file == p.name),
            "comic_map": comic_map.get(p.name) or comic_map.get(p.stem) or None,
        }
        flat.append(item)
        volumes_map.setdefault(vol, []).append(item)
    volumes = [{"volume": k, "chapters": v} for k, v in volumes_map.items()]
    return {
        "ok": True,
        "book_title": btitle,
        "chapters": flat,
        "volumes": volumes,
        "last_read_chapter": last_read_file,
        "last_read_percent": int(prog_info.get("last_read_percent") or 0),
        "last_char_offset": int(prog_info.get("last_char_offset") or 0),
        "last_scroll_ratio": float(prog_info.get("last_scroll_ratio") or 0.0),
        "chapter_progress_map": prog_map,
    }


class NovelProgressReq(BaseModel):
    book_id: str = Field(min_length=1, validation_alias=AliasChoices("book_id", "book"))
    chapter_file: str = Field(min_length=1, validation_alias=AliasChoices("chapter_file", "file"))
    read_percent: int = Field(default=0, ge=0, le=100)
    char_offset: int = Field(default=0, ge=0, le=2147483647)
    scroll_ratio: float = Field(default=0, ge=0, le=1)


@router.post("/novel/progress")
@router.post("/novels/progress")
def api_novel_progress(payload: NovelProgressReq, request: Request) -> dict[str, Any]:
    if not save_novel_reading_progress(
        payload.book_id,
        payload.chapter_file,
        read_percent=payload.read_percent,
        char_offset=payload.char_offset,
        scroll_ratio=payload.scroll_ratio,
        username=request.state.username,
    ):
        raise HTTPException(status_code=404, detail="章节不存在")
    return {"ok": True}


@router.get("/novel/chapter")
def api_novel_chapter(book: str, file: str, request: Request) -> dict[str, Any]:
    fname = safe_component(file)
    try:
        content = novel_manager.read_chapter(book, fname, str(NOVELS_DIR))
    except FileNotFoundError:
        bpath, _ = _novel_book_path(book)
        matches = [p for p in novel_manager.chapter_files(bpath) if Path(p).name == fname]
        if not matches:
            raise HTTPException(status_code=404, detail=f"未找到章节：{fname}")
        content = Path(matches[0]).read_text(encoding="utf-8", errors="ignore")
    cleaned = novel_manager.clean_for_tomato(content, fname)
    audit = novel_manager.audit_for_tomato(cleaned) if request.state.username == "admin" else None
    return {"ok": True, "filename": fname, "title": cleaned["title"], "content": content, "audit": audit}


@router.post("/novel/save_chapter")
def api_novel_save_chapter(req: SaveChapterReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = safe_component(req.file)
    vol = safe_component((req.volume or "第一卷").strip() or "第一卷")
    bpath, _ = novel_manager.get_book_path(req.book, str(NOVELS_DIR))
    candidates = [p for p in novel_manager.chapter_files(bpath) if os.path.basename(p) == fname]
    target = candidates[0] if candidates else within(bpath, "01_正文", vol, fname)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    atomic_write(target, req.content)
    sync_novels_from_disk()
    cleaned = novel_manager.clean_for_tomato(req.content, fname)
    audit = novel_manager.audit_for_tomato(cleaned)
    return {"ok": True, "filename": fname, "audit": audit}


@router.get("/novel/settings")
def api_novel_settings(book: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    bpath, _ = novel_manager.get_book_path(book, str(NOVELS_DIR))
    sdir = Path(bpath) / "00_设定集"
    docs = []
    if sdir.exists():
        for f in sorted(sdir.glob("*.md")):
            docs.append({"filename": f.name, "title": f.stem, "size": f.stat().st_size})
    return {"ok": True, "settings": docs}


@router.get("/novel/setting")
def api_novel_setting(book: str, file: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = safe_component(file)
    bpath, _ = novel_manager.get_book_path(book, str(NOVELS_DIR))
    target = Path(within(bpath, "00_设定集", fname))
    if not target.exists():
        raise HTTPException(status_code=404, detail="设定文档不存在")
    return {"ok": True, "filename": fname, "content": target.read_text(encoding="utf-8", errors="ignore")}


@router.post("/novel/save_setting")
def api_novel_save_setting(req: SaveSettingReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = safe_component(req.file)
    bpath, _ = novel_manager.get_book_path(req.book, str(NOVELS_DIR))
    target = within(bpath, "00_设定集", fname)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    atomic_write(target, req.content)
    return {"ok": True, "filename": fname}


@router.get("/novel/tomato_clean")
def api_novel_tomato_clean(book: str, file: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    fname = safe_component(file)
    raw = novel_manager.read_chapter(book, fname, str(NOVELS_DIR))
    cleaned = novel_manager.clean_for_tomato(raw, fname)
    audit = novel_manager.audit_for_tomato(cleaned)
    return {"ok": True, "filename": fname, **cleaned, "audit": audit}


@router.post("/novel/tomato_autofix")
def api_novel_tomato_autofix(req: TomatoFixReq, request: Request) -> dict[str, Any]:
    require_admin(request)
    raw = req.content
    if not raw and req.book and req.file:
        raw = novel_manager.read_chapter(req.book, safe_component(req.file), str(NOVELS_DIR))
    cleaned = novel_manager.clean_for_tomato(raw, req.file)
    if req.wrong_word:
        fixed = cleaned["content"].replace(req.wrong_word, req.correct_word or "")
        replaced = cleaned["content"].count(req.wrong_word)
    else:
        res = novel_manager.auto_fix_tomato_content(cleaned["content"])
        fixed = res["fixed_content"]
        replaced = res["replaced_count"]
    new_cleaned = novel_manager.clean_for_tomato(fixed, req.file)
    audit = novel_manager.audit_for_tomato(new_cleaned)
    if req.save and req.book and req.file:
        api_novel_save_chapter(SaveChapterReq(book=req.book, file=req.file, content=fixed), request)
    return {"ok": True, "replaced_count": replaced, **new_cleaned, "audit": audit}


@router.get("/novel/cover")
def api_novel_cover(book: str) -> Response:
    try:
        bpath, btitle = novel_manager.get_book_path(book, str(NOVELS_DIR))
    except FileNotFoundError:
        with closing(get_conn()) as conn:
            row = conn.execute("SELECT title FROM novels WHERE book_id=?", (book,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到小说") from None
        btitle = row["title"] or book
    else:
        sdir = Path(bpath) / "00_设定集"
        for ext in ("png", "webp", "jpg", "jpeg"):
            cand = sdir / f"cover.{ext}"
            try:
                content = cand.read_bytes()
            except FileNotFoundError:
                continue
            if len(content) > 200:
                mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
                return Response(content=content, media_type=mime)
    # Dark obsidian + Tang-gold SVG cover matching unified platform aesthetic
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
  <text x="180" y="405" font-size="11" fill="#b89f78" text-anchor="middle" letter-spacing="3">TANGMANGE × NOVEL HUB</text>
</svg>"""
    return Response(content=svg.encode("utf-8"), media_type="image/svg+xml")


@router.get("/novel/app_settings")
def api_novel_get_app_settings(request: Request) -> dict[str, Any]:
    require_admin(request)
    cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
    settings = novel_manager.get_user_settings(cfg_dir)
    masked = {**settings, "deepseek_api_key": "********" if settings.get("deepseek_api_key") else ""}
    return {"ok": True, "settings": masked}


@router.post("/novel/app_settings")
def api_novel_save_app_settings(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
    current = novel_manager.get_user_settings(cfg_dir)
    merged = {**current, **payload}
    if payload.get("deepseek_api_key") == "********":
        merged["deepseek_api_key"] = current.get("deepseek_api_key", "")
    saved = novel_manager.save_user_settings(merged, cfg_dir)
    masked = {**saved, "deepseek_api_key": "********" if saved.get("deepseek_api_key") else ""}
    return {"ok": True, "settings": masked}


@router.post("/novel/test_deepseek")
def api_novel_test_deepseek(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    import deepseek_client  # type: ignore

    cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
    api_key = str(payload.get("api_key") or "").strip()
    if payload.get("use_saved_key") or api_key == "********" or not api_key:
        api_key = novel_manager.get_user_settings(cfg_dir).get("deepseek_api_key", "")
    base_url = str(payload.get("base_url") or "").strip()
    ok, msg = deepseek_client.test_api_key(api_key, base_url)
    return {"ok": ok, "message": msg}


@router.post("/novel/book_meta")
def api_novel_book_meta(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    book_id = payload.get("book_id")
    if not book_id:
        raise HTTPException(status_code=400, detail="缺少作品编号")
    meta_update = {}
    for k in ("title", "genre", "description", "author", "tags", "novel_type", "scale_type"):
        if k in payload:
            meta_update[k] = payload[k]
    save_res = novel_manager.save_book_meta(book_id, meta_update, str(NOVELS_DIR), rename=False)
    target_id = save_res.get("book_id", book_id)
    if payload.get("cover_base64"):
        novel_manager.save_book_cover(target_id, payload["cover_base64"], root_dir=str(NOVELS_DIR))
    sync_novels_from_disk()
    return {"ok": True, "book_id": target_id, "meta": save_res.get("meta", {})}


@router.post("/novel/delete_book")
def api_novel_delete_book(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    book_id = payload.get("book_id")
    confirm_title = str(payload.get("confirm_title") or "").strip()
    if not book_id:
        raise HTTPException(status_code=400, detail="缺少作品编号")
    _, btitle = novel_manager.get_book_path(book_id, str(NOVELS_DIR))
    clean_confirm = re.sub(r"^[《【\s]+|[》】\s]+$", "", confirm_title)
    clean_btitle = re.sub(r"^[《【\s]+|[》】\s]+$", "", btitle)
    clean_id = re.sub(r"^[《【\s]+|[》】\s]+$", "", book_id)
    if clean_confirm != clean_btitle and clean_confirm != clean_id:
        raise HTTPException(status_code=400, detail=f"确认失败：请输入完整书名「{btitle}」")
    del_res = novel_manager.delete_book_safe(book_id, str(NOVELS_DIR))
    conn = get_conn()
    try:
        conn.execute("DELETE FROM novels WHERE book_id = ?", (book_id,))
        conn.execute(
            "INSERT OR REPLACE INTO deleted_tombstones(entity_type, entity_id, deleted_at) VALUES ('novel', ?, ?)",
            (book_id, time.time()),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "result": del_res, "message": f"作品《{btitle}》已安全移入回收站"}


@router.post("/novel/delete_chapter")
def api_novel_delete_chapter(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    book_id = str(payload.get("book_id") or payload.get("book") or "").strip()
    fname = safe_component(str(payload.get("file") or ""))
    if not book_id or not fname:
        raise HTTPException(status_code=400, detail="缺少作品编号或章节文件名")
    try:
        res = delete_novel_chapter_safe(book_id, fname)
        sync_novels_from_disk()
        return res
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/novel/export_tomato_zip")
def api_novel_export_tomato_zip(book: str, request: Request) -> Response:
    require_admin(request)
    zip_bytes, zip_name = novel_manager.export_tomato_zip(book, str(NOVELS_DIR))
    encoded = urllib.parse.quote(zip_name)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{encoded}"; filename*=UTF-8\'\'{encoded}'},
    )


@router.get("/novel/chapter_extras")
def api_novel_chapter_extras(book: str, file: str) -> dict[str, Any]:
    fname = safe_component(file)
    return {"ok": True, **novel_manager.get_chapter_extras(book, fname, str(NOVELS_DIR))}


@router.post("/novel/save_chapter_notes")
def api_novel_save_chapter_notes(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    require_admin(request)
    book = payload.get("book") or ""
    fname = safe_component(payload.get("file") or "")
    bpath, _ = novel_manager.get_book_path(book, str(NOVELS_DIR))
    extras = novel_manager.get_chapter_extras(book, fname, str(NOVELS_DIR))
    meta = dict(extras.get("meta") or {})
    note = str(payload.get("author_note") or "")
    comments = payload.get("chapter_comments") or []
    meta.update(chapter_filename=fname, chapter_code=extras["chap_dir"], author_note=note, chapter_comments=comments)
    directory = within(bpath, "02_插图", extras["chap_dir"])
    atomic_write(os.path.join(directory, "作者有话说.md"), note)
    atomic_write(os.path.join(directory, "章节评论.md"), "\n\n".join(str(c) for c in comments))
    atomic_json(os.path.join(directory, "meta.json"), meta)
    return {"ok": True, "meta": meta}


@router.get("/novel/illustration")
def api_novel_illustration(book: str, file: str, name: str) -> Response:
    fname = safe_component(file)
    img_name = safe_component(name)
    bpath, _ = novel_manager.get_book_path(book, str(NOVELS_DIR))
    extras = novel_manager.get_chapter_extras(book, fname, str(NOVELS_DIR))
    target = Path(within(bpath, "02_插图", extras["chap_dir"], img_name))
    if not target.exists():
        raise HTTPException(status_code=404, detail="插画文件不存在")
    mime = "image/jpeg" if target.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return Response(content=target.read_bytes(), media_type=mime)


@router.get("/novel/outline_check")
def api_novel_outline_check(book: str, request: Request, count: int = 1) -> dict[str, Any]:
    require_admin(request)
    import auto_writer  # type: ignore

    bpath, _ = novel_manager.get_book_path(book, str(NOVELS_DIR))
    c_files = novel_manager.chapter_files(bpath)
    current_max = 0
    for cf in c_files:
        m = re.search(r"第(\d+)章", Path(cf).name)
        if m:
            current_max = max(current_max, int(m.group(1)))
    start_chap = current_max + 1
    check = auto_writer.inspect_book_outlines(bpath, start_chap, novel_manager.validate_chapter_count(count))
    check.update(book_id=book, start_chapter=start_chap, current_max=current_max, target_count=count)
    return {"ok": True, "check": check}


@router.get("/novel/fanqie_publish_package")
def api_novel_fanqie_package(book: str, file: str, request: Request) -> dict[str, Any]:
    require_admin(request)
    return {"ok": True, **novel_manager.get_fanqie_publish_payload(book, safe_component(file), str(NOVELS_DIR))}


def _cloud_bridge_cfg() -> dict[str, str]:
    """Read NovelRemoteHub .bridge-config.json (token + server_url) when running locally."""
    candidates = [
        NOVEL_DATA_DIR / ".bridge-config.json",
        Path(r"D:\RuanJian\NovelRemoteHub\.bridge-config.json"),
    ]
    for cfg_path in candidates:
        if cfg_path.exists():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                return {
                    "token": str(data.get("token") or "").strip(),
                    "server_url": str(data.get("server_url") or CLOUD_NOVEL_BASE).strip().rstrip("/"),
                }
            except Exception:
                pass
    return {"token": "", "server_url": CLOUD_NOVEL_BASE.rstrip("/")}


_LOCAL_ENGINES_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


def _discover_local_engines(force_refresh: bool = False) -> Optional[dict[str, Any]]:
    """Discover live local desktop Antigravity / Codex / DeepSeek models and efforts directly."""
    if IS_CLOUD:
        return None
    now = time.time()
    if not force_refresh and _LOCAL_ENGINES_CACHE["data"] and (now - float(_LOCAL_ENGINES_CACHE["ts"])) < 30.0:
        return _LOCAL_ENGINES_CACHE["data"]
    try:
        import deepseek_client  # type: ignore
        import desktop_agents  # type: ignore

        catalog = desktop_agents.catalog()
        engines = list(catalog.get("engines") or [])
        cfg_dir = str(NOVEL_DATA_DIR if NOVEL_DATA_DIR.exists() else DATA_DIR)
        try:
            ds = deepseek_client.discover(cfg_dir)
            if ds and ds.get("available"):
                engines = [e for e in engines if e.get("id") != "deepseek"] + [ds]
        except Exception:
            pass
        result = {
            "engines": engines,
            "updated_at": catalog.get("updated_at") or now,
            "stale": False,
            "source": "local_desktop",
        }
        _LOCAL_ENGINES_CACHE["ts"] = now
        _LOCAL_ENGINES_CACHE["data"] = result
        return result
    except Exception:
        return None


@router.get("/novel/engines")
def api_novel_local_engines(request: Request) -> dict[str, Any]:
    """Return live local desktop engine/model catalog for EXE."""
    require_admin(request)
    local = _discover_local_engines()
    if local and local.get("engines"):
        return local
    cfg = _cloud_bridge_cfg()
    headers = {"Accept": "application/json"}
    if cfg.get("token"):
        headers["X-Novel-Token"] = cfg["token"]
    req = urllib.request.Request(f"{cfg['server_url']}/api/engines", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {"engines": [], "error": str(exc), "stale": True}


@router.get("/novel/cloud/{subpath:path}")
@router.post("/novel/cloud/{subpath:path}")
async def api_novel_cloud_proxy(subpath: str, request: Request) -> Response:
    """Relay AI task / engine / auto-writer / fanqie calls with local live discovery + shared bridge auth."""
    require_admin(request)
    allowed_prefixes = (
        "status",
        "engines",
        "refresh_agents",
        "active_tasks",
        "task_status",
        "auto_write_status",
        "dispatch_task",
        "cancel_task",
        "trigger_auto_write",
        "request_sync",
        "app_settings",
        "test_deepseek",
        "fanqie_books",
        "fanqie_publish_list",
        "fanqie_publisher.user.js",
        "novel_synopsis",
    )
    if not any(subpath.startswith(p) for p in allowed_prefixes):
        raise HTTPException(status_code=403, detail="禁止代理非授权路径")

    # On desktop EXE, serve live local Antigravity/Codex/DeepSeek discovery directly for instant accurate models/efforts
    if not IS_CLOUD and subpath == "engines" and request.method == "GET":
        local_cat = _discover_local_engines()
        if local_cat and any(e.get("models") for e in local_cat.get("engines", [])):
            return JSONResponse(content=local_cat)
    if not IS_CLOUD and subpath == "refresh_agents" and request.method == "POST":
        _discover_local_engines(force_refresh=True)

    cfg = _cloud_bridge_cfg()
    qs = request.url.query
    base_url = cfg["server_url"] or CLOUD_NOVEL_BASE.rstrip("/")
    target = f"{base_url}/api/{subpath}" + (f"?{qs}" if qs else "")
    headers = {"Accept": "application/json, text/javascript, */*"}
    token = (
        request.headers.get("X-Novel-Token")
        or request.cookies.get("novel_token")
        or cfg.get("token")
    )
    if not token and NOVEL_DATA_DIR.exists():
        tf = NOVEL_DATA_DIR / "auth_token"
        if tf.exists():
            token = tf.read_text(encoding="utf-8").strip()
    if token:
        headers["X-Novel-Token"] = token

    body_bytes = await request.body() if request.method == "POST" else None
    if body_bytes is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(target, data=body_bytes, headers=headers, method=request.method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            ctype = resp.headers.get("Content-Type") or "application/json"
            return Response(content=resp.read(), status_code=resp.status, media_type=ctype.split(";")[0])
    except urllib.error.HTTPError as exc:
        if not IS_CLOUD and subpath == "engines":
            local_cat = _discover_local_engines()
            if local_cat:
                return JSONResponse(content=local_cat)
        return Response(content=exc.read(), status_code=exc.code, media_type="application/json")
    except Exception as exc:
        if not IS_CLOUD and subpath == "engines":
            local_cat = _discover_local_engines()
            if local_cat:
                return JSONResponse(content=local_cat)
        return JSONResponse(status_code=503, content={"ok": False, "offline": True, "error": str(exc)})
