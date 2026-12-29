"""Convert local PNG comic pages & covers to compact WebP and push to cloud /comic/."""
import base64
import hashlib
import json
import re
import threading
import urllib.request
from contextlib import closing
from io import BytesIO
from pathlib import Path

from PIL import Image

from backend.cloud_db_sync import CLOUD_BASE_URL, _SYNC_LOCK, _read_bridge_token
from backend.comic_publication import (
    ACTIVE_EDITION, MANIFEST, POLICY, active_edition, edition_names, load_json, pick_cover, plain_path,
    published_files, verify_edition,
)
from backend.config import COMICS_DIR
from backend.db import get_conn

CLOUD_BASE = f"{CLOUD_BASE_URL}/comic"
_BRIDGE_UPLOAD_LOCK = threading.Lock()
_HASH_CACHE_LOCK = threading.Lock()
_UPLOADED_FILE_HASHES: dict[str, str] = {}


def get_bridge_token() -> str:
    token = _read_bridge_token()
    if not token:
        raise RuntimeError("未找到漫画云端同步令牌")
    return token


def to_webp_bytes(src_png: Path, max_width: int = 1080, quality: int = 85) -> bytes:
    out = BytesIO()
    with Image.open(plain_path(src_png)) as img:
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        if img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize((max_width, int(img.height * ratio)), Image.Resampling.LANCZOS)
        img.save(out, format="WEBP", quality=quality, method=5)
    return out.getvalue()


