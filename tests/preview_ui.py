"""隔离虚构纯小说 UI 预览服务（监听 http://127.0.0.1:18744）。

仅提供内存虚构数据用于前后端双视口视觉与交互验收，绝不打开真实 SQLite 或真实个人小说目录。
"""
import argparse
import io
import json
import time
import zipfile
from copy import deepcopy
from html import escape
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(title="墨枢书阁 · 隔离预览服务", docs_url=None, redoc_url=None, openapi_url=None)

NOW = time.time()


def _make_sample_content(book_title: str, chap_idx: int, chap_title: str) -> str:
    return (
        f"# {chap_title}\n\n"
        f"　　夜色如墨，长安城外的松风掠过青瓦。这是《{book_title}》第 {chap_idx} 章的虚构预览正文。\n\n"
        f"　　“这一局棋，你打算怎么破？”少年按步就班地执起一枚黑子，指尖在灯火下微凉。\n\n"
        f"　　“不必破局，掀了棋盘便是。”窗外骤雨初歇，檐角滴水声清脆如玉。\n\n"
        f"　　案头铜炉青烟袅袅，旧账本上还留着三年前未曾了结的线索，静待下一章揭晓。\n"
    )


def _init_fixture() -> dict[str, Any]:
    books: dict[str, dict[str, Any]] = {}
    chapters_by_book: dict[str, list[dict[str, Any]]] = {}
    contents: dict[tuple[str, str], str] = {}
    revisions: list[dict[str, Any]] = []
    settings_docs: dict[str, dict[str, str]] = {}
    trash_items: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []

    # 书籍 1：重点续读书（含 2 卷，第二卷 150 章用于真实验证千章虚拟滚动窗口！）
    b1_id = "qingshan_ji"
    b1_chaps: list[dict[str, Any]] = []
    for i in range(1, 13):
        fname = f"第{i:03d}章_雪夜访故人{i}.md"
        rp = f"第一卷_长安风雪/{fname}"
        title = f"第{i:03d}章 雪夜访故人{i}"
        text = _make_sample_content("青山纪事", i, title)
        contents[(b1_id, rp)] = text
        b1_chaps.append({
            "rel_path": rp,
            "filename": fname,
            "title": title,
            "volume": "第一卷_长安风雪",
            "volume_order": 1,
            "chapter_order": i,
            "word_count": len(text.replace(" ", "").replace("\n", "")),
            "char_count": len(text.replace(" ", "").replace("\n", "")),
            "updated_at": NOW - (200 - i) * 60,
            "read_percent": 100 if i < 5 else (72 if i == 5 else 0),
            "char_offset": 120 if i == 5 else 0,
            "scroll_ratio": 0.72 if i == 5 else 0.0,
            "is_last_read": i == 5,
        })
    for i in range(13, 163):
        fname = f"第{i:03d}章_星河问剑{i}.md"
        rp = f"第二卷_星河万里/{fname}"
        title = f"第{i:03d}章 星河问剑{i}"
        text = _make_sample_content("青山纪事", i, title)
        contents[(b1_id, rp)] = text
        b1_chaps.append({
            "rel_path": rp,
            "filename": fname,
            "title": title,
            "volume": "第二卷_星河万里",
            "volume_order": 2,
            "chapter_order": i,
            "word_count": 3100 + (i % 7) * 80,
            "char_count": 3100 + (i % 7) * 80,
            "updated_at": NOW - (165 - i) * 60,
            "read_percent": 0,
            "char_offset": 0,
            "scroll_ratio": 0.0,
            "is_last_read": False,
        })

    chapters_by_book[b1_id] = b1_chaps
    books[b1_id] = {
        "id": b1_id,
        "book_id": b1_id,
        "title": "青山纪事",
        "author": "墨枢居士",
        "genre": "东方玄幻 / 权谋",
        "novel_type": "million_long",
        "scale_type": "million_long",
        "status": "serial",
        "description": "一盏残灯照见长安旧事，少年执卷入局，以笔墨重定山河秩序。",
        "tags": ["国风", "群像", "权谋"],
        "cover_url": f"/api/novel/cover?book={b1_id}&v=1",
        "cover_version": 1,
        "chapter_count": len(b1_chaps),
        "word_count": sum(c["word_count"] for c in b1_chaps),
        "latest_chapter_title": b1_chaps[-1]["title"],
        "latest_chapter_rel_path": b1_chaps[-1]["rel_path"],
        "updated_at": NOW - 60,
        "in_bookshelf": True,
        "is_pinned": True,
        "read_status": "reading",
        "last_opened_at": NOW - 30,
        "last_read_rel_path": b1_chaps[4]["rel_path"],
        "last_read_chapter": b1_chaps[4]["filename"],
        "last_read_chapter_title": b1_chaps[4]["title"],
        "last_read_percent": 72,
        "last_char_offset": 120,
        "last_scroll_ratio": 0.72,
        "last_read_at": NOW - 30,
        "active_task": None,
    }
    settings_docs[b1_id] = {
        "01_世界观设定.md": "# 世界观\n\n九州分为九大书院，灵脉随文心潮汐起伏。",
        "02_人物卡.md": "# 核心人物\n\n- 沈砚：寒门画师，掌墨枢古印。\n- 陆昭宁：长安司天监女官。",
        "03_主线细纲.md": "# 主线细纲\n\n第163章：雪夜密信送抵西市，真相初现。",
    }
    revisions.append({
        "id": 1,
        "book_id": b1_id,
        "rel_path": b1_chaps[4]["rel_path"],
        "source": "manual",
        "note": "初稿保存前自动快照",
        "content": _make_sample_content("青山纪事", 5, b1_chaps[4]["title"]).replace("掀了棋盘便是", "先观其变再定"),
        "word_count": 132,
        "content_sha256": "rev1sha",
        "created_at": NOW - 3600,
    })

    # 额外 26 本虚构书，验证 24 本/页分页、筛选与排序
    extra_specs = [
        ("yunhai_xingzhou", "云海星舟录", "科幻修真", "serial", True, "reading"),
        ("gucheng_huaying", "旧城花影集", "古言轻悬疑", "completed", True, "completed"),
        ("xueling_changge", "雪岭长歌", "历史架空", "serial", False, "unread"),
        ("qingci_qitan", "青瓷奇谈", "民俗志怪", "completed", False, "unread"),
    ]
    for idx in range(26):
        if idx < len(extra_specs):
            bid, title, genre, st, shelf, rstat = extra_specs[idx]
        else:
            bid = f"demo_book_{idx:02d}"
            title = f"山海拾遗录·卷{idx}"
            genre = "奇幻冒险" if idx % 2 == 0 else "历史演义"
            st = "completed" if idx % 3 == 0 else "serial"
            shelf = idx < 8
            rstat = "reading" if shelf else "unread"
        rp = f"第一卷/第001章_启程.md"
        ctitle = "第001章 启程"
        txt = _make_sample_content(title, 1, ctitle)
        contents[(bid, rp)] = txt
        chapters_by_book[bid] = [{
            "rel_path": rp,
            "filename": "第001章_启程.md",
            "title": ctitle,
            "volume": "第一卷",
            "volume_order": 1,
            "chapter_order": 1,
            "word_count": 2800,
            "char_count": 2800,
            "updated_at": NOW - (idx + 2) * 3600,
            "read_percent": 35 if shelf else 0,
            "char_offset": 0,
            "scroll_ratio": 0.35 if shelf else 0.0,
            "is_last_read": shelf,
        }]
        books[bid] = {
            "id": bid,
            "book_id": bid,
            "title": title,
            "author": f"作者{idx % 5 + 1}",
            "genre": genre,
            "novel_type": "short_story" if idx % 4 == 0 else "million_long",
            "scale_type": "short_story" if idx % 4 == 0 else "million_long",
            "status": st,
            "description": f"《{title}》虚构隔离预览样本作品简介。",
            "tags": [genre.split("/")[0].strip()],
            "cover_url": f"/api/novel/cover?book={bid}&v=1",
            "cover_version": 1,
            "chapter_count": 1,
            "word_count": 2800 + idx * 1200,
            "latest_chapter_title": ctitle,
            "latest_chapter_rel_path": rp,
            "updated_at": NOW - (idx + 2) * 3600,
            "in_bookshelf": shelf,
            "is_pinned": False,
            "read_status": rstat,
            "last_opened_at": NOW - (idx + 2) * 3600 if shelf else 0.0,
            "last_read_rel_path": rp if shelf else "",
            "last_read_chapter": "第001章_启程.md" if shelf else "",
            "last_read_chapter_title": ctitle if shelf else "",
            "last_read_percent": 35 if shelf else 0,
            "last_char_offset": 0,
            "last_scroll_ratio": 0.35 if shelf else 0.0,
            "last_read_at": NOW - (idx + 2) * 3600 if shelf else 0.0,
            "active_task": None,
        }
        settings_docs[bid] = {"01_核心设定.md": f"# 《{title}》核心设定\n\n虚构预览设定集。"}

    trash_items.append({
        "trash_id": "trash_demo_001",
        "entity_type": "chapter",
        "book_id": b1_id,
        "rel_path": "第一卷_长安风雪/第000章_废弃序章.md",
        "title": "第000章 废弃序章",
        "deleted_at": NOW - 7200,
    })

    return {
        "books": books,
        "chapters": chapters_by_book,
        "contents": contents,
        "revisions": revisions,
        "settings": settings_docs,
        "trash": trash_items,
        "tasks": tasks,
        "app_settings": {
            "deepseek_api_key": "",
            "deepseek_base_url": "https://api.deepseek.com",
            "deepseek_model": "deepseek-flash",
            "default_engine": "deepseek",
            "default_effort": "high",
            "target_words": 3000,
            "min_words": 2600,
            "max_words": 3600,
            "context_budget": 24000,
            "auto_write_enabled": False,
            "auto_write_chapters": 5,
            "auto_write_time": "06:00",
            "auto_write_engine_order": ["antigravity", "codex", "deepseek"],
            "auto_write_fallback": True,
            "enable_review_loop": True,
            "default_platform": "tomato",
        },
        "pending_drafts": {},
        "notes": {},
        "bridge": {
            "is_cloud": True,
            "online": True,
            "stale": False,
            "paired": True,
            "desktop_id": "preview-desktop-01",
            "desktop_name": "DESKTOP-PREVIEW",
            "app_version": "3.3.0",
            "last_seen_at": NOW,
            "status": "connected",
            "enabled": True,
            "connected": True,
            "cloud_url": "https://scientificexploration.art/novel",
            "last_error": "",
            "active_remote_tasks": 0,
        },
    }


