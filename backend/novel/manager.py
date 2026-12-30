"""多书架作品、分卷、章节、设定集、封面、设置与 .trash 回收站管理器（零硬编码路径）。"""
import base64
import datetime
import glob
import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional, Union

from PIL import Image, ImageOps

from backend.novel.storage import (
    atomic_json,
    atomic_write,
    safe_component,
    safe_rel_path,
    sha256_bytes,
    within,
    within_rel,
)

# 写作偏好子集键名（用于任务快照与记忆预算）
WRITING_SETTING_KEYS: tuple[str, ...] = (
    "default_chapter_words",
    "writing_context_mode",
    "writing_context_chars",
    "auto_read_previous",
    "auto_check_ledger",
    "strict_tomato_layout",
    "auto_ensure_outline",
)

# 前端新别名键 -> 规范配置键映射
_SETTING_ALIASES: dict[str, str] = {
    "default_batch_count": "batch_count",
    "strict_tomato": "strict_tomato_layout",
    "context_mode": "writing_context_mode",
    "context_budget": "writing_context_chars",
    "deepseek_model": "deepseek_default_model",
}

_CHAPTER_ID_LOCK = threading.RLock()
_META_CACHE_LOCK = threading.Lock()
_CHAPTER_META_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_CHAPTER_META_CACHE_MAX = 4096

_CN_NUM_MAP = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


def resolve_books_root(root_dir: Optional[Union[str, Path]]) -> Path:
    """解析书库根目录；仅接受显式注入或环境变量，绝不硬编码个人目录。"""
    raw = root_dir if root_dir is not None else os.environ.get("NOVEL_HUB_BOOKS_DIR", "")
    text = str(raw).strip()
    if not text:
        raise ValueError("必须显式提供书库根目录 root_dir（或配置 NOVEL_HUB_BOOKS_DIR）")
    return Path(text).resolve()


def resolve_config_dir(config_dir: Optional[Union[str, Path]]) -> Path:
    """解析配置目录（存放 .user_settings.json）。"""
    raw = config_dir if config_dir is not None else os.environ.get("NOVEL_HUB_DATA_DIR", "")
    text = str(raw).strip()
    if not text:
        raise ValueError("必须显式提供配置目录 config_dir（或配置 NOVEL_HUB_DATA_DIR）")
    return Path(text).resolve()


def _parse_cn_number(token: str) -> int:
    """解析简易中文数字（一~九百九十九）用于自然分卷排序。"""
    if token.isdigit():
        return int(token)
    total = 0
    current = 0
    for ch in token:
        if ch in _CN_NUM_MAP:
            current = _CN_NUM_MAP[ch]
        elif ch == "十":
            total += (current or 1) * 10
            current = 0
        elif ch == "百":
            total += (current or 1) * 100
            current = 0
        elif ch == "千":
            total += (current or 1) * 1000
            current = 0
    return total + current


def _volume_natural_key(volume_name: str) -> tuple[int, int, str]:
    if not volume_name or volume_name == "正文":
        return (0, 0, volume_name)
    m_num = re.search(r"第(\d+|[零〇一二两三四五六七八九十百千]+)卷", volume_name)
    if m_num:
        return (1, _parse_cn_number(m_num.group(1)), volume_name)
    m_prefix = re.match(r"^(\d+)[_.\-\s]", volume_name)
    if m_prefix:
        return (1, int(m_prefix.group(1)), volume_name)
    return (2, 0, volume_name)


def _chapter_natural_key(filename: str) -> tuple[int, int, str]:
    m = re.search(r"第(\d+)章", filename)
    if m:
        return (0, int(m.group(1)), filename)
    m_prefix = re.match(r"^(\d+)[_.\-\s]", filename)
    if m_prefix:
        return (1, int(m_prefix.group(1)), filename)
    return (2, 0, filename)


def _extract_display_title(markdown_text: str, filename: str) -> str:
    """按番茄规范提取章节显示标题。"""
    base = os.path.basename(filename)
    if base.lower().endswith(".md"):
        base = base[:-3]
    match = re.match(r"(第\d+章)[_：:\s]*(.*)", base)
    if match:
        suffix = match.group(2).strip()
        return f"{match.group(1)} {suffix}".strip()
    for line in markdown_text.splitlines()[:10]:
        stripped = line.strip()
        if stripped.startswith(("### 第", "## 第", "# 第")):
            cleaned = re.sub(r"^[#\s]+", "", stripped).replace("：", " ").replace(":", " ").replace("_", " ").strip()
            if cleaned:
                return cleaned
    return base.replace("_", " ").strip()


def _net_char_count(markdown_text: str) -> int:
    """计算去除 Markdown 标题/分割线与空白后的净正文字数（与番茄清洗一致）。"""
    clean_chars = 0
    for raw_line in markdown_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(("# ", "## ", "### ")):
            continue
        if re.match(r"^[-*_]{3,}$", line):
            continue
        text = re.sub(r"\*{1,3}(.*?)\*{1,3}", r"\1", line)
        text = re.sub(r"^>\s*", "", text)
        text = re.sub(r"`(.*?)`", r"\1", text)
        text = text.replace("\u3000", "").strip()
        clean_chars += len(text)
    return clean_chars


def _normalize_chapter_rel_path(chapter_ref: str) -> str:
    """规范化章节相对路径（统一相对 01_正文/，兼容带 01_正文/ 前缀）。"""
    normalized = safe_rel_path(chapter_ref)
    if normalized.startswith("01_正文/"):
        normalized = normalized[len("01_正文/") :]
    return safe_rel_path(normalized)


def _load_order_config(book_path: Path) -> dict[str, Any]:
    order_file = book_path / "01_正文" / ".chapter-order.json"
    if not order_file.is_file():
        return {"volumes": [], "chapters": []}
    try:
        data = json.loads(order_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                "volumes": [str(v) for v in data.get("volumes", []) if isinstance(v, str)],
                "chapters": [str(c) for c in data.get("chapters", []) if isinstance(c, str)],
            }
    except (OSError, ValueError):
        pass
    return {"volumes": [], "chapters": []}


def _save_order_config(book_path: Path, volumes: list[str], chapters: list[str]) -> None:
    order_file = book_path / "01_正文" / ".chapter-order.json"
    atomic_json(order_file, {"schema": 1, "volumes": volumes, "chapters": chapters})


# ----------------- 1. 全局写作设置 -----------------


def validate_chapter_count(value: Any = 1) -> int:
    """校验连续创作章节数必须为 1~100 的整数。"""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
        raise ValueError("续写章节数必须为 1 到 100 的整数")
    return value


def chapter_word_bounds(value: str) -> tuple[int, int]:
    """解析并校验单章目标字数区间（如 4000-5000）。"""
    if not isinstance(value, str) or not re.fullmatch(r"\d{3,5}-\d{3,5}", value):
        raise ValueError("目标字数范围无效")
    lower, upper = map(int, value.split("-"))
    if not 500 <= lower <= upper <= 50000:
        raise ValueError("目标字数须按从小到大填写，范围为 500 至 50000")
    return lower, upper


def default_user_settings() -> dict[str, Any]:
    """返回完整的默认写作与系统配置。"""
    return {
        "default_novel_type": "million_long",
        "default_engine": "antigravity",
        "default_model": "Gemini 3.8 Flash (High)",
        "default_effort": "high",
        "default_chapter_words": "4000-5000",
        "batch_count": 1,
        "writing_context_mode": "layered",
        "writing_context_chars": 64000,
        "auto_read_previous": True,
        "auto_check_ledger": True,
        "strict_tomato_layout": True,
        "theme_mode": "dark-gold",
        "reader_font_size": 20,
        "deepseek_enabled": False,
        "deepseek_api_key": "",
        "deepseek_base_url": "https://api.deepseek.com",
        "deepseek_default_model": "deepseek-flash",
        "auto_write_enabled": False,
        "auto_write_chapters": 10,
        "auto_write_time": "06:00",
        "auto_write_engine_order": ["antigravity", "codex", "deepseek"],
        "auto_write_fallback": True,
        "auto_ensure_outline": False,
        "cloud_bridge_enabled": False,
        "cloud_bridge_url": "",
        "cloud_bridge_token": "",
    }


