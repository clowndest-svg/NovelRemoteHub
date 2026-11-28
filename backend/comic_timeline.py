"""Contract and bounded asset validation for scroll-driven comic pages."""
import math
import re
from pathlib import Path

from PIL import Image

SCHEMA = "motion-timeline/v1"
MAX_ASSET_BYTES = 4 * 1024 * 1024
MAX_PAGE_BYTES = 12 * 1024 * 1024
ASSET_FILE = re.compile(r"motion_([0-9]{2,})_[a-z0-9][a-z0-9-]{0,35}\.(webp|png|mp3|ogg)")
_LAYER_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,35}")
_TRANSFORM = {"x": (-100, 100), "y": (-100, 100), "scale": (.2, 4), "rotate": (-180, 180)}


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def _keys(data, required, optional=()):
    return isinstance(data, dict) and set(required) <= data.keys() <= set(required) | set(optional)


def _vector(values, limits):
    return isinstance(values, list) and len(values) == len(limits) and all(
        _number(value, *bounds) for value, bounds in zip(values, limits)
    )


def _track(frames, fields, inset=False):
    if not isinstance(frames, list) or not 2 <= len(frames) <= 12:
        return False
    previous = -1
    for frame in frames:
        if not _keys(frame, ("t", "inset") if inset else ("t",), fields) or not _number(frame["t"], 0, 1):
            return False
        if frame["t"] <= previous:
            return False
        previous = frame["t"]
        if inset and not _vector(frame["inset"], [(0, 45)] * 4):
            return False
        if any(key in frame and not _number(frame[key], *bounds) for key, bounds in fields.items()):
            return False
    return frames[0]["t"] == 0 and previous == 1


def timeline_assets(config, page, *, required=False):
    """Return ordered, distinct filenames after validating every timeline field."""
    label = f"第 {page} 页"
    version = config.get("schema_version") if isinstance(config, dict) else None
    if version is None and not required:
        return ()
    if version != SCHEMA or not _keys(config, (
        "schema_version", "runway_vh", "camera_track", "layers", "panel_mask",
    ), ("interaction", "audio")):
        raise ValueError(f"{label}缺少可识别的动态分镜")
    if (not _number(config["runway_vh"], 80, 240) or not _track(config["camera_track"], _TRANSFORM)
            or not _track(config["panel_mask"], {}, inset=True)):
        raise ValueError(f"{label}的滚动、镜头或画框关键帧无效")
    layers = config["layers"]
    if not isinstance(layers, list) or not 2 <= len(layers) <= 10:
        raise ValueError(f"{label}需要 2 到 10 个独立画层")

    files = []
    seen_ids = set()

    def add_file(name, allowed):
        match = ASSET_FILE.fullmatch(name) if isinstance(name, str) else None
        if not match or match[1] != f"{page:02d}" or match[2] not in allowed:
            raise ValueError(f"{label}的素材文件名无效")
        if name not in files:
            files.append(name)

    for layer in layers:
        if (not _keys(layer, ("id", "src", "rect", "keyframes"))
                or not isinstance(layer["id"], str) or not _LAYER_ID.fullmatch(layer["id"])
                or layer["id"] in seen_ids
                or not _vector(layer["rect"], [(-1, 2), (-1, 2), (.01, 3), (.01, 3)])
                or not _track(layer["keyframes"], _TRANSFORM | {"opacity": (0, 1)})):
            raise ValueError(f"{label}的图层位置、名称或动作关键帧无效")
        seen_ids.add(layer["id"])
        add_file(layer["src"], ("png", "webp"))
    if len(files) < 2:
        raise ValueError(f"{label}不能以同一图片冒充独立图层")

    interaction = config.get("interaction")
    if "interaction" in config and (
        not _keys(interaction, ("trigger", "label", "at_t"), ("hold_ms",))
        or interaction["trigger"] not in ("click", "hold")
        or not isinstance(interaction["label"], str) or not 0 < len(interaction["label"].strip()) <= 48
        or not _number(interaction["at_t"], .1, .9)
        or (interaction["trigger"] == "hold" and not _number(interaction.get("hold_ms"), 350, 2500))
        or (interaction["trigger"] == "click" and "hold_ms" in interaction)
    ):
        raise ValueError(f"{label}的交互配置无效")
    if "audio" in config:
        audio = config["audio"]
        if (not _keys(audio, ("src", "at_t", "gain")) or not _number(audio["at_t"], 0, 1)
                or not _number(audio["gain"], 0, 1)):
            raise ValueError(f"{label}的声音配置无效")
        add_file(audio["src"], ("mp3", "ogg"))
    return tuple(files)


def validate_asset(path: Path):
    size = path.stat().st_size
    if not 0 < size <= MAX_ASSET_BYTES:
        raise ValueError(f"{path.name} 的大小超出动态素材限制")
    suffix = path.suffix
    if suffix in (".png", ".webp"):
        try:
            with Image.open(path) as image:
                expected = {".png": "PNG", ".webp": "WEBP"}[suffix]
                if (image.format != expected or image.width * image.height > 8_000_000
                        or getattr(image, "n_frames", 1) != 1):
                    raise ValueError(f"{path.name} 不是合格的静态画层")
                image.load()
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError(f"{path.name} 无法解码") from exc
    else:
        with path.open("rb") as stream:
            magic = stream.read(4)
        if not (suffix == ".ogg" and magic == b"OggS"
                or suffix == ".mp3" and (magic[:3] == b"ID3"
                                         or len(magic) >= 2 and magic[0] == 255 and magic[1] & 224 == 224)):
            raise ValueError(f"{path.name} 的音频格式无效")
    return size
