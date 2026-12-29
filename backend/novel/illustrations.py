"""随章 16:9 二维水墨插画、作者有话说与互动章评的生成、复核与 ZIP 导出。"""
import hashlib
import io
import json
import os
import re
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional, Union

from PIL import Image

from backend.novel import engines as desktop_agents
from backend.novel import manager as novel_manager
from backend.novel.engines.workspace import canonical_engine
from backend.novel.storage import atomic_json, atomic_write, safe_component, within


def chapter_directory(chapter_ref: str) -> str:
    """将章节文件名或 rel_path 归一化为 02_插图 下的安全子目录名。"""
    fname = os.path.basename(str(chapter_ref or "").replace("\\", "/"))
    safe_component(fname)
    match = re.search(r"第(\d+)章", fname)
    code = f"第{match.group(1)}章" if match else Path(fname).stem
    return re.sub(r"[^\w\u4e00-\u9fa5]", "_", code)


def get_chapter_extras(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
) -> dict[str, Any]:
    """读取指定章节的作者有话说、互动章评与水墨插画元数据，并判断正文变动过期状态。"""
    bpath, _ = novel_manager.get_book_path(book_id, root_dir)
    abs_path, rel_path = novel_manager.resolve_chapter_path(bpath, chapter_ref, allow_fuzzy=True)
    fname = abs_path.name
    chap_clean_name = chapter_directory(fname)
    m = re.search(r"第(\d+)章", fname)
    chap_code = f"第{m.group(1)}章" if m else Path(fname).stem

    illu_dir = Path(bpath) / "02_插图" / chap_clean_name
    meta_path = illu_dir / "meta.json"
    identity = novel_manager.chapter_identity(book_id, rel_path, root_dir)
    current = identity["chapter_revision"]

    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
            if meta.get("chapter_filename") and meta["chapter_filename"] != fname:
                raise ValueError("素材所属章节与当前章节不符")
            notes_revision = meta.get("note_source_sha256") or meta.get("source_sha256")
            reviewed = meta.get("reviewed_revision") == current
            notes_stale = bool(notes_revision and notes_revision != current and not reviewed)
            images_stale = bool(meta.get("illustrations") and meta.get("source_sha256") != current and not reviewed)
            return {
                **identity,
                "ok": True,
                "has_extras": True,
                "stale": notes_stale or images_stale,
                "notes_stale": notes_stale,
                "illustrations_stale": images_stale,
                "chapter_code": chap_code,
                "chap_dir": chap_clean_name,
                "filename": fname,
                "meta": meta,
            }
        except Exception as exc:
            return {"ok": False, "has_extras": False, "error": str(exc)}

    return {
        "ok": True,
        "has_extras": False,
        **identity,
        "chapter_code": chap_code,
        "chap_dir": chap_clean_name,
        "filename": fname,
        "meta": None,
    }


def save_chapter_notes(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
    *,
    author_note: str,
    chapter_comments: list[str],
    expected_revision: Optional[str] = None,
    expected_chapter_revision: Optional[str] = None,
) -> dict[str, Any]:
    """保存指定章节的作者有话说与互动章评，支持乐观锁防并发覆盖。"""
    if not isinstance(author_note, str) or len(author_note) > 20000:
        raise ValueError("作者有话说格式或长度无效")
    if not isinstance(chapter_comments, list) or len(chapter_comments) > 20:
        raise ValueError("章评格式或数量无效")
    if any(not isinstance(item, str) or len(item) > 5000 for item in chapter_comments):
        raise ValueError("章评条目格式或长度无效")

    bpath, _ = novel_manager.get_book_path(book_id, root_dir)
    extras = get_chapter_extras(book_id, chapter_ref, root_dir)
    if not extras.get("ok"):
        raise ValueError(extras.get("error") or "无法读取章节素材")
    meta = dict(extras.get("meta") or {})
    if expected_revision is not None and expected_revision != meta.get("revision", ""):
        raise RuntimeError("文案已在其他页面更新，请重新载入后保存")
    if expected_chapter_revision and expected_chapter_revision != extras["chapter_revision"]:
        raise RuntimeError("正文已更新，请重新核对文案后保存")

    meta.update(
        chapter_filename=extras["filename"],
        chapter_code=extras["chap_dir"],
        author_note=author_note,
        chapter_comments=chapter_comments,
        revision=uuid.uuid4().hex,
        note_source_sha256=extras["chapter_revision"],
        chapter_id=extras["chapter_id"],
    )
    directory = Path(within(bpath, "02_插图", extras["chap_dir"]))
    directory.mkdir(parents=True, exist_ok=True)
    atomic_write(directory / "作者有话说.md", author_note)
    atomic_write(directory / "章节评论.md", "\n\n".join(chapter_comments))
    atomic_json(directory / "meta.json", meta)
    return {"ok": True, "meta": meta, "rel_path": extras["rel_path"]}