def get_user_settings(config_dir: Optional[Union[str, Path]] = None) -> dict[str, Any]:
    """读取用户全局设置（含缺失项默认补齐）。"""
    defaults = default_user_settings()
    try:
        cfg_root = resolve_config_dir(config_dir)
    except ValueError:
        return defaults
    cfg_path = cfg_root / ".user_settings.json"
    if cfg_path.is_file():
        try:
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                defaults.update(saved)
        except (OSError, ValueError):
            pass
    return defaults


def public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """返回脱敏后的公开设置（绝不回显明文 deepseek_api_key / cloud_bridge_token），附带前端别名字段。"""
    masked = dict(settings)
    masked["deepseek_api_key"] = "********" if str(settings.get("deepseek_api_key") or "").strip() else ""
    has_bridge_token = bool(str(settings.get("cloud_bridge_token") or "").strip())
    masked["cloud_bridge_token"] = "********" if has_bridge_token else ""
    masked["cloud_bridge_token_configured"] = has_bridge_token
    masked["default_batch_count"] = masked.get("batch_count", 1)
    masked["strict_tomato"] = masked.get("strict_tomato_layout", True)
    masked["context_mode"] = masked.get("writing_context_mode", "layered")
    masked["context_budget"] = masked.get("writing_context_chars", 64000)
    masked["deepseek_model"] = masked.get("deepseek_default_model", "deepseek-flash")
    return masked


def writing_preferences(config_dir: Optional[Union[str, Path]] = None) -> dict[str, Any]:
    """提取创作任务所需的核心偏好子集。"""
    settings = get_user_settings(config_dir)
    return {key: settings[key] for key in WRITING_SETTING_KEYS}


