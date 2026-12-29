"""Validate staged original artwork; only a reviewed snapshot may be published."""
import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlparse

from PIL import Image
from backend.comic_timeline import ASSET_FILE, MAX_PAGE_BYTES, timeline_assets, validate_asset

POLICY = "publication-policy.json"
MANIFEST = "publication.json"
RECEIPT = "chatgpt-downloads.json"  # old browser drafts only
CODEX_RECEIPT = "codex-artifacts.json"
IMAGE_FILE = re.compile(r"page_([0-9]{2,})\.(png|jpg|jpeg|webp)$", re.I)
ACTIVE_EDITION = "active-edition.json"
EDITION_DIR = re.compile(r"rev_[0-9a-f]{32}")
SHA256 = re.compile(r"[0-9a-f]{64}")


def plain_path(path: Path) -> Path:
    """No symlink, directory junction, '..', alternate suffix or redirected parent."""
    if path.resolve() != path.absolute():
        raise ValueError(f"不允许重定向的工作区路径：{path.name}")
    if path.is_file() and path.stat().st_nlink > 1:
        raise ValueError(f"不允许使用目录之外也可修改的硬链接文件：{path.name}")
    return path


def require_publication(volume_dir: Path) -> None:
    plain_path(volume_dir).mkdir(parents=True, exist_ok=True)
    if not plain_path(volume_dir / POLICY).exists():
        write_json(volume_dir / POLICY, {"version": 1})


def write_json(path: Path, value: dict) -> None:
    plain_path(path)
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def load_json(path: Path) -> dict:
    data = json.loads(plain_path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 格式无效")
    return data


def file_digest(path: Path) -> str:
    with plain_path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=16384)
def _published_digest(path: Path, size: int, mtime_ns: int, device: int, inode: int) -> str:
    return file_digest(path)


def pick_cover(series_dir: Path, outline: dict | None = None, *, min_size: int = 0) -> Path | None:
    """Choose the authoritative cover image inside series_dir (newest mtime; .webp breaks ties)."""
    if not series_dir.is_dir():
        return None
    if isinstance(outline, dict):
        raw_cover = str(outline.get("cover_image") or "").strip().split("?", 1)[0]
        if raw_cover and not raw_cover.startswith("/design-refs/"):
            name = raw_cover.rsplit("/", 1)[-1]
            if (
                name
                and name.lower() not in ("cover.png", "cover.webp")
                and re.fullmatch(r"[\w.-]+\.(?:png|webp|jpg|jpeg)", name, re.I)
            ):
                try:
                    cand = plain_path(series_dir / name)
                    if cand.is_file() and cand.stat().st_size >= min_size:
                        return cand
                except (OSError, ValueError):
                    pass

    best: tuple[tuple[int, int], Path] | None = None
    for name in ("cover.webp", "cover.png"):
        try:
            cand = plain_path(series_dir / name)
            if not cand.is_file():
                continue
            st = cand.stat()
            if st.st_size < min_size:
                continue
            rank = (st.st_mtime_ns, 1 if name == "cover.webp" else 0)
            if best is None or rank > best[0]:
                best = (rank, cand)
        except (OSError, ValueError):
            continue
    return best[1] if best is not None else None


def validate_uploaded_image(path: Path, max_bytes: int = 16 * 1024 * 1024) -> None:
    """Validate an uploaded cover or comic page image by decoding it safely."""
    size = path.stat().st_size
    if not 0 < size <= max_bytes:
        raise ValueError(f"{path.name} 超过图片上传大小限制")
    suffix = path.suffix.lower().lstrip(".")
    fmt = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}.get(suffix)
    if not fmt:
        raise ValueError(f"{path.name} 不是支持的图片格式")
    try:
        with Image.open(path) as art:
            w, h = art.size
            if art.format != fmt or w <= 0 or h <= 0 or w * h > 32_000_000 or getattr(art, "n_frames", 1) != 1:
                raise ValueError(f"{path.name} 图片格式或尺寸无效")
            art.verify()
        with Image.open(path) as art:
            art.load()
    except (SyntaxError, Image.DecompressionBombError, OSError) as exc:
        raise ValueError(f"{path.name} 图片无法解码") from exc


