"""云端与 Windows 桌面端双向增量同步、安全文档读取与三方冲突双端原稿保护。"""
import base64
import json
import threading
from pathlib import Path
from typing import Any, Callable, Optional, Union

from backend.novel import illustrations
from backend.novel import manager as novel_manager
from backend.novel import story_memory
from backend.novel import sync
from backend.novel.storage import atomic_json, atomic_write, safe_component, safe_rel_path, sha256_bytes, within, within_rel

SYNC_STATE_FILENAME = "bridge_sync_state.json"
MEMORY_FILES: tuple[str, ...] = ("index.json", "reviews.json", "state.json")
_SYNC_STATE_LOCK = threading.RLock()


def _normalize_meta_for_sync(meta_raw: dict[str, Any]) -> dict[str, Any]:
    return {
        key: meta_raw[key]
        for key in ("title", "genre", "author", "description", "tags", "novel_type", "status")
        if key in meta_raw
    }


def _compute_extras_bundle_digest(
    meta_json: str,
    author_note: str,
    comments_md: str,
    images_sha: dict[str, str],
) -> str:
    return sync.digest(
        {
            "meta_json": meta_json,
            "author_note": author_note,
            "comments_md": comments_md,
            "images": dict(sorted(images_sha.items())),
        }
    )


def _read_extras_dir(illu_dir: Path) -> Optional[dict[str, Any]]:
    if not illu_dir.is_dir():
        return None
    meta_file = illu_dir / "meta.json"
    note_file = illu_dir / "作者有话说.md"
    comm_file = illu_dir / "章节评论.md"

    meta_json_text = meta_file.read_text(encoding="utf-8-sig") if meta_file.is_file() else ""
    author_note_text = note_file.read_text(encoding="utf-8-sig") if note_file.is_file() else ""
    comments_md_text = comm_file.read_text(encoding="utf-8-sig") if comm_file.is_file() else ""

    meta_obj: dict[str, Any] = {}
    if meta_json_text:
        try:
            loaded = json.loads(meta_json_text)
            if isinstance(loaded, dict):
                meta_obj = loaded
        except ValueError:
            meta_obj = {}

    image_bytes: dict[str, bytes] = {}
    image_sha: dict[str, str] = {}
    listed_names: list[str] = []
    for item in meta_obj.get("illustrations", meta_obj.get("images", [])):
        if isinstance(item, dict) and item.get("filename"):
            listed_names.append(safe_component(str(item["filename"])))
    for img_path in sorted(illu_dir.iterdir(), key=lambda p: p.name):
        if not img_path.is_file():
            continue
        if img_path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and not img_path.name.startswith("."):
            if img_path.name not in listed_names:
                listed_names.append(img_path.name)

    for fname in sorted(set(listed_names)):
        img_target = Path(within(illu_dir, fname))
        if img_target.is_file():
            raw = img_target.read_bytes()
            image_bytes[fname] = raw
            image_sha[fname] = sha256_bytes(raw)

    if not meta_json_text and not author_note_text and not comments_md_text and not image_bytes:
        return None

    comments_list: list[str]
    if isinstance(meta_obj.get("chapter_comments"), list):
        comments_list = [str(c) for c in meta_obj["chapter_comments"]]
    elif comments_md_text:
        comments_list = [c for c in comments_md_text.split("\n\n") if c.strip()]
    else:
        comments_list = []

    bundle_sha = _compute_extras_bundle_digest(meta_json_text, author_note_text, comments_md_text, image_sha)
    return {
        "meta_json": meta_json_text,
        "author_note": author_note_text,
        "chapter_comments": comments_list,
        "comments_md": comments_md_text,
        "image_bytes": image_bytes,
        "image_sha": image_sha,
        "sha256": bundle_sha,
    }


