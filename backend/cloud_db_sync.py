"""Bidirectional Local <-> Cloud SQLite DB Sync & Automatic Cloud DB Failover."""
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from backend.comic_publication import EDITION_DIR
from backend.config import DB_PATH, IS_CLOUD, NOVEL_DATA_DIR
from backend.db import _DB_LOCK, _ensure_default_admin, get_conn, init_db
from backend.redis_mgr import redis_mgr

CLOUD_BASE_URL = os.environ.get("CLOUD_HUB_ORIGIN", "https://scientificexploration.art").rstrip("/")
_SYNC_STOP = threading.Event()
_SYNC_THREAD: Optional[threading.Thread] = None

SYNC_STATE: dict[str, Any] = {
    "db_mode": "cloud_primary" if IS_CLOUD else "local_primary",
    "last_sync_at": 0.0,
    "last_sync_ok": False,
    "last_error": "",
}


def _read_bridge_token() -> str:
    for p in (NOVEL_DATA_DIR / "auth_token", DB_PATH.parent / "auth_token"):
        if p.exists():
            val = p.read_text(encoding="utf-8").strip()
            if val:
                return val
    for cfg_path in (NOVEL_DATA_DIR / ".bridge-config.json", Path(r"D:\RuanJian\NovelRemoteHub\.bridge-config.json")):
        if cfg_path.exists():
            try:
                tok = str(json.loads(cfg_path.read_text(encoding="utf-8")).get("token") or "").strip()
                if tok:
                    return tok
            except Exception:
                pass
    return ""


def is_local_db_healthy() -> bool:
    try:
        if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
            return False
        conn = sqlite3.connect(str(DB_PATH), timeout=3, check_same_thread=False)
        try:
            conn.execute("SELECT COUNT(*) FROM users").fetchone()
            conn.execute("SELECT COUNT(*) FROM series").fetchone()
            conn.execute("SELECT COUNT(*) FROM novels").fetchone()
        finally:
            conn.close()
        return True
    except Exception:
        return False


def _volume_key(row):
    return row["series_id"], int(row["volume_number"])


def _versioned_volumes(pages):
    result = set()
    for page in pages:
        parts = str(page.get("image_rel_path") or "").rsplit("/", 2)
        if len(parts) == 3 and EDITION_DIR.fullmatch(parts[1]):
            result.add(_volume_key(page))
    return result


def export_db_snapshot() -> dict[str, Any]:
    """Export relational unified_hub.db tables as JSON snapshot."""
    tables = [
        "users",
        "revoked_sessions",
        "novels",
        "novel_chapters",
        "series",
        "volumes",
        "pages",
        "bookshelf",
        "novel_bookshelf",
        "novel_chapter_progress",
        "reading_progress",
        "novel_comic_links",
        "notifications",
        "deleted_tombstones",
    ]
    with _DB_LOCK:
        conn = get_conn()
        try:
            data: dict[str, list[dict[str, Any]]] = {}
            for tbl in tables:
                try:
                    rows = conn.execute(f"SELECT * FROM {tbl}").fetchall()
                    data[tbl] = [dict(r) for r in rows]
                except Exception:
                    data[tbl] = []
            editions = _versioned_volumes(data["pages"])
            for table in ("volumes", "pages"):
                data[table] = [row for row in data[table] if _volume_key(row) not in editions]
            return {"ok": True, "exported_at": time.time(), "tables": data}
        finally:
            conn.close()


