#!/usr/bin/env bash
# Run on the comic host inside a private release directory; never restores live user data.
set -Eeuo pipefail
umask 077
stage=$(cd -- "$(dirname -- "$0")" && pwd -P)
app=/opt/comic_hub
public=${COMIC_PUBLIC_ORIGIN:-https://scientificexploration.art/comic}
health=${COMIC_HEALTH_URL:-http://172.17.0.1:18666/api/health}
cd "$stage"
files=(backend/*.py frontend/dist/index.html)
# Python modules present only in this release are listed explicitly; refuse to overwrite an unknown live file.
mapfile -t new_files < new-files.txt
for f in "${new_files[@]}"; do [[ $f =~ ^backend/[a-z][a-z0-9_]*\.py$ ]]; done
is_new() { local n; for n in "${new_files[@]}"; do [[ $1 != "$n" ]] || return 0; done; return 1; }
exec 9> /opt/comic_hub/.release.lock
flock -n 9 || { printf 'Another comic release is running\n' >&2; exit 1; }
atomic_install() {
    local tmp
    tmp=$(mktemp -- "$2.release.XXXXXX")
    install -m 0644 -- "$1" "$tmp"
    mv -fT -- "$tmp" "$2"
}
restore_code() {
    (cd backup && sha256sum -c ../baseline.sha256) || return 1
    for f in "${files[@]}"; do
        if is_new "$f"; then rm -f -- "$app/$f" || return 1; else atomic_install "backup/$f" "$app/$f" || return 1; fi
    done
    systemctl restart comic-hub
}
if [[ ${1:-} == --rollback ]]; then
    (cd "$app" && sha256sum -c "$stage/active.sha256") || { printf 'Newer release is active; refusing stale rollback\n' >&2; exit 1; }
    restore_code
    printf 'Previous code restored; SQLite was not replaced.\n'
    exit
fi
[[ $# == 0 && ! -e backup ]]
sha256sum -c release.sha256
(cd "$app" && sha256sum -c "$stage/baseline.sha256")
"$app/.venv/bin/python" -m py_compile backend/*.py
mkdir -m 0700 backup
for f in "${files[@]}"; do
    if is_new "$f"; then [[ ! -e "$app/$f" ]]; else install -D -m 0600 "$app/$f" "backup/$f"; fi
done
(cd backup && sha256sum -c ../baseline.sha256)
# SQLite online backup also captures committed WAL transactions without stopping readers.
python3 - <<'PY'
import sqlite3
from contextlib import closing
with closing(sqlite3.connect('file:/opt/shared_hub/unified_hub.db?mode=ro', uri=True, timeout=5)) as src, closing(sqlite3.connect('backup/unified_hub.db')) as dst:
    src.backup(dst)
    if dst.execute('pragma quick_check').fetchone() != ('ok',): raise SystemExit('Backup integrity check failed')
PY
for asset in frontend/dist/assets/*; do
    [[ -f $asset ]]
    if [[ -e "$app/$asset" ]]; then cmp "$asset" "$app/$asset"; else atomic_install "$asset" "$app/$asset"; fi
done
on_error() {
    rc=$?; trap - ERR INT TERM; set +e
    restore_code && printf 'PREVIOUS CODE RESTORED\n' >&2 || printf 'ROLLBACK FAILED: %s/backup\n' "$stage" >&2
    exit "$rc"
}
trap on_error ERR
trap 'false' INT TERM
for f in "${files[@]}"; do atomic_install "$f" "$app/$f"; done
systemctl restart comic-hub
curl -fsS --retry 12 --retry-all-errors --retry-delay 1 --max-time 4 "$health" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d.get("is_cloud") and d.get("local_db_healthy") and d.get("ok"); print("Cloud SQLite healthy")'
curl -fsS --max-time 12 "$public/?release=$(basename "$stage")" -o served-index.html
cmp served-index.html frontend/dist/index.html
for asset in frontend/dist/assets/*; do
    curl -fsS --max-time 15 "$public/assets/$(basename "$asset")" | cmp - "$asset"
done
status=$(curl -sS --max-time 8 -w '%{http_code}' -o /dev/null "$public/api/series")
[[ $status == 401 ]]
systemctl is-active --quiet comic-hub
(cd "$app" && sha256sum "${files[@]}") > active.sha256
trap - ERR INT TERM
printf 'Verified public HTML, all assets, anonymous access boundary and service health. Rollback: bash %q --rollback\n' "$stage/deploy-comic.sh"