def full_book_snapshot(book_root: Union[str, Path]) -> dict[str, Any]:
    """扩展 sync.book_snapshot，纳入 .story-memory/ 与 02_插图/ 的完整同步快照。"""
    path = Path(book_root).resolve()
    base = sync.book_snapshot(path)

    memory_map: dict[str, str] = {}
    mem_dir = path / ".story-memory"
    if mem_dir.is_dir():
        for fname in MEMORY_FILES:
            fpath = mem_dir / fname
            if fpath.is_file():
                memory_map[fname] = sync.digest(fpath.read_text(encoding="utf-8-sig").encode("utf-8"))

    extras_map: dict[str, str] = {}
    illu_root = path / "02_插图"
    if illu_root.is_dir():
        for rel_path in base.get("chapters", {}):
            chap_dir = illustrations.chapter_directory(rel_path)
            bundle = _read_extras_dir(Path(within(illu_root, chap_dir)))
            if bundle is not None:
                extras_map[rel_path] = bundle["sha256"]

    snapshot = {
        "chapters": dict(base.get("chapters") or {}),
        "settings": dict(base.get("settings") or {}),
        "meta": dict(base.get("meta") or {}),
        "cover_hash": str(base.get("cover_hash") or ""),
        "memory": memory_map,
        "extras": extras_map,
    }
    return {**snapshot, "revision": sync.digest(snapshot)}


def read_document(
    book_root: Union[str, Path],
    kind: str,
    file_ref: str = "",
) -> dict[str, Any]:
    """按安全路径边界读取单份章节、设定、记忆、封面或随章素材包。"""
    root = Path(book_root).resolve()
    doc_kind = str(kind or "").strip().lower()

    if doc_kind == "chapters":
        clean_rel = safe_rel_path(file_ref)
        target = within_rel(root / "01_正文", clean_rel)
        if not target.is_file():
            raise FileNotFoundError(f"章节不存在：{clean_rel}")
        text = target.read_text(encoding="utf-8-sig")
        return {
            "ok": True,
            "kind": "chapters",
            "file": clean_rel,
            "content": text,
            "sha256": sync.digest(text.encode("utf-8")),
        }

    if doc_kind == "settings":
        clean_name = safe_component(file_ref)
        target = Path(within(root, "00_设定集", clean_name))
        if not target.is_file():
            raise FileNotFoundError(f"设定文档不存在：{clean_name}")
        text = target.read_text(encoding="utf-8-sig")
        return {
            "ok": True,
            "kind": "settings",
            "file": clean_name,
            "content": text,
            "sha256": sync.digest(text.encode("utf-8")),
        }

    if doc_kind == "memory":
        clean_name = safe_component(file_ref)
        if clean_name not in MEMORY_FILES:
            raise ValueError(f"不允许同步的记忆文件：{clean_name}")
        target = Path(within(root, ".story-memory", clean_name))
        if not target.is_file():
            raise FileNotFoundError(f"记忆文件不存在：{clean_name}")
        text = target.read_text(encoding="utf-8-sig")
        return {
            "ok": True,
            "kind": "memory",
            "file": clean_name,
            "content": text,
            "sha256": sync.digest(text.encode("utf-8")),
        }

    if doc_kind == "cover":
        cover_path = novel_manager.get_book_cover_path(root.name, root.parent)
        if cover_path is None or not cover_path.is_file():
            raise FileNotFoundError("作品暂无封面")
        raw = cover_path.read_bytes()
        return {
            "ok": True,
            "kind": "cover",
            "file": cover_path.name,
            "cover_base64": base64.b64encode(raw).decode("ascii"),
            "sha256": sync.cover_fingerprint(raw),
        }

    if doc_kind == "extras_bundle":
        clean_rel = safe_rel_path(file_ref)
        chap_dir = illustrations.chapter_directory(clean_rel)
        illu_dir = Path(within(root, "02_插图", chap_dir))
        bundle = _read_extras_dir(illu_dir)
        if bundle is None:
            raise FileNotFoundError(f"随章素材不存在：{clean_rel}")
        return {
            "ok": True,
            "kind": "extras_bundle",
            "file": clean_rel,
            "rel_path": clean_rel,
            "chap_dir": chap_dir,
            "meta_json": bundle["meta_json"],
            "author_note": bundle["author_note"],
            "chapter_comments": bundle["chapter_comments"],
            "comments_md": bundle["comments_md"],
            "images": {
                fname: base64.b64encode(raw).decode("ascii")
                for fname, raw in bundle["image_bytes"].items()
            },
            "sha256": bundle["sha256"],
        }

    raise ValueError(f"不支持的同步文档类型：{kind}")