def published_files(volume_dir: Path, expected_pages: int) -> dict[int, Path]:
    """Read only the files named and sealed by the publisher, or return no pages."""
    def matches(name: str, digest: str) -> bool:
        path = plain_path(volume_dir / name)
        stat = path.stat()
        return _published_digest(path, stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino) == digest

    try:
        m = load_json(volume_dir / MANIFEST)
        files = m["files"]
        version = m.get("version")
        if version not in (1, 2) or not isinstance(files, dict) or len(files) != expected_pages:
            return {}
        result = {}
        for name, digest in files.items():
            match = IMAGE_FILE.fullmatch(name)
            if not match or not matches(name, digest):
                return {}
            result[int(match[1])] = volume_dir / name
        if set(result) != set(range(1, expected_pages + 1)) or not all(
                matches(name, m["metadata"][name]) for name in ("script.json", "story.md")):
            return {}
        if version == 2:
            if not EDITION_DIR.fullmatch(volume_dir.name):
                return {}
            assets = m["assets"]
            if not isinstance(assets, dict) or not assets or not all(
                    ASSET_FILE.fullmatch(name) and matches(name, digest) for name, digest in assets.items()):
                return {}
        return result
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {}


def edition_names(pointer: dict) -> tuple[str, str | None]:
    current, previous = pointer.get("edition"), pointer.get("previous")
    if (pointer.get("version") != 1 or not isinstance(current, str) or not EDITION_DIR.fullmatch(current)
            or (previous is not None and (not isinstance(previous, str) or not EDITION_DIR.fullmatch(previous)
                                          or current == previous))):
        raise ValueError("动态卷版本指针无效")
    return current, previous


def active_edition(volume_dir: Path, expected_pages: int) -> tuple[Path, dict[int, Path]] | None:
    pointer = volume_dir / ACTIVE_EDITION
    if not pointer.is_file():
        return None
    try:
        names = edition_names(load_json(pointer))
        for name in filter(None, names):
            directory = volume_dir / name
            pages = published_files(directory, expected_pages)
            if pages:
                return directory, pages
    except (OSError, ValueError):
        pass
    return None


def verify_edition(directory: Path, expected_pages: int) -> None:
    pages = published_files(directory, expected_pages)
    if not pages:
        raise ValueError("动态卷的原图、脚本或动效素材尚未完整上传")
    manifest = load_json(directory / MANIFEST)
    if manifest.get("version") != 2:
        raise ValueError("动态卷需要版本封存清单")
    script = load_json(directory / "script.json")
    rows = script.get("pages")
    if (script.get("total_pages") != expected_pages or not isinstance(rows, list)
            or len(rows) != expected_pages):
        raise ValueError("动态卷的页数不符合大纲")
    files = set()
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.get("page") != number or row.get("image") != pages[number].name:
            raise ValueError("动态卷的静态页与分镜编号不一致")
        names = timeline_assets(row.get("motion_config"), number, required=True)
        if sum(plain_path(directory / name).stat().st_size for name in names) > MAX_PAGE_BYTES:
            raise ValueError("动态卷的单页素材超出限制")
        files.update(names)
    if files != set(manifest["assets"]):
        raise ValueError("动态卷的封存素材与分镜不一致")


@lru_cache(maxsize=2048)
def _cached_edition_assets(
    volume_str: str, edition: str, ptr_mtime_ns: int, ptr_size: int, man_mtime_ns: int, man_size: int
) -> dict[str, str] | None:
    volume = Path(volume_str)
    if edition not in edition_names(load_json(volume / ACTIVE_EDITION)):
        return None
    manifest = load_json(volume / edition / MANIFEST)
    if manifest.get("version") != 2:
        return None
    combined = manifest["files"] | manifest["assets"]
    return {
        k: v
        for k, v in combined.items()
        if isinstance(k, str) and isinstance(v, str) and (IMAGE_FILE.fullmatch(k) or ASSET_FILE.fullmatch(k))
    }


@lru_cache(maxsize=2048)
def _cached_legacy_manifest_files(volume_str: str, man_mtime_ns: int, man_size: int) -> dict[str, str] | None:
    manifest = load_json(Path(volume_str) / MANIFEST)
    if manifest.get("version") != 1 or not isinstance(manifest.get("files"), dict):
        return None
    return {
        k: v
        for k, v in manifest["files"].items()
        if isinstance(k, str) and isinstance(v, str) and IMAGE_FILE.fullmatch(k)
    }