STATE = _init_fixture()


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "app_name": "墨枢书阁",
        "version": "3.3.0",
        "version_code": 30300,
        "is_cloud": bool(STATE["bridge"]["is_cloud"]),
        "local_db_healthy": True,
        "redis_mode": "memory",
        "books_count": len(STATE["books"]),
        "active_tasks_count": sum(1 for t in STATE["tasks"] if t["status"] in ("queued", "running")),
        "legacy_bridge_warning": {"detected": False, "processes": [], "message": ""},
    }


@app.get("/api/version")
@app.get("/novel/api/version")
def version() -> dict[str, Any]:
    return {
        "ok": True,
        "version": "3.3.0",
        "version_code": 30300,
        "app_name": "墨枢书阁",
        "apk_version": "2.5.1",
        "versionCode": 28,
        "versionName": "2.5.1",
        "desktop_latest": None,
    }


@app.get("/api/updates/latest")
def updates_latest() -> dict[str, Any]:
    return {
        "ok": True,
        "app_name": "墨枢书阁",
        "server_version": "3.3.0",
        "server_version_code": 30300,
        "checked_at": int(time.time()),
        "windows": None,
        "android": None,
        "packages": [],
    }


@app.get("/api/update/status")
@app.post("/api/update/check")
@app.post("/api/update/config")
def update_status_mock() -> dict[str, Any]:
    return {
        "ok": True,
        "is_cloud": bool(STATE["bridge"]["is_cloud"]),
        "status": "latest",
        "current_version": "3.3.0",
        "current_version_code": 30300,
        "auto_check": True,
        "progress": 0,
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "message": "当前已是最新版本 v3.3.0",
        "update": None,
        "server_package": None,
        "can_self_replace": False,
        "last_checked_at": time.time(),
    }


