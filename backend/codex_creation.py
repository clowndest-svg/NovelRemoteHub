"""Prepare isolated Codex workspaces and track their files; never impersonate the desktop user."""
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from backend import comic_agent
from backend.comic_publication import (
    CODEX_RECEIPT, IMAGE_FILE, MANIFEST, POLICY, RECEIPT, inspect_draft, load_json,
    plain_path, publish_draft, published_files, require_publication, write_json,
)
from backend.config import COMICS_DIR, IS_CLOUD, TASKS_DIR, WORKSPACE_ROOT, assert_in_creation_workspace
from backend.db import _DB_LOCK, get_conn, sync_workspace_comics
from backend.redis_mgr import redis_mgr

_LOCK = threading.RLock()
_OPEN = {"prepared", "awaiting_user", "review_ready", "paused"}
_WAIT = "任务已在 Codex 桌面端预填，请检查工作区并点击发送。唐漫阁只跟踪候选文件，不读取 Codex 会话。"


def _local():
    if IS_CLOUD:
        raise ValueError("云端不能启动或验收桌面创作，请在本机唐漫阁打开 Codex")


def _checked(path):
    plain_path(path)
    return assert_in_creation_workspace(path)


def _component(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w-]+", value) or
            re.fullmatch(r"(?i:con|aux|prn|nul|(?:com|lpt)[1-9¹²³])", value)):
        raise ValueError("非法剧集或卷目录名称")
    return value


def _current_path():
    return _checked(TASKS_DIR / "current_task.json")


def _current():
    path = _current_path()
    if not path.exists():
        return {}
    task = load_json(path)
    # A deleted series cascades its DB tasks but not these off-library draft
    # files. Don't block the whole studio or revive them when the ID is reused.
    if task.get("db_task_id"):
        with _DB_LOCK, closing(get_conn()) as conn:
            if not conn.execute("SELECT 1 FROM creation_tasks WHERE id=? AND series_id=? AND volume_number=?",
                                (task["db_task_id"], task.get("series_id"), task.get("volume_number"))).fetchone():
                return {}
    return task


def _codex(task):
    return task.get("engine") == comic_agent.ENGINE


def _key(task):
    if _codex(task):
        return task["task_id"]
    # Bind a legacy review to its original dispatch, not merely to a series ID.
    old = [task.get(k) for k in ("series_id", "volume_number", "created_at", "dispatch_marker", "db_task_id")]
    return hashlib.sha256(json.dumps(old).encode()).hexdigest()


def _vol_info(task):
    series_dir = _checked(COMICS_DIR / _component(task["series_id"]))
    outline = load_json(_checked(series_dir / "master_outline.json"))
    volume = task["volume_number"]
    meta = next((v for v in outline["volumes"] if int(v["volume"]) == volume), None)
    if meta is None:
        raise ValueError("未找到本卷大纲")
    folder = _component(meta.get("vol_dir") or f"vol_{volume:02d}")
    return outline, meta, _checked(series_dir / folder)


def _bound_draft(task):
    _, meta, volume_dir = _vol_info(task)
    if volume_dir != Path(task["vol_dir"]) or task["planned_pages"] != int(meta.get("planned_pages", 22)):
        raise ValueError("卷目录或规划页数已变化，请重新建立创作任务")
    draft = TASKS_DIR / "comic_drafts" / task["series_id"] / volume_dir.name
    if _codex(task):
        if not re.fullmatch(r"[0-9a-f]{32}", task.get("task_id", "")):
            raise ValueError("候选任务标识无效")
        draft /= task["task_id"]
    elif not task.get("conversation_id"):
        raise ValueError("旧候选任务无效")
    if _checked(draft) != Path(task["draft_dir"]) or not draft.is_dir():
        raise ValueError("候选工作区已被移动或替换")
    return draft


def _for_volume(series, volume):
    _local()
    task = _current()
    if task.get("series_id") != series or task.get("volume_number") != volume:
        raise ValueError("这不是当前候选卷，请刷新创作台")
    return task


def _update(task, status, message):
    if task.get("status") == status and task.get("dispatch_message") == message:
        return
    task.update(status=status, dispatch_message=message)
    write_json(_current_path(), task)
    if task.get("db_task_id"):
        db_status = {"completed": "completed", "paused": "paused", "cancelled": "paused"}.get(status, "in_progress")
        with _DB_LOCK, closing(get_conn()) as conn, conn:
            conn.execute("UPDATE creation_tasks SET status=?,message=? WHERE id=?", (db_status, message, task["db_task_id"]))


