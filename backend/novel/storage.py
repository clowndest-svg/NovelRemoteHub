"""原子文件操作、安全路径校验与跨卷相对路径规范化。"""
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Union

# Windows 保留设备名（不区分大小写，忽略扩展名）
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)


def safe_component(value: str) -> str:
    """校验单个路径片段，阻止路径穿越、非法字符与 Windows 保留名。"""
    if not isinstance(value, str) or not value or value in (".", ".."):
        raise ValueError("名称不能为空或为相对路径保留符")
    if any(ch in value for ch in '/\\\x00:*?"<>|') or value.endswith((".", " ")):
        raise ValueError("名称包含非法路径字符")
    stem = value.split(".", 1)[0].strip().lower()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise ValueError(f"名称不能使用系统保留名：{value}")
    return value


def safe_rel_path(rel_path: str, *, allow_hidden: bool = False) -> str:
    """校验并归一化 POSIX 风格相对路径（如 `第一卷/第001章_开端.md`）。"""
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("相对路径不能为空")
    raw = rel_path.strip().replace("\\", "/")
    if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
        raise ValueError("相对路径禁止使用绝对路径或盘符")
    parts = [part for part in raw.split("/") if part]
    if not parts:
        raise ValueError("相对路径不能为空")
    cleaned: list[str] = []
    for part in parts:
        safe_component(part)
        if not allow_hidden and part.startswith("."):
            raise ValueError("相对路径禁止包含隐藏目录或文件")
        cleaned.append(part)
    return "/".join(cleaned)


def within(root: Union[str, Path], *parts: str) -> str:
    """拼接并严格限制目标路径位于 root 目录边界之内。"""
    base = Path(root).resolve()
    target = base.joinpath(*(safe_component(part) for part in parts)).resolve()
    if os.path.commonpath((str(base), str(target))) != str(base):
        raise ValueError("路径超出允许目录边界")
    return str(target)


def within_rel(root: Union[str, Path], rel_path: str, *, allow_hidden: bool = False) -> Path:
    """将已校验的相对路径解析到 root 目录下并返回 Path 对象。"""
    normalized = safe_rel_path(rel_path, allow_hidden=allow_hidden)
    return Path(within(root, *normalized.split("/")))


def atomic_write(path: Union[str, Path], data: Union[str, bytes]) -> None:
    """使用同目录临时文件 + fsync + os.replace 原子落盘，避免半写损坏。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd, temporary = tempfile.mkstemp(prefix=".write-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def atomic_json(path: Union[str, Path], data: Any) -> None:
    """以 UTF-8 缩进格式原子写入 JSON 文件。"""
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))


def atomic_create(path: Union[str, Path], data: Union[str, bytes]) -> None:
    """排他原子创建新文件，若目标已存在则保留原文件并抛出 FileExistsError。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd, temporary = tempfile.mkstemp(prefix=".create-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, target)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def sha256_bytes(raw: bytes) -> str:
    """计算字节流 SHA-256 十六进制摘要。"""
    return hashlib.sha256(raw).hexdigest()


def sha256_text(text: str) -> str:
    """计算 UTF-8 文本 SHA-256 十六进制摘要。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
