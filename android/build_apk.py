"""墨枢书阁（MoShu ShuGe）原生 Android APK 零 Gradle 极速构建脚本。

特性：
1. 直接复用本机 Android SDK Build-Tools（aapt2 / d8 / zipalign / apksigner）与 OpenJDK 17，~3 秒出包；
2. 版本号与更新说明单一真源读取自 `backend/config.py`（零多处版本漂移），同时写入二进制 AndroidManifest.xml 与 `assets/build-info.json` 供云端服务端全自动解析；
3. 使用 Pillow 自动生成温润朱砂印章「墨」多分辨率图标；
4. 签名密钥库本地持久化保存于 `.keystore/moshu-release.jks`（严禁纳入 Git），支持后续版本无损覆盖自动升级。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time
from typing import Optional
import zipfile

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ANDROID_DIR = ROOT / "android"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import config as app_config  # noqa: E402


def _find_android_sdk() -> Path:
    candidates: list[Path] = []
    for env_name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            candidates.append(Path(raw))
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "Android" / "Sdk")
    for drive_root in ("D:/Android/Sdk", "C:/Android/Sdk"):
        candidates.append(Path(drive_root))
    for p in candidates:
        if p.is_dir() and (p / "platforms").is_dir() and (p / "build-tools").is_dir():
            return p.resolve()
    raise RuntimeError("未找到 Android SDK，请设置 ANDROID_HOME 或安装 Android SDK platforms + build-tools")


def _pick_highest_subdir(parent: Path, prefix: str = "") -> Path:
    items: list[tuple[tuple[int, ...], Path]] = []
    for child in parent.iterdir():
        if not child.is_dir():
            continue
        name = child.name
        if prefix and not name.startswith(prefix):
            continue
        ver_str = name[len(prefix):] if prefix else name
        parts: list[int] = []
        for token in ver_str.replace("-", ".").split("."):
            if token.isdigit():
                parts.append(int(token))
        if parts:
            items.append((tuple(parts), child))
    if not items:
        raise RuntimeError(f"目录 {parent} 下未找到可用的 SDK 工具版本")
    items.sort(key=lambda x: x[0], reverse=True)
    return items[0][1]


def _find_jdk_bin(tool_name: str) -> str:
    ext = ".exe" if os.name == "nt" else ""
    java_home = os.environ.get("JAVA_HOME", "").strip()
    if java_home:
        cand = Path(java_home) / "bin" / f"{tool_name}{ext}"
        if cand.is_file():
            return str(cand)
    found = shutil.which(tool_name)
    if found:
        return found
    java_path = shutil.which("java")
    if java_path:
        cand = Path(java_path).resolve().parent / f"{tool_name}{ext}"
        if cand.is_file():
            return str(cand)
    raise RuntimeError(f"未找到 JDK 工具：{tool_name}")


def _run(cmd: list[str], desc: str, *, env: Optional[dict[str, str]] = None) -> str:
    print(f"[STEP] {desc}...")
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=env)
    if proc.returncode != 0:
        if proc.stdout:
            print(proc.stdout)
        if proc.stderr:
            print(proc.stderr)
        raise RuntimeError(f"Command failed ({proc.returncode}): {desc}")
    return proc.stdout


def _generate_launcher_icons(res_dir: Path) -> None:
    """生成番茄风朱砂印章「墨」多分辨率启动图标（48~192px），零外部图标依赖。"""
    densities = {
        "drawable": 192,
        "drawable-mdpi": 48,
        "drawable-hdpi": 72,
        "drawable-xhdpi": 96,
        "drawable-xxhdpi": 144,
        "drawable-xxxhdpi": 192,
    }
    font_candidates = [
        Path("C:/Windows/Fonts/STZHONGS.TTF"),
        Path("C:/Windows/Fonts/simsun.ttc"),
        Path("C:/Windows/Fonts/msyhbd.ttc"),
        Path("C:/Windows/Fonts/msyh.ttc"),
    ]
    font_path = next((p for p in font_candidates if p.is_file()), None)

    for folder, size in densities.items():
        out_dir = res_dir / folder
        out_dir.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        pad = max(2, size // 24)
        radius = max(8, int(size * 0.22))
        # 番茄橙底色 + 纯白细内框
        draw.rounded_rectangle(
            [pad, pad, size - pad - 1, size - pad - 1],
            radius=radius,
            fill=(255, 95, 0, 255),
        )
        inner_pad = pad + max(2, size // 18)
        draw.rounded_rectangle(
            [inner_pad, inner_pad, size - inner_pad - 1, size - inner_pad - 1],
            radius=max(6, radius - max(2, size // 24)),
            outline=(255, 255, 255, 175),
            width=max(1, size // 48),
        )
        glyph = "墨"
        font_size = int(size * 0.54)
        font = ImageFont.truetype(str(font_path), font_size) if font_path else ImageFont.load_default()
        bbox = draw.textbbox((0, 0), glyph, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = (size - tw) / 2 - bbox[0]
        ty = (size - th) / 2 - bbox[1] - (size * 0.02)
        draw.text((tx, ty), glyph, font=font, fill=(255, 255, 255, 255))
        img.save(out_dir / "ic_launcher.png", format="PNG")


def _ensure_keystore(keystore_dir: Path, keytool_exe: str) -> tuple[Path, str, str]:
    """确保本地持久化签名证书存在（仅存于 gitignored `.keystore/`，严禁提交到仓库）。"""
    keystore_dir.mkdir(parents=True, exist_ok=True)
    ks_path = keystore_dir / "moshu-release.jks"
    meta_path = keystore_dir / "keystore.json"
    alias = "moshu_release"

    if ks_path.is_file() and meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return ks_path, str(meta["alias"]), str(meta["password"])

    password = secrets.token_urlsafe(24)
    _run(
        [
            keytool_exe,
            "-genkeypair",
            "-v",
            "-storetype",
            "PKCS12",
            "-keystore",
            str(ks_path),
            "-alias",
            alias,
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-storepass",
            password,
            "-keypass",
            password,
            "-dname",
            "CN=MoShuShuGe, OU=Reader, O=MoShuShuGe, L=Changan, ST=Shaanxi, C=CN",
        ],
        "Generating persistent local Android release keystore",
    )
    meta_path.write_text(
        json.dumps({"alias": alias, "password": password}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return ks_path, alias, password


def _git_commit() -> str:
    try:
        proc = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except OSError:
        pass
    return "unknown"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(131072), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def build_apk(*, version: str, version_code: int, notes: str, release_dir: Path, keystore_dir: Path) -> tuple[Path, Path]:
    sdk_dir = _find_android_sdk()
    platform_dir = _pick_highest_subdir(sdk_dir / "platforms", prefix="android-")
    bt_dir = _pick_highest_subdir(sdk_dir / "build-tools")
    android_jar = platform_dir / "android.jar"
    if not android_jar.is_file():
        raise RuntimeError(f"缺少 android.jar：{android_jar}")

    aapt2 = str(bt_dir / ("aapt2.exe" if os.name == "nt" else "aapt2"))
    d8 = str(bt_dir / ("d8.bat" if os.name == "nt" else "d8"))
    zipalign = str(bt_dir / ("zipalign.exe" if os.name == "nt" else "zipalign"))
    apksigner = str(bt_dir / ("apksigner.bat" if os.name == "nt" else "apksigner"))

    javac = _find_jdk_bin("javac")
    keytool = _find_jdk_bin("keytool")
    jdk_home = str(Path(javac).resolve().parents[1])
    tool_env = dict(os.environ)
    tool_env["JAVA_HOME"] = jdk_home

    build_dir = ROOT / ".cache" / "android_build"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
    res_stage = build_dir / "res"
    gen_dir = build_dir / "gen"
    classes_dir = build_dir / "classes"
    dex_dir = build_dir / "dex"
    for d in (res_stage, gen_dir, classes_dir, dex_dir, release_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 复制静态资源并生成多分辨率朱砂印章图标
    shutil.copytree(ANDROID_DIR / "res", res_stage, dirs_exist_ok=True)
    _generate_launcher_icons(res_stage)

    # 1. aapt2 compile
    compiled_res = build_dir / "compiled_res.zip"
    _run([aapt2, "compile", "--dir", str(res_stage), "-o", str(compiled_res)], "Compiling Android resources (aapt2)")

    # 2. aapt2 link（注入精确 versionCode / versionName 并生成 R.java）
    linked_apk = build_dir / "linked.apk"
    _run(
        [
            aapt2,
            "link",
            "-I",
            str(android_jar),
            "--manifest",
            str(ANDROID_DIR / "AndroidManifest.xml"),
            "--version-code",
            str(version_code),
            "--version-name",
            version,
            "--java",
            str(gen_dir),
            "-o",
            str(linked_apk),
            str(compiled_res),
        ],
        f"Linking AndroidManifest & resources (v{version} / code {version_code})",
    )

    # 3. 生成 BuildConfig.java 并用 javac 编译全部源码
    bc_dir = gen_dir / "com" / "moshushuge" / "reader"
    bc_dir.mkdir(parents=True, exist_ok=True)
    (bc_dir / "BuildConfig.java").write_text(
        "package com.moshushuge.reader;\n"
        "public final class BuildConfig {\n"
        f"    public static final int VERSION_CODE = {int(version_code)};\n"
        f"    public static final String VERSION_NAME = {json.dumps(version)};\n"
        f"    public static final String APP_NAME = {json.dumps(app_config.APP_NAME)};\n"
        "}\n",
        encoding="utf-8",
    )

    java_files = sorted(str(p) for p in (ANDROID_DIR / "src").rglob("*.java"))
    java_files += sorted(str(p) for p in gen_dir.rglob("*.java"))
    _run(
        [
            javac,
            "-encoding",
            "UTF-8",
            "-cp",
            str(android_jar),
            "-d",
            str(classes_dir),
            "-source",
            "1.8",
            "-target",
            "1.8",
            *java_files,
        ],
        f"Compiling {len(java_files)} Java source files (javac)",
        env=tool_env,
    )

    # 4. d8 转译为 classes.dex
    class_files = sorted(str(p) for p in classes_dir.rglob("*.class"))
    _run(
        [
            d8,
            "--release",
            "--min-api",
            "24",
            "--lib",
            str(android_jar),
            "--output",
            str(dex_dir),
            *class_files,
        ],
        "Building Dalvik bytecode (d8 --release)",
        env=tool_env,
    )

    # 5. 注入 classes.dex 与 assets/build-info.json（供云端自动解析版本说明/commit/构建时间）
    unsigned_apk = build_dir / "unsigned.apk"
    shutil.copyfile(linked_apk, unsigned_apk)
    build_info = {
        "app_name": app_config.APP_NAME,
        "package_name": "com.moshushuge.reader",
        "version": version,
        "version_code": int(version_code),
        "notes": notes,
        "commit": _git_commit(),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with zipfile.ZipFile(unsigned_apk, "a", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(dex_dir / "classes.dex", "classes.dex")
        zf.writestr("assets/build-info.json", json.dumps(build_info, ensure_ascii=False, indent=2).encode("utf-8"))

    # 6. zipalign 4 字节对齐
    aligned_apk = build_dir / "aligned.apk"
    _run([zipalign, "-f", "-p", "4", str(unsigned_apk), str(aligned_apk)], "Aligning APK (zipalign -p 4)")

    # 7. apksigner v1+v2+v3 正式签名并验签
    ks_path, alias, password = _ensure_keystore(keystore_dir, keytool)
    signed_apk = build_dir / "signed.apk"
    _run(
        [
            apksigner,
            "sign",
            "--ks",
            str(ks_path),
            "--ks-key-alias",
            alias,
            "--ks-pass",
            f"pass:{password}",
            "--key-pass",
            f"pass:{password}",
            "--v1-signing-enabled",
            "true",
            "--v2-signing-enabled",
            "true",
            "--v3-signing-enabled",
            "true",
            "--out",
            str(signed_apk),
            str(aligned_apk),
        ],
        "Signing APK with v1+v2+v3 schemes (apksigner)",
        env=tool_env,
    )
    _run([apksigner, "verify", "--print-certs", str(signed_apk)], "Verifying APK signature", env=tool_env)

    plain_out = release_dir / f"{app_config.APP_NAME}.apk"
    versioned_out = release_dir / f"{app_config.APP_NAME}-v{version}-android.apk"
    shutil.copyfile(signed_apk, plain_out)
    shutil.copyfile(signed_apk, versioned_out)

    sha = _sha256(versioned_out)
    kb = versioned_out.stat().st_size / 1024.0
    print(f"[OK] Built Android Release APK v{version} (code={version_code}, {kb:.1f} KB, SHA256={sha})")
    print(f"[OK] Output: {plain_out}")
    print(f"[OK] OTA Upload APK: {versioned_out}")
    return plain_out, versioned_out


def main() -> None:
    ap = argparse.ArgumentParser(description="Build signed MoShu ShuGe Android APK.")
    ap.add_argument("--version", default=app_config.APP_VERSION)
    ap.add_argument("--version-code", type=int, default=app_config.APP_VERSION_CODE)
    ap.add_argument("--notes", default=app_config.APP_RELEASE_NOTES)
    ap.add_argument("--release-dir", type=Path, default=ROOT / "release")
    ap.add_argument("--keystore-dir", type=Path, default=ROOT / ".keystore")
    args = ap.parse_args()
    build_apk(
        version=args.version,
        version_code=args.version_code,
        notes=args.notes,
        release_dir=args.release_dir,
        keystore_dir=args.keystore_dir,
    )


if __name__ == "__main__":
    main()