def _inspection_args(task):
    if _codex(task):
        return {"task_id": task["task_id"], "require_cover": bool(task.get("require_cover"))}
    outline, _, _ = _vol_info(task)
    return {"thread_url": outline.get("chatgpt_thread_url") or "", "require_cover": bool(task.get("require_cover"))}


def _refresh(task, draft):
    legacy = not _codex(task)
    if legacy and task.get("status") != "review_ready":
        return None  # never promote a stale, unconfirmed browser task
    if task.get("status") not in _OPEN:
        return None
    receipt = draft / (RECEIPT if legacy else CODEX_RECEIPT)
    if not plain_path(receipt).is_file() and task.get("status") != "review_ready":
        return None
    try:
        review = inspect_draft(draft, task["planned_pages"], **_inspection_args(task))
    except (OSError, ValueError) as exc:
        if not legacy:
            _update(task, "awaiting_user", f"候选尚不能发布：{exc}")
        return None
    _update(task, "review_ready", "整卷原图、剧本及分镜已收齐，请人工逐页验收后发布")
    return review


def check_active_dispatch():
    if IS_CLOUD or not _LOCK.acquire(blocking=False):
        return
    try:
        task = _current()
        if _codex(task) and task.get("status") in _OPEN - {"review_ready"}:
            _refresh(task, _bound_draft(task))
    finally:
        _LOCK.release()


def _candidate_pages(draft):
    return sorted((p.name for p in draft.iterdir() if IMAGE_FILE.fullmatch(p.name) and plain_path(p).is_file()),
                  key=lambda name: (int(IMAGE_FILE.fullmatch(name)[1]), name))


def get_creation_state(series_id="changan_fox"):
    series = _checked(COMICS_DIR / _component(series_id))
    with _DB_LOCK, closing(get_conn()) as conn:
        series_row = conn.execute("SELECT title FROM series WHERE series_id=?", (series_id,)).fetchone()
        rows = conn.execute("SELECT * FROM volumes WHERE series_id=? ORDER BY volume_number", (series_id,)).fetchall()
        latest = conn.execute("SELECT * FROM creation_tasks WHERE series_id=? ORDER BY id DESC LIMIT 1", (series_id,)).fetchone()
    vols = [dict(v) for v in rows]
    active = next((v for v in vols if v["status"] == "in_progress"), None)
    pending = next((v for v in vols if v["status"] == "pending"), None)
    task = {} if IS_CLOUD else _current()
    dispatch = None
    if task.get("series_id") == series_id and task.get("draft_dir"):
        dispatch = {k: task.get(k) for k in ("status", "volume_number", "dispatch_message", "draft_dir")}
        dispatch.update(engine=task.get("engine", "legacy"), task_id=_key(task), has_draft=False, draft_pages=0,
                        requires_user_submit=_codex(task) and task.get("status") == "awaiting_user")
        if not _codex(task) and task.get("status") not in {"completed", "review_ready", "cancelled"}:
            dispatch.update(status="paused", dispatch_message="旧版创作不再跟踪。可用 Codex 创建全新的候选稿。")
        if dispatch["status"] not in {"completed", "cancelled"}:
            try:
                draft = _bound_draft(task)
                dispatch.update(has_draft=True, draft_pages=len(_candidate_pages(draft)))
            except (OSError, ValueError, KeyError) as exc:
                dispatch.update(dispatch_message=str(exc))
    busy = _codex(task) and task.get("status") in _OPEN or task.get("status") == "review_ready"
    return {"series_id": series_id, "series_title": series_row["title"] if series_row else series_id,
            "engine": comic_agent.ENGINE, "has_cover": any((series / n).is_file() for n in ("cover.png", "cover.webp")),
            "agent_busy": bool(busy), "agent_lock": {"busy": bool(busy), "owner": task.get("series_id") if busy else ""},
            "is_cloud": IS_CLOUD, "workspace_root": str(WORKSPACE_ROOT), "workspace_locked": True,
            "dispatch": dispatch, "desktop_dispatch": not IS_CLOUD, "redis_mode": redis_mgr.mode, "volumes": vols,
            "active_volume": active, "next_volume": pending, "can_start_next": not busy and active is None and pending is not None,
            "latest_task": dict(latest) if latest else None, "cached_status": redis_mgr.get_json(f"tangmange:creation:{series_id}")}


