"""组装「墨枢书阁」云端方案 A 发布包（仅包含代码、内置模板与构建后的静态资源，严禁打包运行数据或密钥）。"""
import argparse
import hashlib
import re
import shutil
from pathlib import Path

CLOUD_TOP_BACKEND = (
    "__init__.py",
    "config.py",
    "db.py",
    "redis_mgr.py",
    "updater.py",
    "app.py",
)
ALLOWED_NOVEL_EXTS = frozenset({".py", ".js", ".mjs"})
FORBIDDEN_NAMES = frozenset({
    "desktop_launcher.py",
    ".env",
    ".user_settings.json",
    "access_password",
    "auth_token",
    "unified_hub.db",
    "novel_studio.db",
})


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_novel_engine_files(root: Path) -> list[str]:
    novel_dir = root / "backend" / "novel"
    if not novel_dir.is_dir():
        raise ValueError(f"Missing backend/novel directory: {novel_dir}")
    out: list[str] = []
    for p in sorted(novel_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if "__pycache__" in rel.parts or any(part.startswith(".") for part in rel.parts):
            continue
        if p.name in FORBIDDEN_NAMES or p.suffix.lower() not in ALLOWED_NOVEL_EXTS:
            continue
        out.append(rel.as_posix())
    if not out:
        raise ValueError("No files found under backend/novel/")
    return out


def collect_frontend_files(root: Path) -> tuple[list[str], list[str]]:
    dist = root / "frontend" / "dist"
    index_html = dist / "index.html"
    assets_dir = dist / "assets"
    if not index_html.is_file() or not assets_dir.is_dir():
        raise ValueError("Missing frontend/dist build output; run `npm run build --prefix frontend` first")
    if any(p.is_dir() for p in assets_dir.iterdir()):
        raise ValueError("frontend/dist/assets must be flat without nested subdirectories")

    assets = sorted(
        "frontend/dist/assets/" + p.name
        for p in assets_dir.iterdir()
        if p.is_file() and not p.name.startswith(".")
    )
    if not all(re.fullmatch(r"frontend/dist/assets/[\w.\-]+", a) for a in assets):
        raise ValueError("Unexpected asset filename under frontend/dist/assets")

    index_text = index_html.read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)="\./(assets/[\w.\-]+)"', index_text)
    if not refs or not all("frontend/dist/" + ref in assets for ref in refs):
        raise ValueError("frontend/dist/index.html references missing assets")

    extra_static: list[str] = []
    dist_resolved = dist.resolve()
    for p in sorted(dist_resolved.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(dist_resolved)
        if any(part.startswith(".") for part in rel.parts):
            continue
        rel_posix = rel.as_posix()
        if rel_posix == "index.html" or rel_posix.startswith("assets/"):
            continue
        if not re.fullmatch(r"[\w./\-]+", rel_posix):
            raise ValueError(f"Unexpected static file path: {rel_posix}")
        extra_static.append("frontend/dist/" + rel_posix)

    return ["frontend/dist/index.html"] + extra_static, assets


def main() -> None:
    ap = argparse.ArgumentParser(description="Assemble MoShu ShuGe pure-novel cloud release bundle.")
    ap.add_argument("--output", type=Path, required=True, help="New non-existing output directory")
    ap.add_argument("--baseline", type=Path, default=None, help="Optional baseline sha256sum file for incremental updates")
    args = ap.parse_args()

    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve()
    if out.exists():
        raise ValueError(f"Output directory already exists: {out}")

    top_files = [f"backend/{name}" for name in CLOUD_TOP_BACKEND]
    for rel in top_files:
        if not (root / rel).is_file():
            raise ValueError(f"Missing required backend module: {rel}")

    engine_files = collect_novel_engine_files(root)
    frontend_core, frontend_assets = collect_frontend_files(root)
    extra_meta = ["requirements.txt"]
    if not (root / "requirements.txt").is_file():
        raise ValueError("Missing requirements.txt")

    all_app_files = top_files + engine_files + frontend_core + frontend_assets + extra_meta
    for f in all_app_files:
        if Path(f).name in FORBIDDEN_NAMES or f.endswith((".db", ".pem", ".key", ".log")):
            raise ValueError(f"Refusing to package forbidden file: {f}")

    baseline_lines: list[str] = []
    mode = "initial"
    if args.baseline is not None:
        mode = "incremental"
        for line in args.baseline.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            val, name = line.split(maxsplit=1)
            if not re.fullmatch(r"[a-f0-9]{64}", val):
                raise ValueError(f"Invalid baseline checksum: {line}")
            baseline_lines.append(f"{val}  {name.lstrip('*')}")

    out.mkdir(parents=True, exist_ok=False)
    for rel in all_app_files:
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / rel, dst)

    deploy_src = root / "ops" / "deploy-novel.sh"
    if not deploy_src.is_file():
        raise ValueError(f"Missing {deploy_src}")
    # 强制转为 Unix LF 换行，防止 Windows CRLF 导致 Linux bash 执行失败
    deploy_bytes = deploy_src.read_bytes().replace(b"\r\n", b"\n")
    (out / "deploy-novel.sh").write_bytes(deploy_bytes)

    def _write_lf(name: str, lines: list[str]) -> None:
        (out / name).write_bytes(("".join(line + "\n" for line in lines)).encode("utf-8"))

    _write_lf("mode.txt", [mode])
    _write_lf("manifest.txt", all_app_files)
    _write_lf("baseline.sha256", baseline_lines)

    inventory = all_app_files + ["deploy-novel.sh", "mode.txt", "manifest.txt", "baseline.sha256"]
    _write_lf("release.sha256", [f"{digest(out / f)}  {f}" for f in inventory])

    print(
        f"[OK] mode={mode} backend_top={len(top_files)} novel_engine={len(engine_files)} "
        f"assets={len(frontend_assets)} out={out}"
    )


if __name__ == "__main__":
    main()
