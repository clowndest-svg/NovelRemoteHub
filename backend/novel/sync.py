"""单用户 SHA-256 增量作品与设定同步辅助模块（基于跨卷唯一 rel_path）。"""
import hashlib
import io
import json
import os
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, Union
from urllib.parse import urlencode

from PIL import Image

from backend.novel import manager as novel_manager
from backend.novel.storage import atomic_write, safe_component, safe_rel_path, within, within_rel


def content_fingerprint(
    chapters: list[dict[str, Any]],
    settings: list[dict[str, Any]],
) -> str:
    """计算作品全部章节与设定的规范内容指纹。"""
    records: list[tuple[str, str, str]] = []
    for kind, documents in (("chapters", chapters), ("settings", settings)):
        for document in documents:
            doc_key = str(document.get("rel_path") or document.get("filename") or "")
            doc_digest = hashlib.sha256(str(document["content"]).encode("utf-8")).hexdigest()
            records.append((kind, doc_key, doc_digest))
    payload = json.dumps(sorted(records), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def digest(value: Any) -> str:
    """计算字节流或规范 JSON 对象的 SHA-256 十六进制摘要。"""
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def cover_fingerprint(image_data: Union[str, bytes]) -> str:
    """基于归一化 RGB 像素计算封面视觉指纹，避免元数据差异导致误判变更。"""
    raw = novel_manager.decode_cover(image_data)
    with Image.open(io.BytesIO(raw)) as image:
        pixels = image.convert("RGB")
        dimensions = f"{pixels.width}x{pixels.height}:".encode("ascii")
        return digest(dimensions + pixels.tobytes())


def book_snapshot(book_path: Union[str, Path]) -> dict[str, Any]:
    """构建单部作品的 SHA-256 增量同步快照（章节以跨卷 rel_path 为键）。"""
    path = Path(book_path).resolve()
    body_root = path / "01_正文"
    chapters_map: dict[str, str] = {}
    for file_str in novel_manager.chapter_files(path):
        cpath = Path(file_str)
        rel_key = cpath.relative_to(body_root).as_posix()
        chapters_map[rel_key] = digest(cpath.read_text(encoding="utf-8-sig").encode("utf-8"))

    settings_map: dict[str, str] = {}
    settings_dir = path / "00_设定集"
    if settings_dir.is_dir():
        for spath in sorted(settings_dir.glob("*.md")):
            if spath.name.startswith("."):
                continue
            settings_map[spath.name] = digest(spath.read_text(encoding="utf-8-sig").encode("utf-8"))

    meta_raw = novel_manager.read_book_meta(path, path.name)
    meta = {
        key: meta_raw[key]
        for key in ("title", "genre", "author", "description", "tags", "novel_type", "status")
        if key in meta_raw
    }
    cover = novel_manager.get_book_cover_path(path.name, path.parent) if path.parent.is_dir() else None
    cover_hash = cover_fingerprint(cover.read_bytes()) if cover and cover.is_file() else ""
    snapshot = {
        "chapters": chapters_map,
        "settings": settings_map,
        "meta": meta,
        "cover_hash": cover_hash,
    }
    return {**snapshot, "revision": digest(snapshot)}


def sync_direction(
    local: Any,
    remote: Any,
    baseline: Any,
    initial: str = "local",
) -> str:
    """三方对账判定：返回 same / local / remote / conflict。"""
    if local == remote:
        return "same"
    if baseline is None:
        if local is None:
            return "remote"
        if remote is None:
            return "local"
        return initial
    if local == baseline:
        return "remote"
    if remote == baseline:
        return "local"
    return "conflict"


def archive_conflict_file(
    path: Union[str, Path],
    root: Union[str, Path],
    category: str,
) -> Path:
    """将被远端删除或覆盖的本地文件安全归档到目录内隐藏子目录。"""
    base = Path(root).resolve()
    src = Path(path).resolve()
    target = (base / category / uuid.uuid4().hex / src.name).resolve()
    if not src.is_relative_to(base) or not target.is_relative_to(base):
        raise ValueError("归档路径超出作品目录")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, target)
    return target