_INSTRUCTIONS = """# 本卷漫画候选稿
只在当前候选工作区工作。阅读 brief.json 的本作设定、剧情、人物和卷概要，参考 references/ 内随任务提供的既有素材（如有），不要套用其他作品的角色或剧情。先定稿 story.md 和逐页 script.json，再在 Codex 桌面端使用实际图像生成功能逐页绘制、检查并保存原始图像，不得用脚本绘图、截图、占位图、复制旧页或转换格式代替。若当前 Codex 没有生图权限或无法取得原文件，请保留已生成内容并报告阻塞，不要编造记录。不需要打开网页或调用其他代理。

每页独立、3:4 竖幅，至少 700×900，2–3 个连续分镜；保持人物、美术和道具连续，图内不绘对白或 UI。文件按 page_01.png 等顺序命名，保留实际 PNG/JPEG/WebP 扩展名。若 brief.json.require_cover 为 true，还需独立绘制竖版封面 cover.png。

script.json 含 total_pages 和有序的 pages。每项包含整数 page、image 文件名、title、narration、dialogue 字符串、panels（2–3 个镜头描述字符串）、motion_config（默认 {"camera":"still"}）、bubbles（数组；有对白时写 text、speaker 与位置，无对白时为空）。对白只在软件中显示一次。剧本和分镜须与每张原图一致。

检查全卷后最后写 codex-artifacts.json：source 固定为 codex_desktop，task_id 取自 brief.json，pages 为有序数组，每项有 page、filename、sha256（原始文件字节的实际 SHA-256）。如需封面，另有 cover: {"sha256":"封面实际摘要"}。这是本地文件清单，不是平台来源证明，无需会话 URL 或消息 ID。不要写入正式卷、数据库或发布状态；通知用户回唐漫阁人工验收。
"""


def _prepare_workspace(draft, task, outline, meta, state):
    draft.mkdir(parents=True, exist_ok=False)
    context = {k: outline[k] for k in ("title", "subtitle", "era", "source_book_id", "source_chapter_file",
                                        "description", "art_style_anchor", "characters", "tags") if k in outline}
    context.update({k: task[k] for k in ("task_id", "volume_number", "planned_pages", "require_cover")}, volume=meta)
    # Copy a small set of read-only reference material into the dedicated folder,
    # rather than opening the main comics/database workspace in the desktop app.
    refs = draft / "references"
    series = Path(task["vol_dir"]).parent
    for name in ("cover.png", "cover.webp"):
        cover = _checked(series / name)
        if cover.is_file():
            refs.mkdir(exist_ok=True)
            shutil.copyfile(cover, refs / name)
            break
    prior = next((v for v in reversed(state["volumes"]) if v["volume_number"] < task["volume_number"] and v["status"] == "completed"), None)
    if prior:
        older = _checked(series / _component(prior["vol_dir"]))
        if plain_path(older / POLICY).is_file():
            art = published_files(older, prior["planned_pages"])
        else:
            art = {i: _checked(older / n) for i, n in enumerate(_candidate_pages(older), 1)} if older.is_dir() else {}
        if art:
            refs.mkdir(exist_ok=True)
            first = art[min(art)]
            shutil.copyfile(first, refs / ("previous-page" + first.suffix))
            story = _checked(older / "story.md")
            if story.is_file():
                context["previous_story_ending"] = story.read_text(encoding="utf-8-sig")[-2500:]
    write_json(draft / "brief.json", context)
    (draft / comic_agent.TASK_FILE).write_text(_INSTRUCTIONS, encoding="utf-8")


def _open(task):
    draft = _bound_draft(task)
    try:
        comic_agent.open_draft(draft)
    except (RuntimeError, OSError, ValueError) as exc:
        _update(task, "paused", f"未能确认 Codex 已打开，候选稿已保留，可重新打开：{exc}")
        raise
    _update(task, "awaiting_user", _WAIT)
    return {"ok": True, "volume_number": task["volume_number"], "title": task["title"], "dispatch_status": "awaiting_user",
            "task_id": _key(task), "draft_dir": str(draft), "requires_user_submit": True, "message": _WAIT}