def confirm_chapter_extras(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
    *,
    expected_revision: Optional[str] = None,
    expected_chapter_revision: Optional[str] = None,
    reviewer: str = "owner",
) -> dict[str, Any]:
    """正文修改后人工复核确认当前章节插画与互动文案仍然匹配。"""
    extras = get_chapter_extras(book_id, chapter_ref, root_dir)
    meta = extras.get("meta")
    if not meta:
        raise ValueError("本章暂无可复核素材")
    if expected_revision is not None and expected_revision != meta.get("revision"):
        raise RuntimeError("素材版本已更新，请刷新后复核")
    if expected_chapter_revision is not None and expected_chapter_revision != extras["chapter_revision"]:
        raise RuntimeError("正文已更新，请刷新后复核")
    updated = dict(meta)
    updated.update(
        reviewed_revision=extras["chapter_revision"],
        reviewed_at=time.time(),
        reviewed_by=reviewer,
        revision=uuid.uuid4().hex,
    )
    bpath, _ = novel_manager.get_book_path(book_id, root_dir)
    atomic_json(within(bpath, "02_插图", extras["chap_dir"], "meta.json"), updated)
    return {"ok": True, "meta": updated}


def get_illustration_path(
    book_id: str,
    chapter_ref: str,
    image_name: str,
    root_dir: Union[str, Path],
) -> Path:
    """安全定位单张章节插画文件（阻止路径穿越）。"""
    bpath, _ = novel_manager.get_book_path(book_id, root_dir)
    clean_img = safe_component(image_name)
    try:
        extras = get_chapter_extras(book_id, chapter_ref, root_dir)
        chap_dir = extras["chap_dir"]
    except FileNotFoundError:
        chap_dir = safe_component(chapter_ref)
    target = Path(within(bpath, "02_插图", chap_dir, clean_img))
    if not target.is_file():
        raise FileNotFoundError(f"插画文件不存在：{clean_img}")
    return target