def edition_asset_is_public(volume: Path, edition: str, name: str) -> bool:
    try:
        if not EDITION_DIR.fullmatch(edition) or not (IMAGE_FILE.fullmatch(name) or ASSET_FILE.fullmatch(name)):
            return False
        ptr_stat = plain_path(volume / ACTIVE_EDITION).stat()
        man_stat = plain_path(volume / edition / MANIFEST).stat()
        assets = _cached_edition_assets(
            str(volume), edition, ptr_stat.st_mtime_ns, ptr_stat.st_size, man_stat.st_mtime_ns, man_stat.st_size
        )
        if not assets or name not in assets:
            return False
        path = plain_path(volume / edition / name)
        stat = path.stat()
        return _published_digest(path, stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino) == assets[name]
    except (KeyError, OSError, TypeError, ValueError):
        return False


def legacy_policy_allows_file(volume: Path, name: str) -> bool:
    """For volumes with publication-policy.json, only serve images sealed in publication.json."""
    try:
        if not (volume / POLICY).is_file():
            return True
        if not IMAGE_FILE.fullmatch(name):
            return False
        manifest_path = volume / MANIFEST
        if not manifest_path.is_file():
            return False
        man_stat = plain_path(manifest_path).stat()
        files = _cached_legacy_manifest_files(str(volume), man_stat.st_mtime_ns, man_stat.st_size)
        if not files or name not in files:
            return False
        path = plain_path(volume / name)
        stat = path.stat()
        return _published_digest(path, stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino) == files[name]
    except (KeyError, OSError, TypeError, ValueError):
        return False


def _valid_thread(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname == "chatgpt.com" and bool(
        re.fullmatch(r"/c/[A-Za-z0-9-]+/?", parsed.path)
    )


def _check_image(path: Path, suffix: str, label: str, seen_pixels: set | None = None) -> None:
    fmt = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}[suffix]
    try:
        with Image.open(path) as art:
            w, h = art.size
            if (art.format != fmt or w < 700 or h < 900 or w * h > 32_000_000 or
                    not 0.69 <= w / h <= 0.80 or getattr(art, 'n_frames', 1) != 1):
                raise ValueError(f"{label}不是合格的 3:4 竖版原图")
            art.verify()
        with Image.open(path) as art:
            art.load()  # verify alone does not fully decode JPEG/WebP
            if seen_pixels is not None:
                # Different metadata/compression must not turn a duplicate page
                # into another original. Convert in strips to bound peak memory.
                hsh = hashlib.sha256()
                for y in range(0, h, 128):
                    strip = art.crop((0, y, w, min(y + 128, h))).convert('RGBA')
                    hsh.update(strip.tobytes())
                key = (w, h, hsh.digest())
                if key in seen_pixels:
                    raise ValueError(f"{label}与其他候选原图画面完全重复")
                seen_pixels.add(key)
    except (SyntaxError, Image.DecompressionBombError, OSError) as exc:
        raise ValueError(f"{label}原图无法解码") from exc


@dataclass
class Review:
    files: dict[str, str]
    metadata: dict[str, str]
    cover_hash: str
    story: str
    pages: list[dict]
    assets: dict[str, str] = field(default_factory=dict)

    def token(self, task_key: str) -> str:
        fields = [task_key, self.files, self.metadata, self.cover_hash]
        if self.assets:
            fields.append(self.assets)
        content = json.dumps(fields, sort_keys=True).encode()
        return hashlib.sha256(content).hexdigest()


