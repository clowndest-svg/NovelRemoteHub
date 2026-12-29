"""墨枢书阁单用户 SQLite 数据层（data/novel_studio.db）。

核心职责：
1. 7 张核心表 + meta_kv（novels / novel_chapters / novel_bookshelf / novel_chapter_progress /
   writing_tasks / chapter_revisions / deleted_tombstones）；
2. 基于 (file_mtime_ns, file_size) 的增量章节索引，千章书库无变化时零磁盘重读；
3. 首次启动以只读 URI (?mode=ro) 从旧 unified_hub.db 一次性迁入 admin 的书架与精确进度，
   绝不修改或 DROP 旧库；
4. 章节历史快照、行级 Diff、恢复、AI 任务持久化与软删回收站索引。
"""
import difflib
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from backend.config import DB_PATH, LEGACY_UNIFIED_DB_PATH, NOVELS_DIR
from backend.redis_mgr import redis_mgr

_DB_LOCK = threading.RLock()
_HEALTH_LOCK = threading.Lock()
_HEALTH_CACHE: dict[str, tuple[float, bool]] = {}
_SYNC_CACHE_LOCK = threading.Lock()
_LAST_SYNC_TS: dict[str, float] = {}
SCAN_ERRORS: dict[str, str] = {}

_CHINESE_NUMS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CHINESE_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}
_VOL_NUM_RE = re.compile(r"第?\s*([0-9零〇一二两三四五六七八九十百千万]+)\s*[卷部篇季]")
_CHAP_NUM_RE = re.compile(r"第?\s*([0-9零〇一二两三四五六七八九十百千万]+)\s*[章节回话集]")
_LEADING_NUM_RE = re.compile(r"^(\d+)")
_MAX_REVISIONS_PER_CHAPTER = 50


def _cn_or_int(token: str) -> Optional[int]:
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    total = 0
    section = 0
    num = 0
    valid = False
    for ch in token:
        if ch in _CHINESE_NUMS:
            num = _CHINESE_NUMS[ch]
            valid = True
        elif ch in _CHINESE_UNITS:
            unit = _CHINESE_UNITS[ch]
            valid = True
            if unit == 10000:
                section = (section + num) * unit
                total += section
                section = 0
            else:
                if num == 0 and unit == 10 and section == 0:
                    num = 1
                section += num * unit
            num = 0
        else:
            return None
    return (total + section + num) if valid else None


def _extract_volume_order(vol_name: str) -> tuple[int, str]:
    m = _VOL_NUM_RE.search(vol_name)
    if m:
        val = _cn_or_int(m.group(1))
        if val is not None:
            return val, vol_name
    m2 = _LEADING_NUM_RE.match(vol_name)
    if m2:
        return int(m2.group(1)), vol_name
    return 999999, vol_name


def _extract_chapter_order(filename: str) -> tuple[int, str]:
    stem = Path(filename).stem
    m = _CHAP_NUM_RE.search(stem)
    if m:
        val = _cn_or_int(m.group(1))
        if val is not None:
            return val, stem
    m2 = _LEADING_NUM_RE.match(stem)
    if m2:
        return int(m2.group(1)), stem
    return 999999, stem


def _count_clean_words(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _extract_chapter_title(text: str, filename: str) -> str:
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            heading = s.lstrip("#").strip()
            if heading:
                return heading
        break
    return Path(filename).stem.replace("_", " ").strip() or filename


def _pick_book_cover(book_dir: Path) -> tuple[str, int]:
    settings_dir = book_dir / "00_设定集"
    best_path = ""
    best_mtime = -1
    if settings_dir.is_dir():
        for ext in ("png", "webp", "jpg", "jpeg"):
            cand = settings_dir / f"cover.{ext}"
            if cand.is_file():
                try:
                    st = cand.stat()
                    if st.st_size > 100 and st.st_mtime_ns > best_mtime:
                        best_mtime = st.st_mtime_ns
                        best_path = str(cand)
                except OSError:
                    continue
    return best_path, max(0, best_mtime)


def _read_book_meta(book_dir: Path, book_id: str) -> dict[str, Any]:
    meta_file = book_dir / "00_设定集" / "book.json"
    raw: dict[str, Any] = {}
    if meta_file.is_file():
        try:
            loaded = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, ValueError):
            pass
    tags = raw.get("tags")
    if not isinstance(tags, list):
        tags = []
    clean_tags = [str(t).strip() for t in tags if str(t).strip()]
    novel_type = str(raw.get("novel_type") or raw.get("scale_type") or "million_long").strip() or "million_long"
    status = str(raw.get("status") or "serial").strip() or "serial"
    if status not in ("serial", "completed", "paused"):
        status = "serial"
    return {
        "title": str(raw.get("title") or book_id).strip() or book_id,
        "author": str(raw.get("author") or "作者").strip() or "作者",
        "genre": str(raw.get("genre") or "网文连载").strip() or "网文连载",
        "novel_type": novel_type,
        "status": status,
        "description": str(raw.get("description") or "").strip(),
        "tags": clean_tags,
    }