def upload_rel_file(rel_path: str, raw: bytes, token: str) -> dict:
    payload = json.dumps(
        {
            "rel_path": rel_path,
            "content_b64": base64.b64encode(raw).decode("ascii"),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{CLOUD_BASE}/api/sync/upload-file",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-Novel-Token": token,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _sync_plan(series_id: str, *, editions_only=False) -> list[tuple[Path, bool, str]]:
    if not re.fullmatch(r"[\w-]+", series_id):
        raise ValueError("无效的漫画剧集 ID")
    sdir = plain_path(COMICS_DIR / series_id)
    outline = plain_path(sdir / "master_outline.json")
    outline_bytes = outline.read_bytes()
    outline_data = json.loads(outline_bytes.decode("utf-8-sig"))
    volumes = outline_data["volumes"]
    plan = [(outline, False, hashlib.sha256(outline_bytes).hexdigest())]
    cover = pick_cover(sdir, outline_data)
    if cover is not None:
        plan.append((cover, cover.suffix.lower() == ".png", ""))
    # Only directories bound in the outline. Never enumerate tasks/comic_drafts
    # or copy an abandoned volume just because its filename begins with vol_.
    for volume in volumes:
        vname = volume.get("vol_dir") or f"vol_{int(volume['volume']):02d}"
        if not isinstance(vname, str) or not re.fullmatch(r"[\w-]+", vname):
            raise ValueError("无效的卷目录")
        vol_dir = plain_path(sdir / vname)
        if not vol_dir.is_dir():
            continue
        expected_pages = int(volume.get("planned_pages", 22))
        pointer = plain_path(vol_dir / ACTIVE_EDITION)
        if pointer.is_file():
            pointer_bytes = pointer.read_bytes()
            name, _ = edition_names(json.loads(pointer_bytes.decode("utf-8-sig")))
            active = active_edition(vol_dir, expected_pages)
            if not active or active[0].name != name:
                raise ValueError(f"{vname} 的当前动态版本不完整，已停止同步")
            edition = active[0]
            verify_edition(edition, expected_pages)
            seal_path = plain_path(edition / MANIFEST)
            seal_bytes = seal_path.read_bytes()
            seal = json.loads(seal_bytes.decode("utf-8-sig"))
            for fname, digest in (seal["metadata"] | seal["files"] | seal["assets"]).items():
                plan.append((plain_path(edition / fname), False, digest))
            plan.append((seal_path, False, hashlib.sha256(seal_bytes).hexdigest()))
            plan.append((pointer, False, hashlib.sha256(pointer_bytes).hexdigest()))
            continue
        if editions_only:
            continue
        policy = plain_path(vol_dir / POLICY)
        manifest = plain_path(vol_dir / MANIFEST)
        if manifest.exists() and not policy.is_file():
            raise ValueError(f"{vname} 缺少审核策略，不能按旧版卷导出")
        if policy.is_file():
            plan.append((policy, False, ""))
            status = plain_path(vol_dir / "status.json")
            if status.is_file():
                plan.append((status, False, ""))
            if not manifest.exists():
                continue  # no publication: no images, script, or story
            sealed = manifest.read_bytes()
            seal = json.loads(sealed.decode("utf-8-sig"))
            approved = published_files(vol_dir, expected_pages)
            if not approved:
                raise ValueError(f"{vname} 与规划页数或发布清单不匹配，已停止同步")
            for name in ("story.md", "script.json"):
                plan.append((vol_dir / name, False, seal["metadata"][name]))
            plan.extend((img, False, seal["files"][img.name]) for img in approved.values())
            plan.append((manifest, False, hashlib.sha256(sealed).hexdigest()))
        else:
            for name in ("script.json", "story.md", "status.json"):
                path = plain_path(vol_dir / name)
                if path.is_file():
                    plan.append((path, False, ""))
            for png in sorted(vol_dir.glob("page_*.png")):
                plan.append((plain_path(png), True, ""))
    return plan


def sync_series_to_cloud(series_id: str = "changan_fox", *, editions_only=False, incremental: bool = False) -> None:
    plan = _sync_plan(series_id, editions_only=editions_only)
    token = get_bridge_token()
    total_kb = 0
    # Memory stays bounded to one file even when the library grows to many volumes.
    for path, convert, expected_hash in plan:
        raw = to_webp_bytes(path) if convert else plain_path(path).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if expected_hash and digest != expected_hash:
            raise ValueError(f"{path.name} 在同步期间发生变化，已停止发布清单同步")
        rel = (path.with_suffix('.webp') if convert else path).relative_to(COMICS_DIR).as_posix()
        if incremental:
            with _HASH_CACHE_LOCK:
                if _UPLOADED_FILE_HASHES.get(rel) == digest:
                    continue
        res = upload_rel_file(rel, raw, token)
        if not res.get('ok'):
            raise RuntimeError(f"云端未确认 {rel}，已停止同步")
        with _HASH_CACHE_LOCK:
            _UPLOADED_FILE_HASHES[rel] = digest
        total_kb += len(raw) // 1024
        print(f"UPLOADED {rel} ({len(raw) // 1024} KB)")
    print(f"SYNC_COMPLETE files={len(plan)} total_kb={total_kb}")


def sync_dynamic_editions_to_cloud() -> None:
    for path in sorted(COMICS_DIR.iterdir()):
        if path.is_dir() and not path.name.startswith(".") and any(path.glob(f"*/{ACTIVE_EDITION}")):
            sync_series_to_cloud(path.name, editions_only=True)


def sync_all_series_to_cloud() -> bool:
    """Incrementally upload all non-tombstoned local series; returns False if another sync/upload is already active."""
    if _SYNC_LOCK.locked() or not _BRIDGE_UPLOAD_LOCK.acquire(blocking=False):
        return False
    try:
        if _SYNC_LOCK.locked():
            return False
        if not COMICS_DIR.exists():
            return True
        tombstoned: dict[str, float] = {}
        try:
            with closing(get_conn()) as conn:
                for row in conn.execute(
                    "SELECT entity_id, deleted_at FROM deleted_tombstones WHERE entity_type = 'series'"
                ).fetchall():
                    tombstoned[row["entity_id"]] = float(row["deleted_at"] or 0.0)
        except Exception:
            tombstoned = {}

        for path in sorted(COMICS_DIR.iterdir()):
            if not path.is_dir() or path.name.startswith("."):
                continue
            outline = path / "master_outline.json"
            if not outline.is_file():
                continue
            try:
                if outline.stat().st_mtime <= tombstoned.get(path.name, 0.0):
                    continue
            except OSError:
                continue
            sync_series_to_cloud(path.name, editions_only=False, incremental=True)
        return True
    finally:
        _BRIDGE_UPLOAD_LOCK.release()


if __name__ == "__main__":
    sync_series_to_cloud("changan_fox")
