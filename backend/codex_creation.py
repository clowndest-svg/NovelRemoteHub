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
    ACTIVE_EDITION, CODEX_RECEIPT, IMAGE_FILE, MANIFEST, POLICY, RECEIPT, active_edition, inspect_draft, load_json,
    plain_path, publish_draft, publish_edition, published_files, require_publication, write_json,
)
from backend.comic_timeline import SCHEMA, timeline_assets
from backend.config import COMICS_DIR, IS_CLOUD, NOVELS_DIR, TASKS_DIR, WORKSPACE_ROOT, assert_in_creation_workspace
from backend.db import _DB_LOCK, _build_chapter_comic_map, get_conn, sync_workspace_comics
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
        return {"task_id": task["task_id"], "require_cover": bool(task.get("require_cover")),
                "require_timeline": task.get("format") == SCHEMA}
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
                        kind=task.get("kind", "new"),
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


_INSTRUCTIONS = """# 本卷动态漫画候选稿
只在 JuQingChuangZuo 打开任务。把创作产物写在 brief.json 指定的 allowed_write_root 内。读本作设定及 references/ 随附的原著和画面资料；先分镜，按视觉连续性统一角色、服饰、道具与场景。

每页创作 3:4 竖幅合成画页（至少 700×900）作为阅读对照，按 page_01.png 等顺序命名，保留真实格式。画面中留出对白空间。需要封面时独立绘制 cover.png。每幕准备能独立运动的背景、角色及前景，根据需要给手臂、头部和道具额外画层。在滚动时间轴上指定角色动作、镜头与画框；挑关键叙事动作添加明确的点击或长按提示。不要用整张图的重复平移、旧图或占位图冒充原创动作。

script.json 包含 total_pages 和按序的 pages。每项含 page（整数）、image、title、narration、dialogue（字符串）、panels（2–3 个分镜描述字符串）、bubbles（每项有 text，按需添加 speaker 与位置）、motion_config。动态配置按 brief.json 中的 motion_example 书写。t 从 0 到 1 严格递增，每条轨道至少两个点；x/y 是舞台尺寸百分比，rotate 是度，rect 为 [左,上,宽,高] 的舞台归一化坐标，画框 inset 为 [上,右,下,左] 的裁切百分比。用 JSON 数字填写同行参数。runway_vh 取 80–240。交互可省略，marker at_t 取 0.1–0.9，长按毫秒取 350–2500；声音可省略，配置为 {src, at_t, gain}。

每页 2–10 个原画图层，图层命名 motion_01_background.webp 等，图层只用 PNG 或 WebP，音效文件用同页命名的 MP3 或 Ogg。单资源最多 4 MiB，每页资源合计最多 12 MiB。没有生图或保存能力时保留已完成内容并说明缺项，不编造文件验证结果。

逐页核对后最后写 codex-artifacts.json。source 为 codex_desktop，task_id 取 brief.json，pages 为有序 {page,filename,sha256} 数组，assets 为每个动态素材文件名到 SHA-256 摘要的对象。需要封面时填写 cover: {"sha256":"实际摘要"}。回唐漫阁的同一校样界面检查静态原图、滚动及互动，最后由作者确认整卷发布。
"""