@app.get("/api/novel/books")
def list_books() -> dict[str, Any]:
    books = list(STATE["books"].values())
    books.sort(key=lambda b: (1 if b["is_pinned"] else 0, b["last_read_at"], b["updated_at"]), reverse=True)
    read_list = [b for b in books if b["last_read_at"] > 0 and b["last_read_rel_path"]]
    return {"ok": True, "books": books, "last_read_book": read_list[0] if read_list else None}


@app.post("/api/novel/books")
@app.post("/api/novel/books/create")
def create_book(body: dict[str, Any]) -> dict[str, Any]:
    title = str(body.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="书名不能为空")
    bid = f"book_{int(time.time())}"
    rp = "第一卷/第001章_开篇.md"
    STATE["contents"][(bid, rp)] = _make_sample_content(title, 1, "第001章 开篇")
    STATE["chapters"][bid] = [{
        "rel_path": rp, "filename": "第001章_开篇.md", "title": "第001章 开篇",
        "volume": "第一卷", "volume_order": 1, "chapter_order": 1,
        "word_count": 120, "char_count": 120, "updated_at": time.time(),
        "read_percent": 0, "char_offset": 0, "scroll_ratio": 0.0, "is_last_read": False,
    }]
    book = {
        "id": bid, "book_id": bid, "title": title, "author": str(body.get("author") or "作者"),
        "genre": str(body.get("genre") or "网文连载"), "novel_type": str(body.get("novel_type") or "million_long"),
        "scale_type": str(body.get("novel_type") or "million_long"), "status": "serial",
        "description": str(body.get("description") or ""), "tags": list(body.get("tags") or []),
        "cover_url": f"/api/novel/cover?book={bid}&v=1", "cover_version": 1,
        "chapter_count": 1, "word_count": 120, "latest_chapter_title": "第001章 开篇",
        "latest_chapter_rel_path": rp, "updated_at": time.time(),
        "in_bookshelf": True, "is_pinned": False, "read_status": "unread",
        "last_opened_at": time.time(), "last_read_rel_path": "", "last_read_chapter": "",
        "last_read_chapter_title": "", "last_read_percent": 0, "last_char_offset": 0,
        "last_scroll_ratio": 0.0, "last_read_at": 0.0, "active_task": None,
    }
    STATE["books"][bid] = book
    STATE["settings"][bid] = {"01_核心设定.md": f"# 《{title}》核心设定\n\n待补充。"}
    return {"ok": True, "book_id": bid, "book": book, "meta": book, "init_task_id": None}


@app.patch("/api/novel/books/{book_id}")
@app.post("/api/novel/book_meta")
def patch_book(body: dict[str, Any], book_id: str = "") -> dict[str, Any]:
    bid = book_id or str(body.get("book_id") or "")
    book = STATE["books"].get(bid)
    if not book:
        raise HTTPException(status_code=404, detail="未找到作品")
    for k in ("title", "author", "genre", "novel_type", "status", "description", "tags"):
        if k in body and body[k] is not None:
            book[k] = body[k]
    return {"ok": True, "book_id": bid, "meta": book, "book": book}


@app.delete("/api/novel/books/{book_id}")
@app.post("/api/novel/delete_book")
def delete_book(book_id: str = "", body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    bid = book_id or str((body or {}).get("book_id") or "")
    book = STATE["books"].pop(bid, None)
    if not book:
        raise HTTPException(status_code=404, detail="未找到作品")
    tid = f"trash_book_{bid}"
    STATE["trash"].insert(0, {"trash_id": tid, "entity_type": "book", "book_id": bid, "rel_path": "", "title": book["title"], "deleted_at": time.time()})
    return {"ok": True, "book_id": bid, "trash_id": tid, "message": f"《{book['title']}》已移入回收站"}


@app.post("/api/novel/bookshelf")
def update_bookshelf(body: dict[str, Any]) -> dict[str, Any]:
    bid = str(body.get("book_id") or "")
    book = STATE["books"].get(bid)
    if not book:
        raise HTTPException(status_code=404, detail="未找到作品")
    action = body.get("action")
    if action == "toggle":
        book["in_bookshelf"] = not book["in_bookshelf"]
    elif action == "add":
        book["in_bookshelf"] = True
    elif action == "remove":
        book["in_bookshelf"] = False
    elif "in_bookshelf" in body:
        book["in_bookshelf"] = bool(body["in_bookshelf"])
    if "is_pinned" in body:
        book["is_pinned"] = bool(body["is_pinned"])
    if body.get("read_status") in ("reading", "completed", "unread"):
        book["read_status"] = body["read_status"]
    if body.get("touch_opened"):
        book["last_opened_at"] = time.time()
    return {
        "ok": True, "book_id": bid, "in_bookshelf": book["in_bookshelf"],
        "is_pinned": book["is_pinned"], "read_status": book["read_status"],
        "last_opened_at": book["last_opened_at"],
    }


@app.get("/api/novel/cover")
def cover(book: str) -> Response:
    b = STATE["books"].get(book)
    title = escape((b["title"] if b else book)[:12])
    genre = escape((b.get("genre") if b else "连载精选")[:10])
    palettes = [
        ("#D87250", "#A6452B", "#FFF5EE"),
        ("#4C74AE", "#2C4C78", "#EEF4FF"),
        ("#4E826A", "#2E5947", "#ECF9F2"),
        ("#836895", "#563E68", "#F7F1FC"),
        ("#C08C49", "#8E5F24", "#FFF8EB"),
        ("#536E85", "#32495D", "#EFF5FA"),
    ]
    idx = sum(ord(ch) for ch in book) % len(palettes)
    c1, c2, fg = palettes[idx]
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 480">'
        f'<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/></linearGradient></defs>'
        '<rect width="360" height="480" fill="url(#bg)"/>'
        '<rect x="0" y="0" width="22" height="480" fill="#000" fill-opacity="0.14"/>'
        '<rect x="22" y="0" width="4" height="480" fill="#FFF" fill-opacity="0.18"/>'
        f'<text x="48" y="88" font-size="18" font-weight="600" fill="{fg}" fill-opacity="0.82" font-family="sans-serif">{genre}</text>'
        f'<text x="48" y="210" font-size="38" font-weight="800" fill="#FFFFFF" font-family="sans-serif">{title}</text>'
        '<line x1="48" y1="242" x2="128" y2="242" stroke="#FFFFFF" stroke-opacity="0.55" stroke-width="4" stroke-linecap="round"/>'
        '<text x="48" y="424" font-size="15" font-weight="600" fill="#FFFFFF" fill-opacity="0.72" font-family="sans-serif">墨枢书阁</text>'
        '</svg>'
    )
    return Response(content=svg.encode("utf-8"), media_type="image/svg+xml")