def inspect_draft(draft: Path, expected_pages: int, thread_url: str = "", *, task_id: str = "",
                  require_cover: bool = False, require_timeline: bool = False) -> Review:
    # The caller, never an untrusted draft, selects the protocol. A browser
    # receipt cannot satisfy a new Codex job, nor can an old job ID be reused.
    if expected_pages < 1:
        raise ValueError("本卷没有规划页数")
    if task_id:
        receipt = load_json(draft / CODEX_RECEIPT)
        if receipt.get("task_id") != task_id or receipt.get("source") != "codex_desktop":
            raise ValueError("候选清单不是本次 Codex 任务的产物")
    else:
        if not _valid_thread(thread_url):
            raise ValueError("旧版候选需要原先绑定的 ChatGPT 对话")
        receipt = load_json(draft / RECEIPT)
        bound_url = receipt.get("conversation_url")
        if (receipt.get("source") != "chatgpt_browser_download" or not isinstance(bound_url, str) or
                bound_url.rstrip("/") != thread_url.rstrip("/")):
            raise ValueError("需要本漫画绑定对话的 ChatGPT 下载记录")
    entries = receipt.get("pages")
    if not isinstance(entries, list) or len(entries) != expected_pages:
        raise ValueError(f"需要完整的 {expected_pages} 页候选记录")

    script_bytes = plain_path(draft / "script.json").read_bytes()
    script = json.loads(script_bytes.decode("utf-8-sig"))
    pages = script.get("pages") if isinstance(script, dict) else None
    if (not isinstance(pages, list) or len(pages) != expected_pages or
            type(script.get("total_pages")) is not int or script["total_pages"] != expected_pages or
            any(not isinstance(p, dict) for p in pages)):
        raise ValueError("分镜页码不完整或顺序错误")
    if task_id and not isinstance(script.get("bgm_mood", ""), str):
        raise ValueError("分镜的 bgm_mood 应为字符串")
    story_bytes = plain_path(draft / "story.md").read_bytes()
    story = story_bytes.decode("utf-8-sig").strip()
    if not story:
        raise ValueError("缺少本卷剧本")

    hashes: dict[str, str] = {}
    asset_hashes: dict[str, str] = {}
    declared_assets = receipt.get("assets", {}) if task_id else {}
    if not isinstance(declared_assets, dict):
        raise ValueError("动态素材清单格式无效")
    sources: set[str] = set()
    seen_pixels = set() if task_id else None  # historical imports keep their original policy

    def legacy_source(entry: dict, label: str) -> None:
        source = entry.get("message_id")
        if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9_-]{12,120}", source) or source in sources:
            raise ValueError(f"{label}缺少独立的 ChatGPT 出图消息记录")
        sources.add(source)

    for number, (entry, page) in enumerate(zip(entries, pages), 1):
        if not isinstance(entry, dict):
            raise ValueError(f"第 {number} 页候选记录无效")
        label = f"第 {number} 页"
        name = entry.get("filename", "")
        match = IMAGE_FILE.fullmatch(name) if isinstance(name, str) else None
        if (not match or name != f"page_{number:02d}.{match[2].lower()}" or
                type(entry.get("page")) is not int or entry["page"] != number or
                type(page.get("page")) is not int or page["page"] != number or page.get("image") != name):
            raise ValueError(f"{label}文件与分镜不一致")
        if task_id:
            panels = page.get("panels")
            zones = page.get("motion_config", {}).get("effect_zones", []) if isinstance(page.get("motion_config"), dict) else None
            bubbles = page.get("bubbles")
            if (not isinstance(panels, list) or not 2 <= len(panels) <= 3 or
                    not all(isinstance(p, str) and p.strip() for p in panels) or
                    not all(isinstance(page.get(k), str) for k in ("title", "narration", "dialogue")) or
                    not page["title"].strip() or not isinstance(page.get("prompt", ""), str) or
                    not isinstance(zones, list) or not all(isinstance(z, dict) for z in zones) or
                    not isinstance(bubbles, list) or not all(isinstance(b, dict) and isinstance(b.get("text"), str)
                                                            and b["text"].strip() for b in bubbles)):
                raise ValueError(f"{label}缺少完整分镜、对白或显示配置")
            total = 0
            page_asset_hashes = set()
            for asset in timeline_assets(page["motion_config"], number, required=require_timeline):
                asset_path = plain_path(draft / asset)
                total += validate_asset(asset_path)
                asset_hash = file_digest(asset_path)
                if asset_hash != declared_assets.get(asset) or asset_hash in page_asset_hashes:
                    raise ValueError(f"{asset} 已变化、重复或未纳入候选清单")
                asset_hashes[asset] = asset_hash
                page_asset_hashes.add(asset_hash)
            if total > MAX_PAGE_BYTES:
                raise ValueError(f"{label}动态素材合计超过 12 MiB")
        else:
            legacy_source(entry, label)
        path = plain_path(draft / name)
        digest = file_digest(path)
        if digest != entry.get("sha256") or digest in hashes.values():
            raise ValueError(f"{label}文件已变化或与其他页重复")
        _check_image(path, match[2], label, seen_pixels)
        hashes[name] = digest
    if task_id and {p.name for p in draft.iterdir() if IMAGE_FILE.fullmatch(p.name)} != set(hashes):
        raise ValueError("存在清单之外的候选页，请移走多余版本后重新验收")
    if (set(asset_hashes) != set(declared_assets) or set(asset_hashes) !=
            {p.name for p in draft.iterdir() if ASSET_FILE.fullmatch(p.name)}):
        raise ValueError("动态素材与候选清单或分镜不一致")
    cover_hash = ""
    if require_cover:
        record = receipt.get("cover")
        cover = plain_path(draft / "cover.png")
        cover_hash = file_digest(cover)
        if not isinstance(record, dict) or record.get("sha256") != cover_hash or cover_hash in hashes.values():
            raise ValueError("需要独立且与候选清单一致的封面原图")
        if not task_id:
            legacy_source(record, "封面")
        _check_image(cover, "png", "封面", seen_pixels)
    metadata = {"script.json": hashlib.sha256(script_bytes).hexdigest(), "story.md": hashlib.sha256(story_bytes).hexdigest()}
    return Review(hashes, metadata, cover_hash, story, pages, asset_hashes)


