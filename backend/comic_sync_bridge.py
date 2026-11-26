"""Convert local PNG comic pages & covers to compact WebP and push to cloud /comic/."""
import base64
import hashlib
import json
import re
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image

from backend.comic_publication import MANIFEST, POLICY, plain_path, published_files
from backend.config import COMICS_DIR

CLOUD_BASE = "https://scientificexploration.art/comic"
BRIDGE_CFG = Path(r"D:\RuanJian\NovelRemoteHub\.bridge-config.json")


def get_bridge_token() -> str:
    if BRIDGE_CFG.exists():
        return json.loads(BRIDGE_CFG.read_text(encoding="utf-8")).get("token", "").strip()
    raise RuntimeError(f"未找到桥接令牌文件：{BRIDGE_CFG}")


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


def _sync_plan(series_id: str) -> list[tuple[Path, bool, str]]:
    if not re.fullmatch(r"[\w-]+", series_id):
        raise ValueError("无效的漫画剧集 ID")
    sdir = plain_path(COMICS_DIR / series_id)
    outline = plain_path(sdir / "master_outline.json")
    outline_bytes = outline.read_bytes()
    volumes = json.loads(outline_bytes.decode("utf-8-sig"))["volumes"]
    plan = [(outline, False, hashlib.sha256(outline_bytes).hexdigest())]
    for name in ("cover.png", "cover.webp"):
        cover = plain_path(sdir / name)
        if cover.is_file():
            plan.append((cover, name.endswith(".png"), ""))
            break
    # Only directories bound in the outline. Never enumerate tasks/comic_drafts
    # or copy an abandoned volume just because its filename begins with vol_.
    for volume in volumes:
        vname = volume.get("vol_dir") or f"vol_{int(volume['volume']):02d}"
        if not isinstance(vname, str) or not re.fullmatch(r"[\w-]+", vname):
            raise ValueError("无效的卷目录")
        vol_dir = plain_path(sdir / vname)
        if not vol_dir.is_dir():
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
            approved = published_files(vol_dir, int(volume.get("planned_pages", 22)))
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


def sync_series_to_cloud(series_id: str = "changan_fox") -> None:
    plan = _sync_plan(series_id)
    token = get_bridge_token()
    total_kb = 0
    # Memory stays bounded to one file even when the library grows to many volumes.
    for path, convert, expected_hash in plan:
        raw = to_webp_bytes(path) if convert else plain_path(path).read_bytes()
        if expected_hash and hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ValueError(f"{path.name} 在同步期间发生变化，已停止发布清单同步")
        rel = (path.with_suffix('.webp') if convert else path).relative_to(COMICS_DIR).as_posix()
        res = upload_rel_file(rel, raw, token)
        if not res.get('ok'):
            raise RuntimeError(f"云端未确认 {rel}，已停止同步")
        total_kb += len(raw) // 1024
        print(f"UPLOADED {rel} ({len(raw) // 1024} KB)")
    print(f"SYNC_COMPLETE files={len(plan)} total_kb={total_kb}")


if __name__ == "__main__":
    sync_series_to_cloud("changan_fox")