@app.get("/api/novel/chapters")
def chapters(book: str) -> dict[str, Any]:
    b = STATE["books"].get(book)
    chaps = STATE["chapters"].get(book)
    if not b or chaps is None:
        raise HTTPException(status_code=404, detail="未找到小说")
    vols_map: dict[str, dict[str, Any]] = {}
    prog_map: dict[str, dict[str, Any]] = {}
    for c in chaps:
        v = vols_map.setdefault(c["volume"], {"volume": c["volume"], "volume_order": c["volume_order"], "chapter_count": 0, "word_count": 0, "chapters": []})
        v["chapters"].append(c)
        v["chapter_count"] += 1
        v["word_count"] += c["word_count"]
        if c["read_percent"] > 0:
            prog_map[c["rel_path"]] = {"read_percent": c["read_percent"], "char_offset": c["char_offset"], "scroll_ratio": c["scroll_ratio"], "updated_at": c["updated_at"]}
    return {
        "ok": True,
        "book_id": book,
        "book_title": b["title"],
        "volumes": list(vols_map.values()),
        "chapters": chaps,
        "last_read_rel_path": b["last_read_rel_path"],
        "last_read_chapter": b["last_read_chapter"],
        "last_read_percent": b["last_read_percent"],
        "last_char_offset": b["last_char_offset"],
        "last_scroll_ratio": b["last_scroll_ratio"],
        "chapter_progress_map": prog_map,
    }


@app.get("/api/novel/chapter")
def chapter(book: str, rel_path: str = "", file: str = "") -> dict[str, Any]:
    chaps = STATE["chapters"].get(book)
    if chaps is None:
        raise HTTPException(status_code=404, detail="未找到小说")
    ref = rel_path or file
    target = next((c for c in chaps if c["rel_path"] == ref or c["filename"] == ref), None)
    if not target:
        raise HTTPException(status_code=404, detail="未找到章节")
    rp = target["rel_path"]
    text = STATE["contents"].get((book, rp), "")
    idx = chaps.index(target)
    prev_tail = STATE["contents"].get((book, chaps[idx - 1]["rel_path"]), "")[-800:] if idx > 0 else ""
    pending = (
        {"draft_id": "draft_preview_1", "content": text + "\n　　（AI 审稿修订建议：增加一段风雪环境描写以强化张力。）", "created_at": NOW - 120, "source": "ai"}
        if book == "qingshan_ji" and idx == 4
        else None
    )
    return {
        "ok": True, "book_id": book, "rel_path": rp, "filename": target["filename"], "volume": target["volume"],
        "title": target["title"], "content": text, "word_count": target["word_count"], "content_sha256": "previewsha",
        "updated_at": target["updated_at"], "prev_chapter_tail": prev_tail, "pending_draft": pending,
        "audit": {"dialogue_ratio": 0.34, "read_minutes": 4, "typo_hits": [], "sensitive_hits": [], "layout_warnings": []},
    }


@app.post("/api/novel/save_chapter")
def save_chapter(body: dict[str, Any]) -> dict[str, Any]:
    book = str(body.get("book") or "")
    rp = str(body.get("rel_path") or body.get("file") or "")
    content = str(body.get("content") or "")
    old = STATE["contents"].get((book, rp))
    rev_id = None
    if old is not None and old != content:
        rev_id = len(STATE["revisions"]) + 1
        STATE["revisions"].insert(0, {"id": rev_id, "book_id": book, "rel_path": rp, "source": body.get("source") or "manual", "note": body.get("note") or "", "content": old, "word_count": len(old), "content_sha256": f"rev{rev_id}", "created_at": time.time()})
    STATE["contents"][(book, rp)] = content
    return {"ok": True, "rel_path": rp, "filename": Path(rp).name, "volume": body.get("volume") or "第一卷", "word_count": len(content.replace(" ", "").replace("\n", "")), "revision_id": rev_id, "audit": {}}


@app.post("/api/novel/progress")
def save_progress(body: dict[str, Any]) -> dict[str, Any]:
    bid = str(body.get("book_id") or body.get("book") or "")
    ref = str(body.get("rel_path") or body.get("chapter_file") or body.get("file") or "")
    book = STATE["books"].get(bid)
    chaps = STATE["chapters"].get(bid) or []
    target = next((c for c in chaps if c["rel_path"] == ref or c["filename"] == ref), None)
    if book and target:
        pct = int(body.get("read_percent") or 0)
        target["read_percent"] = pct
        target["char_offset"] = int(body.get("char_offset") or 0)
        target["scroll_ratio"] = float(body.get("scroll_ratio") or 0.0)
        book.update(last_read_rel_path=target["rel_path"], last_read_chapter=target["filename"], last_read_chapter_title=target["title"], last_read_percent=pct, last_read_at=time.time())
    return {"ok": True, "rel_path": target["rel_path"] if target else ref}


@app.get("/api/novel/revisions")
def list_revs(book: str, rel_path: str = "", file: str = "") -> dict[str, Any]:
    ref = rel_path or file
    items = [
        {k: v for k, v in r.items() if k != "content"}
        for r in STATE["revisions"]
        if r["book_id"] == book and (r["rel_path"] == ref or Path(r["rel_path"]).name == ref)
    ]
    return {"ok": True, "revisions": items}


@app.get("/api/novel/revisions/{rev_id}")
def rev_detail(rev_id: int) -> dict[str, Any]:
    rev = next((r for r in STATE["revisions"] if r["id"] == rev_id), None)
    if not rev:
        raise HTTPException(status_code=404, detail="快照不存在")
    cur = STATE["contents"].get((rev["book_id"], rev["rel_path"]), "")
    return {"ok": True, "revision": {**rev, "current_content": cur, "diff_lines": [{"type": "delete", "text": "旧版段落示例"}, {"type": "insert", "text": "新版段落示例"}]}}