def _archive_conflict_copy(
    book_root: Path,
    conflict_dir_name: str,
    kind: str,
    key: str,
    content: Union[str, bytes],
) -> Path:
    safe_sub = safe_component(conflict_dir_name)
    safe_kind = safe_component(kind)
    clean_rel = safe_rel_path(key)
    target = within_rel(book_root / ".sync-conflicts" / safe_sub / safe_kind, clean_rel)
    atomic_write(target, content)
    return target


def _write_extras_bundle(book_root: Path, item: dict[str, Any]) -> None:
    clean_rel = safe_rel_path(str(item.get("rel_path") or ""))
    chap_dir = safe_component(str(item.get("chap_dir") or illustrations.chapter_directory(clean_rel)))
    target_dir = Path(within(book_root, "02_插图", chap_dir))
    target_dir.mkdir(parents=True, exist_ok=True)

    meta_json_text = str(item.get("meta_json") or "")
    author_note = str(item.get("author_note") or "")
    comments_md = item.get("comments_md")
    if comments_md is None:
        raw_comments = item.get("chapter_comments") or []
        comments_md = "\n\n".join(str(c) for c in raw_comments)
    comments_md_text = str(comments_md or "")

    if author_note or (target_dir / "作者有话说.md").exists():
        atomic_write(target_dir / "作者有话说.md", author_note)
    if comments_md_text or (target_dir / "章节评论.md").exists():
        atomic_write(target_dir / "章节评论.md", comments_md_text)
    if meta_json_text:
        atomic_write(target_dir / "meta.json", meta_json_text)

    images = item.get("images") or {}
    if isinstance(images, dict):
        for img_name, b64_data in images.items():
            clean_img = safe_component(str(img_name))
            raw = base64.b64decode(str(b64_data), validate=True)
            atomic_write(Path(within(target_dir, clean_img)), raw)