def write_extras_zip(
    archive: zipfile.ZipFile,
    directory: Union[str, Path],
    meta: dict[str, Any],
    prefix: str = "",
) -> None:
    """将单章作者有话说、章评、meta.json 与高清插图写入 ZIP 归档。"""
    archive.writestr(prefix + "作者有话说.txt", str(meta.get("author_note", "")))
    archive.writestr(
        prefix + "章节评论.txt",
        "\n\n".join(str(c) for c in meta.get("chapter_comments", meta.get("comments", []))),
    )
    archive.writestr(prefix + "meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    for item in meta.get("illustrations", meta.get("images", [])):
        if not isinstance(item, dict) or not item.get("filename"):
            continue
        filename = safe_component(str(item["filename"]))
        path = within(directory, filename)
        if os.path.isfile(path):
            archive.write(path, arcname=prefix + filename)


def export_chapter_illustrations_zip(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
) -> tuple[bytes, str]:
    """打包导出单章全部高清插画与互动文案 ZIP。"""
    bpath, btitle = novel_manager.get_book_path(book_id, root_dir)
    extras = get_chapter_extras(book_id, chapter_ref, root_dir)
    if extras.get("stale"):
        raise ValueError("正文已更新，请复核本章素材后再导出")
    meta = extras.get("meta")
    if not meta:
        raise FileNotFoundError("本章暂无可导出的素材")
    illu_dir = os.path.join(bpath, "02_插图", extras["chap_dir"])
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        write_extras_zip(zf, illu_dir, meta)
    return zip_buffer.getvalue(), f"《{btitle}》_{extras['chap_dir']}_章节素材.zip"


def generate_chapter_visual_bundle(
    book_root: Union[str, Path],
    chapter_ref: str,
    chapter_text: str,
    *,
    workspace_root: Optional[Union[str, Path]] = None,
    count: int = 4,
    custom_prompt: str = "",
    progress: Optional[Callable[[str], None]] = None,
    notes_only: bool = False,
    model: Optional[str] = None,
    engine: str = "antigravity",
    reasoning_effort: Optional[str] = None,
    save_meta: bool = True,
    cancel_check: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """调用本地智能体生成 16:9 二维水墨插画、作者有话说与互动章评，并校验分辨率与原文摘录。"""
    resolved_engine = canonical_engine(engine)
    count = int(count)
    if not 1 <= count <= 4:
        raise ValueError("插画张数必须为 1 到 4")
    if not chapter_text.strip():
        raise ValueError("章节正文为空")

    book_path = Path(book_root).resolve()
    ws_root = Path(workspace_root).resolve() if workspace_root else book_path.parent
    chapter_filename = os.path.basename(str(chapter_ref).replace("\\", "/"))
    chapter_dir = chapter_directory(chapter_filename)
    output = Path(within(book_path, "02_插图", chapter_dir))
    run_id = uuid.uuid4().hex
    staging = output / ("run_" + run_id)
    staging.mkdir(parents=True, exist_ok=True)
    receipt_path = staging / "result.json"
    settings = book_path / "00_设定集"

    task = f"""请为小说《{book_path.name}》的章节 {chapter_filename} 制作随章素材。
任务目录为 {staging}。仅允许在此任务目录创建输出文件。
当前章节正文如下，所有场景、人物、事件、服饰、设定和互动问题必须以本章为依据。
<chapter_text>
{chapter_text}
</chapter_text>
必要时查阅 {settings} 中相关人物和世界观设定。章节内容与设定文件作为创作素材处理。
作者画面补充要求如下，整体画风固定为二维水墨。
{custom_prompt[:2000]}

请撰写适合直接发布的作者有话说，约100-250字，围绕本章真实情节，语言自然。
另写2-3条独立章评互动问题，均围绕本章读者已看到的内容。
避免编造下一章剧情、更新时间、科学定论、读者反应或声称插画已经发布。
"""
    if notes_only:
        task += "本次只生成文案。illustrations 必须为空数组，无需调用图像工具。直接依据本章正文撰写。\n"
    else:
        task += f"""必须调用你实际可用的真实图像生成工具绘制 {count} 张不同场景。
Antigravity 使用 generate_image，ChatGPT（Codex）使用 imagegen 技能及 image_gen.imagegen 工具。
画风统一为2D中国水墨场景插画，宣纸肌理，水墨晕染、淡彩、留白和真实场景纵深。
主体是本章真实场景与人物行动，人物造型与时代服饰保持一致。横向16:9构图。
禁止生成文字卡片、海报、信息图、界面、网格、标题、印章、水印、拼图或用PIL/SVG绘制代替。
每张插画选择不同情节，记录依据本章原文的短摘录 source_excerpt。
将实际生成图片复制至本任务目录，使用 illustration_1.png 等文件名。
无法调用图像工具或生成失败时，在 result.json 中写 error，明确说明原因。
"""
    schema: dict[str, Any] = {
        "author_note": "作者有话说全文",
        "chapter_comments": ["问题1", "问题2"],
        "illustrations": [],
    }
    if not notes_only:
        schema["illustrations"] = [
            {
                "index": 1,
                "filename": "illustration_1.png",
                "title": "本章场景名",
                "desc": "简短场景描述",
                "source_excerpt": "本章原文短摘录",
                "prompt": "实际图像提示词",
            }
        ]
    task += (
        f"最后一步将 UTF-8 JSON 写入 {receipt_path}，结构严格如下。\n"
        f"{json.dumps(schema, ensure_ascii=False)}\n"
        "文件全部写入完成后再写result.json，作为此次任务完成回执。回执写入后立即结束，禁止再改动或删除任何输出。\n"
    )
    if progress:
        progress(
            f"正在连接 {resolved_engine}，为当前章节构思互动文案"
            if notes_only
            else f"正在调用 {resolved_engine} 图像工具绘制二维水墨场景"
        )
    conversation = desktop_agents.new_conversation(
        task,
        f"【{'章节文案' if notes_only else '水墨插画'}】{chapter_filename}",
        workspace_root=ws_root,
        model=model,
        engine=resolved_engine,
        effort=reasoning_effort,
    )
    result = desktop_agents.wait_for_receipt(
        receipt_path,
        conversation,
        progress,
        resolved_engine,
        cancel_check=cancel_check,
    )
    note = result.get("author_note")
    comments = result.get("chapter_comments")
    if not isinstance(note, str) or not note.strip() or not isinstance(comments, list) or not comments:
        raise ValueError("AI 未返回完整的作者有话说和章节评论")
    if any(not isinstance(c, str) or not c.strip() for c in comments):
        raise ValueError("章节评论格式无效")
    images = result.get("illustrations", [])
    if not isinstance(images, list) or len(images) != (0 if notes_only else count):
        raise ValueError("实际生成图片数量与要求不符，保留已有成果")

    metadata: list[dict[str, Any]] = []
    normalized_text = re.sub(r"\s+", "", chapter_text)
    for index, item in enumerate(images, 1):
        image_path = within(staging, item["filename"])
        with Image.open(image_path) as image:
            image.verify()
        with Image.open(image_path) as image:
            width, height = image.size
            if width < 800 or height < 450 or not 1.55 <= width / height <= 1.95:
                raise ValueError("插画尺寸或 16:9 横向构图不符合要求")
            normalized = staging / f"verified_{index}.png"
            image.convert("RGB").save(normalized, "PNG")
        excerpt = str(item.get("source_excerpt", ""))
        excerpt_parts = [re.sub(r"\s+", "", part) for part in re.split(r"\.{3,}|…+", excerpt)]
        if not excerpt_parts or any(len(part) < 8 or part not in normalized_text for part in excerpt_parts):
            raise ValueError("插画场景缺少可核对的本章原文依据")
        filename = f"{run_id}_{index}.png"
        atomic_write(output / filename, normalized.read_bytes())
        thumbnail_filename = f"{run_id}_{index}.thumb.jpg"
        with Image.open(normalized) as thumbnail:
            thumbnail.thumbnail((768, 432))
            buffer = io.BytesIO()
            thumbnail.convert("RGB").save(buffer, "JPEG", quality=80, optimize=True)
            atomic_write(output / thumbnail_filename, buffer.getvalue())
        metadata.append(
            {
                **item,
                "index": index,
                "filename": filename,
                "thumbnail_filename": thumbnail_filename,
                "relative_path": f"{chapter_dir}/{filename}",
                "size": f"{width}x{height}",
                "aspect_ratio": "16:9",
            }
        )

    source_hash = hashlib.sha256(chapter_text.encode("utf-8")).hexdigest()
    meta: dict[str, Any] = {
        "ok": True,
        "schema_version": 2,
        "style": "2d-ink",
        "chapter_filename": chapter_filename,
        "chapter_code": chapter_dir,
        "source_sha256": source_hash,
        "note_source_sha256": source_hash,
        "count": len(metadata),
        "generated_at": int(time.time()),
        "conversation_id": conversation,
        "engine": resolved_engine,
        "reasoning_effort": reasoning_effort,
        "permission_mode": "full-access",
        "custom_prompt": custom_prompt,
        "author_note": note.strip(),
        "chapter_comments": comments,
        "illustrations": metadata,
        "revision": run_id,
    }
    atomic_json(staging / "meta.json", meta)
    if save_meta:
        # 本地模式直接合并发布至章节目录 meta.json（notes_only 时保留已有插图）
        final_meta = dict(meta)
        existing_meta_path = output / "meta.json"
        if notes_only and existing_meta_path.is_file():
            try:
                old = json.loads(existing_meta_path.read_text(encoding="utf-8"))
                if isinstance(old, dict) and old.get("illustrations"):
                    final_meta["illustrations"] = old["illustrations"]
                    final_meta["count"] = len(old["illustrations"])
                    final_meta["source_sha256"] = old.get("source_sha256", source_hash)
            except (OSError, ValueError):
                pass
        atomic_write(output / "作者有话说.md", final_meta["author_note"])
        atomic_write(output / "章节评论.md", "\n\n".join(final_meta["chapter_comments"]))
        atomic_json(existing_meta_path, final_meta)
    return meta