@app.post("/api/novel/revisions/{rev_id}/restore")
def rev_restore(rev_id: int) -> dict[str, Any]:
    rev = next((r for r in STATE["revisions"] if r["id"] == rev_id), None)
    if not rev:
        raise HTTPException(status_code=404, detail="快照不存在")
    STATE["contents"][(rev["book_id"], rev["rel_path"])] = rev["content"]
    return {"ok": True, "rel_path": rev["rel_path"], "content": rev["content"], "backup_revision_id": rev_id, "word_count": rev["word_count"]}


@app.get("/api/novel/trash")
def get_trash(book: str = "") -> dict[str, Any]:
    items = [x for x in STATE["trash"] if not book or x["book_id"] == book]
    return {"ok": True, "items": items}


@app.post("/api/novel/trash/restore")
def restore_trash(body: dict[str, Any]) -> dict[str, Any]:
    tid = str(body.get("trash_id") or "")
    item = next((x for x in STATE["trash"] if x["trash_id"] == tid), None)
    if not item:
        raise HTTPException(status_code=404, detail="回收站条目不存在")
    STATE["trash"].remove(item)
    return {"ok": True, "trash_id": tid, "restored_path": item["rel_path"], "entity_type": item["entity_type"], "book_id": item["book_id"]}


def _preview_setting_cat(fname: str) -> str:
    if any(k in fname for k in ("人物", "角色", "阵营")):
        return "characters"
    if any(k in fname for k in ("大纲", "细纲", "主线", "分卷")):
        return "outline"
    if any(k in fname for k in ("账本", "伏笔", "线索")):
        return "ledger"
    if any(k in fname for k in ("简介", "文案", "宣推")):
        return "synopsis"
    if any(k in fname for k in ("世界", "设定", "规则", "体系", "背景")):
        return "world"
    return "other"


@app.get("/api/novel/settings")
def get_settings(book: str) -> dict[str, Any]:
    docs = STATE["settings"].get(book) or {}
    return {
        "ok": True,
        "settings": [
            {
                "filename": k,
                "title": Path(k).stem,
                "category": _preview_setting_cat(k),
                "size": len(v.encode("utf-8")),
                "updated_at": NOW,
            }
            for k, v in docs.items()
        ],
    }


@app.get("/api/novel/setting")
def get_setting(book: str, file: str) -> dict[str, Any]:
    docs = STATE["settings"].get(book) or {}
    if file not in docs:
        raise HTTPException(status_code=404, detail="设定不存在")
    return {"ok": True, "filename": file, "title": Path(file).stem, "category": _preview_setting_cat(file), "content": docs[file]}


@app.post("/api/novel/setting")
@app.post("/api/novel/save_setting")
def save_setting(body: dict[str, Any]) -> dict[str, Any]:
    book = str(body.get("book") or "")
    fname = str(body.get("file") or "")
    STATE["settings"].setdefault(book, {})[fname] = str(body.get("content") or "")
    return {"ok": True, "filename": fname}


@app.get("/api/novel/writing_memory")
def writing_memory(book: str) -> dict[str, Any]:
    chars = [
        {"name": "沈砚", "detail": "潜伏西市，持有墨枢古印", "source": "02_人物卡.md", "offset": 0, "status": "潜伏西市"},
        {"name": "陆昭宁", "detail": "司天监女官，已识破伪账", "source": "02_人物卡.md", "offset": 36, "status": "暗中调查"},
    ]
    return {
        "ok": True,
        "book_id": book,
        "ready": True,
        "characters": chars,
        "characters_map": {c["name"]: {"detail": c["detail"], "source": c["source"], "offset": c["offset"]} for c in chars},
        "synopsis": "一盏残灯照见长安旧事，少年执卷入局。",
        "open_threads": [
            {"id": "th_01", "title": "三年前旧账本缺失的第七页", "planted_chapter": 12, "status": "open", "detail": "落款印鉴与司天监密档一致"},
            {"id": "th_02", "title": "雪夜密信中的青铜钥匙", "planted_chapter": 88, "status": "open", "detail": "尚未开启太液池密室"},
        ],
        "review_history": [
            {"chapter": 162, "verdict": "pass", "issues": [], "timestamp": NOW - 600, "engine": "deepseek"},
            {"chapter": 161, "verdict": "revised", "issues": ["对白衔接润色"], "timestamp": NOW - 3600, "engine": "codex"},
        ],
        "last_hook": "檐角滴水声骤停，门外传来三轻一重的叩门暗号。",
        "pending_drafts": list(STATE["pending_drafts"].get(book) or []),
        "summary_stats": {"indexed_chapters": 162, "open_threads_count": 2, "characters_count": len(chars)},
    }


@app.delete("/api/novel/pending_draft")
def discard_pending_draft(book: str = "", draft_id: str = "") -> dict[str, Any]:
    items = STATE["pending_drafts"].get(book) or []
    before = len(items)
    STATE["pending_drafts"][book] = [d for d in items if d.get("draft_id") != draft_id]
    return {"ok": True, "book_id": book, "draft_id": draft_id, "discarded": len(STATE["pending_drafts"][book]) < before}


@app.get("/api/novel/outline_check")
def outline_check(book: str, count: int = 1) -> dict[str, Any]:
    return {
        "ok": True,
        "check": {
            "ready": True, "book_id": book, "start_chapter": 163, "current_max": 162,
            "target_count": count, "missing_chapters": [], "summary": "细纲完备，可直接连载续写", "details": [],
        },
    }