def apply_remote_push(
    books_dir: Union[str, Path],
    book_id: str,
    task_id: str,
    payload: dict[str, Any],
    *,
    db_module: Optional[Any] = None,
    sse_publisher: Optional[Callable[[str, str, str, str], None]] = None,
) -> dict[str, Any]:
    """在单书排他写锁下对桌面端回推文档执行三方冲突校验并原子落盘。"""
    clean_book_id = safe_component(str(book_id or "").strip())
    clean_task_id = safe_component(str(task_id or "remote_sync").strip())
    base = Path(books_dir).resolve()
    book_root = Path(within(base, clean_book_id))

    writes = payload.get("writes") if isinstance(payload.get("writes"), dict) else {}
    expected_remote = payload.get("expected_remote") if isinstance(payload.get("expected_remote"), dict) else {}
    allow_create = bool(payload.get("allow_create_book", False))

    if not book_root.is_dir():
        if not allow_create:
            raise FileNotFoundError(f"作品《{clean_book_id}》不存在")
        w_meta = writes.get("meta") if isinstance(writes.get("meta"), dict) else {}
        novel_manager.create_book(
            clean_book_id,
            base,
            author=str(w_meta.get("author") or "作者"),
            genre=str(w_meta.get("genre") or "科幻修真 / 网文"),
            novel_type=str(w_meta.get("novel_type") or w_meta.get("scale_type") or "million_long"),
            description=str(w_meta.get("description") or ""),
            tags=w_meta.get("tags") if isinstance(w_meta.get("tags"), list) else None,
            status=str(w_meta.get("status") or "serial"),
            create_starter_setting=False,
        )

    with story_memory.writer_lock(book_root, timeout=5.0):
        live = full_book_snapshot(book_root)
        conflicts: list[dict[str, Any]] = []
        pending_conflict_archives: list[tuple[str, str, Union[str, bytes], Optional[str]]] = []

        # 1. 预检全部章节写入
        exp_chapters = expected_remote.get("chapters") if isinstance(expected_remote.get("chapters"), dict) else {}
        chap_writes: list[tuple[str, str, str]] = []
        for item in writes.get("chapters") or []:
            if not isinstance(item, dict) or not item.get("rel_path"):
                continue
            clean_rel = safe_rel_path(str(item["rel_path"]))
            content = str(item.get("content") or "")
            incoming_sha = sync.digest(content.encode("utf-8"))
            current_sha = live["chapters"].get(clean_rel)
            expected_sha = exp_chapters.get(clean_rel)
            if current_sha is not None and current_sha != expected_sha and current_sha != incoming_sha:
                conflicts.append(
                    {
                        "kind": "chapters",
                        "file": clean_rel,
                        "cloud_sha256": current_sha,
                        "desktop_sha256": incoming_sha,
                    }
                )
                pending_conflict_archives.append(("chapters", clean_rel, content, content))
            else:
                chap_writes.append((clean_rel, content, incoming_sha))

        # 2. 预检全部设定写入
        exp_settings = expected_remote.get("settings") if isinstance(expected_remote.get("settings"), dict) else {}
        set_writes: list[tuple[str, str]] = []
        for item in writes.get("settings") or []:
            if not isinstance(item, dict) or not item.get("filename"):
                continue
            clean_name = safe_component(str(item["filename"]))
            content = str(item.get("content") or "")
            incoming_sha = sync.digest(content.encode("utf-8"))
            current_sha = live["settings"].get(clean_name)
            expected_sha = exp_settings.get(clean_name)
            if current_sha is not None and current_sha != expected_sha and current_sha != incoming_sha:
                conflicts.append(
                    {
                        "kind": "settings",
                        "file": clean_name,
                        "cloud_sha256": current_sha,
                        "desktop_sha256": incoming_sha,
                    }
                )
                pending_conflict_archives.append(("settings", clean_name, content, None))
            else:
                set_writes.append((clean_name, content))

        # 3. 预检 .story-memory/ 写入
        exp_memory = expected_remote.get("memory") if isinstance(expected_remote.get("memory"), dict) else {}
        mem_writes: dict[str, str] = {}
        raw_mem = writes.get("memory") if isinstance(writes.get("memory"), dict) else {}
        for fname, content_raw in raw_mem.items():
            clean_name = safe_component(str(fname))
            if clean_name not in MEMORY_FILES:
                continue
            content = str(content_raw)
            incoming_sha = sync.digest(content.encode("utf-8"))
            current_sha = live["memory"].get(clean_name)
            expected_sha = exp_memory.get(clean_name)
            if current_sha is not None and current_sha != expected_sha and current_sha != incoming_sha:
                conflicts.append(
                    {
                        "kind": "memory",
                        "file": clean_name,
                        "cloud_sha256": current_sha,
                        "desktop_sha256": incoming_sha,
                    }
                )
                pending_conflict_archives.append(("memory", clean_name, content, None))
            else:
                mem_writes[clean_name] = content

        # 4. 预检 02_插图/ 随章素材包写入
        exp_extras = expected_remote.get("extras") if isinstance(expected_remote.get("extras"), dict) else {}
        extras_writes: list[dict[str, Any]] = []
        for item in writes.get("extras") or []:
            if not isinstance(item, dict) or not item.get("rel_path"):
                continue
            clean_rel = safe_rel_path(str(item["rel_path"]))
            meta_json_text = str(item.get("meta_json") or "")
            author_note = str(item.get("author_note") or "")
            comments_md = item.get("comments_md")
            if comments_md is None:
                raw_c = item.get("chapter_comments") or []
                comments_md = "\n\n".join(str(c) for c in raw_c)
            comments_md_text = str(comments_md or "")
            images_sha: dict[str, str] = {}
            raw_imgs = item.get("images") if isinstance(item.get("images"), dict) else {}
            for img_name, b64_data in raw_imgs.items():
                clean_img = safe_component(str(img_name))
                raw_bytes = base64.b64decode(str(b64_data), validate=True)
                images_sha[clean_img] = sha256_bytes(raw_bytes)
            incoming_sha = _compute_extras_bundle_digest(meta_json_text, author_note, comments_md_text, images_sha)
            current_sha = live["extras"].get(clean_rel)
            expected_sha = exp_extras.get(clean_rel)
            if current_sha is not None and current_sha != expected_sha and current_sha != incoming_sha:
                conflicts.append(
                    {
                        "kind": "extras",
                        "file": clean_rel,
                        "cloud_sha256": current_sha,
                        "desktop_sha256": incoming_sha,
                    }
                )
                pending_conflict_archives.append(
                    ("extras", f"{clean_rel}.bundle.json", json.dumps(item, ensure_ascii=False, indent=2), None)
                )
            else:
                extras_writes.append(item)

        # 5. 预检 meta 与 cover
        meta_write: Optional[dict[str, Any]] = None
        if isinstance(writes.get("meta"), dict) and writes["meta"]:
            incoming_meta = _normalize_meta_for_sync(writes["meta"])
            if "meta" in expected_remote and isinstance(expected_remote.get("meta"), dict):
                exp_meta = _normalize_meta_for_sync(expected_remote["meta"])
                live_meta = _normalize_meta_for_sync(live["meta"])
                if live_meta != exp_meta and live_meta != incoming_meta:
                    conflicts.append(
                        {
                            "kind": "meta",
                            "file": "book.json",
                            "cloud_sha256": sync.digest(live_meta),
                            "desktop_sha256": sync.digest(incoming_meta),
                        }
                    )
                    pending_conflict_archives.append(
                        ("meta", "book.json", json.dumps(incoming_meta, ensure_ascii=False, indent=2), None)
                    )
                else:
                    meta_write = writes["meta"]
            else:
                meta_write = writes["meta"]

        cover_write: Optional[str] = None
        raw_cover_b64 = writes.get("cover_base64")
        if isinstance(raw_cover_b64, str) and raw_cover_b64.strip():
            incoming_cov_sha = sync.cover_fingerprint(raw_cover_b64)
            live_cov = live.get("cover_hash") or ""
            exp_cov = str(expected_remote.get("cover_hash") or "")
            if live_cov and live_cov != exp_cov and live_cov != incoming_cov_sha:
                conflicts.append(
                    {
                        "kind": "cover",
                        "file": "cover.png",
                        "cloud_sha256": live_cov,
                        "desktop_sha256": incoming_cov_sha,
                    }
                )
                pending_conflict_archives.append(("cover", "cover.png", novel_manager.decode_cover(raw_cover_b64), None))
            else:
                cover_write = raw_cover_b64

        # 检测到任何并发修改冲突：绝不覆盖任何线上文件，保留双端原稿并返回冲突详情
        if conflicts:
            for c_kind, c_key, c_data, chap_text in pending_conflict_archives:
                _archive_conflict_copy(book_root, clean_task_id, c_kind, c_key, c_data)
                if c_kind == "chapters" and chap_text is not None and db_module is not None:
                    try:
                        db_module.save_chapter_revision(
                            clean_book_id,
                            c_key,
                            chap_text,
                            source="conflict_desktop",
                            note=f"远程任务 {clean_task_id} 回推冲突：云端已被并发修改，已保留双端原稿",
                        )
                    except Exception:
                        pass
            return {
                "ok": False,
                "conflict": True,
                "conflicts": conflicts,
                "detail": "检测到云端与桌面端并发修改冲突，已保留双端原稿，请核对后重试",
            }

        # 无冲突：先对将被覆盖的现有章节写入快照，再原子落盘所有改动
        written_chapters: list[str] = []
        body_root = book_root / "01_正文"
        for clean_rel, content, incoming_sha in chap_writes:
            target_path = within_rel(body_root, clean_rel)
            if target_path.is_file():
                old_text = target_path.read_text(encoding="utf-8-sig", errors="ignore")
                if sync.digest(old_text.encode("utf-8")) != incoming_sha and db_module is not None:
                    try:
                        db_module.save_chapter_revision(
                            clean_book_id,
                            clean_rel,
                            old_text,
                            source="remote_sync",
                            note=f"远程桌面任务 {clean_task_id} 同步前备份",
                        )
                    except Exception:
                        pass
            novel_manager.save_chapter(clean_book_id, clean_rel, content, base)
            written_chapters.append(clean_rel)

        for clean_name, content in set_writes:
            novel_manager.save_setting(clean_book_id, clean_name, content, base)

        if meta_write is not None:
            novel_manager.save_book_meta(clean_book_id, meta_write, base, rename=False)

        if cover_write is not None:
            novel_manager.save_book_cover(clean_book_id, cover_write, base)

        for fname, content in mem_writes.items():
            target = Path(within(book_root, ".story-memory", fname))
            atomic_write(target, content)

        for item in extras_writes:
            _write_extras_bundle(book_root, item)

        if db_module is not None:
            try:
                db_module.sync_novels_from_disk(force=True)
            except Exception:
                pass

        if sse_publisher is not None:
            for rel_path in written_chapters:
                try:
                    sse_publisher(clean_task_id, clean_book_id, rel_path, Path(rel_path).name)
                except Exception:
                    pass

        return {
            "ok": True,
            "conflict": False,
            "written_chapters": written_chapters,
            "snapshot": full_book_snapshot(book_root),
        }