def save_user_settings(
    settings: dict[str, Any],
    config_dir: Union[str, Path],
) -> dict[str, Any]:
    """校验并原子持久化全局写作与 AI 引擎设置。"""
    if not isinstance(settings, dict):
        raise ValueError("设置必须为对象")
    # 先写入兼容别名键，再写入规范键，确保前端同时回传新旧字段时规范键始终优先生效
    normalized: dict[str, Any] = {}
    for key, value in settings.items():
        if key in _SETTING_ALIASES:
            canonical_key = _SETTING_ALIASES[key]
            if canonical_key not in settings:
                normalized[canonical_key] = value
    for key in settings:
        if key not in _SETTING_ALIASES and key != "cloud_bridge_token_configured":
            normalized[key] = settings[key]

    for key in (
        "auto_read_previous",
        "auto_check_ledger",
        "strict_tomato_layout",
        "deepseek_enabled",
        "auto_write_enabled",
        "auto_write_fallback",
        "auto_ensure_outline",
        "cloud_bridge_enabled",
    ):
        if key in normalized and not isinstance(normalized[key], bool):
            raise ValueError(f"开关设置 {key} 必须为布尔值")
    if "default_novel_type" in normalized and normalized["default_novel_type"] not in (
        "million_long",
        "mid_short",
        "short_story",
    ):
        raise ValueError("默认作品体量类型无效")
    if "auto_write_chapters" in normalized:
        validate_chapter_count(normalized["auto_write_chapters"])
    if "auto_write_time" in normalized:
        raw_time = normalized["auto_write_time"]
        if not isinstance(raw_time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", raw_time):
            raise ValueError("定时时间格式无效，须为 00:00–23:59 的 HH:MM")
    if "auto_write_engine_order" in normalized:
        order = normalized["auto_write_engine_order"]
        if not isinstance(order, list) or not order or any(e not in ("antigravity", "codex", "deepseek") for e in order):
            raise ValueError("AI 引擎优先级列表格式无效")
    if "batch_count" in normalized:
        validate_chapter_count(normalized["batch_count"])
    if normalized.get("default_engine", "antigravity") not in ("antigravity", "codex", "deepseek"):
        raise ValueError("默认执行端无效")
    if "default_chapter_words" in normalized:
        chapter_word_bounds(normalized["default_chapter_words"])
    if "reader_font_size" in normalized and (
        isinstance(normalized["reader_font_size"], bool)
        or not isinstance(normalized["reader_font_size"], int)
        or not 14 <= normalized["reader_font_size"] <= 32
    ):
        raise ValueError("阅读字号必须为 14 到 32 的整数")
    for key in (
        "deepseek_api_key",
        "deepseek_base_url",
        "default_effort",
        "deepseek_default_model",
        "default_model",
        "theme_mode",
        "cloud_bridge_url",
        "cloud_bridge_token",
    ):
        if key in normalized and (not isinstance(normalized[key], str) or len(normalized[key]) > 4096):
            raise ValueError(f"设置项 {key} 格式或长度无效")
    if "cloud_bridge_url" in normalized:
        normalized["cloud_bridge_url"] = normalized["cloud_bridge_url"].strip().rstrip("/")
    if normalized.get("writing_context_mode", "layered") not in ("layered", "full"):
        raise ValueError("写作资料模式无效")
    budget = normalized.get("writing_context_chars", 64000)
    if isinstance(budget, bool) or not isinstance(budget, int) or not 24000 <= budget <= 800000:
        raise ValueError("写作资料预算须为 24000 到 800000 字符")

    cfg_root = resolve_config_dir(config_dir)
    cfg_root.mkdir(parents=True, exist_ok=True)
    current = get_user_settings(cfg_root)
    if normalized.get("deepseek_api_key") == "********":
        normalized["deepseek_api_key"] = current.get("deepseek_api_key", "")
    if normalized.get("cloud_bridge_token") == "********":
        normalized["cloud_bridge_token"] = current.get("cloud_bridge_token", "")
    current.update(normalized)
    atomic_json(cfg_root / ".user_settings.json", current)
    return current


# ----------------- 2. 作品与封面管理 -----------------


def get_book_meta_file(book_path: Union[str, Path]) -> Path:
    return Path(book_path) / "00_设定集" / "book.json"


def _find_cover_file(book_path: Path) -> Optional[Path]:
    setting_dir = book_path / "00_设定集"
    if not setting_dir.is_dir():
        return None
    candidates = [
        p
        for p in setting_dir.glob("cover.*")
        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
    return candidates[0]


def read_book_meta(book_path: Union[str, Path], book_id: Optional[str] = None) -> dict[str, Any]:
    """读取单部作品元数据（自动补齐缺失字段、简介摘录与最新封面）。"""
    bpath = Path(book_path)
    resolved_id = book_id or bpath.name
    meta_file = get_book_meta_file(bpath)
    meta: dict[str, Any] = {
        "id": resolved_id,
        "title": resolved_id,
        "genre": "科幻修真 / 网文",
        "novel_type": "million_long",
        "scale_type": "million_long",
        "status": "serial",
        "author": "作者",
        "description": "",
        "tags": [],
        "cover": "",
        "has_cover": False,
        "cover_mtime": 0,
        "created_at": None,
        "updated_at": None,
    }
    if meta_file.is_file():
        try:
            saved = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                meta.update(saved)
        except (OSError, ValueError):
            pass
    elif (bpath / "00_设定集").is_dir():
        intro_candidates = sorted((bpath / "00_设定集").glob("*简介*.md")) + sorted(
            (bpath / "00_设定集").glob("*文案*.md")
        )
        if intro_candidates:
            try:
                lines = [
                    line.strip()
                    for line in intro_candidates[0].read_text(encoding="utf-8-sig", errors="ignore").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
                meta["description"] = "\n".join(lines[:6])[:300]
            except OSError:
                pass

    novel_type = str(meta.get("novel_type") or meta.get("scale_type") or "million_long")
    meta["novel_type"] = novel_type
    meta["scale_type"] = novel_type
    if meta.get("status") not in ("serial", "completed", "paused"):
        meta["status"] = "serial"
    if not isinstance(meta.get("tags"), list):
        meta["tags"] = []

    cover_path = _find_cover_file(bpath)
    if cover_path is not None:
        meta["cover"] = cover_path.name
        meta["has_cover"] = True
        try:
            meta["cover_mtime"] = cover_path.stat().st_mtime_ns
        except OSError:
            meta["cover_mtime"] = 0
    else:
        meta["cover"] = ""
        meta["has_cover"] = False
        meta["cover_mtime"] = 0
    return meta


def create_book(
    title: str,
    root_dir: Union[str, Path],
    *,
    author: str = "作者",
    genre: str = "科幻修真 / 网文",
    novel_type: str = "million_long",
    description: str = "",
    tags: Optional[list[str]] = None,
    status: str = "serial",
    initial_volume: Optional[str] = None,
    create_starter_setting: bool = True,
) -> dict[str, Any]:
    """在书库目录下离线创建全新小说工程目录、book.json 与初始设定。"""
    base = resolve_books_root(root_dir)
    base.mkdir(parents=True, exist_ok=True)
    clean_title = safe_component(str(title or "").strip())
    if novel_type not in ("million_long", "mid_short", "short_story"):
        raise ValueError("作品体量类型必须为 million_long / mid_short / short_story")
    if status not in ("serial", "completed", "paused"):
        raise ValueError("作品状态必须为 serial / completed / paused")
    if tags is not None and (not isinstance(tags, list) or any(not isinstance(t, str) for t in tags)):
        raise ValueError("作品标签格式无效")

    target_dir = Path(within(base, clean_title))
    if target_dir.exists():
        raise FileExistsError(f"作品《{clean_title}》已存在")

    (target_dir / "00_设定集").mkdir(parents=True, exist_ok=True)
    if initial_volume is not None:
        if initial_volume.strip():
            (target_dir / "01_正文" / safe_component(initial_volume.strip())).mkdir(parents=True, exist_ok=True)
        else:
            (target_dir / "01_正文").mkdir(parents=True, exist_ok=True)
    elif novel_type == "short_story":
        (target_dir / "01_正文").mkdir(parents=True, exist_ok=True)
    elif novel_type == "mid_short":
        (target_dir / "01_正文" / "第一卷_开端篇").mkdir(parents=True, exist_ok=True)
    else:
        (target_dir / "01_正文" / "第一卷_人界篇").mkdir(parents=True, exist_ok=True)

    now_ts = int(time.time())
    meta = {
        "id": clean_title,
        "title": clean_title,
        "author": str(author or "作者").strip()[:200] or "作者",
        "genre": str(genre or "科幻修真 / 网文").strip()[:200] or "科幻修真 / 网文",
        "novel_type": novel_type,
        "scale_type": novel_type,
        "status": status,
        "description": str(description or "").strip()[:10000],
        "tags": [t.strip() for t in (tags or []) if t.strip()][:20],
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    atomic_json(get_book_meta_file(target_dir), meta)
    if create_starter_setting:
        outline_md = (
            f"# 《{clean_title}》世界观与核心大纲\n\n"
            f"- 作者：{meta['author']}\n"
            f"- 题材：{meta['genre']}\n"
            f"- 体量：{novel_type}\n"
            f"- 简介：{meta['description'] or '待完善'}\n"
        )
        atomic_write(target_dir / "00_设定集" / "01_核心设定.md", outline_md)
    return {"ok": True, "book_id": clean_title, "path": str(target_dir), "meta": read_book_meta(target_dir, clean_title)}


def save_book_meta(
    book_id: str,
    meta_data: dict[str, Any],
    root_dir: Union[str, Path],
    rename: bool = True,
) -> dict[str, Any]:
    """更新作品元数据，可选原子重命名作品目录。"""
    base = resolve_books_root(root_dir)
    bpath, _ = get_book_path(book_id, base, fuzzy=False)
    current = read_book_meta(bpath, book_id)
    updated = dict(current)

    for key in ("title", "genre", "author", "description", "tags", "novel_type", "scale_type", "status"):
        if key not in meta_data:
            continue
        value = meta_data[key]
        if key == "tags":
            if not isinstance(value, list) or any(not isinstance(tag, str) for tag in value):
                raise ValueError("作品标签格式无效")
            updated[key] = [t.strip() for t in value if t.strip()][:20]
        elif key == "status":
            if value not in ("serial", "completed", "paused"):
                raise ValueError("作品状态必须为 serial / completed / paused")
            updated[key] = value
        elif key in ("novel_type", "scale_type"):
            if value not in ("million_long", "mid_short", "short_story"):
                raise ValueError("作品体量类型无效")
            updated["novel_type"] = value
            updated["scale_type"] = value
        else:
            if not isinstance(value, str) or len(value) > (10000 if key == "description" else 200):
                raise ValueError("作品信息格式或长度无效")
            updated[key] = value

    new_title = meta_data.get("new_title") or updated["title"]
    if not isinstance(new_title, str) or not new_title.strip():
        raise ValueError("书名不能为空")
    updated["title"] = new_title.strip()

    target_id = book_id
    if rename and new_title.strip() != book_id:
        target_id = safe_component(new_title.strip())
        new_path = within(base, target_id)
        if os.path.exists(new_path):
            raise FileExistsError(f"目标书名《{target_id}》已存在")
        os.replace(bpath, new_path)
        bpath = new_path

    updated["id"] = target_id
    updated["updated_at"] = int(time.time())
    try:
        atomic_json(get_book_meta_file(bpath), updated)
    except Exception:
        if target_id != book_id:
            os.replace(bpath, within(base, book_id))
        raise
    return {"ok": True, "book_id": target_id, "meta": read_book_meta(bpath, target_id)}


def decode_cover(image_data: Union[str, bytes]) -> bytes:
    """校验并标准化封面图片为 PNG 字节流（<= 8MB，<= 1600万像素）。"""
    if isinstance(image_data, str):
        raw = base64.b64decode(image_data.split(",", 1)[-1], validate=True)
    elif isinstance(image_data, bytes):
        raw = image_data
    else:
        raise ValueError("封面格式无效")
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("封面不能超过 8MB")
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in ("PNG", "JPEG", "WEBP") or image.width * image.height > 16000000:
                raise ValueError("请选择 PNG、JPG 或 WEBP 封面，像素不能超过 1600 万")
            image.load()
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, "PNG")
            return buffer.getvalue()
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("封面图片无法读取") from error


@lru_cache(maxsize=128)
def cover_thumbnail(filename: str, signature: tuple[int, int]) -> bytes:
    """按文件 (mtime_ns, size) 签名缓存 320x480 JPEG 竖封缩略图。"""
    _ = signature
    with Image.open(filename) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((320, 480), Image.Resampling.LANCZOS)
        if image.mode in ("RGBA", "LA") or "transparency" in image.info:
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, "#111827")
            background.paste(rgba, mask=rgba.getchannel("A"))
            image = background
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, "JPEG", quality=82, optimize=True)
        return buffer.getvalue()


def save_book_cover(
    book_id: str,
    image_data: Union[str, bytes],
    root_dir: Union[str, Path],
) -> str:
    """保存标准化封面到 00_设定集/cover.png 并清理其他旧扩展名封面。"""
    base = resolve_books_root(root_dir)
    bpath, _ = get_book_path(book_id, base, fuzzy=False)
    raw = decode_cover(image_data)
    cover_path = Path(bpath) / "00_设定集" / "cover.png"
    atomic_write(cover_path, raw)
    for old in (Path(bpath) / "00_设定集").glob("cover.*"):
        if old != cover_path and old.is_file():
            try:
                old.unlink()
            except OSError:
                pass
    return str(cover_path)


def get_book_cover_path(book_id: str, root_dir: Union[str, Path]) -> Optional[Path]:
    """返回作品最新封面文件路径（无封面时返回 None）。"""
    bpath, _ = get_book_path(book_id, root_dir)
    return _find_cover_file(Path(bpath))


def list_books(root_dir: Union[str, Path]) -> list[dict[str, Any]]:
    """列出书库下全部作品（利用增量章节扫描汇总字数、章数与最新章）。"""
    base = resolve_books_root(root_dir)
    if not base.is_dir():
        return []
    books: list[dict[str, Any]] = []
    for entry in os.scandir(base):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        bpath = Path(entry.path)
        chapters = scan_chapters_incremental(bpath)
        settings = sorted((bpath / "00_设定集").glob("*.md")) if (bpath / "00_设定集").is_dir() else []
        total_words = sum(item["word_count"] for item in chapters)
        latest_mtime = max((int(item["mtime"]) for item in chapters), default=0)
        meta = read_book_meta(bpath, entry.name)
        meta_file = get_book_meta_file(bpath)
        meta_mtime_ns = meta_file.stat().st_mtime_ns if meta_file.is_file() else 0
        cover_mtime_ns = int(meta.get("cover_mtime") or 0)
        if not latest_mtime and meta.get("updated_at"):
            latest_mtime = int(meta["updated_at"])
        latest_chap = chapters[-1] if chapters else None
        books.append(
            {
                "id": entry.name,
                "book_id": entry.name,
                "title": meta.get("title", entry.name),
                "genre": meta.get("genre", "科幻修真 / 网文"),
                "novel_type": meta.get("novel_type", "million_long"),
                "scale_type": meta.get("novel_type", "million_long"),
                "status": meta.get("status", "serial"),
                "author": meta.get("author", "作者"),
                "tags": meta.get("tags", []),
                "description": meta.get("description", ""),
                "cover": meta.get("cover", ""),
                "has_cover": meta.get("has_cover", False),
                "cover_mtime": cover_mtime_ns,
                "cover_version": f"{meta_mtime_ns}-{cover_mtime_ns}",
                "path": str(bpath),
                "chapter_count": len(chapters),
                "settings_count": len(settings),
                "word_count": total_words,
                "latest_chapter_title": latest_chap["title"] if latest_chap else "",
                "latest_chapter_rel_path": latest_chap["rel_path"] if latest_chap else "",
                "last_chapter_title": latest_chap["title"] if latest_chap else "",
                "updated_at": latest_mtime,
                "has_outline": (bpath / "00_设定集").is_dir(),
            }
        )
    books.sort(key=lambda item: item.get("updated_at", 0), reverse=True)
    return books


def get_book_path(
    book_id: Optional[str],
    root_dir: Union[str, Path],
    *,
    fuzzy: bool = True,
) -> tuple[str, str]:
    """定位作品绝对路径与显示书名；支持平台截断书名的可选模糊匹配。"""
    base = resolve_books_root(root_dir)
    if not book_id:
        books = list_books(base)
        if not books:
            raise FileNotFoundError("书架暂无作品")
        book_id = books[0]["id"]
    path = within(base, book_id)
    if os.path.isdir(path):
        return path, str(read_book_meta(path, book_id).get("title", book_id))
    if fuzzy:
        matched: Optional[str] = None
        for entry in sorted(base.iterdir(), key=lambda p: p.name) if base.is_dir() else []:
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            bid = entry.name
            btitle = str(read_book_meta(entry, bid).get("title", bid))
            if book_id in bid or bid in book_id or book_id in btitle or btitle in book_id:
                matched = bid
                break
            if len(os.path.commonprefix([book_id, bid])) >= 4:
                matched = bid
                break
        if matched:
            resolved = within(base, matched)
            return resolved, str(read_book_meta(resolved, matched).get("title", matched))
    raise FileNotFoundError(f"作品「{book_id}」不存在")


# ----------------- 3. 分卷与章节管理（跨卷唯一 rel_path + 增量扫描） -----------------


def chapter_files(book_path: Union[str, Path]) -> list[str]:
    """返回作品 01_正文 下全部正式章节绝对路径，支持自定义分卷/章节排序并跳过隐藏目录。"""
    root = Path(book_path).resolve()
    body_root = root / "01_正文"
    if not body_root.is_dir():
        return []

    order_cfg = _load_order_config(root)
    vol_rank = {name: idx for idx, name in enumerate(order_cfg["volumes"])}
    chap_rank = {rel: idx for idx, rel in enumerate(order_cfg["chapters"])}

    entries: list[tuple[tuple[Any, ...], str]] = []
    for directory, subdirs, names in os.walk(body_root):
        subdirs[:] = [name for name in subdirs if not name.startswith(".")]
        for name in names:
            if not name.endswith(".md") or name.startswith("."):
                continue
            full_path = Path(directory) / name
            rel_path = full_path.relative_to(body_root).as_posix()
            vol_name = rel_path.split("/", 1)[0] if "/" in rel_path else "正文"
            if chap_rank and rel_path in chap_rank:
                sort_key: tuple[Any, ...] = (0, chap_rank[rel_path], rel_path)
            else:
                v_custom = (0, vol_rank[vol_name]) if vol_name in vol_rank else (1, _volume_natural_key(vol_name))
                sort_key = (1, v_custom, _chapter_natural_key(name), rel_path)
            entries.append((sort_key, str(full_path)))

    entries.sort(key=lambda item: item[0])
    return [item[1] for item in entries]


def _read_chapter_meta_cached(abs_path: Path, st_mtime_ns: int, st_size: int) -> dict[str, Any]:
    """按 (abs_path, mtime_ns, size) 缓存正文标题、净字数与内容 SHA-256，避免重复扫盘读文件。"""
    cache_key = (str(abs_path), st_mtime_ns, st_size)
    with _META_CACHE_LOCK:
        cached = _CHAPTER_META_CACHE.get(cache_key)
        if cached is not None:
            return cached
    raw_bytes = abs_path.read_bytes()
    text = raw_bytes.decode("utf-8-sig", errors="ignore")
    meta = {
        "title": _extract_display_title(text, abs_path.name),
        "word_count": _net_char_count(text),
        "content_sha256": sha256_bytes(text.encode("utf-8")),
    }
    with _META_CACHE_LOCK:
        if len(_CHAPTER_META_CACHE) >= _CHAPTER_META_CACHE_MAX:
            _CHAPTER_META_CACHE.clear()
        _CHAPTER_META_CACHE[cache_key] = meta
    return meta


def chapter_identities(book_path: Union[str, Path]) -> dict[str, dict[str, str]]:
    """维护跨编辑/无歧义重命名稳定的服务端章节身份（键为章节绝对路径）。"""
    root = Path(book_path).resolve()
    registry_path = root / ".chapter-identities.json"
    with _CHAPTER_ID_LOCK:
        registry: dict[str, Any] = {}
        if registry_path.is_file():
            try:
                loaded = json.loads(registry_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    registry = loaded
            except (OSError, ValueError):
                registry = {}
        previous: dict[str, Any] = registry.get("records", {})
        records = {key: {**value, "active": False} for key, value in previous.items()}
        result: dict[str, dict[str, str]] = {}
        used: set[str] = set()
        files = chapter_files(root)
        numbers = [
            int(match.group(1)) if (match := re.search(r"第(\d+)章", Path(filename).name)) else None
            for filename in files
        ]
        for filename, number in zip(files, numbers):
            path = Path(filename)
            relative = path.relative_to(root).as_posix()
            st = path.stat()
            cached = _read_chapter_meta_cached(path, st.st_mtime_ns, st.st_size)
            revision = cached["content_sha256"]
            candidates = [
                key
                for key, record in previous.items()
                if key not in used
                and record.get("path") == relative
                and (record.get("active") or record.get("revision") == revision)
            ]
            if not candidates:
                candidates = [
                    key
                    for key, record in previous.items()
                    if key not in used
                    and record.get("active")
                    and (
                        record.get("revision") == revision
                        or (
                            number is not None
                            and numbers.count(number) == 1
                            and record.get("number") == number
                        )
                    )
                ]
            identifier = candidates[0] if len(candidates) == 1 else uuid.uuid4().hex
            used.add(identifier)
            records[identifier] = {"path": relative, "revision": revision, "number": number, "active": True}
            result[str(path)] = {"chapter_id": identifier, "chapter_revision": revision}
        updated = {"schema": 1, "records": records}
        if updated != registry and root.is_dir():
            atomic_json(registry_path, updated)
        return result


def resolve_chapter_path(
    book_path: Union[str, Path],
    chapter_ref: str,
    *,
    allow_fuzzy: bool = True,
) -> tuple[Path, str]:
    """将章节引用（跨卷 rel_path 或无歧义 filename）解析为 (绝对路径, 规范 rel_path)。"""
    root = Path(book_path).resolve()
    body_root = root / "01_正文"
    normalized = _normalize_chapter_rel_path(chapter_ref)

    # 1. 优先精确匹配 rel_path（跨卷唯一）
    direct = within_rel(body_root, normalized)
    if direct.is_file():
        return direct, direct.relative_to(body_root).as_posix()

    # 2. 若仅传入文件名（无路径分隔符），按 basename 唯一匹配
    if "/" not in normalized:
        all_files = [Path(p) for p in chapter_files(root)]
        exact_name = [p for p in all_files if p.name == normalized]
        if len(exact_name) == 1:
            return exact_name[0], exact_name[0].relative_to(body_root).as_posix()
        if len(exact_name) > 1:
            raise ValueError(f"跨卷存在同名章节「{normalized}」，请使用完整相对路径 rel_path 定位")
        if allow_fuzzy:
            match = re.search(r"第(\d+)章", normalized)
            if match:
                target_num = int(match.group(1))
                num_matches = [
                    p
                    for p in all_files
                    if (m2 := re.search(r"第(\d+)章", p.name)) and int(m2.group(1)) == target_num
                ]
                if len(num_matches) == 1:
                    return num_matches[0], num_matches[0].relative_to(body_root).as_posix()

    raise FileNotFoundError(f"未找到章节：{chapter_ref}")


def chapter_identity(book_id: str, chapter_ref: str, root_dir: Union[str, Path]) -> dict[str, str]:
    """获取指定章节（支持 rel_path 或无歧义 filename）的稳定 ID 与内容修订哈希。"""
    book_path, _ = get_book_path(book_id, root_dir)
    abs_path, rel_path = resolve_chapter_path(book_path, chapter_ref, allow_fuzzy=False)
    identities = chapter_identities(book_path)
    info = identities.get(str(abs_path))
    if not info:
        raise ValueError("章节身份无法唯一确认，请刷新章节目录")
    return {**info, "rel_path": rel_path}


def scan_chapters_incremental(
    book_path: Union[str, Path],
    existing_index: Optional[dict[str, dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """增量扫描作品章节元数据：仅当 (file_mtime_ns, file_size) 变化时重读 .md 算字数与 SHA-256。"""
    root = Path(book_path).resolve()
    body_root = root / "01_正文"
    if not body_root.is_dir():
        return []

    files = chapter_files(root)
    existing = existing_index or {}
    volume_order_map: dict[str, int] = {}
    chapters: list[dict[str, Any]] = []

    for chap_idx, file_str in enumerate(files, start=1):
        abs_path = Path(file_str)
        rel_path = abs_path.relative_to(body_root).as_posix()
        vol_name = rel_path.split("/", 1)[0] if "/" in rel_path else "正文"
        if vol_name not in volume_order_map:
            volume_order_map[vol_name] = len(volume_order_map) + 1
        vol_order = volume_order_map[vol_name]

        try:
            st = abs_path.stat()
        except OSError:
            continue
        mtime_ns = st.st_mtime_ns
        size = st.st_size

        prev = existing.get(rel_path)
        if (
            prev is not None
            and prev.get("file_mtime_ns") == mtime_ns
            and prev.get("file_size") == size
            and prev.get("content_sha256")
            and "word_count" in prev
            and prev.get("title")
        ):
            title = str(prev["title"])
            word_count = int(prev["word_count"])
            content_sha256 = str(prev["content_sha256"])
        else:
            computed = _read_chapter_meta_cached(abs_path, mtime_ns, size)
            title = computed["title"]
            word_count = computed["word_count"]
            content_sha256 = computed["content_sha256"]

        raw_title = abs_path.name[:-3] if abs_path.name.lower().endswith(".md") else abs_path.name
        chapters.append(
            {
                "rel_path": rel_path,
                "volume_name": vol_name,
                "volume": vol_name,
                "volume_order": vol_order,
                "chapter_order": chap_idx,
                "chapter_file": abs_path.name,
                "filename": abs_path.name,
                "title": title,
                "raw_title": raw_title,
                "word_count": word_count,
                "char_count": word_count,
                "file_mtime_ns": mtime_ns,
                "file_size": size,
                "mtime": st.st_mtime,
                "updated_at": st.st_mtime,
                "content_sha256": content_sha256,
            }
        )
    return chapters


def list_volumes(book_id: str, root_dir: Union[str, Path]) -> list[dict[str, Any]]:
    """列出作品全部分卷（包含空卷与各卷章节数、字数统计）。"""
    bpath_str, _ = get_book_path(book_id, root_dir)
    bpath = Path(bpath_str)
    body_root = bpath / "01_正文"
    chapters = scan_chapters_incremental(bpath)
    order_cfg = _load_order_config(bpath)
    vol_rank = {name: idx for idx, name in enumerate(order_cfg["volumes"])}

    vol_map: dict[str, dict[str, Any]] = {}
    if body_root.is_dir():
        for entry in body_root.iterdir():
            if entry.is_dir() and not entry.name.startswith("."):
                vol_map[entry.name] = {
                    "volume": entry.name,
                    "volume_name": entry.name,
                    "chapter_count": 0,
                    "word_count": 0,
                    "chapters": [],
                }
    for ch in chapters:
        vname = ch["volume_name"]
        bucket = vol_map.setdefault(
            vname,
            {
                "volume": vname,
                "volume_name": vname,
                "chapter_count": 0,
                "word_count": 0,
                "chapters": [],
            },
        )
        bucket["chapters"].append(ch)
        bucket["chapter_count"] += 1
        bucket["word_count"] += ch["word_count"]

    def _vsort(item: dict[str, Any]) -> tuple[Any, ...]:
        name = item["volume_name"]
        if name in vol_rank:
            return (0, vol_rank[name], name)
        return (1, _volume_natural_key(name), name)

    result = sorted(vol_map.values(), key=_vsort)
    for idx, item in enumerate(result, start=1):
        item["volume_order"] = idx
    return result


def create_volume(book_id: str, volume_name: str, root_dir: Union[str, Path]) -> dict[str, Any]:
    """在作品 01_正文/ 下新建分卷目录并追加到分卷顺序配置。"""
    clean_vol = safe_component(str(volume_name or "").strip())
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    bpath = Path(bpath_str)
    vol_dir = Path(within(bpath, "01_正文", clean_vol))
    if vol_dir.exists():
        raise FileExistsError(f"分卷「{clean_vol}」已存在")
    vol_dir.mkdir(parents=True, exist_ok=False)
    cfg = _load_order_config(bpath)
    if clean_vol not in cfg["volumes"]:
        cfg["volumes"].append(clean_vol)
        _save_order_config(bpath, cfg["volumes"], cfg["chapters"])
    return {"ok": True, "book_id": book_id, "volume": clean_vol, "volume_name": clean_vol, "path": str(vol_dir)}


def rename_volume(
    book_id: str,
    old_name: str,
    new_name: str,
    root_dir: Union[str, Path],
) -> dict[str, Any]:
    """重命名分卷目录并同步更新自定义排序记录。"""
    old_clean = safe_component(str(old_name or "").strip())
    new_clean = safe_component(str(new_name or "").strip())
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    bpath = Path(bpath_str)
    src = Path(within(bpath, "01_正文", old_clean))
    dst = Path(within(bpath, "01_正文", new_clean))
    if not src.is_dir():
        raise FileNotFoundError(f"分卷「{old_clean}」不存在")
    if dst.exists():
        raise FileExistsError(f"目标分卷「{new_clean}」已存在")
    os.replace(src, dst)
    cfg = _load_order_config(bpath)
    new_vols = [new_clean if v == old_clean else v for v in cfg["volumes"]]
    old_prefix = old_clean + "/"
    new_chaps = [
        (new_clean + "/" + c[len(old_prefix) :]) if c.startswith(old_prefix) else c
        for c in cfg["chapters"]
    ]
    _save_order_config(bpath, new_vols, new_chaps)
    return {"ok": True, "book_id": book_id, "old_volume": old_clean, "new_volume": new_clean}


def read_chapter(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
    *,
    allow_fuzzy: bool = True,
) -> str:
    """读取章节原始 Markdown 文本（优先 rel_path，兼容无歧义 filename）。"""
    book_path, _ = get_book_path(book_id, root_dir)
    abs_path, _ = resolve_chapter_path(book_path, chapter_ref, allow_fuzzy=allow_fuzzy)
    return abs_path.read_text(encoding="utf-8-sig")


def read_chapter_detail(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
) -> dict[str, Any]:
    """读取章节完整详情（附带 rel_path、修订哈希、上一章末尾 800 字与未合入 AI 草稿）。"""
    from backend.novel import story_memory

    bpath_str, btitle = get_book_path(book_id, root_dir)
    bpath = Path(bpath_str)
    abs_path, rel_path = resolve_chapter_path(bpath, chapter_ref, allow_fuzzy=True)
    content = abs_path.read_text(encoding="utf-8-sig")
    st = abs_path.stat()
    vol_name = rel_path.split("/", 1)[0] if "/" in rel_path else "正文"
    word_count = _net_char_count(content)
    content_sha = sha256_bytes(content.encode("utf-8"))
    identities = chapter_identities(bpath)
    ident = identities.get(str(abs_path), {"chapter_id": "", "chapter_revision": content_sha})

    # 提取上一章末尾 800 字供双栏写作台右侧参考抽屉展示
    all_files = chapter_files(bpath)
    prev_tail = ""
    try:
        idx = all_files.index(str(abs_path))
        if idx > 0:
            prev_text = Path(all_files[idx - 1]).read_text(encoding="utf-8-sig", errors="ignore")
            prev_tail = prev_text[-800:]
    except (ValueError, OSError):
        prev_tail = ""

    pending_draft = story_memory.get_pending_draft(bpath, rel_path)
    return {
        "ok": True,
        "book_id": Path(bpath_str).name,
        "book_title": btitle,
        "rel_path": rel_path,
        "volume_name": vol_name,
        "volume": vol_name,
        "filename": abs_path.name,
        "title": _extract_display_title(content, abs_path.name),
        "content": content,
        "word_count": word_count,
        "char_count": word_count,
        "file_mtime_ns": st.st_mtime_ns,
        "file_size": st.st_size,
        "updated_at": st.st_mtime,
        "content_sha256": content_sha,
        "chapter_id": ident.get("chapter_id", ""),
        "chapter_revision": ident.get("chapter_revision", content_sha),
        "prev_chapter_tail": prev_tail,
        "pending_draft": pending_draft,
    }


def save_chapter(
    book_id: str,
    chapter_ref: str,
    content: str,
    root_dir: Union[str, Path],
    *,
    volume: Optional[str] = None,
) -> dict[str, Any]:
    """原子保存或新建章节（严格按 rel_path 定位，彻底杜绝跨卷同名覆盖）。"""
    if not isinstance(content, str):
        raise ValueError("章节正文必须为字符串")
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    bpath = Path(bpath_str)
    body_root = bpath / "01_正文"
    body_root.mkdir(parents=True, exist_ok=True)

    normalized = _normalize_chapter_rel_path(chapter_ref)
    if not normalized.lower().endswith(".md"):
        normalized += ".md"

    if "/" in normalized:
        target_path = within_rel(body_root, normalized)
    else:
        existing_matches = [Path(p) for p in chapter_files(bpath) if Path(p).name == normalized]
        if volume is not None and volume.strip():
            clean_vol = safe_component(volume.strip())
            if clean_vol == "正文":
                target_path = Path(within(body_root, normalized))
            else:
                target_path = Path(within(body_root, clean_vol, normalized))
        elif len(existing_matches) == 1:
            target_path = existing_matches[0]
        elif len(existing_matches) > 1:
            raise ValueError(f"跨卷存在同名章节「{normalized}」，请明确传入 rel_path 或 volume")
        else:
            meta = read_book_meta(bpath, book_id)
            if meta.get("novel_type") == "short_story":
                target_path = Path(within(body_root, normalized))
            else:
                existing_vols = [d.name for d in sorted(body_root.iterdir()) if d.is_dir() and not d.name.startswith(".")]
                default_vol = existing_vols[-1] if existing_vols else "第一卷"
                target_path = Path(within(body_root, default_vol, normalized))

    target_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target_path, content)
    st = target_path.stat()
    rel_path = target_path.relative_to(body_root).as_posix()
    vol_name = rel_path.split("/", 1)[0] if "/" in rel_path else "正文"
    word_count = _net_char_count(content)
    content_sha = sha256_bytes(content.encode("utf-8"))
    return {
        "ok": True,
        "book_id": Path(bpath_str).name,
        "rel_path": rel_path,
        "volume_name": vol_name,
        "volume": vol_name,
        "filename": target_path.name,
        "title": _extract_display_title(content, target_path.name),
        "word_count": word_count,
        "char_count": word_count,
        "file_mtime_ns": st.st_mtime_ns,
        "file_size": st.st_size,
        "updated_at": st.st_mtime,
        "content_sha256": content_sha,
    }


def rename_chapter(
    book_id: str,
    old_rel_path: str,
    new_filename: str,
    root_dir: Union[str, Path],
    *,
    target_volume: Optional[str] = None,
) -> dict[str, Any]:
    """安全重命名或跨卷移动章节，并同步更新自定义排序。"""
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    bpath = Path(bpath_str)
    body_root = bpath / "01_正文"
    src_path, resolved_old_rel = resolve_chapter_path(bpath, old_rel_path, allow_fuzzy=False)

    clean_new_name = safe_component(str(new_filename or "").strip())
    if not clean_new_name.lower().endswith(".md"):
        clean_new_name += ".md"

    if target_volume is not None:
        clean_vol = target_volume.strip()
        if not clean_vol or clean_vol == "正文":
            dst_path = Path(within(body_root, clean_new_name))
        else:
            dst_path = Path(within(body_root, safe_component(clean_vol), clean_new_name))
    else:
        dst_path = Path(within(src_path.parent, clean_new_name))

    if dst_path.resolve() == src_path.resolve():
        new_rel = src_path.relative_to(body_root).as_posix()
        vol_name = new_rel.split("/", 1)[0] if "/" in new_rel else "正文"
        return {
            "ok": True,
            "old_rel_path": resolved_old_rel,
            "new_rel_path": new_rel,
            "volume_name": vol_name,
            "filename": src_path.name,
        }
    if dst_path.exists():
        raise FileExistsError(f"目标章节已存在：{dst_path.relative_to(body_root).as_posix()}")

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src_path, dst_path)
    new_rel = dst_path.relative_to(body_root).as_posix()

    cfg = _load_order_config(bpath)
    if resolved_old_rel in cfg["chapters"]:
        cfg["chapters"] = [new_rel if c == resolved_old_rel else c for c in cfg["chapters"]]
        _save_order_config(bpath, cfg["volumes"], cfg["chapters"])

    vol_name = new_rel.split("/", 1)[0] if "/" in new_rel else "正文"
    return {
        "ok": True,
        "book_id": Path(bpath_str).name,
        "old_rel_path": resolved_old_rel,
        "new_rel_path": new_rel,
        "rel_path": new_rel,
        "volume_name": vol_name,
        "volume": vol_name,
        "filename": dst_path.name,
    }


def reorder_chapters(
    book_id: str,
    ordered_rel_paths: list[str],
    root_dir: Union[str, Path],
    *,
    volume_order: Optional[list[str]] = None,
) -> dict[str, Any]:
    """持久化分卷与章节的自定义展示顺序（保留未列出的其余章节在末尾）。"""
    if not isinstance(ordered_rel_paths, list):
        raise ValueError("章节排序列表必须为数组")
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    bpath = Path(bpath_str)
    body_root = bpath / "01_正文"
    existing_rels = [Path(p).relative_to(body_root).as_posix() for p in chapter_files(bpath)]
    existing_set = set(existing_rels)

    cleaned_order: list[str] = []
    seen: set[str] = set()
    for item in ordered_rel_paths:
        rel = _normalize_chapter_rel_path(str(item))
        if rel not in existing_set:
            raise FileNotFoundError(f"排序列表包含不存在的章节：{rel}")
        if rel not in seen:
            seen.add(rel)
            cleaned_order.append(rel)

    # 若仅传入单卷内排序，则保持全书其余章节相对顺序不变，将该卷章节按新顺序回填
    if len(cleaned_order) < len(existing_rels):
        target_set = set(cleaned_order)
        merged: list[str] = []
        iter_new = iter(cleaned_order)
        for rel in existing_rels:
            if rel in target_set:
                merged.append(next(iter_new))
            else:
                merged.append(rel)
        final_chapters = merged
    else:
        final_chapters = cleaned_order

    cfg = _load_order_config(bpath)
    final_volumes = cfg["volumes"]
    if volume_order is not None:
        if not isinstance(volume_order, list):
            raise ValueError("分卷排序列表必须为数组")
        final_volumes = [safe_component(str(v).strip()) for v in volume_order if str(v).strip()]

    _save_order_config(bpath, final_volumes, final_chapters)
    return {
        "ok": True,
        "book_id": Path(bpath_str).name,
        "volumes": final_volumes,
        "chapters": final_chapters,
    }


# ----------------- 4. 设定集管理 -----------------


def _categorize_setting_name(filename: str) -> str:
    """按文件名语义归类设定文档，支撑前端分组展示。"""
    if any(k in filename for k in ("人物", "角色", "阵营")):
        return "characters"
    if any(k in filename for k in ("大纲", "细纲", "主线", "分卷")):
        return "outline"
    if any(k in filename for k in ("账本", "长期记忆", "伏笔", "线索")):
        return "ledger"
    if any(k in filename for k in ("简介", "文案", "宣推")):
        return "synopsis"
    if any(k in filename for k in ("世界观", "设定", "规则", "体系", "背景")):
        return "world"
    return "other"


def list_settings(book_id: str, root_dir: Union[str, Path]) -> list[dict[str, Any]]:
    """列出作品 00_设定集 下全部 Markdown 设定文档。"""
    bpath_str, _ = get_book_path(book_id, root_dir)
    s_dir = Path(bpath_str) / "00_设定集"
    if not s_dir.is_dir():
        return []
    result: list[dict[str, Any]] = []
    for path in sorted(s_dir.glob("*.md"), key=lambda p: p.name):
        if path.name.startswith("."):
            continue
        try:
            st = path.stat()
            preview = path.read_text(encoding="utf-8-sig", errors="ignore")[:180].strip()
        except OSError:
            continue
        result.append(
            {
                "filename": path.name,
                "title": path.stem,
                "category": _categorize_setting_name(path.name),
                "size": st.st_size,
                "mtime": st.st_mtime,
                "updated_at": st.st_mtime,
                "preview": preview,
            }
        )
    return result


def read_setting(book_id: str, filename: str, root_dir: Union[str, Path]) -> dict[str, Any]:
    """读取单份设定集文档内容。"""
    clean_name = safe_component(filename)
    bpath_str, _ = get_book_path(book_id, root_dir)
    target = Path(within(bpath_str, "00_设定集", clean_name))
    if not target.is_file():
        raise FileNotFoundError(f"设定文档不存在：{clean_name}")
    content = target.read_text(encoding="utf-8-sig")
    st = target.stat()
    return {
        "ok": True,
        "book_id": Path(bpath_str).name,
        "filename": target.name,
        "title": target.stem,
        "category": _categorize_setting_name(target.name),
        "content": content,
        "size": st.st_size,
        "updated_at": st.st_mtime,
    }


def save_setting(
    book_id: str,
    filename: str,
    content: str,
    root_dir: Union[str, Path],
) -> dict[str, Any]:
    """保存或新建设定集文档。"""
    if not isinstance(content, str):
        raise ValueError("设定内容必须为字符串")
    clean_name = safe_component(str(filename or "").strip())
    if not clean_name.lower().endswith(".md"):
        clean_name += ".md"
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    target = Path(within(bpath_str, "00_设定集", clean_name))
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, content)
    st = target.stat()
    return {
        "ok": True,
        "book_id": Path(bpath_str).name,
        "filename": target.name,
        "title": target.stem,
        "category": _categorize_setting_name(target.name),
        "size": st.st_size,
        "updated_at": st.st_mtime,
    }


# ----------------- 5. 软删除与 .trash 回收站一键还原 -----------------


def _trash_meta_path(trash_dir: Path, trash_id: str) -> Path:
    return trash_dir / f"{trash_id}.trash.json"


def delete_book_safe(book_id: str, root_dir: Union[str, Path]) -> dict[str, Any]:
    """软删除整部作品：移入 <root_dir>/.trash 并写入元数据以支持一键还原。"""
    base = resolve_books_root(root_dir)
    bpath_str, btitle = get_book_path(book_id, base, fuzzy=False)
    bpath = Path(bpath_str)
    actual_id = bpath.name
    trash_dir = Path(within(base, ".trash"))
    trash_dir.mkdir(parents=True, exist_ok=True)
    now_ts = int(time.time())
    trash_id = f"book_{now_ts}_{uuid.uuid4().hex[:8]}"
    archive_name = f"{actual_id}_deleted_{now_ts}_{uuid.uuid4().hex[:6]}"
    target_path = Path(within(trash_dir, archive_name))
    os.replace(bpath, target_path)
    meta = {
        "trash_id": trash_id,
        "entity_type": "book",
        "kind": "book",
        "book_id": actual_id,
        "title": btitle,
        "rel_path": "",
        "original_rel_path": "",
        "volume_name": "",
        "filename": actual_id,
        "archive_name": archive_name,
        "deleted_at": now_ts,
    }
    atomic_json(_trash_meta_path(trash_dir, trash_id), meta)
    return {
        "ok": True,
        "trash_id": trash_id,
        "archived_to": str(target_path),
        "trash_path": str(target_path),
        "deleted_book": actual_id,
    }


def delete_chapter_safe(
    book_id: str,
    chapter_ref: str,
    root_dir: Union[str, Path],
) -> dict[str, Any]:
    """软删除单章：移入 <book>/01_正文/.trash 并记录原卷与 rel_path 以支持一键还原。"""
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    bpath = Path(bpath_str)
    src_path, rel_path = resolve_chapter_path(bpath, chapter_ref, allow_fuzzy=False)
    vol_name = rel_path.split("/", 1)[0] if "/" in rel_path else "正文"
    content_preview = src_path.read_text(encoding="utf-8-sig", errors="ignore")[:300]
    title = _extract_display_title(content_preview, src_path.name)
    size = src_path.stat().st_size

    trash_dir = bpath / "01_正文" / ".trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    now_ts = int(time.time())
    trash_id = f"chap_{now_ts}_{uuid.uuid4().hex[:8]}"
    archive_name = f"{src_path.stem}_deleted_{now_ts}_{uuid.uuid4().hex[:6]}{src_path.suffix}"
    dst_path = Path(within(trash_dir, archive_name))
    os.replace(src_path, dst_path)

    meta = {
        "trash_id": trash_id,
        "entity_type": "chapter",
        "kind": "chapter",
        "book_id": bpath.name,
        "title": title,
        "rel_path": rel_path,
        "original_rel_path": rel_path,
        "volume_name": vol_name,
        "filename": src_path.name,
        "archive_name": archive_name,
        "deleted_at": now_ts,
        "size": size,
    }
    atomic_json(_trash_meta_path(trash_dir, trash_id), meta)
    return {
        "ok": True,
        "trash_id": trash_id,
        "book_id": bpath.name,
        "rel_path": rel_path,
        "filename": src_path.name,
        "trash_path": str(dst_path),
        "message": f"章节「{title}」已安全移入回收站",
    }


def delete_setting_safe(
    book_id: str,
    filename: str,
    root_dir: Union[str, Path],
) -> dict[str, Any]:
    """软删除设定集文档至 <book>/00_设定集/.trash 以支持一键还原。"""
    clean_name = safe_component(filename)
    bpath_str, _ = get_book_path(book_id, root_dir, fuzzy=False)
    bpath = Path(bpath_str)
    src_path = Path(within(bpath, "00_设定集", clean_name))
    if not src_path.is_file():
        raise FileNotFoundError(f"设定文档不存在：{clean_name}")
    size = src_path.stat().st_size

    trash_dir = bpath / "00_设定集" / ".trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    now_ts = int(time.time())
    trash_id = f"set_{now_ts}_{uuid.uuid4().hex[:8]}"
    archive_name = f"{src_path.stem}_deleted_{now_ts}_{uuid.uuid4().hex[:6]}{src_path.suffix}"
    dst_path = Path(within(trash_dir, archive_name))
    os.replace(src_path, dst_path)

    meta = {
        "trash_id": trash_id,
        "entity_type": "setting",
        "kind": "setting",
        "book_id": bpath.name,
        "title": src_path.stem,
        "rel_path": f"00_设定集/{clean_name}",
        "original_rel_path": clean_name,
        "volume_name": "",
        "filename": clean_name,
        "archive_name": archive_name,
        "deleted_at": now_ts,
        "size": size,
    }
    atomic_json(_trash_meta_path(trash_dir, trash_id), meta)
    return {
        "ok": True,
        "trash_id": trash_id,
        "book_id": bpath.name,
        "filename": clean_name,
        "trash_path": str(dst_path),
    }


def _collect_trash_dir(
    trash_dir: Path,
    *,
    default_kind: str,
    book_id: str,
) -> list[dict[str, Any]]:
    if not trash_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    tracked_archives: set[str] = set()
    for meta_file in sorted(trash_dir.glob("*.trash.json")):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if not isinstance(meta, dict) or not meta.get("archive_name"):
                continue
            archive_path = trash_dir / str(meta["archive_name"])
            if not archive_path.exists():
                continue
            tracked_archives.add(str(meta["archive_name"]))
            size = archive_path.stat().st_size if archive_path.is_file() else 0
            items.append(
                {
                    "trash_id": str(meta.get("trash_id") or meta_file.stem),
                    "entity_type": str(meta.get("entity_type") or default_kind),
                    "kind": str(meta.get("kind") or default_kind),
                    "book_id": str(meta.get("book_id") or book_id),
                    "title": str(meta.get("title") or meta.get("filename") or archive_path.name),
                    "rel_path": str(meta.get("rel_path") or ""),
                    "original_rel_path": str(meta.get("original_rel_path") or meta.get("rel_path") or ""),
                    "volume_name": str(meta.get("volume_name") or ""),
                    "filename": str(meta.get("filename") or archive_path.name),
                    "deleted_at": int(meta.get("deleted_at") or int(archive_path.stat().st_mtime)),
                    "size": int(meta.get("size") or size),
                    "_trash_dir": str(trash_dir),
                    "_archive_path": str(archive_path),
                    "_meta_path": str(meta_file),
                }
            )
        except (OSError, ValueError):
            continue

    # 兼容历史无 .trash.json 的旧版软删条目
    for entry in sorted(trash_dir.iterdir(), key=lambda p: p.name):
        if entry.name.endswith(".trash.json") or entry.name in tracked_archives or entry.name.startswith("."):
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        legacy_id = f"legacy_{default_kind}_{hashlib.sha1(str(entry).encode('utf-8')).hexdigest()[:12]}"
        original_name = re.sub(r"_deleted_\d+(?:_[0-9a-f]+)?(?=\.[^.]+$|$)", "", entry.name)
        items.append(
            {
                "trash_id": legacy_id,
                "entity_type": default_kind,
                "kind": default_kind,
                "book_id": original_name if default_kind == "book" else book_id,
                "title": Path(original_name).stem if default_kind != "book" else original_name,
                "rel_path": f"第一卷/{original_name}" if default_kind == "chapter" else "",
                "original_rel_path": f"第一卷/{original_name}" if default_kind == "chapter" else original_name,
                "volume_name": "第一卷" if default_kind == "chapter" else "",
                "filename": original_name,
                "deleted_at": int(st.st_mtime),
                "size": st.st_size if entry.is_file() else 0,
                "_trash_dir": str(trash_dir),
                "_archive_path": str(entry),
                "_meta_path": "",
            }
        )
    return items


def _scan_all_trash_raw(root_dir: Union[str, Path], book_id: Optional[str] = None) -> list[dict[str, Any]]:
    base = resolve_books_root(root_dir)
    items: list[dict[str, Any]] = []
    if book_id is None:
        items.extend(_collect_trash_dir(base / ".trash", default_kind="book", book_id=""))
    if base.is_dir():
        for entry in base.iterdir():
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if book_id is not None and entry.name != book_id:
                continue
            items.extend(_collect_trash_dir(entry / "01_正文" / ".trash", default_kind="chapter", book_id=entry.name))
            items.extend(_collect_trash_dir(entry / "00_设定集" / ".trash", default_kind="setting", book_id=entry.name))
    items.sort(key=lambda item: item.get("deleted_at", 0), reverse=True)
    return items


def list_trash(root_dir: Union[str, Path], book_id: Optional[str] = None) -> list[dict[str, Any]]:
    """列出回收站中全部可一键还原的作品、章节与设定文档。"""
    raw_items = _scan_all_trash_raw(root_dir, book_id=book_id)
    return [{k: v for k, v in item.items() if not k.startswith("_")} for item in raw_items]


def restore_trash_item(
    trash_id: str,
    root_dir: Union[str, Path],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """根据 trash_id 一键还原已删除的作品、章节（回到原分卷）或设定文档。"""
    base = resolve_books_root(root_dir)
    raw_items = _scan_all_trash_raw(base, book_id=None)
    target = next((item for item in raw_items if item["trash_id"] == trash_id), None)
    if target is None:
        raise FileNotFoundError(f"回收站中未找到条目：{trash_id}")

    archive_path = Path(target["_archive_path"])
    meta_path = Path(target["_meta_path"]) if target["_meta_path"] else None
    kind = target["entity_type"]
    book_id = safe_component(target["book_id"])

    if kind == "book":
        dst_path = Path(within(base, book_id))
        if dst_path.exists():
            if not overwrite:
                raise FileExistsError(f"作品《{book_id}》已存在，无法直接覆盖还原")
            shutil.rmtree(dst_path)
        os.replace(archive_path, dst_path)
        restored_rel = ""
    elif kind == "chapter":
        bpath = Path(within(base, book_id))
        if not bpath.is_dir():
            raise FileNotFoundError(f"所属作品《{book_id}》不存在，请先还原作品")
        rel_path = _normalize_chapter_rel_path(target["original_rel_path"] or target["filename"])
        dst_path = within_rel(bpath / "01_正文", rel_path)
        if dst_path.exists() and not overwrite:
            raise FileExistsError(f"目标章节已存在：{rel_path}")
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(archive_path, dst_path)
        restored_rel = rel_path
    elif kind == "setting":
        bpath = Path(within(base, book_id))
        if not bpath.is_dir():
            raise FileNotFoundError(f"所属作品《{book_id}》不存在，请先还原作品")
        fname = safe_component(target["filename"])
        dst_path = Path(within(bpath, "00_设定集", fname))
        if dst_path.exists() and not overwrite:
            raise FileExistsError(f"目标设定文档已存在：{fname}")
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(archive_path, dst_path)
        restored_rel = f"00_设定集/{fname}"
    else:
        raise ValueError(f"不支持还原的回收站类型：{kind}")

    if meta_path and meta_path.is_file():
        try:
            meta_path.unlink()
        except OSError:
            pass

    return {
        "ok": True,
        "trash_id": trash_id,
        "entity_type": kind,
        "kind": kind,
        "book_id": book_id,
        "rel_path": restored_rel,
        "filename": target["filename"],
        "restored_path": str(dst_path),
    }


def purge_trash_item(trash_id: str, root_dir: Union[str, Path]) -> dict[str, Any]:
    """永久清理回收站单条记录。"""
    base = resolve_books_root(root_dir)
    raw_items = _scan_all_trash_raw(base, book_id=None)
    target = next((item for item in raw_items if item["trash_id"] == trash_id), None)
    if target is None:
        raise FileNotFoundError(f"回收站中未找到条目：{trash_id}")
    archive_path = Path(target["_archive_path"])
    meta_path = Path(target["_meta_path"]) if target["_meta_path"] else None
    if archive_path.is_dir():
        shutil.rmtree(archive_path)
    elif archive_path.is_file():
        archive_path.unlink()
    if meta_path and meta_path.is_file():
        meta_path.unlink()
    return {"ok": True, "trash_id": trash_id, "purged": True}


# ----------------- 6. 全文创作资料聚合 -----------------


def full_writing_context(book_path: Union[str, Path]) -> tuple[str, dict[str, bytes]]:
    """无截断读取作品全部设定与历史章节，并校验读取期间文件未被并发篡改。"""
    root = Path(book_path).resolve()
    settings = sorted((root / "00_设定集").glob("*.md")) if (root / "00_设定集").is_dir() else []
    chapters = [Path(filename) for filename in chapter_files(root)]
    sections: list[str] = []
    sources_map: dict[str, bytes] = {}
    for label, files in (("全部设定文档", settings), ("此前全部章节，按章序排列", chapters)):
        sections.append(f"【{label}】")
        if not files:
            sections.append("（暂无文档）")
        for path in files:
            if not path.resolve().is_relative_to(root):
                raise ValueError("创作资料超出当前作品目录")
            raw = path.read_bytes()
            sources_map[str(path)] = raw
            text = raw.decode("utf-8-sig")
            relative = path.relative_to(root).as_posix()
            sections.append(f"【文件开始 {relative}，SHA256 {sha256_bytes(raw)}】\n{text}\n【文件结束 {relative}】")
    if any(not Path(path).is_file() or Path(path).read_bytes() != raw for path, raw in sources_map.items()):
        raise RuntimeError("创作资料在读取期间发生修改，请重新读取")
    return "\n\n".join(sections), sources_map