@app.get("/api/novel/engines")
@app.post("/api/novel/engines/refresh")
def engines() -> dict[str, Any]:
    bridge = STATE["bridge"]
    bridge_online = bool(bridge.get("online"))
    is_cloud = bool(bridge.get("is_cloud"))
    remote_reason = "" if (not is_cloud or bridge_online) else "Windows 电脑桌面端当前离线，请打开电脑上的「墨枢书阁」并保持云端桥接在线。"
    return {
        "ok": True,
        "engines": [
            {
                "id": "deepseek",
                "name": "DeepSeek (官方直连 API)",
                "available": True,
                "default_model": "deepseek-flash",
                "models": [
                    {
                        "id": "deepseek-flash",
                        "name": "deepseek-flash (DeepSeek-V4.1-Flash 官方主力)",
                        "label": "deepseek-flash (DeepSeek-V4.1-Flash 官方主力)",
                        "efforts": [
                            {"id": "high", "name": "深度思考 (High)"},
                            {"id": "max", "name": "极限推演 (Max)"},
                            {"id": "low", "name": "快速思考 (Low)"},
                            {"id": "none", "name": "非思考极速 (None)"},
                        ],
                        "default_effort": "high",
                    },
                    {
                        "id": "deepseek-v4-pro",
                        "name": "deepseek-v4-pro (DeepSeek-V4-Pro 旗舰专业)",
                        "label": "deepseek-v4-pro (DeepSeek-V4-Pro 旗舰专业)",
                        "efforts": [
                            {"id": "high", "name": "旗舰深度 (High)"},
                            {"id": "max", "name": "极限推演 (Max)"},
                            {"id": "low", "name": "快速推理 (Low)"},
                            {"id": "none", "name": "标准创作 (None)"},
                        ],
                        "default_effort": "high",
                    },
                ],
                "reason": "",
            },
            {
                "id": "antigravity",
                "name": "Antigravity 本地引擎",
                "available": (not is_cloud) or bridge_online,
                "remote_desktop": is_cloud,
                "desktop_only": False,
                "bridge_online": bridge_online,
                "default_model": "gemini-pro" if ((not is_cloud) or bridge_online) else "",
                "models": (
                    [{"id": "gemini-pro", "label": "Gemini Pro", "efforts": ["medium", "high"]}]
                    if ((not is_cloud) or bridge_online)
                    else []
                ),
                "reason": remote_reason,
            },
            {
                "id": "codex",
                "name": "ChatGPT（Codex）",
                "available": (not is_cloud) or bridge_online,
                "remote_desktop": is_cloud,
                "desktop_only": False,
                "bridge_online": bridge_online,
                "default_model": "gpt-5.4" if ((not is_cloud) or bridge_online) else "",
                "models": (
                    [{"id": "gpt-5.4", "label": "GPT-5.4", "efforts": ["medium", "high"]}]
                    if ((not is_cloud) or bridge_online)
                    else []
                ),
                "reason": remote_reason,
            },
        ],
        "updated_at": NOW,
        "is_cloud": is_cloud,
        "bridge": {
            "online": bridge_online,
            "paired": bool(bridge.get("paired")),
            "desktop_name": str(bridge.get("desktop_name") or ""),
            "last_seen_at": float(bridge.get("last_seen_at") or 0.0),
        },
    }


@app.post("/api/novel/engines/wake")
def wake_engine(body: dict[str, Any]) -> dict[str, Any]:
    eng = str(body.get("engine") or "deepseek")
    bridge = STATE["bridge"]
    if bridge.get("is_cloud") and eng in ("antigravity", "codex") and not bridge.get("online"):
        return {
            "ok": False,
            "engine": eng,
            "bridge_offline": True,
            "message": "Windows 电脑桌面端当前离线，无法唤醒本地引擎。请先启动电脑端「墨枢书阁」并确认桥接在线。",
        }
    return {
        "ok": True,
        "engine": eng,
        "remote_desktop": bool(bridge.get("is_cloud") and eng in ("antigravity", "codex")),
        "message": f"预览模式：{eng} 引擎连通正常",
    }


@app.get("/api/novel/bridge/status")
def bridge_status() -> dict[str, Any]:
    return {"ok": True, **deepcopy(STATE["bridge"])}


@app.post("/api/novel/bridge/pair_code")
def bridge_pair_code() -> dict[str, Any]:
    now_ts = time.time()
    return {"ok": True, "code": "K7M9P2QR", "expires_at": now_ts + 300, "ttl_seconds": 300}


@app.post("/api/novel/bridge/connect")
def bridge_connect(body: dict[str, Any]) -> dict[str, Any]:
    code_or_key = str(body.get("code_or_key") or "").strip()
    if not code_or_key:
        raise HTTPException(status_code=400, detail="请输入配对码或设备通行密钥")
    cloud_url = str(body.get("cloud_url") or STATE["bridge"]["cloud_url"]).strip()
    STATE["bridge"].update(
        online=True,
        stale=False,
        paired=True,
        enabled=True,
        connected=True,
        status="connected",
        cloud_url=cloud_url,
        last_seen_at=time.time(),
        last_error="",
    )
    return {"ok": True, **deepcopy(STATE["bridge"]), "message": "预览模式：已配对并连接云端桥接"}


@app.post("/api/novel/bridge/reconnect")
def bridge_reconnect() -> dict[str, Any]:
    STATE["bridge"].update(online=True, stale=False, connected=True, status="connected", last_seen_at=time.time(), last_error="")
    return {"ok": True, **deepcopy(STATE["bridge"]), "message": "预览模式：已触发云端桥接重连"}


@app.post("/api/novel/bridge/disconnect")
def bridge_disconnect() -> dict[str, Any]:
    STATE["bridge"].update(online=False, stale=False, paired=False, enabled=False, connected=False, status="unconfigured", desktop_name="", last_seen_at=0.0)
    return {"ok": True, **deepcopy(STATE["bridge"]), "disconnected": True}


@app.get("/api/novel/tasks")
def get_tasks(book: str = "") -> dict[str, Any]:
    items = [t for t in STATE["tasks"] if not book or t["book_id"] == book]
    return {"ok": True, "tasks": items, "active_count": sum(1 for t in STATE["tasks"] if t["status"] in ("queued", "running"))}


@app.post("/api/novel/tasks")
def submit_task(body: dict[str, Any]) -> dict[str, Any]:
    tid = f"task_{int(time.time() * 1000)}"
    workflow = str(body.get("workflow") or "serial")
    eng = str(body.get("engine") or "deepseek")
    exec_mode = "remote_desktop" if (STATE["bridge"].get("is_cloud") and eng in ("antigravity", "codex")) else "local"
    target_doc = str((body.get("params") or {}).get("target_doc") or "")
    task = {
        "task_id": tid, "book_id": str(body.get("book_id") or "qingshan_ji"),
        "workflow": workflow, "engine": eng,
        "model": str(body.get("model") or "deepseek-flash"), "effort": str(body.get("effort") or "high"),
        "execution_mode": exec_mode, "params": {"execution_mode": exec_mode},
        "status": "completed", "stage": "done", "progress": 100, "chapter_count": int(body.get("count") or 1),
        "prompt": str(body.get("prompt") or ""), "logs": ["[预览模式] 模拟任务执行完毕"],
        "result": {"ok": True, "summary": "预览模式任务执行完毕", "content": "预览模式模拟生成的设定或正文结果。", "target_doc": target_doc},
        "error": "", "created_at": time.time(), "updated_at": time.time(),
    }
    STATE["tasks"].insert(0, task)
    return {"ok": True, "task_id": tid, "task": task}