# ----------------- 桌面端同步基线与拉取冲突保护辅助 -----------------


def load_sync_baseline(
    data_dir: Union[str, Path],
    book_id: Optional[str] = None,
) -> dict[str, Any]:
    """读取桌面端本地记录的云端三方同步基线快照。"""
    state_path = Path(data_dir).resolve() / SYNC_STATE_FILENAME
    with _SYNC_STATE_LOCK:
        all_state: dict[str, Any] = {}
        if state_path.is_file():
            try:
                loaded = json.loads(state_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    all_state = loaded
            except (OSError, ValueError):
                all_state = {}
        if book_id is not None:
            books = all_state.get("books") if isinstance(all_state.get("books"), dict) else {}
            entry = books.get(book_id)
            return dict(entry) if isinstance(entry, dict) else {}
        return all_state


def save_sync_baseline(
    data_dir: Union[str, Path],
    book_id: str,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    """原子更新指定作品在桌面端的三方同步基线快照。"""
    clean_book = safe_component(book_id)
    state_path = Path(data_dir).resolve() / SYNC_STATE_FILENAME
    with _SYNC_STATE_LOCK:
        all_state = load_sync_baseline(data_dir)
        books = dict(all_state.get("books") or {})
        books[clean_book] = dict(snapshot)
        all_state["schema"] = 1
        all_state["books"] = books
        atomic_json(state_path, all_state)
        return dict(books[clean_book])


def archive_deleted_local(target_path: Union[str, Path], book_root: Union[str, Path]) -> Path:
    """云端已删除且本地未修改时，安全归档本地文件到 .sync-archive。"""
    return sync.archive_conflict_file(target_path, book_root, ".sync-archive")


def save_pull_conflict(
    book_root: Union[str, Path],
    book_id: str,
    task_id: str,
    kind: str,
    key: str,
    local_content: Optional[Union[str, bytes]],
    remote_content: Optional[Union[str, bytes]],
    *,
    db_module: Optional[Any] = None,
) -> dict[str, Any]:
    """拉取阶段检测到双端并发修改冲突时，同时保留本地与云端双端原稿与章节快照。"""
    root = Path(book_root).resolve()
    clean_task = safe_component(f"pull_{task_id}")
    archived_paths: dict[str, str] = {}

    if remote_content is not None:
        r_path = _archive_conflict_copy(root, clean_task, f"{kind}_remote", key, remote_content)
        archived_paths["remote_archive"] = str(r_path)
    if local_content is not None:
        l_path = _archive_conflict_copy(root, clean_task, f"{kind}_local", key, local_content)
        archived_paths["local_archive"] = str(l_path)

    if kind == "chapters" and db_module is not None:
        clean_rel = safe_rel_path(key)
        if isinstance(remote_content, str):
            try:
                db_module.save_chapter_revision(
                    book_id,
                    clean_rel,
                    remote_content,
                    source="conflict_remote",
                    note=f"拉取同步冲突（任务 {task_id}）：云端并发修改副本",
                )
            except Exception:
                pass
        if isinstance(local_content, str):
            try:
                db_module.save_chapter_revision(
                    book_id,
                    clean_rel,
                    local_content,
                    source="conflict_local",
                    note=f"拉取同步冲突（任务 {task_id}）：本地原稿",
                )
            except Exception:
                pass

    return archived_paths


def apply_pulled_document(
    books_dir: Union[str, Path],
    book_id: str,
    kind: str,
    key: str,
    doc_payload: dict[str, Any],
    *,
    db_module: Optional[Any] = None,
) -> None:
    """将从云端拉取并校验过摘要的文档安全写入桌面端作品目录。"""
    clean_book = safe_component(book_id)
    base = Path(books_dir).resolve()
    book_root = Path(within(base, clean_book))
    doc_kind = str(kind or "").strip().lower()

    if doc_kind == "chapters":
        clean_rel = safe_rel_path(key)
        content = str(doc_payload.get("content") or "")
        target = within_rel(book_root / "01_正文", clean_rel)
        if target.is_file() and db_module is not None:
            old_text = target.read_text(encoding="utf-8-sig", errors="ignore")
            if sync.digest(old_text.encode("utf-8")) != sync.digest(content.encode("utf-8")):
                try:
                    db_module.save_chapter_revision(
                        clean_book,
                        clean_rel,
                        old_text,
                        source="remote_sync",
                        note="远程任务执行前同步云端最新章前备份",
                    )
                except Exception:
                    pass
        novel_manager.save_chapter(clean_book, clean_rel, content, base)
        return

    if doc_kind == "settings":
        clean_name = safe_component(key)
        content = str(doc_payload.get("content") or "")
        novel_manager.save_setting(clean_book, clean_name, content, base)
        return

    if doc_kind == "memory":
        clean_name = safe_component(key)
        if clean_name not in MEMORY_FILES:
            raise ValueError(f"不允许的记忆文件：{clean_name}")
        content = str(doc_payload.get("content") or "")
        atomic_write(Path(within(book_root, ".story-memory", clean_name)), content)
        return

    if doc_kind == "cover":
        raw_b64 = str(doc_payload.get("cover_base64") or "")
        if not raw_b64:
            for cover in (book_root / "00_设定集").glob("cover.*"):
                archive_deleted_local(cover, book_root)
            return
        for cover in (book_root / "00_设定集").glob("cover.*"):
            archive_deleted_local(cover, book_root)
        novel_manager.save_book_cover(clean_book, raw_b64, base)
        return

    if doc_kind == "extras_bundle":
        _write_extras_bundle(book_root, doc_payload)
        return

    raise ValueError(f"未知的拉取文档类型：{kind}")