def merge_db_snapshot(snapshot: dict[str, Any]) -> dict[str, int]:
    """Merge a cloud or local DB snapshot cleanly with FK integrity preserved."""
    tables = snapshot.get("tables") or {}
    merged: dict[str, int] = {}
    with _DB_LOCK:
        conn = get_conn()
        try:
            _ensure_default_admin(conn)

            # 1. Users (keep newer updated_at or higher session_version)
            for u in tables.get("users", []):
                if not u.get("username"):
                    continue
                cur = conn.execute("SELECT * FROM users WHERE username = ?", (u["username"],)).fetchone()
                if not cur:
                    conn.execute(
                        """
                        INSERT INTO users(username, password_hash, role, session_version, created_by, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            u["username"],
                            u.get("password_hash", ""),
                            u.get("role", "reader"),
                            int(u.get("session_version") or 0),
                            u.get("created_by", ""),
                            float(u.get("created_at") or time.time()),
                            u.get("updated_at"),
                        ),
                    )
                else:
                    in_ver = int(u.get("session_version") or 0)
                    cur_ver = int(cur["session_version"] or 0)
                    in_upd = float(u.get("updated_at") or 0)
                    cur_upd = float(cur["updated_at"] or 0)
                    if in_ver > cur_ver or in_upd > cur_upd or (u.get("password_hash") and not cur["password_hash"]):
                        conn.execute(
                            """
                            UPDATE users SET password_hash=?, role=?, session_version=?, updated_at=?
                            WHERE username=?
                            """,
                            (
                                u.get("password_hash") or cur["password_hash"],
                                u.get("role", cur["role"]),
                                max(in_ver, cur_ver),
                                u.get("updated_at") or cur["updated_at"],
                                u["username"],
                            ),
                        )
            merged["users"] = len(tables.get("users", []))

            # 2. Revoked sessions
            for rs in tables.get("revoked_sessions", []):
                if rs.get("token_hash"):
                    conn.execute(
                        "INSERT OR IGNORE INTO revoked_sessions(token_hash, username, expires_at, revoked_at) VALUES (?, ?, ?, ?)",
                        (rs["token_hash"], rs.get("username", ""), int(rs.get("expires_at") or 0), rs.get("revoked_at")),
                    )

            # 0. Merge deletion tombstones cleanly so deletions never resurrect across Local <-> Cloud sync
            tomb_map: dict[tuple[str, str], float] = {}
            for row in conn.execute("SELECT entity_type, entity_id, deleted_at FROM deleted_tombstones").fetchall():
                tomb_map[(row["entity_type"], row["entity_id"])] = float(row["deleted_at"] or 0)
            for tb in tables.get("deleted_tombstones", []):
                et, eid = tb.get("entity_type"), tb.get("entity_id")
                dt = float(tb.get("deleted_at") or 0)
                if not et or not eid:
                    continue
                tomb_map[(et, eid)] = max(tomb_map.get((et, eid), 0.0), dt)
                conn.execute(
                    """
                    INSERT INTO deleted_tombstones(entity_type, entity_id, deleted_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                        deleted_at=MAX(deleted_tombstones.deleted_at, excluded.deleted_at)
                    """,
                    (et, eid, dt),
                )
            for (et, eid), dt in tomb_map.items():
                if et == "novel":
                    conn.execute("DELETE FROM novels WHERE book_id = ? AND COALESCE(updated_at, 0) <= ?", (eid, dt))
                elif et == "series":
                    conn.execute("DELETE FROM series WHERE series_id = ? AND COALESCE(updated_at, 0) <= ?", (eid, dt))
                elif et == "novel_chapter" and "::" in eid:
                    bk, chf = eid.split("::", 1)
                    conn.execute("DELETE FROM novel_chapters WHERE book_id = ? AND chapter_file = ? AND COALESCE(updated_at, 0) <= ?", (bk, chf, dt))
                elif et == "bookshelf_off" and "::" in eid:
                    un, sid = eid.split("::", 1)
                    conn.execute("DELETE FROM bookshelf WHERE username = ? AND series_id = ? AND COALESCE(added_at, 0) <= ?", (un, sid, dt))
                elif et == "novel_bookshelf_off" and "::" in eid:
                    un, bk = eid.split("::", 1)
                    conn.execute("DELETE FROM novel_bookshelf WHERE username = ? AND book_id = ? AND COALESCE(added_at, 0) <= ?", (un, bk, dt))

            # 3. Novels
            for n in tables.get("novels", []):
                bid = n.get("book_id")
                if not bid or tomb_map.get(("novel", bid), 0.0) >= float(n.get("updated_at") or 0):
                    continue
                owner = n.get("owner_username") or "admin"
                conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (owner,))
                conn.execute(
                    """
                    INSERT INTO novels(book_id, title, author, genre, novel_type, description, chapter_count, word_count, owner_username, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(book_id) DO UPDATE SET
                        title=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) THEN excluded.title ELSE novels.title END,
                        author=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) THEN excluded.author ELSE novels.author END,
                        genre=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) THEN excluded.genre ELSE novels.genre END,
                        description=CASE WHEN excluded.updated_at >= COALESCE(novels.updated_at, 0) AND excluded.description != '' THEN excluded.description ELSE novels.description END,
                        chapter_count=MAX(novels.chapter_count, excluded.chapter_count),
                        word_count=MAX(novels.word_count, excluded.word_count),
                        updated_at=MAX(COALESCE(novels.updated_at, 0), COALESCE(excluded.updated_at, 0))
                    """,
                    (
                        bid,
                        n.get("title", bid),
                        n.get("author", "作者"),
                        n.get("genre", ""),
                        n.get("novel_type", "million_long"),
                        n.get("description", ""),
                        int(n.get("chapter_count") or 0),
                        int(n.get("word_count") or 0),
                        owner,
                        float(n.get("updated_at") or 0),
                    ),
                )
            merged["novels"] = len(tables.get("novels", []))

            # 4. Novel chapters
            existing_novels = {r["book_id"] for r in conn.execute("SELECT book_id FROM novels").fetchall()}
            for nc in tables.get("novel_chapters", []):
                if nc.get("book_id") in existing_novels and nc.get("chapter_file"):
                    if tomb_map.get(("novel_chapter", f"{nc['book_id']}::{nc['chapter_file']}"), 0.0) >= float(nc.get("updated_at") or 0):
                        continue
                    conn.execute(
                        """
                        INSERT INTO novel_chapters(book_id, volume_name, chapter_file, chapter_title, chapter_order, word_count, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(book_id, chapter_file) DO UPDATE SET
                            volume_name=excluded.volume_name,
                            chapter_title=excluded.chapter_title,
                            chapter_order=excluded.chapter_order,
                            word_count=excluded.word_count,
                            updated_at=MAX(COALESCE(novel_chapters.updated_at, 0), COALESCE(excluded.updated_at, 0))
                        """,
                        (
                            nc["book_id"],
                            nc.get("volume_name", "第一卷"),
                            nc["chapter_file"],
                            nc.get("chapter_title", ""),
                            int(nc.get("chapter_order") or 0),
                            int(nc.get("word_count") or 0),
                            float(nc.get("updated_at") or 0),
                        ),
                    )

            # 5. Series
            for s in tables.get("series", []):
                sid = s.get("series_id")
                if not sid or tomb_map.get(("series", sid), 0.0) >= float(s.get("updated_at") or 0):
                    continue
                src_bk = s.get("source_book_id")
                if src_bk and src_bk not in existing_novels:
                    src_bk = None
                owner = s.get("owner_username") or "admin"
                conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (owner,))
                conn.execute(
                    """
                    INSERT INTO series(series_id, title, subtitle, author, era, tags_json, cover_image, hero_image, heat_score, description, chatgpt_thread_url, source_book_id, owner_username, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(series_id) DO UPDATE SET
                        title=CASE WHEN excluded.updated_at >= COALESCE(series.updated_at, 0) THEN excluded.title ELSE series.title END,
                        subtitle=CASE WHEN excluded.updated_at >= COALESCE(series.updated_at, 0) THEN excluded.subtitle ELSE series.subtitle END,
                        chatgpt_thread_url=CASE WHEN excluded.chatgpt_thread_url != '' THEN excluded.chatgpt_thread_url ELSE series.chatgpt_thread_url END,
                        source_book_id=COALESCE(excluded.source_book_id, series.source_book_id),
                        updated_at=MAX(COALESCE(series.updated_at, 0), COALESCE(excluded.updated_at, 0))
                    """,
                    (
                        sid,
                        s.get("title", sid),
                        s.get("subtitle", ""),
                        s.get("author", "Antigravity × ChatGPT"),
                        s.get("era", "大唐"),
                        s.get("tags_json", "[]"),
                        s.get("cover_image", ""),
                        s.get("hero_image", ""),
                        s.get("heat_score", "289.6万"),
                        s.get("description", ""),
                        s.get("chatgpt_thread_url", ""),
                        src_bk,
                        owner,
                        float(s.get("updated_at") or 0),
                    ),
                )
            merged["series"] = len(tables.get("series", []))

            # 6. Volumes & Pages
            # A dynamic edition is indexed only after its files and pointer
            # activate. A DB-only sync must neither advertise nor overwrite it.
            edition_rows = conn.execute("SELECT series_id,volume_number,image_rel_path FROM pages "
                                        "WHERE image_rel_path LIKE '%/rev_%/%'").fetchall()
            editions = _versioned_volumes(tables.get("pages", [])) | _versioned_volumes(map(dict, edition_rows))
            existing_series = {r["series_id"] for r in conn.execute("SELECT series_id FROM series").fetchall()}
            for v in tables.get("volumes", []):
                if v.get("series_id") in existing_series and _volume_key(v) not in editions:
                    conn.execute(
                        """
                        INSERT INTO volumes(series_id, volume_number, vol_dir, title, subtitle, summary, planned_pages, completed_pages, status, bgm_mood, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(series_id, volume_number) DO UPDATE SET
                            completed_pages=MAX(volumes.completed_pages, excluded.completed_pages),
                            status=CASE WHEN excluded.completed_pages >= volumes.completed_pages THEN excluded.status ELSE volumes.status END,
                            updated_at=MAX(COALESCE(volumes.updated_at, 0), COALESCE(excluded.updated_at, 0))
                        """,
                        (
                            v["series_id"],
                            int(v["volume_number"]),
                            v.get("vol_dir", f"vol_{int(v['volume_number']):02d}"),
                            v.get("title", ""),
                            v.get("subtitle", ""),
                            v.get("summary", ""),
                            int(v.get("planned_pages") or 22),
                            int(v.get("completed_pages") or 0),
                            v.get("status", "pending"),
                            v.get("bgm_mood", "winter_lullaby"),
                            float(v.get("updated_at") or 0),
                        ),
                    )
            for p in tables.get("pages", []):
                if p.get("series_id") in existing_series and _volume_key(p) not in editions:
                    has_vol = conn.execute(
                        "SELECT 1 FROM volumes WHERE series_id=? AND volume_number=?",
                        (p["series_id"], int(p["volume_number"])),
                    ).fetchone()
                    if has_vol:
                        conn.execute(
                            """
                            INSERT INTO pages(series_id, volume_number, page_number, title, narration, dialogue, prompt, image_rel_path, has_image, motion_config_json, bubbles_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(series_id, volume_number, page_number) DO UPDATE SET
                                has_image=MAX(pages.has_image, excluded.has_image),
                                motion_config_json=excluded.motion_config_json,
                                bubbles_json=excluded.bubbles_json
                            """,
                            (
                                p["series_id"],
                                int(p["volume_number"]),
                                int(p["page_number"]),
                                p.get("title", ""),
                                p.get("narration", ""),
                                p.get("dialogue", ""),
                                p.get("prompt", ""),
                                p.get("image_rel_path", ""),
                                int(p.get("has_image") or 0),
                                p.get("motion_config_json", "{}"),
                                p.get("bubbles_json", "[]"),
                            ),
                        )

            # 7. Novel-Comic Links, Bookshelf & Reading Progress
            for l in tables.get("novel_comic_links", []):
                if l.get("book_id") in existing_novels and l.get("series_id") in existing_series:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO novel_comic_links(book_id, series_id, volume_number, chapter_file, relation_type, created_by, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            l["book_id"],
                            l["series_id"],
                            int(l.get("volume_number") or 1),
                            l.get("chapter_file", ""),
                            l.get("relation_type", "adaptation"),
                            l.get("created_by") or "admin",
                            float(l.get("created_at") or time.time()),
                        ),
                    )

            for bs in tables.get("bookshelf", []):
                if bs.get("series_id") in existing_series and bs.get("username"):
                    if tomb_map.get(("bookshelf_off", f"{bs['username']}::{bs['series_id']}"), 0.0) >= float(bs.get("added_at") or 0):
                        continue
                    conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (bs["username"],))
                    conn.execute(
                        """
                        INSERT INTO bookshelf(username, series_id, added_at, last_read_volume, last_read_page)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(username, series_id) DO UPDATE SET
                            added_at=MAX(COALESCE(bookshelf.added_at, 0), excluded.added_at),
                            last_read_volume=MAX(bookshelf.last_read_volume, excluded.last_read_volume),
                            last_read_page=MAX(bookshelf.last_read_page, excluded.last_read_page)
                        """,
                        (
                            bs["username"],
                            bs["series_id"],
                            float(bs.get("added_at") or time.time()),
                            int(bs.get("last_read_volume") or 1),
                            int(bs.get("last_read_page") or 1),
                        ),
                    )

            existing_novels_set = {r["book_id"] for r in conn.execute("SELECT book_id FROM novels").fetchall()}
            for nb in tables.get("novel_bookshelf", []):
                if nb.get("book_id") in existing_novels_set and nb.get("username"):
                    if tomb_map.get(("novel_bookshelf_off", f"{nb['username']}::{nb['book_id']}"), 0.0) >= float(nb.get("added_at") or 0):
                        continue
                    conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (nb["username"],))
                    conn.execute(
                        """
                        INSERT INTO novel_bookshelf(username, book_id, added_at, last_read_chapter, last_read_percent, last_char_offset, last_read_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(username, book_id) DO UPDATE SET
                            added_at=MAX(COALESCE(novel_bookshelf.added_at, 0), excluded.added_at),
                            last_read_chapter=CASE WHEN COALESCE(excluded.last_read_at, 0) >= COALESCE(novel_bookshelf.last_read_at, 0) AND excluded.last_read_chapter != '' THEN excluded.last_read_chapter ELSE novel_bookshelf.last_read_chapter END,
                            last_read_percent=CASE WHEN COALESCE(excluded.last_read_at, 0) >= COALESCE(novel_bookshelf.last_read_at, 0) THEN excluded.last_read_percent ELSE novel_bookshelf.last_read_percent END,
                            last_char_offset=CASE WHEN COALESCE(excluded.last_read_at, 0) >= COALESCE(novel_bookshelf.last_read_at, 0) THEN excluded.last_char_offset ELSE novel_bookshelf.last_char_offset END,
                            last_read_at=MAX(COALESCE(novel_bookshelf.last_read_at, 0), COALESCE(excluded.last_read_at, 0))
                        """,
                        (
                            nb["username"],
                            nb["book_id"],
                            float(nb.get("added_at") or time.time()),
                            nb.get("last_read_chapter") or "",
                            int(nb.get("last_read_percent") or 0),
                            int(nb.get("last_char_offset") or 0),
                            float(nb.get("last_read_at") or 0),
                        ),
                    )

            for ncp in tables.get("novel_chapter_progress", []):
                if ncp.get("book_id") in existing_novels_set and ncp.get("username") and ncp.get("chapter_file"):
                    conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (ncp["username"],))
                    conn.execute(
                        """
                        INSERT INTO novel_chapter_progress(username, book_id, chapter_file, read_percent, char_offset, scroll_ratio, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(username, book_id, chapter_file) DO UPDATE SET
                            read_percent=MAX(excluded.read_percent, novel_chapter_progress.read_percent),
                            char_offset=CASE WHEN excluded.updated_at >= COALESCE(novel_chapter_progress.updated_at, 0) THEN excluded.char_offset ELSE novel_chapter_progress.char_offset END,
                            scroll_ratio=CASE WHEN excluded.updated_at >= COALESCE(novel_chapter_progress.updated_at, 0) THEN excluded.scroll_ratio ELSE novel_chapter_progress.scroll_ratio END,
                            updated_at=MAX(COALESCE(novel_chapter_progress.updated_at, 0), COALESCE(excluded.updated_at, 0))
                        """,
                        (
                            ncp["username"],
                            ncp["book_id"],
                            ncp["chapter_file"],
                            int(ncp.get("read_percent") or 0),
                            int(ncp.get("char_offset") or 0),
                            float(ncp.get("scroll_ratio") or 0.0),
                            float(ncp.get("updated_at") or 0.0),
                        ),
                    )

            for rp in tables.get("reading_progress", []):
                if rp.get("series_id") in existing_series and rp.get("username"):
                    conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role) VALUES (?, '', 'reader')", (rp["username"],))
                    conn.execute(
                        """
                        INSERT INTO reading_progress(username, series_id, volume_number, page_number, read_mode, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(username, series_id, volume_number) DO UPDATE SET
                            page_number=CASE WHEN excluded.updated_at >= COALESCE(reading_progress.updated_at, 0) THEN excluded.page_number ELSE reading_progress.page_number END,
                            read_mode=CASE WHEN excluded.updated_at >= COALESCE(reading_progress.updated_at, 0) THEN excluded.read_mode ELSE reading_progress.read_mode END,
                            updated_at=MAX(COALESCE(reading_progress.updated_at, 0), COALESCE(excluded.updated_at, 0))
                        """,
                        (
                            rp["username"],
                            rp["series_id"],
                            int(rp.get("volume_number") or 1),
                            int(rp.get("page_number") or 1),
                            rp.get("read_mode", "dynamic"),
                            float(rp.get("updated_at") or 0),
                        ),
                    )
            conn.commit()
        finally:
            conn.close()

    # Clear Redis cached listings after merge for all users
    redis_mgr.delete_prefix("tangmange:series:all")
    return merged


def sync_with_cloud(token: Optional[str] = None) -> dict[str, Any]:
    """Perform full bidirectional sync between local EXE SQLite and Cloud unified_hub.db."""
    if IS_CLOUD:
        return {"ok": True, "mode": "cloud_primary"}

    auth_tok = (token or _read_bridge_token()).strip()
    if not auth_tok:
        SYNC_STATE.update(last_sync_ok=False, db_mode="local_only", last_error="未找到云端同步令牌")
        return {"ok": False, "error": "未找到云端同步令牌"}

    try:
        if not is_local_db_healthy():
            # Attempt self-healing / cloud failover restore
            SYNC_STATE["db_mode"] = "cloud_failover"
            if DB_PATH.exists():
                corrupt_bak = DB_PATH.with_suffix(".corrupt." + str(int(time.time())))
                try:
                    DB_PATH.replace(corrupt_bak)
                except Exception:
                    pass
            init_db()
        else:
            local_snap = export_db_snapshot()
            push_req = urllib.request.Request(
                f"{CLOUD_BASE_URL}/comic/api/sync/db-push",
                data=json.dumps(local_snap, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Novel-Token": auth_tok},
                method="POST",
            )
            with urllib.request.urlopen(push_req, timeout=12) as resp:
                resp.read()

        pull_req = urllib.request.Request(
            f"{CLOUD_BASE_URL}/comic/api/sync/db-snapshot",
            headers={"X-Novel-Token": auth_tok},
            method="GET",
        )
        with urllib.request.urlopen(pull_req, timeout=12) as resp:
            cloud_snap = json.loads(resp.read().decode("utf-8"))
        merged = merge_db_snapshot(cloud_snap)
        SYNC_STATE.update(
            db_mode="local_synced",
            last_sync_at=time.time(),
            last_sync_ok=True,
            last_error="",
        )
        return {"ok": True, "merged": merged, "sync_state": dict(SYNC_STATE)}
    except Exception as exc:
        SYNC_STATE.update(
            db_mode="cloud_failover" if not is_local_db_healthy() else "local_offline",
            last_sync_ok=False,
            last_error=str(exc)[:200],
        )
        return {"ok": False, "error": str(exc), "sync_state": dict(SYNC_STATE)}


def proxy_to_cloud_api(path: str, method: str, query_str: str, headers: dict[str, str], body: Optional[bytes]) -> tuple[int, dict[str, str], bytes]:
    """Failover proxy when local DB is unavailable or damaged: route cleanly to Cloud DB API."""
    if path.startswith("/api/novel/cloud/"):
        target_path = "/novel/api/" + path[len("/api/novel/cloud/"):]
    elif path.startswith("/api/"):
        target_path = f"/comic{path}"
    else:
        target_path = f"/comic{path}"

    target_url = f"{CLOUD_BASE_URL}{target_path}" + (f"?{query_str}" if query_str else "")
    fwd_headers = {"Accept": "application/json"}
    tok = headers.get("x-novel-token")
    if tok:
        fwd_headers["X-Novel-Token"] = tok
    if headers.get("cookie"):
        fwd_headers["Cookie"] = headers["cookie"]
    if body is not None:
        fwd_headers["Content-Type"] = headers.get("content-type", "application/json")

    req = urllib.request.Request(target_url, data=body if method in ("POST", "PUT", "DELETE") else None, headers=fwd_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, {"Content-Type": resp.headers.get("Content-Type", "application/json"), "X-DB-Failover": "cloud"}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {"Content-Type": exc.headers.get("Content-Type", "application/json"), "X-DB-Failover": "cloud"}, exc.read()


def _sync_loop() -> None:
    # Initial sync shortly after launch
    if not _SYNC_STOP.wait(2.0):
        sync_with_cloud()
    while not _SYNC_STOP.wait(45.0):
        sync_with_cloud()


def start_cloud_sync_loop() -> None:
    global _SYNC_THREAD
    if IS_CLOUD:
        return
    if _SYNC_THREAD and _SYNC_THREAD.is_alive():
        return
    _SYNC_STOP.clear()
    _SYNC_THREAD = threading.Thread(target=_sync_loop, daemon=True, name="cloud-db-sync")
    _SYNC_THREAD.start()


def stop_cloud_sync_loop() -> None:
    _SYNC_STOP.set()