def start_volume_creation(series_id, volume_number, model_id="", reasoning_effort=""):
    _local()
    with _LOCK:
        state = get_creation_state(series_id)
        if state["agent_busy"]:
            raise ValueError(f"请先验收或停止跟踪《{state['agent_lock']['owner']}》的当前候选稿")
        available = state["active_volume"] or state["next_volume"]
        if not available or available["volume_number"] != volume_number:
            raise ValueError("只能创作当前卷或已解锁的下一卷")
        task = {"series_id": series_id, "volume_number": volume_number, "engine": comic_agent.ENGINE, "task_id": uuid.uuid4().hex}
        outline, meta, live = _vol_info(task)
        if plain_path(live / MANIFEST).exists():
            raise ValueError("正式卷已有发布清单")
        if live.is_dir() and not (live / POLICY).exists() and _candidate_pages(live):
            raise ValueError("此卷已有旧版正式画页，不能改为候选卷；请为新卷创建 Codex 任务")
        book = outline.get("source_book_id")
        with _DB_LOCK, closing(get_conn()) as conn:
            if not book or not conn.execute("SELECT 1 FROM novels WHERE book_id=?", (book,)).fetchone():
                raise ValueError("请先关联已经入库的原著小说")
        planned = int(meta.get("planned_pages", 22))
        if planned < 1:
            raise ValueError("需要规划本卷页数")
        comic_agent.get_model_catalog()  # detect missing app before mutating the volume
        draft = _checked(TASKS_DIR / "comic_drafts" / series_id / live.name / task["task_id"])
        task.update(draft_dir=str(draft), vol_dir=str(live), planned_pages=planned, require_cover=not state["has_cover"],
                    title=meta["title"], created_at=time.time(), status="prepared", dispatch_message="候选稿已准备，可在 Codex 打开")
        _prepare_workspace(draft, task, outline, meta, state)
        require_publication(live)
        with _DB_LOCK, closing(get_conn()) as conn, conn:
            task["db_task_id"] = conn.execute(
                "INSERT INTO creation_tasks(series_id,volume_number,workspace_path,status,total_pages,completed_pages,message,started_at) "
                "VALUES (?,?,?,'in_progress',?,0,?,?)", (series_id, volume_number, str(draft), planned, task["dispatch_message"], task["created_at"])
            ).lastrowid
        write_json(_current_path(), task)
        write_json(live / "status.json", {"series_id": series_id, "volume": volume_number, "status": "in_progress",
                                         "planned_pages": planned, "completed_pages": 0, "updated_at": time.time()})
        sync_workspace_comics()
        return _open(task)


def reopen_draft(series, volume, task_id):
    with _LOCK:
        task = _for_volume(series, volume)
        if _key(task) != task_id or not _codex(task) or task.get("status") not in _OPEN - {"review_ready"}:
            raise ValueError("本任务已经变化或无需打开，请刷新创作台")
        comic_agent.get_model_catalog()
        return _open(task)


def cancel_draft(series, volume, task_id):
    with _LOCK:
        task = _for_volume(series, volume)
        if task_id != _key(task) or task.get("status") in {"completed", "cancelled"}:
            raise ValueError("本次任务已变化，请刷新后重试")
        _update(task, "cancelled", "已停止跟踪，旧候选文件保留但不能发布；如 Codex 仍在运行，请在桌面端停止。")
        return {"ok": True, "message": task["dispatch_message"]}


def get_review_draft(series, volume):
    task = _for_volume(series, volume)
    if task.get("status") in {"completed", "cancelled"}:
        raise ValueError("没有待验收的候选稿")
    return _bound_draft(task)


def get_review_bundle(series, volume):
    with _LOCK:
        task = _for_volume(series, volume)
        draft = get_review_draft(series, volume)
        review = _refresh(task, draft)
        return {"files": list(review.files) if review else _candidate_pages(draft),
                "cover": "cover.png" if task.get("require_cover") and plain_path(draft / "cover.png").is_file() else None,
                "story": review.story if review else "", "pages": review.pages if review else [],
                "review_token": review.token(_key(task)) if review else None, "task_id": _key(task)}


def publish_reviewed_volume(series, volume, review_token):
    with _LOCK:
        task = _for_volume(series, volume)
        draft = get_review_draft(series, volume)
        if task.get("status") != "review_ready" or not review_token:
            raise ValueError("请先打开完整候选稿，逐页核对后再发布")
        with _DB_LOCK, closing(get_conn()) as conn:
            if not conn.execute("SELECT 1 FROM creation_tasks WHERE id=? AND series_id=? AND volume_number=?",
                                (task.get("db_task_id"), series, volume)).fetchone():
                raise ValueError("原始建档任务已不存在，请重新创建候选稿")
        publish_draft(draft, Path(task["vol_dir"]), task["planned_pages"], expected_token=review_token,
                      task_key=_key(task), **_inspection_args(task))
        _update(task, "completed", "整卷经人工验收，已正式入库")
        with _DB_LOCK, closing(get_conn()) as conn, conn:
            conn.execute("UPDATE creation_tasks SET completed_pages=?,completed_at=? WHERE id=?",
                         (task["planned_pages"], time.time(), task["db_task_id"]))
        sync_workspace_comics()
        return {"ok": True, "published_pages": task["planned_pages"]}
