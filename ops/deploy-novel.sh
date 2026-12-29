#!/usr/bin/env bash
# 墨枢书阁（MoShu ShuGe）云端方案 A 受控原子发布与回滚脚本
# 仅在目标 Linux 服务器私有发布目录（chmod 0700）内执行；严禁覆盖线上 SQLite 读者数据。
set -Eeuo pipefail
umask 077

stage=$(cd -- "$(dirname -- "$0")" && pwd -P)
cd "$stage"

APP_DIR=${NOVEL_STUDIO_APP_DIR:-/opt/novel_studio}
DATA_DIR=${NOVEL_STUDIO_DATA_DIR:-/opt/novel_studio/data}
RELEASES_DIR=${NOVEL_RELEASES_DIR:-/opt/novel_studio/releases}
NOVEL_DATA_DIR=${NOVEL_HUB_DATA_DIR:-/root/novel_hub_data}
NOVEL_BOOKS_DIR=${NOVEL_HUB_BOOKS_DIR:-${NOVEL_DATA_DIR}/books}
LEGACY_UNIFIED_DB=${LEGACY_UNIFIED_DB_PATH:-/opt/shared_hub/unified_hub.db}
LEGACY_COMIC_DATA=${LEGACY_COMIC_DATA_DIR:-/root/comic_hub_data}
LEGACY_COMIC_APP=${LEGACY_COMIC_APP_DIR:-/opt/comic_hub}
ENV_FILE=${NOVEL_STUDIO_ENV_FILE:-/etc/novel-studio.env}
SERVICE_NAME=${NOVEL_STUDIO_SERVICE:-novel-studio}
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
BIND_HOST=${NOVEL_STUDIO_BIND_HOST:-172.17.0.1}
BIND_PORT=${NOVEL_STUDIO_BIND_PORT:-8899}
PUBLIC_ORIGIN=${NOVEL_PUBLIC_ORIGIN:-https://scientificexploration.art}
NGINX_CONTAINER=${NGINX_CONTAINER:-qingsu-tls}
NGINX_CONF=${NGINX_CONF:-/opt/qingsu/tls/default.conf}
BACKUP_ROOT=${HUB_BACKUP_ROOT:-/opt/hub_backups}
CRON_FILE=/etc/cron.d/hub-daily-backup

mkdir -p /var/lock
exec 9> /var/lock/novel-studio-release.lock
flock -n 9 || { printf 'Another novel-studio release is already running\n' >&2; exit 1; }

atomic_install() {
    local src="$1" dst="$2" mode="${3:-0644}" tmp
    mkdir -p -- "$(dirname -- "$dst")"
    tmp=$(mktemp -- "${dst}.release.XXXXXX")
    install -m "$mode" -- "$src" "$tmp"
    mv -fT -- "$tmp" "$dst"
}

# Docker 单文件 bind mount 必须原地覆写保持 inode 不变，严禁 mv 替换
write_nginx_inplace() {
    local src="$1"
    cat -- "$src" > "$NGINX_CONF"
}

restore_previous_state() {
    printf 'Restoring previous code and proxy configuration (SQLite reader data preserved)...\n' >&2
    if [[ -f "$stage/backup/default.conf" && -f "$NGINX_CONF" ]]; then
        write_nginx_inplace "$stage/backup/default.conf" || true
        docker exec "$NGINX_CONTAINER" nginx -t >/dev/null 2>&1 && docker exec "$NGINX_CONTAINER" nginx -s reload >/dev/null 2>&1 || true
    fi
    if [[ -f "$stage/backup/hub-daily-backup" ]]; then
        atomic_install "$stage/backup/hub-daily-backup" "$CRON_FILE" 0644 || true
    fi
    if [[ -f "$stage/backup/was_initial.flag" ]]; then
        systemctl disable --now "$SERVICE_NAME" >/dev/null 2>&1 || true
        systemctl enable --now novel-hub >/dev/null 2>&1 || true
        systemctl enable --now comic-hub >/dev/null 2>&1 || true
    elif [[ -d "$stage/backup/app" ]]; then
        while IFS= read -r rel; do
            [[ -n "$rel" ]] || continue
            if [[ -f "$stage/backup/app/$rel" ]]; then
                atomic_install "$stage/backup/app/$rel" "$APP_DIR/$rel" 0644 || return 1
            else
                rm -f -- "$APP_DIR/$rel" || true
            fi
        done < "$stage/manifest.txt"
        systemctl restart "$SERVICE_NAME" || return 1
    fi
}

if [[ ${1:-} == "--rollback" ]]; then
    [[ -d "$stage/backup" ]] || { printf 'Missing backup directory in %s\n' "$stage" >&2; exit 1; }
    if [[ -f "$stage/active.sha256" && ! -f "$stage/backup/was_initial.flag" ]]; then
        (cd "$APP_DIR" && sha256sum -c "$stage/active.sha256") || {
            printf 'Newer release is active; refusing stale rollback\n' >&2
            exit 1
        }
    fi
    restore_previous_state
    printf 'Rollback completed; live SQLite data was NOT overwritten.\n'
    exit 0
fi

[[ $# == 0 && ! -e "$stage/backup" ]] || { printf 'Usage: bash deploy-novel.sh [--rollback] (fresh release dir required)\n' >&2; exit 1; }

# 1. 校验发布包完整性与可选基线
sha256sum -c release.sha256
if [[ -s baseline.sha256 && -d "$APP_DIR" ]]; then
    (cd "$APP_DIR" && sha256sum -c "$stage/baseline.sha256")
fi

# 2. 准备 Python 3.11+ 虚拟环境并编译校验全部后端源码
mkdir -p "$APP_DIR" "$DATA_DIR" "$RELEASES_DIR" "$BACKUP_ROOT"
if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
    if [[ -x "${LEGACY_COMIC_APP}/.venv/bin/python" ]]; then
        python3 -m venv "$APP_DIR/.venv"
        if ! "$APP_DIR/.venv/bin/pip" install --no-input --timeout 15 --retries 1 -r "$stage/requirements.txt" >/dev/null 2>&1; then
            # 离线或镜像慢速兜底：复制旧 comic-hub 虚拟环境的 Python 3.11 site-packages
            src_site=$("${LEGACY_COMIC_APP}/.venv/bin/python" -c 'import site; print(site.getsitepackages()[0])')
            dst_site=$("$APP_DIR/.venv/bin/python" -c 'import site; print(site.getsitepackages()[0])')
            cp -a "${src_site}/." "${dst_site}/"
        fi
    else
        python3 -m venv "$APP_DIR/.venv"
        "$APP_DIR/.venv/bin/pip" install --no-input -r "$stage/requirements.txt"
    fi
fi

"$APP_DIR/.venv/bin/python" - <<'PY'
import fastapi, pydantic, redis, uvicorn, PIL  # noqa: F401
import sys
assert sys.version_info >= (3, 11), f"Python 3.11+ required, got {sys.version}"
PY

mapfile -t py_files < <(grep -E '^backend/.*\.py$' manifest.txt)
"$APP_DIR/.venv/bin/python" -m py_compile "${py_files[@]}"

# 3. 备份现有代码、代理配置、定时任务与 SQLite 在线热备
mkdir -m 0700 "$stage/backup"
if [[ ! -f "$SERVICE_FILE" ]]; then
    touch "$stage/backup/was_initial.flag"
fi
if [[ -f "$NGINX_CONF" ]]; then
    install -m 0600 "$NGINX_CONF" "$stage/backup/default.conf"
fi
if [[ -f "$CRON_FILE" ]]; then
    install -m 0600 "$CRON_FILE" "$stage/backup/hub-daily-backup"
fi
if [[ -f "${NOVEL_DATA_DIR}/.user_settings.json" ]]; then
    install -m 0600 "${NOVEL_DATA_DIR}/.user_settings.json" "$stage/backup/.user_settings.json"
fi

mkdir -m 0700 "$stage/backup/app"
while IFS= read -r rel; do
    [[ -n "$rel" ]] || continue
    if [[ -f "$APP_DIR/$rel" ]]; then
        install -D -m 0600 "$APP_DIR/$rel" "$stage/backup/app/$rel"
    fi
done < manifest.txt

# 严格只读热备旧 unified_hub.db（唯一真源 /opt/shared_hub/unified_hub.db）与现存 novel_studio.db
LEGACY_UNIFIED_DB="$LEGACY_UNIFIED_DB" DATA_DIR="$DATA_DIR" STAGE_DIR="$stage" python3 - <<'PY'
import os, sqlite3
from contextlib import closing
from pathlib import Path

def hot_backup(src_path: Path, dst_path: Path) -> None:
    if not src_path.is_file() or src_path.stat().st_size == 0:
        return
    uri = f"file:{src_path.as_posix()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as src, closing(sqlite3.connect(str(dst_path))) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit(f"Backup integrity check failed: {dst_path}")

stage = Path(os.environ["STAGE_DIR"])
hot_backup(Path(os.environ["LEGACY_UNIFIED_DB"]), stage / "backup" / "unified_hub.db")
hot_backup(Path(os.environ["DATA_DIR"]) / "novel_studio.db", stage / "backup" / "novel_studio.db")
PY

# 4. 漫画旧图冷备并释放磁盘（先验包再清理原图，保留归档包）
ts=$(date +%Y%m%d-%H%M%S)
comic_targets=()
[[ -d "${LEGACY_COMIC_DATA}/workspace/comics" ]] && comic_targets+=("${LEGACY_COMIC_DATA}")
[[ -d "${LEGACY_COMIC_APP}/design_refs" ]] && comic_targets+=("${LEGACY_COMIC_APP}/design_refs")
if (( ${#comic_targets[@]} > 0 )); then
    archive="${BACKUP_ROOT}/comic-hub-cold-archive-${ts}.tar.gz"
    tar -czf "$archive" "${comic_targets[@]}"
    tar -tzf "$archive" >/dev/null
    chmod 0600 "$archive"
    rm -rf -- "${LEGACY_COMIC_DATA}/workspace/comics" "${LEGACY_COMIC_APP}/design_refs"
    printf 'Archived and reclaimed legacy comic artwork -> %s\n' "$archive"
fi

# 5. 生成或保留 /etc/novel-studio.env（0600，自动生成 PERSONAL_DEVICE_KEY 且动态继承旧 comic-hub 主机白名单，绝不硬编码公网 IP）
if [[ ! -f "$ENV_FILE" ]]; then
    gen_key=$("$APP_DIR/.venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(32))')
    merged_hosts=$(LEGACY_DROPIN="${LEGACY_ALLOWED_HOSTS_DROPIN:-/etc/systemd/system/comic-hub.service.d/allowed-hosts.conf}" "$APP_DIR/.venv/bin/python" - <<'PY'
import os, re
from pathlib import Path

base = [
    "scientificexploration.art",
    "www.scientificexploration.art",
    "127.0.0.1",
    "172.17.0.1",
    "localhost",
]
seen = set(base)
dropin = Path(os.environ.get("LEGACY_DROPIN", ""))
if dropin.is_file():
    text = dropin.read_text(encoding="utf-8", errors="ignore")
    for m in re.finditer(r'(?:COMIC|NOVEL)_HUB_ALLOWED_HOSTS\s*=\s*["\']?([^\s"\']+)', text):
        for item in m.group(1).split(","):
            host = item.strip().strip('"').strip("'").lower()
            if host and host not in seen:
                seen.add(host)
                base.append(host)
print(",".join(base))
PY
)
    {
        printf 'NOVEL_HUB_CLOUD_MODE=1\n'
        printf 'NOVEL_STUDIO_APP_ROOT=%s\n' "$APP_DIR"
        printf 'NOVEL_STUDIO_DATA_DIR=%s\n' "$DATA_DIR"
        printf 'NOVEL_STUDIO_DB_PATH=%s/novel_studio.db\n' "$DATA_DIR"
        printf 'NOVEL_RELEASES_DIR=%s\n' "$RELEASES_DIR"
        printf 'NOVEL_HUB_DATA_DIR=%s\n' "$NOVEL_DATA_DIR"
        printf 'NOVEL_HUB_BOOKS_DIR=%s\n' "$NOVEL_BOOKS_DIR"
        printf 'LEGACY_UNIFIED_DB_PATH=%s\n' "$LEGACY_UNIFIED_DB"
        printf 'NOVEL_HUB_REDIS=1\n'
        printf 'NOVEL_HUB_ALLOWED_HOSTS=%s\n' "$merged_hosts"
        printf 'PERSONAL_DEVICE_KEY=%s\n' "$gen_key"
    } > "${ENV_FILE}.tmp"
    chmod 0600 "${ENV_FILE}.tmp"
    mv -fT "${ENV_FILE}.tmp" "$ENV_FILE"
    printf 'Created %s (0600) with generated PERSONAL_DEVICE_KEY and merged allowed hosts.\n' "$ENV_FILE"
elif ! grep -q '^NOVEL_RELEASES_DIR=' "$ENV_FILE"; then
    printf 'NOVEL_RELEASES_DIR=%s\n' "$RELEASES_DIR" >> "$ENV_FILE"
    chmod 0600 "$ENV_FILE"
fi

on_error() {
    rc=$?
    trap - ERR INT TERM
    set +e
    restore_previous_state
    exit "$rc"
}
trap on_error ERR
trap 'false' INT TERM

# 6. 原子安装代码与前端静态资源
while IFS= read -r rel; do
    [[ -n "$rel" ]] || continue
    atomic_install "$stage/$rel" "$APP_DIR/$rel" 0644
done < manifest.txt

# 7. 只读迁移旧 unified_hub.db 中 admin 书架与阅读进度入新 novel_studio.db（并校验旧库 SHA-256 未被改写）
legacy_sha_before=""
if [[ -f "$LEGACY_UNIFIED_DB" ]]; then
    legacy_sha_before=$(sha256sum "$LEGACY_UNIFIED_DB" | awk '{print $1}')
fi
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
PYTHONPATH="$APP_DIR" "$APP_DIR/.venv/bin/python" - <<'PY'
from backend import db
db.init_db()
sync_stats = db.sync_novels_from_disk(force=True)
mig = db.migrate_from_unified_db_once()
print("Migration summary:", {"sync": sync_stats, "migration": mig})
PY
if [[ -n "$legacy_sha_before" ]]; then
    legacy_sha_after=$(sha256sum "$LEGACY_UNIFIED_DB" | awk '{print $1}')
    [[ "$legacy_sha_before" == "$legacy_sha_after" ]] || {
        printf 'CRITICAL: legacy unified_hub.db checksum changed!\n' >&2
        exit 1
    }
fi

# 8. 停用并禁用旧 comic-hub 与 novel-hub（保留代码作冷备），启用新 novel-studio.service
systemctl disable --now comic-hub >/dev/null 2>&1 || true
systemctl disable --now novel-hub >/dev/null 2>&1 || true

cat > "$stage/novel-studio.service" <<EOF
[Unit]
Description=MoShu ShuGe Pure Novel Studio (Cloud Mode A)
After=network.target redis.service

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
EnvironmentFile=${ENV_FILE}
ExecStart=${APP_DIR}/.venv/bin/python -m uvicorn backend.app:app --host ${BIND_HOST} --port ${BIND_PORT} --proxy-headers --forwarded-allow-ips=127.0.0.1,172.17.0.1
Restart=on-failure
RestartSec=3
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
atomic_install "$stage/novel-studio.service" "$SERVICE_FILE" 0644
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"

# 9. 原地修补 Docker qingsu-tls Nginx 双 server 块（保持 inode 不变，/comic/ -> 302 /novel/，/novel/ 关闭缓冲支持 SSE）
if [[ -f "$NGINX_CONF" ]]; then
    NGINX_SRC="$stage/backup/default.conf" NGINX_OUT="$stage/patched-default.conf" BIND_HOST="$BIND_HOST" BIND_PORT="$BIND_PORT" python3 - <<'PY'
import os, re
from pathlib import Path

text = Path(os.environ["NGINX_SRC"]).read_text(encoding="utf-8")
upstream = f"http://{os.environ['BIND_HOST']}:{os.environ['BIND_PORT']}"

def replace_balanced_location(src: str, header_pattern: str, replacement: str) -> str:
    """使用括号平衡扫描替换整段 Nginx location 块，兼容块内嵌套 if {...} 语句。"""
    regex = re.compile(header_pattern)
    out = []
    pos = 0
    while True:
        m = regex.search(src, pos)
        if not m:
            out.append(src[pos:])
            break
        out.append(src[pos:m.start()])
        brace_idx = src.find("{", m.start())
        if brace_idx < 0:
            out.append(src[m.start():])
            break
        depth = 0
        end = brace_idx
        while end < len(src):
            ch = src[end]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end += 1
                    break
            end += 1
        out.append(replacement)
        pos = end
    return "".join(out)

# 移除所有 server 块中的旧漫画静态资产正则 location 与旧 location = /novel（保证重入幂等）
text = replace_balanced_location(
    text,
    r"location\s+~\*\s+\^/comic/\(assets\|design-refs\)/[^\n{]*\{",
    "",
)
text = replace_balanced_location(
    text,
    r"location\s*=\s*/novel\s*\{",
    "",
)
# 将两处 server 块中的 location = /comic 与 location /comic/ 统一 302 跳转至 /novel/（透传 ?k= 等查询参数）
text = replace_balanced_location(
    text,
    r"location\s*=\s*/comic\s*\{",
    "location = /comic {\n        return 302 /novel/$is_args$args;\n    }",
)
text = replace_balanced_location(
    text,
    r"location\s+/comic/\s*\{",
    "location /comic/ {\n        return 302 /novel/$is_args$args;\n    }",
)
# 强化两处 server 块中的 location ^~ /novel/（前置 location = /novel 防止漏入主站并透传 ?k=，关闭缓冲保 SSE，放开 50M 上传）
novel_block = (
    "location = /novel {\n"
    "        return 302 /novel/$is_args$args;\n"
    "    }\n\n"
    "    location ^~ /novel/ {\n"
    f"        proxy_pass {upstream};\n"
    "        proxy_http_version 1.1;\n"
    "        proxy_set_header Host $host;\n"
    "        proxy_set_header X-Real-IP $remote_addr;\n"
    "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
    "        proxy_set_header X-Forwarded-Proto $scheme;\n"
    "        proxy_buffering off;\n"
    "        proxy_cache off;\n"
    "        proxy_read_timeout 3600s;\n"
    "        client_max_body_size 50M;\n"
    "    }"
)
text = replace_balanced_location(text, r"location\s+(?:\^~\s+)?/novel/\s*\{", novel_block)
Path(os.environ["NGINX_OUT"]).write_text(text, encoding="utf-8")
PY
    write_nginx_inplace "$stage/patched-default.conf"
    docker exec "$NGINX_CONTAINER" nginx -t
    docker exec "$NGINX_CONTAINER" nginx -s reload
fi

# 10. 接管每日定时热备脚本与 /etc/cron.d/hub-daily-backup
cat > "$stage/daily_backup.sh" <<EOF
#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
BACKUP_ROOT="${BACKUP_ROOT}"
DATA_DIR="${DATA_DIR}"
NOVEL_DATA_DIR="${NOVEL_DATA_DIR}"
LEGACY_DB="${LEGACY_UNIFIED_DB}"
STAMP=\$(date +%Y%m%d-%H%M%S)
DEST="\${BACKUP_ROOT}/daily-\${STAMP}"
mkdir -m 0700 -p "\$DEST"
python3 - "\$DATA_DIR/novel_studio.db" "\$DEST/novel_studio.db" <<'PY'
import sqlite3, sys
from contextlib import closing
from pathlib import Path
src_p, dst_p = Path(sys.argv[1]), Path(sys.argv[2])
if src_p.is_file():
    with closing(sqlite3.connect(f"file:{src_p.as_posix()}?mode=ro", uri=True, timeout=10)) as s, closing(sqlite3.connect(str(dst_p))) as d:
        s.backup(d)
        if d.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit("daily backup quick_check failed")
PY
[[ -f "\${NOVEL_DATA_DIR}/.user_settings.json" ]] && install -m 0600 "\${NOVEL_DATA_DIR}/.user_settings.json" "\$DEST/.user_settings.json"
[[ -f "\${LEGACY_DB}" ]] && install -m 0600 "\${LEGACY_DB}" "\$DEST/unified_hub.db.cold"
find "\$BACKUP_ROOT" -maxdepth 1 -type d -name 'daily-*' | sort -r | tail -n +8 | xargs -r rm -rf --
EOF
atomic_install "$stage/daily_backup.sh" "$APP_DIR/daily_backup.sh" 0700
printf '30 3 * * * root %s/daily_backup.sh >/dev/null 2>&1\n' "$APP_DIR" > "$stage/hub-daily-backup"
atomic_install "$stage/hub-daily-backup" "$CRON_FILE" 0644

# 11. 探活与安全边界验真（任一失败自动触发回滚）
curl -fsS --retry 12 --retry-all-errors --retry-delay 1 --max-time 4 "http://${BIND_HOST}:${BIND_PORT}/api/health" \
    | "$APP_DIR/.venv/bin/python" -c 'import json,sys; d=json.load(sys.stdin); assert d.get("ok") and d.get("is_cloud") and d.get("local_db_healthy"); print("Health OK:", d.get("app_name"), d.get("books_count"))'

curl -fsS --max-time 6 "http://${BIND_HOST}:${BIND_PORT}/novel/api/version" \
    | "$APP_DIR/.venv/bin/python" -c 'import json,sys; d=json.load(sys.stdin); assert d.get("ok") and d.get("apk_version") == "2.5.1"; print("APK compat version OK")'

curl -fsS --max-time 6 "http://${BIND_HOST}:${BIND_PORT}/novel/api/updates/latest" \
    | "$APP_DIR/.venv/bin/python" -c 'import json,sys; d=json.load(sys.stdin); assert d.get("ok") and "packages" in d; print("OTA auto-parser OK:", (d.get("windows") or {}).get("version") or "no-installer-yet")'

api_status=$(curl -sS --max-time 8 -w '%{http_code}' -o /dev/null "${PUBLIC_ORIGIN}/novel/api/novel/books")
[[ "$api_status" == "401" ]]

comic_code=$(curl -sS --max-time 8 -w '%{http_code}' -o /dev/null "${PUBLIC_ORIGIN}/comic/")
[[ "$comic_code" == "302" ]]

systemctl is-active --quiet "$SERVICE_NAME"
(cd "$APP_DIR" && mapfile -t flist < "$stage/manifest.txt" && sha256sum "${flist[@]}") > "$stage/active.sha256"

trap - ERR INT TERM
printf 'Verified novel-studio Cloud Mode A health, APK compat, /comic/->/novel/ 302 and device gate. Rollback: bash %q --rollback\n' "$stage/deploy-novel.sh"