def validate_draft(draft: Path, expected_pages: int, thread_url: str = "", *, task_id: str = "",
                   require_cover: bool = False) -> tuple[dict[str, str], dict[str, str]]:
    review = inspect_draft(draft, expected_pages, thread_url, task_id=task_id, require_cover=require_cover)
    return review.files, review.metadata


def publish_draft(draft: Path, volume_dir: Path, expected_pages: int, thread_url: str = "", *,
                  require_cover: bool = False, task_id: str = "", expected_token: str | None = None,
                  task_key: str = "") -> None:
    review = inspect_draft(draft, expected_pages, thread_url, task_id=task_id, require_cover=require_cover)
    if (expected_token is not None or task_id) and expected_token != review.token(task_key or task_id):
        raise ValueError("候选稿已变化，请重新打开验收并逐页确认")
    require_publication(volume_dir)
    if plain_path(volume_dir / MANIFEST).exists():
        raise ValueError("本卷已有发布清单，不会覆盖原稿")
    for name, digest in (review.files | review.metadata).items():
        _copy_sealed(draft / name, volume_dir / name, digest)
    if require_cover:
        _copy_sealed(draft / "cover.png", volume_dir.parent / "cover.png", review.cover_hash)
    # Readers and sync ignore staged bytes until the final manifest is committed.
    write_json(volume_dir / MANIFEST, {"version": 1, "files": review.files, "metadata": review.metadata})


def _copy_sealed(source: Path, target: Path, digest: str) -> None:
    plain_path(target)
    with NamedTemporaryFile(dir=target.parent, delete=False) as out:
        temp = Path(out.name)
    try:
        shutil.copyfile(plain_path(source), temp)
        if file_digest(temp) != digest:
            raise ValueError(f"{target.name} 在验收期间发生变化，请重新核对")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def publish_edition(draft: Path, volume_dir: Path, expected_pages: int, *, task_id: str,
                    require_cover: bool, expected_token: str, remake: bool) -> None:
    review = inspect_draft(draft, expected_pages, task_id=task_id, require_cover=require_cover, require_timeline=True)
    if expected_token != review.token(task_id):
        raise ValueError("候选稿已变化，请重新打开验收并逐页确认")
    name = f"rev_{task_id}"
    if not EDITION_DIR.fullmatch(name):
        raise ValueError("任务版本无效")
    version = plain_path(volume_dir / name)
    previous = active_edition(volume_dir, expected_pages)
    manifest = {"version": 2, "files": review.files, "metadata": review.metadata, "assets": review.assets,
                "kind": "remake" if remake else "new", "parent_edition": previous[0].name if previous else None}
    seal = plain_path(version / MANIFEST)
    if previous and previous[0] == version:
        old = load_json(seal)
        if any(old[k] != manifest[k] for k in ("files", "metadata", "assets")):
            raise ValueError("这个版本已经封存")
        return  # retry when publication was activated before task status was persisted
    version.mkdir(parents=True, exist_ok=True)
    if seal.exists():
        if load_json(seal) != manifest:
            raise ValueError("这个版本已封存，请建立新的候选稿")
    else:
        for filename, digest in (review.files | review.metadata | review.assets).items():
            _copy_sealed(draft / filename, version / filename, digest)
        write_json(seal, manifest)
    verify_edition(version, expected_pages)
    if require_cover:
        _copy_sealed(draft / "cover.png", volume_dir.parent / "cover.png", review.cover_hash)
    write_json(volume_dir / ACTIVE_EDITION, {"version": 1, "edition": name,
                                           "previous": previous[0].name if previous else None})