def _read_custom_order(chapters_root: Path) -> tuple[list[str], list[str]]:
    order_file = chapters_root / ".chapter-order.json"
    if order_file.is_file():
        try:
            loaded = json.loads(order_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                vols = [str(x) for x in loaded.get("volumes", []) if isinstance(x, str)]
                chaps = [str(x) for x in loaded.get("chapters", []) if isinstance(x, str)]
                return vols, chaps
        except (OSError, ValueError):
            pass
    return [], []


def clear_scan_caches() -> None:
    with _SYNC_CACHE_LOCK:
        _LAST_SYNC_TS.clear()
    with _HEALTH_LOCK:
        _HEALTH_CACHE.clear()
    SCAN_ERRORS.clear()


def get_conn() -> sqlite3.Connection:
    if not DB_PATH.parent.exists():
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def is_local_db_healthy(force: bool = False) -> bool:
    key = str(DB_PATH)
    now = time.monotonic()
    if not force:
        with _HEALTH_LOCK:
            cached = _HEALTH_CACHE.get(key)
            if cached is not None and (now - cached[0]) < 10.0:
                return cached[1]
    ok = False
    try:
        with closing(get_conn()) as conn:
            row = conn.execute("PRAGMA quick_check").fetchone()
            ok = bool(row and row[0] == "ok")
    except Exception:
        ok = False
    with _HEALTH_LOCK:
        _HEALTH_CACHE[key] = (now, ok)
    return ok


def init_db() -> None:
    """初始化单用户 7 张核心表与 meta_kv，并清理上次意外退出的僵尸运行态任务。"""
    clear_scan_caches()
    with _DB_LOCK:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with closing(get_conn()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS novels (
                    book_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '作者',
                    genre TEXT NOT NULL DEFAULT '网文连载',
                    novel_type TEXT NOT NULL DEFAULT 'million_long',
                    status TEXT NOT NULL DEFAULT 'serial',
                    description TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    cover_path TEXT NOT NULL DEFAULT '',
                    cover_mtime_ns INTEGER NOT NULL DEFAULT 0,
                    chapter_count INTEGER NOT NULL DEFAULT 0,
                    word_count INTEGER NOT NULL DEFAULT 0,
                    latest_chapter_title TEXT NOT NULL DEFAULT '',
                    latest_chapter_rel_path TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS novel_chapters (
                    book_id TEXT NOT NULL REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    rel_path TEXT NOT NULL,
                    volume_name TEXT NOT NULL DEFAULT '第一卷',
                    volume_order INTEGER NOT NULL DEFAULT 0,
                    chapter_order INTEGER NOT NULL DEFAULT 0,
                    chapter_file TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    word_count INTEGER NOT NULL DEFAULT 0,
                    file_mtime_ns INTEGER NOT NULL DEFAULT 0,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY(book_id, rel_path)
                );
                CREATE INDEX IF NOT EXISTS idx_novel_chapters_book_order
                    ON novel_chapters(book_id, volume_order, chapter_order);
                CREATE INDEX IF NOT EXISTS idx_novel_chapters_book_file
                    ON novel_chapters(book_id, chapter_file);

                CREATE TABLE IF NOT EXISTS novel_bookshelf (
                    book_id TEXT PRIMARY KEY REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    in_bookshelf INTEGER NOT NULL DEFAULT 1,
                    is_pinned INTEGER NOT NULL DEFAULT 0,
                    read_status TEXT NOT NULL DEFAULT 'reading',
                    added_at REAL NOT NULL DEFAULT 0,
                    last_opened_at REAL NOT NULL DEFAULT 0,
                    last_read_rel_path TEXT NOT NULL DEFAULT '',
                    last_read_percent INTEGER NOT NULL DEFAULT 0,
                    last_char_offset INTEGER NOT NULL DEFAULT 0,
                    last_scroll_ratio REAL NOT NULL DEFAULT 0.0,
                    last_read_at REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS novel_chapter_progress (
                    book_id TEXT NOT NULL REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    rel_path TEXT NOT NULL,
                    read_percent INTEGER NOT NULL DEFAULT 0,
                    char_offset INTEGER NOT NULL DEFAULT 0,
                    scroll_ratio REAL NOT NULL DEFAULT 0.0,
                    updated_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY(book_id, rel_path)
                );

                CREATE TABLE IF NOT EXISTS writing_tasks (
                    task_id TEXT PRIMARY KEY,
                    book_id TEXT NOT NULL,
                    workflow TEXT NOT NULL DEFAULT 'serial',
                    engine TEXT NOT NULL DEFAULT 'deepseek',
                    model TEXT NOT NULL DEFAULT '',
                    effort TEXT NOT NULL DEFAULT 'medium',
                    status TEXT NOT NULL DEFAULT 'queued',
                    stage TEXT NOT NULL DEFAULT '',
                    progress INTEGER NOT NULL DEFAULT 0,
                    chapter_count INTEGER NOT NULL DEFAULT 1,
                    prompt TEXT NOT NULL DEFAULT '',
                    params_json TEXT NOT NULL DEFAULT '{}',
                    logs_json TEXT NOT NULL DEFAULT '[]',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    resume_state_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_writing_tasks_book_status
                    ON writing_tasks(book_id, status, updated_at DESC);

                CREATE TABLE IF NOT EXISTS chapter_revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_id TEXT NOT NULL REFERENCES novels(book_id) ON DELETE CASCADE ON UPDATE CASCADE,
                    rel_path TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    note TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL DEFAULT '',
                    word_count INTEGER NOT NULL DEFAULT 0,
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_chapter_revisions_lookup
                    ON chapter_revisions(book_id, rel_path, created_at DESC);

                CREATE TABLE IF NOT EXISTS deleted_tombstones (
                    trash_id TEXT PRIMARY KEY,
                    entity_type TEXT NOT NULL,
                    book_id TEXT NOT NULL DEFAULT '',
                    rel_path TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    trash_path TEXT NOT NULL DEFAULT '',
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    deleted_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_deleted_tombstones_book
                    ON deleted_tombstones(book_id, deleted_at DESC);
                """
            )
            conn.commit()
    mark_interrupted_tasks_on_startup()


def get_meta(key: str, default: str = "") -> str:
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT value FROM meta_kv WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default


def set_meta(key: str, value: str) -> None:
    now = time.time()
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute(
            "INSERT INTO meta_kv(key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value, now),
        )


def sync_novels_from_disk(force: bool = False, books_root: Optional[Path] = None) -> dict[str, int]:
    """增量扫描小说目录入库：仅在 (file_mtime_ns, file_size) 变化时重读正文计算字数与 SHA-256。"""
    root = (books_root or NOVELS_DIR).resolve()
    cache_key = f"{DB_PATH}::{root}"
    now = time.time()
    if not force:
        with _SYNC_CACHE_LOCK:
            last_ts = _LAST_SYNC_TS.get(cache_key, 0.0)
            if (now - last_ts) < 2.0:
                return {"books": 0, "chapters_rehashed": 0, "skipped": 1}

    stats = {"books": 0, "chapters_rehashed": 0, "chapters_cached": 0, "skipped": 0}
    if not root.is_dir():
        return stats

    with _DB_LOCK, closing(get_conn()) as conn:
        disk_book_ids: set[str] = set()
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            # 确认是小说目录（含 00_设定集 或 01_正文）
            if not ((entry / "00_设定集").is_dir() or (entry / "01_正文").is_dir()):
                continue
            book_id = entry.name
            disk_book_ids.add(book_id)
            stats["books"] += 1

            meta = _read_book_meta(entry, book_id)
            cover_path, cover_mtime = _pick_book_cover(entry)
            chapters_root = entry / "01_正文"
            custom_vols, custom_chaps = _read_custom_order(chapters_root) if chapters_root.is_dir() else ([], [])
            vol_rank = {v: idx for idx, v in enumerate(custom_vols)}
            chap_rank = {rp: idx for idx, rp in enumerate(custom_chaps)}

            # 取出该书已有章节缓存，以 (file_mtime_ns, file_size) 实现零读盘跳过
            existing_rows = conn.execute(
                """
                SELECT rel_path, title, word_count, file_mtime_ns, file_size, content_sha256, updated_at
                FROM novel_chapters
                WHERE book_id = ?
                """,
                (book_id,),
            ).fetchall()
            existing_map: dict[str, dict[str, Any]] = {r["rel_path"]: dict(r) for r in existing_rows}

            disk_files: list[tuple[str, str, Path]] = []
            if chapters_root.is_dir():
                for p in chapters_root.rglob("*.md"):
                    if not p.is_file():
                        continue
                    try:
                        rel = p.relative_to(chapters_root)
                    except ValueError:
                        continue
                    if any(part.startswith(".") for part in rel.parts):
                        continue
                    rel_posix = rel.as_posix()
                    vol_name = rel.parts[0] if len(rel.parts) > 1 else "第一卷"
                    disk_files.append((rel_posix, vol_name, p))

            # 先按卷排序（尊重 .chapter-order.json 自定义卷序），再按卷内章节顺序
            vol_names = sorted(
                {v for _, v, _ in disk_files},
                key=lambda v: (0, vol_rank[v], v) if v in vol_rank else (1, _extract_volume_order(v)[0], v),
            )
            vol_order_map = {v: idx + 1 for idx, v in enumerate(vol_names)}
            grouped: dict[str, list[tuple[str, Path]]] = {}
            for rel_posix, vol_name, p in disk_files:
                grouped.setdefault(vol_name, []).append((rel_posix, p))

            ordered_chapters: list[tuple[str, str, int, int, Path]] = []
            global_seq = 0
            for vol_name in vol_names:
                v_ord = vol_order_map[vol_name]
                items = grouped.get(vol_name, [])

                def _chap_sort_key(item: tuple[str, Path]) -> tuple[int, int, int, str]:
                    rp, path_obj = item
                    if rp in chap_rank:
                        return (0, chap_rank[rp], 0, rp)
                    c_num, c_stem = _extract_chapter_order(path_obj.name)
                    return (1, 0, c_num, c_stem)

                items.sort(key=_chap_sort_key)
                for rel_posix, p in items:
                    global_seq += 1
                    ordered_chapters.append((rel_posix, vol_name, v_ord, global_seq, p))

            total_words = 0
            latest_title = ""
            latest_rel = ""
            max_mtime_sec = 0.0
            try:
                max_mtime_sec = entry.stat().st_mtime
            except OSError:
                max_mtime_sec = now

            seen_rels: set[str] = set()
            upserts: list[tuple[Any, ...]] = []
            for rel_posix, vol_name, v_ord, c_ord, p in ordered_chapters:
                seen_rels.add(rel_posix)
                try:
                    st = p.stat()
                except OSError as exc:
                    SCAN_ERRORS[f"{book_id}/{rel_posix}"] = str(exc)
                    continue
                mtime_ns = int(st.st_mtime_ns)
                fsize = int(st.st_size)
                mtime_sec = float(st.st_mtime)
                if mtime_sec > max_mtime_sec:
                    max_mtime_sec = mtime_sec

                cached = existing_map.get(rel_posix)
                if (
                    cached is not None
                    and int(cached["file_mtime_ns"]) == mtime_ns
                    and int(cached["file_size"]) == fsize
                    and cached["content_sha256"]
                ):
                    title = str(cached["title"] or "")
                    wcount = int(cached["word_count"] or 0)
                    sha = str(cached["content_sha256"])
                    stats["chapters_cached"] += 1
                else:
                    try:
                        raw_bytes = p.read_bytes()
                        text = raw_bytes.decode("utf-8", errors="ignore")
                    except OSError as exc:
                        SCAN_ERRORS[f"{book_id}/{rel_posix}"] = str(exc)
                        continue
                    sha = hashlib.sha256(raw_bytes).hexdigest()
                    wcount = _count_clean_words(text)
                    title = _extract_chapter_title(text, p.name)
                    stats["chapters_rehashed"] += 1

                total_words += wcount
                latest_title = title
                latest_rel = rel_posix
                upserts.append((
                    book_id, rel_posix, vol_name, v_ord, c_ord,
                    p.name, title, wcount, mtime_ns, fsize, sha, mtime_sec,
                ))

            with conn:
                conn.execute(
                    """
                    INSERT INTO novels(
                        book_id, title, author, genre, novel_type, status, description,
                        tags_json, cover_path, cover_mtime_ns, chapter_count, word_count,
                        latest_chapter_title, latest_chapter_rel_path, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(book_id) DO UPDATE SET
                        title = excluded.title,
                        author = excluded.author,
                        genre = excluded.genre,
                        novel_type = excluded.novel_type,
                        status = excluded.status,
                        description = excluded.description,
                        tags_json = excluded.tags_json,
                        cover_path = excluded.cover_path,
                        cover_mtime_ns = excluded.cover_mtime_ns,
                        chapter_count = excluded.chapter_count,
                        word_count = excluded.word_count,
                        latest_chapter_title = excluded.latest_chapter_title,
                        latest_chapter_rel_path = excluded.latest_chapter_rel_path,
                        updated_at = excluded.updated_at
                    """,
                    (
                        book_id,
                        meta["title"],
                        meta["author"],
                        meta["genre"],
                        meta["novel_type"],
                        meta["status"],
                        meta["description"],
                        json.dumps(meta["tags"], ensure_ascii=False),
                        cover_path,
                        cover_mtime,
                        len(upserts),
                        total_words,
                        latest_title,
                        latest_rel,
                        max_mtime_sec,
                    ),
                )
                if upserts:
                    conn.executemany(
                        """
                        INSERT INTO novel_chapters(
                            book_id, rel_path, volume_name, volume_order, chapter_order,
                            chapter_file, title, word_count, file_mtime_ns, file_size,
                            content_sha256, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(book_id, rel_path) DO UPDATE SET
                            volume_name = excluded.volume_name,
                            volume_order = excluded.volume_order,
                            chapter_order = excluded.chapter_order,
                            chapter_file = excluded.chapter_file,
                            title = excluded.title,
                            word_count = excluded.word_count,
                            file_mtime_ns = excluded.file_mtime_ns,
                            file_size = excluded.file_size,
                            content_sha256 = excluded.content_sha256,
                            updated_at = excluded.updated_at
                        """,
                        upserts,
                    )
                stale_rels = [rp for rp in existing_map if rp not in seen_rels]
                if stale_rels:
                    conn.executemany(
                        "DELETE FROM novel_chapters WHERE book_id = ? AND rel_path = ?",
                        [(book_id, rp) for rp in stale_rels],
                    )

        # 清理磁盘上已移除的作品记录
        db_books = [r["book_id"] for r in conn.execute("SELECT book_id FROM novels").fetchall()]
        removed_books = [bid for bid in db_books if bid not in disk_book_ids]
        if removed_books:
            with conn:
                conn.executemany("DELETE FROM novels WHERE book_id = ?", [(bid,) for bid in removed_books])

    with _SYNC_CACHE_LOCK:
        _LAST_SYNC_TS[cache_key] = now
    redis_mgr.delete_prefix("moshu:books")
    return stats


def _resolve_chapter_rel_path(conn: sqlite3.Connection, book_id: str, rel_or_file: str) -> str:
    """将旧 chapter_file 或相对路径精确映射回磁盘唯一 rel_path。"""
    target = (rel_or_file or "").strip().replace("\\", "/")
    if not target:
        return ""
    row = conn.execute(
        "SELECT rel_path FROM novel_chapters WHERE book_id = ? AND rel_path = ?",
        (book_id, target),
    ).fetchone()
    if row:
        return str(row["rel_path"])
    fname = Path(target).name
    row2 = conn.execute(
        """
        SELECT rel_path FROM novel_chapters
        WHERE book_id = ? AND chapter_file = ?
        ORDER BY volume_order ASC, chapter_order ASC
        LIMIT 1
        """,
        (book_id, fname),
    ).fetchone()
    return str(row2["rel_path"]) if row2 else target


def migrate_from_unified_db_once(legacy_db_path: Optional[Path] = None) -> dict[str, Any]:
    """首次启动以严格只读 URI (?mode=ro) 从旧 unified_hub.db 迁入 admin 书架与阅读进度。

    绝不打开写句柄、绝不修改或 DROP 旧库；通过 meta_kv 保证严格幂等。
    """
    marker_key = "migrated_from_unified_v1"
    existing = get_meta(marker_key)
    if existing:
        try:
            return {"skipped": True, **json.loads(existing)}
        except ValueError:
            return {"skipped": True, "marker": existing}

    src_path = (legacy_db_path or LEGACY_UNIFIED_DB_PATH).resolve()
    if not src_path.is_file() or src_path == DB_PATH.resolve():
        summary = {"migrated": False, "reason": "no_legacy_db", "shelf_rows": 0, "progress_rows": 0}
        set_meta(marker_key, json.dumps(summary, ensure_ascii=False))
        return summary

    # 先确保磁盘小说与 rel_path 索引就绪，以便把旧 chapter_file 精确回填为跨卷唯一 rel_path
    sync_novels_from_disk(force=True)

    # 严格只读 URI 连接旧库（POSIX/Windows 兼容）
    ro_uri = f"file:{quote(src_path.as_posix(), safe='/:')}?mode=ro"
    shelf_migrated = 0
    progress_migrated = 0
    now = time.time()

    try:
        with closing(sqlite3.connect(ro_uri, uri=True, timeout=5)) as old_conn:
            old_conn.row_factory = sqlite3.Row
            old_tables = {
                r[0] for r in old_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }

            old_shelf: list[dict[str, Any]] = []
            if "novel_bookshelf" in old_tables:
                cols = {r[1] for r in old_conn.execute("PRAGMA table_info(novel_bookshelf)").fetchall()}
                if "username" in cols:
                    rows = old_conn.execute(
                        "SELECT * FROM novel_bookshelf WHERE username = 'admin'"
                    ).fetchall()
                else:
                    rows = old_conn.execute("SELECT * FROM novel_bookshelf").fetchall()
                old_shelf = [dict(r) for r in rows]

            old_prog: list[dict[str, Any]] = []
            if "novel_chapter_progress" in old_tables:
                cols = {r[1] for r in old_conn.execute("PRAGMA table_info(novel_chapter_progress)").fetchall()}
                if "username" in cols:
                    rows = old_conn.execute(
                        "SELECT * FROM novel_chapter_progress WHERE username = 'admin'"
                    ).fetchall()
                else:
                    rows = old_conn.execute("SELECT * FROM novel_chapter_progress").fetchall()
                old_prog = [dict(r) for r in rows]
    except Exception as exc:
        return {"migrated": False, "error": str(exc), "shelf_rows": 0, "progress_rows": 0}

    with _DB_LOCK, closing(get_conn()) as conn, conn:
        known_books = {r["book_id"] for r in conn.execute("SELECT book_id FROM novels").fetchall()}

        for item in old_prog:
            bid = str(item.get("book_id") or "").strip()
            if not bid or bid not in known_books:
                continue
            raw_chap = str(item.get("rel_path") or item.get("chapter_file") or "").strip()
            rel_path = _resolve_chapter_rel_path(conn, bid, raw_chap)
            if not rel_path:
                continue
            pct = max(0, min(100, int(item.get("read_percent") or 0)))
            coff = max(0, int(item.get("char_offset") or 0))
            srat = max(0.0, min(1.0, float(item.get("scroll_ratio") or 0.0)))
            upd = float(item.get("updated_at") or now)
            conn.execute(
                """
                INSERT INTO novel_chapter_progress(book_id, rel_path, read_percent, char_offset, scroll_ratio, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(book_id, rel_path) DO UPDATE SET
                    read_percent = MAX(novel_chapter_progress.read_percent, excluded.read_percent),
                    char_offset = CASE WHEN excluded.updated_at >= novel_chapter_progress.updated_at THEN excluded.char_offset ELSE novel_chapter_progress.char_offset END,
                    scroll_ratio = CASE WHEN excluded.updated_at >= novel_chapter_progress.updated_at THEN excluded.scroll_ratio ELSE novel_chapter_progress.scroll_ratio END,
                    updated_at = MAX(novel_chapter_progress.updated_at, excluded.updated_at)
                """,
                (bid, rel_path, pct, coff, srat, upd),
            )
            progress_migrated += 1

        for item in old_shelf:
            bid = str(item.get("book_id") or "").strip()
            if not bid or bid not in known_books:
                continue
            added_at = float(item.get("added_at") or now)
            raw_last = str(item.get("last_read_rel_path") or item.get("last_read_chapter") or "").strip()
            mapped_rel = _resolve_chapter_rel_path(conn, bid, raw_last) if raw_last else ""
            last_pct = max(0, min(100, int(item.get("last_read_percent") or 0)))
            last_off = max(0, int(item.get("last_char_offset") or 0))
            last_read_at = float(item.get("last_read_at") or 0.0)
            last_opened = max(last_read_at, added_at)

            # 若 novel_chapter_progress 中该书有更新记录，优先同步其精确百分比与滚屏比例
            latest_prog = conn.execute(
                """
                SELECT rel_path, read_percent, char_offset, scroll_ratio, updated_at
                FROM novel_chapter_progress
                WHERE book_id = ?
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (bid,),
            ).fetchone()
            last_srat = 0.0
            if latest_prog:
                if float(latest_prog["updated_at"] or 0.0) >= last_read_at or not mapped_rel:
                    mapped_rel = str(latest_prog["rel_path"])
                    last_pct = int(latest_prog["read_percent"] or 0)
                    last_off = int(latest_prog["char_offset"] or 0)
                    last_srat = float(latest_prog["scroll_ratio"] or 0.0)
                    last_read_at = max(last_read_at, float(latest_prog["updated_at"] or 0.0))
            elif mapped_rel:
                # 兜底把旧书架上的最后阅读章节同步进进度表，确保 0 丢失
                conn.execute(
                    """
                    INSERT OR IGNORE INTO novel_chapter_progress(
                        book_id, rel_path, read_percent, char_offset, scroll_ratio, updated_at
                    ) VALUES (?, ?, ?, ?, 0.0, ?)
                    """,
                    (bid, mapped_rel, last_pct, last_off, last_read_at or added_at),
                )
                progress_migrated += 1

            conn.execute(
                """
                INSERT INTO novel_bookshelf(
                    book_id, in_bookshelf, is_pinned, read_status, added_at, last_opened_at,
                    last_read_rel_path, last_read_percent, last_char_offset, last_scroll_ratio, last_read_at
                ) VALUES (?, 1, 0, 'reading', ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(book_id) DO UPDATE SET
                    in_bookshelf = 1,
                    last_opened_at = MAX(novel_bookshelf.last_opened_at, excluded.last_opened_at),
                    last_read_rel_path = CASE WHEN excluded.last_read_at >= novel_bookshelf.last_read_at AND excluded.last_read_rel_path != '' THEN excluded.last_read_rel_path ELSE novel_bookshelf.last_read_rel_path END,
                    last_read_percent = CASE WHEN excluded.last_read_at >= novel_bookshelf.last_read_at THEN excluded.last_read_percent ELSE novel_bookshelf.last_read_percent END,
                    last_char_offset = CASE WHEN excluded.last_read_at >= novel_bookshelf.last_read_at THEN excluded.last_char_offset ELSE novel_bookshelf.last_char_offset END,
                    last_scroll_ratio = CASE WHEN excluded.last_read_at >= novel_bookshelf.last_read_at THEN excluded.last_scroll_ratio ELSE novel_bookshelf.last_scroll_ratio END,
                    last_read_at = MAX(novel_bookshelf.last_read_at, excluded.last_read_at)
                """,
                (bid, added_at, last_opened, mapped_rel, last_pct, last_off, last_srat, last_read_at),
            )
            shelf_migrated += 1

    summary = {
        "migrated": True,
        "source": str(src_path),
        "shelf_rows": shelf_migrated,
        "progress_rows": progress_migrated,
        "migrated_at": now,
    }
    set_meta(marker_key, json.dumps(summary, ensure_ascii=False))
    return summary


# ================= 书库、书架与阅读进度查询/写入 =================


def get_books_catalog(active_tasks_by_book: Optional[dict[str, dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """一次性聚合书库元数据、书架置顶/阅读状态、精确续读进度与活跃 AI 任务。"""
    active_map = active_tasks_by_book or {}
    with closing(get_conn()) as conn:
        novels = conn.execute("SELECT * FROM novels ORDER BY updated_at DESC").fetchall()
        shelf_rows = {
            r["book_id"]: dict(r)
            for r in conn.execute("SELECT * FROM novel_bookshelf").fetchall()
        }
        # 取每本书最新阅读进度与章节标题
        latest_prog_rows = conn.execute(
            """
            SELECT p.book_id, p.rel_path, p.read_percent, p.char_offset, p.scroll_ratio, p.updated_at,
                   c.title AS chapter_title, c.chapter_file
            FROM novel_chapter_progress p
            LEFT JOIN novel_chapters c ON c.book_id = p.book_id AND c.rel_path = p.rel_path
            ORDER BY p.updated_at DESC
            """
        ).fetchall()
        latest_prog_by_book: dict[str, dict[str, Any]] = {}
        for r in latest_prog_rows:
            bid = r["book_id"]
            if bid not in latest_prog_by_book:
                latest_prog_by_book[bid] = dict(r)

        chapter_titles: dict[tuple[str, str], tuple[str, str]] = {}
        for r in conn.execute("SELECT book_id, rel_path, title, chapter_file FROM novel_chapters").fetchall():
            chapter_titles[(r["book_id"], r["rel_path"])] = (str(r["title"] or ""), str(r["chapter_file"] or ""))

        out: list[dict[str, Any]] = []
        for n in novels:
            bid = n["book_id"]
            shelf = shelf_rows.get(bid) or {}
            prog = latest_prog_by_book.get(bid) or {}
            try:
                tags = json.loads(n["tags_json"] or "[]")
                if not isinstance(tags, list):
                    tags = []
            except ValueError:
                tags = []

            last_rel = str(prog.get("rel_path") or shelf.get("last_read_rel_path") or "")
            ch_title, ch_file = chapter_titles.get((bid, last_rel), ("", Path(last_rel).name if last_rel else ""))
            if not ch_title and prog.get("chapter_title"):
                ch_title = str(prog["chapter_title"])
            if not ch_file and last_rel:
                ch_file = Path(last_rel).name

            last_pct = int(prog["read_percent"]) if prog else int(shelf.get("last_read_percent") or 0)
            last_off = int(prog["char_offset"]) if prog else int(shelf.get("last_char_offset") or 0)
            last_srat = float(prog["scroll_ratio"]) if prog else float(shelf.get("last_scroll_ratio") or 0.0)
            last_read_at = max(float(prog.get("updated_at") or 0.0), float(shelf.get("last_read_at") or 0.0))

            cover_ver = int(n["cover_mtime_ns"] or 0)
            encoded_bid = quote(bid, safe="")
            cover_url = f"/api/novel/cover?book={encoded_bid}" + (f"&v={cover_ver}" if cover_ver else "")

            out.append({
                "id": bid,
                "book_id": bid,
                "title": str(n["title"] or bid),
                "author": str(n["author"] or "作者"),
                "genre": str(n["genre"] or "网文连载"),
                "novel_type": str(n["novel_type"] or "million_long"),
                "scale_type": str(n["novel_type"] or "million_long"),
                "status": str(n["status"] or "serial"),
                "description": str(n["description"] or ""),
                "tags": tags,
                "cover_url": cover_url,
                "cover_version": cover_ver,
                "chapter_count": int(n["chapter_count"] or 0),
                "word_count": int(n["word_count"] or 0),
                "latest_chapter_title": str(n["latest_chapter_title"] or ""),
                "latest_chapter_rel_path": str(n["latest_chapter_rel_path"] or ""),
                "updated_at": float(n["updated_at"] or 0.0),
                "in_bookshelf": bool(shelf.get("in_bookshelf", 0)),
                "is_pinned": bool(shelf.get("is_pinned", 0)),
                "read_status": str(shelf.get("read_status") or ("reading" if last_read_at > 0 else "unread")),
                "last_opened_at": float(shelf.get("last_opened_at") or last_read_at),
                "last_read_rel_path": last_rel,
                "last_read_chapter": ch_file,
                "last_read_chapter_title": ch_title,
                "last_read_percent": last_pct,
                "last_char_offset": last_off,
                "last_scroll_ratio": last_srat,
                "last_read_at": last_read_at,
                "active_task": active_map.get(bid),
            })

        # 默认置顶优先，其次最近阅读/打开时间，最后更新时间
        out.sort(
            key=lambda b: (
                1 if b["is_pinned"] else 0,
                b["last_read_at"],
                b["last_opened_at"],
                b["updated_at"],
            ),
            reverse=True,
        )
        return out


def update_bookshelf(
    book_id: str,
    *,
    action: Optional[str] = None,
    in_bookshelf: Optional[bool] = None,
    is_pinned: Optional[bool] = None,
    read_status: Optional[str] = None,
    touch_opened: bool = False,
) -> Optional[dict[str, Any]]:
    now = time.time()
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        exists = conn.execute("SELECT 1 FROM novels WHERE book_id = ?", (book_id,)).fetchone()
        if not exists:
            return None
        cur = conn.execute("SELECT * FROM novel_bookshelf WHERE book_id = ?", (book_id,)).fetchone()
        cur_shelf = bool(cur["in_bookshelf"]) if cur else False
        cur_pin = bool(cur["is_pinned"]) if cur else False
        cur_status = str(cur["read_status"]) if cur else "unread"
        cur_added = float(cur["added_at"]) if cur and cur["added_at"] else now
        cur_opened = float(cur["last_opened_at"]) if cur else 0.0

        if action == "toggle":
            new_shelf = not cur_shelf
        elif action == "add":
            new_shelf = True
        elif action == "remove":
            new_shelf = False
        elif in_bookshelf is not None:
            new_shelf = bool(in_bookshelf)
        else:
            new_shelf = cur_shelf if cur else True

        new_pin = bool(is_pinned) if is_pinned is not None else (cur_pin if new_shelf else False)
        if read_status in ("reading", "completed", "unread"):
            new_status = read_status
        else:
            new_status = cur_status
        new_opened = now if touch_opened else cur_opened

        conn.execute(
            """
            INSERT INTO novel_bookshelf(
                book_id, in_bookshelf, is_pinned, read_status, added_at, last_opened_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id) DO UPDATE SET
                in_bookshelf = excluded.in_bookshelf,
                is_pinned = excluded.is_pinned,
                read_status = excluded.read_status,
                last_opened_at = excluded.last_opened_at
            """,
            (book_id, 1 if new_shelf else 0, 1 if new_pin else 0, new_status, cur_added, new_opened),
        )
        return {
            "book_id": book_id,
            "in_bookshelf": new_shelf,
            "is_pinned": new_pin,
            "read_status": new_status,
            "last_opened_at": new_opened,
        }


def get_book_chapters_from_db(book_id: str) -> Optional[dict[str, Any]]:
    """按分卷与顺序返回该书全部章节与精确进度映射。"""
    with closing(get_conn()) as conn:
        book_row = conn.execute("SELECT book_id, title FROM novels WHERE book_id = ?", (book_id,)).fetchone()
        if not book_row:
            return None
        chap_rows = conn.execute(
            """
            SELECT rel_path, volume_name, volume_order, chapter_order, chapter_file,
                   title, word_count, updated_at
            FROM novel_chapters
            WHERE book_id = ?
            ORDER BY volume_order ASC, chapter_order ASC
            """,
            (book_id,),
        ).fetchall()
        prog_rows = conn.execute(
            """
            SELECT rel_path, read_percent, char_offset, scroll_ratio, updated_at
            FROM novel_chapter_progress
            WHERE book_id = ?
            ORDER BY updated_at DESC
            """,
            (book_id,),
        ).fetchall()
        shelf_row = conn.execute(
            "SELECT last_read_rel_path, last_read_percent, last_char_offset, last_scroll_ratio FROM novel_bookshelf WHERE book_id = ?",
            (book_id,),
        ).fetchone()

    prog_map: dict[str, dict[str, Any]] = {}
    last_rel = ""
    last_pct = 0
    last_off = 0
    last_srat = 0.0
    for r in prog_rows:
        rp = str(r["rel_path"])
        entry = {
            "read_percent": int(r["read_percent"] or 0),
            "char_offset": int(r["char_offset"] or 0),
            "scroll_ratio": float(r["scroll_ratio"] or 0.0),
            "updated_at": float(r["updated_at"] or 0.0),
        }
        prog_map[rp] = entry
        if not last_rel:
            last_rel = rp
            last_pct = entry["read_percent"]
            last_off = entry["char_offset"]
            last_srat = entry["scroll_ratio"]
    if not last_rel and shelf_row and shelf_row["last_read_rel_path"]:
        last_rel = str(shelf_row["last_read_rel_path"])
        last_pct = int(shelf_row["last_read_percent"] or 0)
        last_off = int(shelf_row["last_char_offset"] or 0)
        last_srat = float(shelf_row["last_scroll_ratio"] or 0.0)

    volumes_map: dict[str, dict[str, Any]] = {}
    flat: list[dict[str, Any]] = []
    for r in chap_rows:
        rp = str(r["rel_path"])
        vol = str(r["volume_name"] or "第一卷")
        v_ord = int(r["volume_order"] or 0)
        c_ord = int(r["chapter_order"] or 0)
        wc = int(r["word_count"] or 0)
        cp = prog_map.get(rp) or {}
        item = {
            "rel_path": rp,
            "filename": str(r["chapter_file"]),
            "title": str(r["title"] or Path(rp).stem),
            "volume": vol,
            "volume_order": v_ord,
            "chapter_order": c_ord,
            "word_count": wc,
            "char_count": wc,
            "updated_at": float(r["updated_at"] or 0.0),
            "read_percent": int(cp.get("read_percent") or 0),
            "char_offset": int(cp.get("char_offset") or 0),
            "scroll_ratio": float(cp.get("scroll_ratio") or 0.0),
            "is_last_read": bool(last_rel and last_rel == rp),
        }
        flat.append(item)
        v_entry = volumes_map.setdefault(
            vol,
            {"volume": vol, "volume_order": v_ord, "chapter_count": 0, "word_count": 0, "chapters": []},
        )
        v_entry["chapters"].append(item)
        v_entry["chapter_count"] += 1
        v_entry["word_count"] += wc

    return {
        "book_id": book_id,
        "book_title": str(book_row["title"] or book_id),
        "volumes": list(volumes_map.values()),
        "chapters": flat,
        "last_read_rel_path": last_rel,
        "last_read_chapter": Path(last_rel).name if last_rel else "",
        "last_read_percent": last_pct,
        "last_char_offset": last_off,
        "last_scroll_ratio": last_srat,
        "chapter_progress_map": prog_map,
    }


def save_reading_progress(
    book_id: str,
    rel_or_file: str,
    *,
    read_percent: int = 0,
    char_offset: int = 0,
    scroll_ratio: float = 0.0,
) -> Optional[str]:
    """保存单用户阅读进度，按跨卷唯一 rel_path 写入并同步更新 novel_bookshelf。"""
    pct = max(0, min(100, int(read_percent or 0)))
    coff = max(0, int(char_offset or 0))
    srat = max(0.0, min(1.0, float(scroll_ratio or 0.0)))
    now = time.time()
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        rel_path = _resolve_chapter_rel_path(conn, book_id, rel_or_file)
        chapter = conn.execute(
            "SELECT 1 FROM novel_chapters WHERE book_id = ? AND rel_path = ?",
            (book_id, rel_path),
        ).fetchone()
        if not chapter:
            return None
        conn.execute(
            """
            INSERT INTO novel_chapter_progress(book_id, rel_path, read_percent, char_offset, scroll_ratio, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id, rel_path) DO UPDATE SET
                read_percent = excluded.read_percent,
                char_offset = excluded.char_offset,
                scroll_ratio = excluded.scroll_ratio,
                updated_at = excluded.updated_at
            """,
            (book_id, rel_path, pct, coff, srat, now),
        )
        conn.execute(
            """
            INSERT INTO novel_bookshelf(
                book_id, in_bookshelf, is_pinned, read_status, added_at, last_opened_at,
                last_read_rel_path, last_read_percent, last_char_offset, last_scroll_ratio, last_read_at
            ) VALUES (?, 1, 0, 'reading', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id) DO UPDATE SET
                read_status = CASE WHEN novel_bookshelf.read_status = 'unread' THEN 'reading' ELSE novel_bookshelf.read_status END,
                last_opened_at = excluded.last_opened_at,
                last_read_rel_path = excluded.last_read_rel_path,
                last_read_percent = excluded.last_read_percent,
                last_char_offset = excluded.last_char_offset,
                last_scroll_ratio = excluded.last_scroll_ratio,
                last_read_at = excluded.last_read_at
            """,
            (book_id, now, now, rel_path, pct, coff, srat, now),
        )
        return rel_path


def get_progress_map(book_id: str = "") -> dict[str, Any]:
    with closing(get_conn()) as conn:
        if book_id:
            rows = conn.execute(
                """
                SELECT book_id, rel_path, read_percent, char_offset, scroll_ratio, updated_at
                FROM novel_chapter_progress WHERE book_id = ? ORDER BY updated_at DESC
                """,
                (book_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT book_id, rel_path, read_percent, char_offset, scroll_ratio, updated_at
                FROM novel_chapter_progress ORDER BY updated_at DESC
                """
            ).fetchall()
    by_book: dict[str, dict[str, Any]] = {}
    for r in rows:
        bid = str(r["book_id"])
        rp = str(r["rel_path"])
        entry = by_book.setdefault(
            bid,
            {
                "last_read_rel_path": rp,
                "last_read_chapter": Path(rp).name,
                "last_read_percent": int(r["read_percent"] or 0),
                "last_char_offset": int(r["char_offset"] or 0),
                "last_scroll_ratio": float(r["scroll_ratio"] or 0.0),
                "last_read_at": float(r["updated_at"] or 0.0),
                "chapters": {},
            },
        )
        entry["chapters"][rp] = {
            "read_percent": int(r["read_percent"] or 0),
            "char_offset": int(r["char_offset"] or 0),
            "scroll_ratio": float(r["scroll_ratio"] or 0.0),
            "updated_at": float(r["updated_at"] or 0.0),
        }
    if book_id:
        return by_book.get(
            book_id,
            {
                "last_read_rel_path": "",
                "last_read_chapter": "",
                "last_read_percent": 0,
                "last_char_offset": 0,
                "last_scroll_ratio": 0.0,
                "last_read_at": 0.0,
                "chapters": {},
            },
        )
    return by_book


def remap_chapter_rel_path(book_id: str, old_rel_path: str, new_rel_path: str) -> None:
    """章节重命名/移动后同步迁移进度、书架指针与历史快照的 rel_path。"""
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute(
            "UPDATE OR REPLACE novel_chapter_progress SET rel_path = ? WHERE book_id = ? AND rel_path = ?",
            (new_rel_path, book_id, old_rel_path),
        )
        conn.execute(
            "UPDATE novel_bookshelf SET last_read_rel_path = ? WHERE book_id = ? AND last_read_rel_path = ?",
            (new_rel_path, book_id, old_rel_path),
        )
        conn.execute(
            "UPDATE chapter_revisions SET rel_path = ? WHERE book_id = ? AND rel_path = ?",
            (new_rel_path, book_id, old_rel_path),
        )


# ================= 章节历史快照与左右 Diff =================


def save_chapter_revision(
    book_id: str,
    rel_path: str,
    content: str,
    *,
    source: str = "manual",
    note: str = "",
) -> Optional[int]:
    """在覆盖写章节前保存历史快照（若与最新快照 SHA-256 相同则跳过重复写入）。"""
    sha = hashlib.sha256((content or "").encode("utf-8")).hexdigest()
    wcount = _count_clean_words(content)
    now = time.time()
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        book_exists = conn.execute("SELECT 1 FROM novels WHERE book_id = ?", (book_id,)).fetchone()
        if not book_exists:
            return None
        latest = conn.execute(
            """
            SELECT id, content_sha256 FROM chapter_revisions
            WHERE book_id = ? AND rel_path = ?
            ORDER BY id DESC LIMIT 1
            """,
            (book_id, rel_path),
        ).fetchone()
        if latest and str(latest["content_sha256"]) == sha:
            return int(latest["id"])
        cur = conn.execute(
            """
            INSERT INTO chapter_revisions(
                book_id, rel_path, source, note, content, word_count, content_sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (book_id, rel_path, source, note, content, wcount, sha, now),
        )
        rev_id = int(cur.lastrowid)
        # 仅保留最近 _MAX_REVISIONS_PER_CHAPTER 条快照防止数据库膨胀
        conn.execute(
            """
            DELETE FROM chapter_revisions
            WHERE book_id = ? AND rel_path = ? AND id NOT IN (
                SELECT id FROM chapter_revisions
                WHERE book_id = ? AND rel_path = ?
                ORDER BY id DESC LIMIT ?
            )
            """,
            (book_id, rel_path, book_id, rel_path, _MAX_REVISIONS_PER_CHAPTER),
        )
        return rev_id


def list_chapter_revisions(book_id: str, rel_or_file: str, limit: int = 30) -> list[dict[str, Any]]:
    with closing(get_conn()) as conn:
        rel_path = _resolve_chapter_rel_path(conn, book_id, rel_or_file)
        rows = conn.execute(
            """
            SELECT id, book_id, rel_path, source, note, word_count, content_sha256, created_at
            FROM chapter_revisions
            WHERE book_id = ? AND rel_path = ?
            ORDER BY id DESC LIMIT ?
            """,
            (book_id, rel_path, max(1, min(100, int(limit)))),
        ).fetchall()
        return [dict(r) for r in rows]


def compute_line_diff(old_text: str, new_text: str) -> list[dict[str, str]]:
    """计算结构化行级 Diff，供双栏写作台直观展示与比对。"""
    old_lines = (old_text or "").splitlines()
    new_lines = (new_text or "").splitlines()
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines)
    diff_lines: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for line in old_lines[i1:i2]:
                diff_lines.append({"type": "equal", "text": line})
        elif tag == "delete":
            for line in old_lines[i1:i2]:
                diff_lines.append({"type": "delete", "text": line})
        elif tag == "insert":
            for line in new_lines[j1:j2]:
                diff_lines.append({"type": "insert", "text": line})
        elif tag == "replace":
            for line in old_lines[i1:i2]:
                diff_lines.append({"type": "delete", "text": line})
            for line in new_lines[j1:j2]:
                diff_lines.append({"type": "insert", "text": line})
    return diff_lines


def get_chapter_revision(revision_id: int) -> Optional[dict[str, Any]]:
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT * FROM chapter_revisions WHERE id = ?", (revision_id,)).fetchone()
        return dict(row) if row else None


# ================= AI 写作任务持久化队列 =================


def upsert_writing_task(task: dict[str, Any]) -> None:
    now = time.time()
    task_id = str(task.get("task_id") or "").strip()
    if not task_id:
        return
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute(
            """
            INSERT INTO writing_tasks(
                task_id, book_id, workflow, engine, model, effort, status, stage, progress,
                chapter_count, prompt, params_json, logs_json, result_json, error,
                resume_state_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                status = excluded.status,
                stage = excluded.stage,
                progress = excluded.progress,
                logs_json = excluded.logs_json,
                result_json = excluded.result_json,
                error = excluded.error,
                resume_state_json = excluded.resume_state_json,
                updated_at = excluded.updated_at
            """,
            (
                task_id,
                str(task.get("book_id") or ""),
                str(task.get("workflow") or "serial"),
                str(task.get("engine") or "deepseek"),
                str(task.get("model") or ""),
                str(task.get("effort") or "medium"),
                str(task.get("status") or "queued"),
                str(task.get("stage") or ""),
                int(task.get("progress") or 0),
                int(task.get("chapter_count") or 1),
                str(task.get("prompt") or ""),
                json.dumps(task.get("params") or {}, ensure_ascii=False),
                json.dumps(task.get("logs") or [], ensure_ascii=False),
                json.dumps(task.get("result") or {}, ensure_ascii=False),
                str(task.get("error") or ""),
                json.dumps(task.get("resume_state") or {}, ensure_ascii=False),
                float(task.get("created_at") or now),
                float(task.get("updated_at") or now),
            ),
        )


def _decode_task_row(row: sqlite3.Row) -> dict[str, Any]:
    def _loads(raw: Any, fallback: Any) -> Any:
        try:
            return json.loads(raw) if raw else fallback
        except ValueError:
            return fallback

    return {
        "task_id": str(row["task_id"]),
        "book_id": str(row["book_id"]),
        "workflow": str(row["workflow"]),
        "engine": str(row["engine"]),
        "model": str(row["model"]),
        "effort": str(row["effort"]),
        "status": str(row["status"]),
        "stage": str(row["stage"]),
        "progress": int(row["progress"] or 0),
        "chapter_count": int(row["chapter_count"] or 1),
        "prompt": str(row["prompt"]),
        "params": _loads(row["params_json"], {}),
        "logs": _loads(row["logs_json"], []),
        "result": _loads(row["result_json"], {}),
        "error": str(row["error"]),
        "resume_state": _loads(row["resume_state_json"], {}),
        "created_at": float(row["created_at"] or 0.0),
        "updated_at": float(row["updated_at"] or 0.0),
    }


def get_writing_task(task_id: str) -> Optional[dict[str, Any]]:
    with closing(get_conn()) as conn:
        row = conn.execute("SELECT * FROM writing_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return _decode_task_row(row) if row else None


def list_writing_tasks(book_id: str = "", status: str = "", limit: int = 50) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if book_id:
        clauses.append("book_id = ?")
        params.append(book_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(200, int(limit))))
    with closing(get_conn()) as conn:
        rows = conn.execute(
            f"SELECT * FROM writing_tasks {where} ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [_decode_task_row(r) for r in rows]


def mark_interrupted_tasks_on_startup() -> int:
    """将上次进程退出遗留的 queued/running 任务标记为中断，避免书卡永久挂起。"""
    now = time.time()
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        cur = conn.execute(
            """
            UPDATE writing_tasks
            SET status = 'failed',
                stage = 'interrupted',
                error = CASE WHEN error = '' THEN '服务重启，任务已中断（如有草稿可在编辑区恢复）' ELSE error END,
                updated_at = ?
            WHERE status IN ('queued', 'running')
            """,
            (now,),
        )
        return int(cur.rowcount or 0)


# ================= 软删墓碑与回收站索引 =================


def record_trash_item(
    trash_id: str,
    entity_type: str,
    *,
    book_id: str = "",
    rel_path: str = "",
    title: str = "",
    trash_path: str = "",
    meta: Optional[dict[str, Any]] = None,
) -> None:
    now = time.time()
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO deleted_tombstones(
                trash_id, entity_type, book_id, rel_path, title, trash_path, meta_json, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trash_id,
                entity_type,
                book_id,
                rel_path,
                title,
                trash_path,
                json.dumps(meta or {}, ensure_ascii=False),
                now,
            ),
        )


def list_trash_records(book_id: str = "") -> list[dict[str, Any]]:
    with closing(get_conn()) as conn:
        if book_id:
            rows = conn.execute(
                "SELECT * FROM deleted_tombstones WHERE book_id = ? ORDER BY deleted_at DESC",
                (book_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM deleted_tombstones ORDER BY deleted_at DESC"
            ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except ValueError:
            meta = {}
        out.append({
            "trash_id": str(r["trash_id"]),
            "entity_type": str(r["entity_type"]),
            "book_id": str(r["book_id"]),
            "rel_path": str(r["rel_path"]),
            "title": str(r["title"]),
            "trash_path": str(r["trash_path"]),
            "meta": meta,
            "deleted_at": float(r["deleted_at"] or 0.0),
        })
    return out


def get_trash_record(trash_id: str) -> Optional[dict[str, Any]]:
    with closing(get_conn()) as conn:
        r = conn.execute("SELECT * FROM deleted_tombstones WHERE trash_id = ?", (trash_id,)).fetchone()
        if not r:
            return None
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except ValueError:
            meta = {}
        return {
            "trash_id": str(r["trash_id"]),
            "entity_type": str(r["entity_type"]),
            "book_id": str(r["book_id"]),
            "rel_path": str(r["rel_path"]),
            "title": str(r["title"]),
            "trash_path": str(r["trash_path"]),
            "meta": meta,
            "deleted_at": float(r["deleted_at"] or 0.0),
        }


def remove_trash_record(trash_id: str) -> None:
    with _DB_LOCK, closing(get_conn()) as conn, conn:
        conn.execute("DELETE FROM deleted_tombstones WHERE trash_id = ?", (trash_id,))


def get_db_summary() -> dict[str, Any]:
    tables = (
        "novels",
        "novel_chapters",
        "novel_bookshelf",
        "novel_chapter_progress",
        "writing_tasks",
        "chapter_revisions",
        "deleted_tombstones",
        "meta_kv",
    )
    counts: dict[str, int] = {}
    with closing(get_conn()) as conn:
        for tbl in tables:
            try:
                counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
            except Exception:
                counts[tbl] = -1
    return {"db_path": str(DB_PATH), "tables": counts}
