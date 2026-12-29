"""Assemble only the selected server modules and a built frontend, never runtime data."""
import argparse
import hashlib
import re
import shutil
from pathlib import Path


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--baseline', type=Path, required=True, help='Verified sha256sum output for production backend and index')
    ap.add_argument('--output', type=Path, required=True, help='A new, not-yet-existing directory')
    ap.add_argument('--module', action='append', required=True, help='Backend filename to deploy, e.g. app.py')
    ap.add_argument('--new-module', action='append', default=[], help='Explicit declaration for modules absent from baseline')
    ap.add_argument('--allow-extra-static', action='store_true', help='Allow non-assets files under frontend/dist (requires deploy-comic.sh support)')
    args = ap.parse_args()
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve()
    old = {}
    for line in args.baseline.read_text().splitlines():
        value, name = line.split(maxsplit=1)
        if not re.fullmatch('[a-f0-9]{64}', value): raise ValueError('Invalid baseline checksum')
        old[name.lstrip('*')] = value
    modules = list(dict.fromkeys(args.module))
    if not all(re.fullmatch('[a-z][a-z_0-9]*[.]py', m) for m in modules): raise ValueError('Invalid module filename')
    files = ['backend/' + m for m in modules] + ['frontend/dist/index.html']
    new = sorted(set(files) - old.keys())
    if new != sorted('backend/' + m for m in args.new_module): raise ValueError(f'Missing or unexpected baseline entries: {new}')
    dist = root / 'frontend/dist'
    dist_resolved = dist.resolve()
    assets_dir = dist / 'assets'
    if any(p.is_dir() for p in assets_dir.iterdir()):
        raise ValueError('deploy-comic.sh requires flat frontend/dist/assets/* without subdirectories')
    assets = sorted('frontend/dist/assets/' + p.name for p in assets_dir.iterdir() if p.is_file())
    extra_static = []
    for p in sorted(dist.rglob('*')):
        if not p.is_file():
            continue
        rp = p.resolve()
        rel = rp.relative_to(dist_resolved)
        if any(part.startswith('.') for part in rel.parts):
            continue
        rel_posix = rel.as_posix()
        if rel_posix == 'index.html' or rel_posix.startswith('assets/'):
            continue
        if not re.fullmatch(r'[\w./\-]+', rel_posix):
            raise ValueError(f'Unexpected static file path: {rel_posix}')
        extra_static.append('frontend/dist/' + rel_posix)
    if extra_static and not args.allow_extra_static:
        raise ValueError(f'Extra static files require updating deploy-comic.sh (or pass --allow-extra-static): {extra_static}')
    refs = re.findall(r'(?:src|href)="\./(assets/[\w.\-]+)"', (dist/'index.html').read_text('utf-8'))
    if not refs or not all('frontend/dist/' + ref in assets for ref in refs): raise ValueError('Built entry references missing assets')
    if not all(re.fullmatch(r'frontend/dist/assets/[\w.\-]+', path) for path in assets): raise ValueError('Unexpected asset path')
    out.mkdir(parents=True, exist_ok=False)
    for f in files + assets + extra_static:
        (out / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / f, out / f)
    shutil.copyfile(root/'ops/deploy-comic.sh', out/'deploy-comic.sh')
    def write(name, lines): (out/name).write_bytes(''.join(line+'\n' for line in lines).encode('ascii'))
    write('baseline.sha256', [f'{old[f]}  {f}' for f in files if f not in new])
    write('new-files.txt', new)
    inventory = files + assets + extra_static + ['deploy-comic.sh', 'baseline.sha256', 'new-files.txt']
    write('release.sha256', [f'{digest(out/f)}  {f}' for f in inventory])
    print(f'{len(modules)} modules, {len(assets)} assets, {len(extra_static)} extra static, {len(new)} new modules: {out}')


if __name__ == '__main__':
    main()