def reconcile(
    root: Union[str, Path],
    manifest: dict[str, Any],
    state: dict[str, Any],
    get_document_func: Callable[[str], Optional[dict[str, Any]]],
    errors: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Any]:
    """根据远端 manifest 拉取单向更新，检测到两端并发修改时保留双端原稿并报冲突。"""
    base = Path(root).resolve()
    for book_id in manifest.get("deleted", {}):
        bpath = Path(within(base, book_id))
        if bpath.exists():
            archive_conflict_file(bpath, base, ".trash")
        state.pop(book_id, None)

    for book_id, remote in manifest.get("books", {}).items():
        try:
            bpath = Path(within(base, book_id))
            bpath.mkdir(parents=True, exist_ok=True)
            local = book_snapshot(bpath)
            previous = state.get(book_id, {})

            for kind, directory in (("chapters", "01_正文"), ("settings", "00_设定集")):
                local_docs: dict[str, str] = local.get(kind, {})
                remote_docs: dict[str, str] = remote.get(kind, {})
                prior_docs: dict[str, str] = previous.get(kind, {})
                for key_name in set(local_docs) | set(remote_docs):
                    if kind == "chapters":
                        clean_key = safe_rel_path(key_name)
                        target = within_rel(bpath / directory, clean_key)
                    else:
                        clean_key = safe_component(key_name)
                        target = Path(within(bpath, directory, clean_key))
                    direction = sync_direction(
                        local_docs.get(key_name),
                        remote_docs.get(key_name),
                        prior_docs.get(key_name),
                        initial="conflict",
                    )
                    if direction == "conflict":
                        raise ValueError(f"《{book_id}》{clean_key} 本地与云端均已修改，已保留两端原稿，请核对后同步")
                    if direction != "remote":
                        continue
                    if key_name not in remote_docs:
                        if target.is_file():
                            if digest(target.read_text(encoding="utf-8-sig").encode("utf-8")) != local_docs.get(key_name):
                                raise ValueError("本地文档在同步期间修改，已保留原稿，请重试")
                            archive_conflict_file(target, bpath, ".sync-archive")
                        continue
                    response = get_document_func(
                        "sync_document?" + urlencode({"book": book_id, "kind": kind, "file": clean_key})
                    )
                    if not response or "content" not in response:
                        raise RuntimeError(f"无法下载《{book_id}》{clean_key}，稍后重试")
                    content = str(response["content"])
                    if digest(content.encode("utf-8")) != remote_docs[key_name]:
                        raise RuntimeError("云端文档读取期间发生变化，稍后重新同步")
                    actual = digest(target.read_text(encoding="utf-8-sig").encode("utf-8")) if target.is_file() else None
                    if actual != local_docs.get(key_name):
                        raise ValueError("本地文档在下载期间修改，已保留原稿，请重试")
                    atomic_write(target, content)

            meta_dir = sync_direction(local["meta"], remote.get("meta"), previous.get("meta"), initial="remote")
            if meta_dir == "conflict":
                raise ValueError(f"《{book_id}》资料在两端同时修改，请核对后同步")
            if meta_dir == "remote" and isinstance(remote.get("meta"), dict):
                if book_snapshot(bpath)["meta"] not in (local["meta"], remote["meta"]):
                    raise ValueError("本地资料在同步期间修改，请重试")
                novel_manager.save_book_meta(book_id, remote["meta"], base, rename=False)

            cov_dir = sync_direction(
                local["cover_hash"] or None,
                remote.get("cover_hash") or None,
                previous.get("cover_hash") or None,
                initial="remote",
            )
            if cov_dir == "conflict":
                raise ValueError(f"《{book_id}》封面在两端同时修改，请核对后同步")
            if cov_dir == "remote" and remote.get("cover_hash"):
                response = get_document_func("sync_document?" + urlencode({"book": book_id, "kind": "cover"}))
                if not response or not response.get("cover_base64"):
                    raise RuntimeError("封面下载失败，稍后重试")
                raw = novel_manager.decode_cover(response["cover_base64"])
                if cover_fingerprint(raw) != remote["cover_hash"]:
                    raise RuntimeError("封面读取期间发生变化，稍后重试")
                if book_snapshot(bpath)["cover_hash"] != local["cover_hash"]:
                    raise ValueError("本地封面在同步期间修改，请重试")
                for cover in (bpath / "00_设定集").glob("cover.*"):
                    archive_conflict_file(cover, bpath, ".sync-archive")
                novel_manager.save_book_cover(book_id, raw, base)
            elif cov_dir == "remote" and not remote.get("cover_hash"):
                for cover in (bpath / "00_设定集").glob("cover.*"):
                    archive_conflict_file(cover, bpath, ".sync-archive")
        except (ValueError, OSError, RuntimeError) as error:
            if errors is None:
                raise
            errors[book_id] = {"error": str(error), "conflict": isinstance(error, ValueError)}
    return state