@app.get("/api/novel/tasks/stream")
async def tasks_stream() -> StreamingResponse:
    async def gen():
        snap = json.dumps({"tasks": STATE["tasks"], "active_count": 0}, ensure_ascii=False)
        yield f"event: snapshot\ndata: {snap}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream; charset=utf-8")


@app.get("/api/novel/auto_write/status")
def auto_write_status() -> dict[str, Any]:
    return {
        "ok": True,
        "enabled": bool(STATE["app_settings"].get("auto_write_enabled", False)),
        "status": "ready",
        "active_engine": "deepseek",
        "message": "三引擎探针检测正常，可随时触发连更",
        "last_run_date": time.strftime("%Y-%m-%d"),
        "last_run_time": NOW - 1800,
        "probe_reports": {
            "antigravity": {"ok": True, "message": "Antigravity 本地引擎在线就绪", "timestamp": NOW - 1800},
            "codex": {"ok": True, "message": "Codex 桌面端连接就绪", "timestamp": NOW - 1800},
            "deepseek": {"ok": True, "message": "DeepSeek 官方直连 API 余额充足", "timestamp": NOW - 1800},
        },
        "novel_reports": {
            "qingshan_ji": {
                "ok": True,
                "step": "ready",
                "chapter_range": "第163至167章",
                "target_count": 5,
                "completed_chapters": 5,
                "task_status": "completed",
                "latest_log": "细纲齐备，模拟连更完成",
            }
        },
        "settings": {
            "auto_write_enabled": bool(STATE["app_settings"].get("auto_write_enabled", False)),
            "auto_write_chapters": int(STATE["app_settings"].get("auto_write_chapters", 5)),
            "auto_write_time": str(STATE["app_settings"].get("auto_write_time", "06:00")),
            "auto_write_engine_order": list(STATE["app_settings"].get("auto_write_engine_order", ["antigravity", "codex", "deepseek"])),
            "auto_write_fallback": bool(STATE["app_settings"].get("auto_write_fallback", True)),
        },
    }


@app.post("/api/novel/auto_write/trigger")
def auto_write_trigger() -> dict[str, Any]:
    return {"ok": True, "message": "预览模式已触发模拟连更", "status": auto_write_status()}


@app.get("/api/novel/tomato_clean")
def tomato_clean(book: str, rel_path: str = "", file: str = "", platform: str = "tomato") -> dict[str, Any]:
    ch = chapter(book, rel_path=rel_path, file=file)
    content = str(ch["content"] or "")
    title = str(ch["title"] or "")
    pure_title = title.split(" ", 1)[-1] if " " in title else title
    issues: list[dict[str, Any]] = []
    idx = content.find("按步就班")
    if idx >= 0:
        issues.append({
            "type": "typo",
            "category": "typo",
            "category_name": "错别字",
            "severity": "info",
            "level": "info",
            "word": "按步就班",
            "wrong": "按步就班",
            "correct": "按部就班",
            "replacement": "按部就班",
            "msg": "疑似错别字「按步就班」",
            "suggestion": "建议替换为「按部就班」",
            "start": idx,
            "end": idx + len("按步就班"),
            "context": content[max(0, idx - 10): idx + 14],
        })
    qimao_len = len(pure_title)
    qimao_ok = 0 < qimao_len <= 20
    return {
        "ok": True,
        "platform": platform,
        "rel_path": ch["rel_path"],
        "filename": ch["filename"],
        "title": title,
        "pure_title": pure_title,
        "qimao_title_ok": qimao_ok,
        "qimao_title_len": qimao_len,
        "platforms": {
            "fanqie": {"id": "fanqie", "name": "番茄小说", "title": title, "pure_title": pure_title, "valid": True, "warnings": []},
            "qimao": {"id": "qimao", "name": "七猫作家中心", "title": pure_title, "pure_title": pure_title, "pure_title_len": qimao_len, "max_title_len": 20, "title_valid": qimao_ok, "valid": qimao_ok, "warnings": []},
            "shuqi": {"id": "shuqi", "name": "书旗作家平台", "title": title, "full_title": title, "pure_title": pure_title, "valid": True, "warnings": []},
        },
        "content": content,
        "word_count": ch["word_count"],
        "paragraph_count": 4,
        "dialogue_ratio": 0.34,
        "read_minutes": 4,
        "issues": issues,
        "audit": {"score": 98 if issues else 100, "dialogue_ratio": 0.34, "read_minutes": 4, "issues": issues},
    }


@app.post("/api/novel/tomato_autofix")
def tomato_autofix(body: dict[str, Any]) -> dict[str, Any]:
    text = str(body.get("content") or "")
    wrong = str(body.get("wrong_word") or "按步就班")
    correct = str(body.get("correct_word") or "按部就班")
    cnt = text.count(wrong) if wrong else 0
    fixed = text.replace(wrong, correct) if cnt else text
    return {"ok": True, "replaced_count": cnt, "content": fixed, "title": "", "issues": [], "audit": {"score": 100}}


@app.get("/api/fanqie_books")
@app.get("/api/novel/fanqie_books")
def fanqie_books() -> dict[str, Any]:
    return {"ok": True, "books": [{"id": b["id"], "title": b["title"]} for b in STATE["books"].values()]}


@app.get("/api/fanqie_publish_list")
@app.get("/api/novel/fanqie_publish_list")
def fanqie_publish_list(book: str) -> dict[str, Any]:
    chaps = STATE["chapters"].get(book) or []
    return {
        "ok": True,
        "book_id": book,
        "chapters": [{"rel_path": c["rel_path"], "filename": c["filename"], "title": c["title"]} for c in chaps],
    }