def _prepare_workspace(draft, task, outline, meta, state):
    context = {k: outline[k] for k in ("title", "subtitle", "era", "source_book_id", "source_chapter_file",
                                        "description", "art_style_anchor", "characters", "tags") if k in outline}
    context.update({k: task[k] for k in ("task_id", "volume_number", "planned_pages", "require_cover", "format", "kind")},
                   volume=meta, allowed_write_root=draft.relative_to(WORKSPACE_ROOT).as_posix(),
                   motion_example={
                       "schema_version": SCHEMA, "runway_vh": 120,
                       "camera_track": [{"t": 0}, {"t": 1, "scale": 1.15}],
                       "layers": [
                           {"id": "background", "src": "motion_01_background.webp", "rect": [0, 0, 1, 1],
                            "keyframes": [{"t": 0}, {"t": 1, "x": -3}]},
                           {"id": "actor", "src": "motion_01_actor.png", "rect": [.2, .2, .6, .75],
                            "keyframes": [{"t": 0, "x": -10}, {"t": 1, "x": 12, "rotate": -5}]},
                       ],
                       "panel_mask": [{"t": 0, "inset": [18, 12, 18, 12]}, {"t": 1, "inset": [0, 0, 0, 0]}],
                       "interaction": {"at_t": .55, "trigger": "hold", "label": "按住推门", "hold_ms": 700},
                   })
    chapters = _source_chapters(task, outline, meta)
    draft.mkdir(parents=True, exist_ok=False)
    # Copy a small set of read-only reference material into the dedicated folder,
    # rather than opening the main comics/database workspace in the desktop app.
    refs = draft / "references"
    series = Path(task["vol_dir"]).parent
    if chapters:
        refs.mkdir(exist_ok=True)
        context["source_chapters"] = []
        for index, (chapter, body) in enumerate(chapters, 1):
            file = f"source-{index:02d}.md"
            (refs / file).write_text(body, encoding="utf-8")
            context["source_chapters"].append({"chapter_file": chapter, "reference_file": f"references/{file}"})
    for name in ("cover.png", "cover.webp"):
        cover = _checked(series / name)
        if cover.is_file():
            refs.mkdir(exist_ok=True)
            shutil.copyfile(cover, refs / name)
            break
    prior = next((v for v in reversed(state["volumes"]) if v["volume_number"] < task["volume_number"] and v["status"] == "completed"), None)
    if prior:
        older = _checked(series / _component(prior["vol_dir"]))
        edition = active_edition(older, prior["planned_pages"])
        if edition:
            older, art = edition
        elif plain_path(older / POLICY).is_file():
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


def _source_chapters(task, outline, meta):
    book = outline["source_book_id"]
    with _DB_LOCK, closing(get_conn()) as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT chapter_file, volume_name FROM novel_chapters WHERE book_id=? ORDER BY chapter_order", (book,),
        )]
        mapping = _build_chapter_comic_map(conn, book, rows, [{"series_id": task["series_id"]}])
    chapters = []
    specified = meta.get("source_chapter_files")
    if specified is not None:
        names = {row["chapter_file"] for row in rows}
        if (not isinstance(specified, list) or not specified or not all(isinstance(name, str) and name in names
                                                                         for name in specified)
                or len(set(specified)) != len(specified)):
            raise ValueError("本卷明确关联的原著章节与小说目录不一致")
    if not rows:
        return chapters
    if Path(book).name != book or book in (".", ".."):
        raise ValueError("原著目录名称不合法")
    source_root = (NOVELS_DIR / book / "01_正文").resolve()
    if not source_root.is_relative_to(NOVELS_DIR.resolve()):
        raise ValueError("原著目录不在小说库内")
    paths = {}
    for path in source_root.rglob("*.md"):
        if path.is_file() and path.resolve().is_relative_to(source_root):
            paths.setdefault(path.name, []).append(path)
    for row in rows:
        name = row["chapter_file"]
        if not (name in specified if specified is not None else
                mapping.get(name, {}).get("volume_number") == task["volume_number"]):
            continue
        candidates = paths.get(name, [])
        exact = [path for path in candidates if path.parent.name == row["volume_name"]]
        matches = exact or candidates
        if len(matches) != 1:
            raise ValueError(f"原著对应章节缺失或不唯一：{name}")
        chapters.append((name, matches[0].read_text(encoding="utf-8-sig")))
    return chapters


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


def start_volume_creation(series_id, volume_number, *, remake=False):
    _local()
    with _LOCK:
        state = get_creation_state(series_id)
        if state["agent_busy"]:
            raise ValueError(f"请先验收或停止跟踪《{state['agent_lock']['owner']}》的当前候选稿")
        available = (next((row for row in state["volumes"] if row["volume_number"] == volume_number
                           and row["status"] == "completed" and row["completed_pages"]), None) if remake
                     else state["active_volume"] or state["next_volume"])
        if not available or available["volume_number"] != volume_number:
            raise ValueError("只能创作当前卷或已解锁的下一卷")
        task = {"series_id": series_id, "volume_number": volume_number, "engine": comic_agent.ENGINE,
                "task_id": uuid.uuid4().hex, "format": SCHEMA, "kind": "remake" if remake else "new"}
        outline, meta, live = _vol_info(task)
        if not remake and (plain_path(live / MANIFEST).exists() or plain_path(live / ACTIVE_EDITION).exists()):
            raise ValueError("正式卷已有发布清单")
        if not remake and live.is_dir() and not (live / POLICY).exists() and _candidate_pages(live):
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
        if not remake:
            require_publication(live)
        with _DB_LOCK, closing(get_conn()) as conn, conn:
            task["db_task_id"] = conn.execute(
                "INSERT INTO creation_tasks(series_id,volume_number,workspace_path,status,total_pages,completed_pages,message,started_at) "
                "VALUES (?,?,?,'in_progress',?,0,?,?)", (series_id, volume_number, str(draft), planned, task["dispatch_message"], task["created_at"])
            ).lastrowid
        write_json(_current_path(), task)
        if not remake:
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


def _partial_timeline_pages(draft, files, planned_pages):
    try:
        script = load_json(draft / "script.json")
    except (OSError, ValueError):
        return []
    if not isinstance(script.get("pages"), list) or script.get("total_pages") != planned_pages:
        return []
    available = set(files)
    preview = []
    seen = set()
    for page in script["pages"][:planned_pages]:
        if not isinstance(page, dict) or not isinstance(page.get("image"), str) or page["image"] not in available:
            continue
        number = page.get("page")
        if type(number) is not int or not 1 <= number <= planned_pages or number in seen:
            continue
        if int(IMAGE_FILE.fullmatch(page["image"])[1]) != number:
            continue
        try:
            timeline_assets(page.get("motion_config"), number, required=True)
        except ValueError:
            continue
        preview.append(page)
        seen.add(number)
    return preview


def get_review_bundle(series, volume):
    with _LOCK:
        task = _for_volume(series, volume)
        draft = get_review_draft(series, volume)
        review = _refresh(task, draft)
        files = list(review.files) if review else _candidate_pages(draft)
        preview = (_partial_timeline_pages(draft, files, task["planned_pages"])
                   if not review and task.get("format") == SCHEMA else [])
        return {"files": files,
                "cover": "cover.png" if task.get("require_cover") and plain_path(draft / "cover.png").is_file() else None,
                "story": review.story if review else "", "pages": review.pages if review else preview,
                "review_token": review.token(_key(task)) if review else None, "task_id": _key(task),
                "kind": task.get("kind", "new")}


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
        if task.get("format") == SCHEMA:
            publish_edition(draft, Path(task["vol_dir"]), task["planned_pages"], expected_token=review_token,
                            task_id=task["task_id"], require_cover=task["require_cover"], remake=task["kind"] == "remake")
        else:
            args = _inspection_args(task)
            args.pop("require_timeline", None)
            publish_draft(draft, Path(task["vol_dir"]), task["planned_pages"], expected_token=review_token,
                          task_key=_key(task), **args)
        _update(task, "completed", "整卷经人工验收，已正式入库")
        with _DB_LOCK, closing(get_conn()) as conn, conn:
            conn.execute("UPDATE creation_tasks SET completed_pages=?,completed_at=? WHERE id=?",
                         (task["planned_pages"], time.time(), task["db_task_id"]))
        sync_workspace_comics()
        return {"ok": True, "published_pages": task["planned_pages"]}