@app.get("/api/fanqie_publish_package")
@app.get("/api/novel/fanqie_publish_package")
def fanqie_publish_package(book: str, file: str = "", rel_path: str = "") -> dict[str, Any]:
    ch = chapter(book, rel_path=rel_path, file=file)
    ext = chapter_extras(book, rel_path=ch["rel_path"])
    pure_t = ch["title"].split(" ", 1)[-1] if " " in ch["title"] else ch["title"]
    return {
        "ok": True,
        "book_id": book,
        "rel_path": ch["rel_path"],
        "chapter_title": pure_t,
        "full_title": ch["title"],
        "content": ch["content"],
        "author_note": ext["author_note"],
        "comments": ext["chapter_comments"],
        "qimao_title_ok": len(pure_t) <= 20,
    }


@app.get("/api/novel_synopsis")
@app.get("/api/novel/novel_synopsis")
def novel_synopsis(book: str) -> dict[str, Any]:
    b = STATE["books"].get(book)
    if not b:
        raise HTTPException(status_code=404, detail="未找到作品")
    return {
        "ok": True,
        "book_id": book,
        "title": b["title"],
        "short_title": b["title"][:15],
        "target_reader": "男频 / 全年龄",
        "category": b["genre"],
        "status": "连载中" if b["status"] == "serial" else "已完结",
        "contest": "无",
        "tags": b.get("tags") or [],
        "roles": ["沈砚", "陆昭宁"],
        "synopsis": b.get("description") or "",
        "synopsis_condensed": (b.get("description") or "")[:300],
    }


@app.get("/api/novel/export_tomato_zip")
def export_zip(book: str) -> Response:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("01_sample.txt", f"Preview export for {book}")
    return Response(content=buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="preview.zip"'})


@app.get("/api/novel/chapter_extras")
def chapter_extras(book: str, rel_path: str = "", file: str = "") -> dict[str, Any]:
    key = (book, rel_path or file)
    saved = STATE["notes"].get(key) or {"author_note": "感谢追读，明日加更！", "chapter_comments": ["这一章的伏笔太绝了！"]}
    return {"ok": True, "chap_dir": "ch005", "author_note": saved["author_note"], "chapter_comments": saved["chapter_comments"], "illustrations": [], "notes_stale": False, "illustrations_stale": False, "meta": saved}


@app.post("/api/novel/save_chapter_notes")
def save_notes(body: dict[str, Any]) -> dict[str, Any]:
    key = (str(body.get("book") or ""), str(body.get("rel_path") or body.get("file") or ""))
    STATE["notes"][key] = {"author_note": str(body.get("author_note") or ""), "chapter_comments": list(body.get("chapter_comments") or [])}
    return {"ok": True, "meta": STATE["notes"][key]}


@app.post("/api/novel/confirm_chapter_extras")
def confirm_extras() -> dict[str, Any]:
    return {"ok": True, "meta": {"confirmed": True}}


@app.post("/api/novel/volumes")
def create_volume(body: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "volume": str(body.get("volume") or "新分卷")}


@app.post("/api/novel/chapters/rename")
def rename_chapter(body: dict[str, Any]) -> dict[str, Any]:
    old_rel = str(body.get("rel_path") or "")
    new_fn = str(body.get("new_filename") or Path(old_rel).name)
    vol = str(body.get("new_volume") or (Path(old_rel).parts[0] if "/" in old_rel else "第一卷"))
    new_rel = f"{vol}/{new_fn}"
    return {"ok": True, "old_rel_path": old_rel, "rel_path": new_rel, "filename": new_fn, "volume": vol}


@app.post("/api/novel/chapters/reorder")
def reorder_chapters(body: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "volume": str(body.get("volume") or ""), "count": len(body.get("order") or [])}


@app.post("/api/novel/delete_chapter")
def delete_chapter(body: dict[str, Any]) -> dict[str, Any]:
    book = str(body.get("book") or "")
    rp = str(body.get("rel_path") or body.get("file") or "")
    chaps = STATE["chapters"].get(book) or []
    STATE["chapters"][book] = [c for c in chaps if c["rel_path"] != rp and c["filename"] != rp]
    tid = f"trash_ch_{int(time.time())}"
    STATE["trash"].insert(0, {"trash_id": tid, "entity_type": "chapter", "book_id": book, "rel_path": rp, "title": Path(rp).stem, "deleted_at": time.time()})
    return {"ok": True, "book_id": book, "rel_path": rp, "trash_id": tid, "message": "章节已移入回收站"}


@app.delete("/api/novel/setting")
def delete_setting(book: str, file: str) -> dict[str, Any]:
    (STATE["settings"].get(book) or {}).pop(file, None)
    return {"ok": True, "filename": file, "trash_id": f"trash_set_{int(time.time())}"}


@app.post("/api/novel/tasks/{task_id}/cancel")
def cancel_task(task_id: str) -> dict[str, Any]:
    for t in STATE["tasks"]:
        if t["task_id"] == task_id:
            t["status"] = "cancelled"
    return {"ok": True, "task_id": task_id, "status": "cancelled"}


@app.post("/api/novel/books/{book_id}/cover")
def upload_cover(book_id: str) -> dict[str, Any]:
    book = STATE["books"].get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到作品")
    book["cover_version"] = int(book.get("cover_version") or 1) + 1
    return {"ok": True, "book_id": book_id, "book": book}


@app.get("/api/novel/export_chapter_illustrations_zip")
def export_ill_zip(book: str, file: str = "") -> Response:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("readme.txt", f"Illustrations preview for {book} {file}")
    return Response(content=buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="illustrations.zip"'})


@app.get("/api/novel/app_settings")
def get_app_settings() -> dict[str, Any]:
    return {"ok": True, "settings": deepcopy(STATE["app_settings"])}


@app.post("/api/novel/app_settings")
def save_app_settings(body: dict[str, Any]) -> dict[str, Any]:
    STATE["app_settings"].update(body)
    return {"ok": True, "settings": deepcopy(STATE["app_settings"])}


@app.post("/api/novel/test_deepseek")
def test_deepseek() -> dict[str, Any]:
    return {"ok": True, "message": "预览模式模拟测试成功"}


@app.get("/api/fanqie_publisher.user.js")
@app.get("/api/novel/fanqie_publisher.user.js")
def fanqie_script() -> Response:
    return Response(content=b"// preview userscript\n", media_type="application/javascript; charset=utf-8")


def mount_frontend() -> None:
    dist = ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18744)
    opts = parser.parse_args()
    mount_frontend()
    uvicorn.run(app, host="127.0.0.1", port=opts.port, access_log=False)
else:
    mount_frontend()
