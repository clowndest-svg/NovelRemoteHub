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
    assets = sorted('frontend/dist/assets/' + p.name for p in (dist / 'assets').iterdir() if p.is_file())
    refs = re.findall(r'(?:src|href)="\./(assets/[\w.\-]+)"', (dist/'index.html').read_text('utf-8'))
    if not refs or not all('frontend/dist/' + ref in assets for ref in refs): raise ValueError('Built entry references missing assets')
    if not all(re.fullmatch(r'frontend/dist/assets/[\w.\-]+', path) for path in assets): raise ValueError('Unexpected asset path')
    out.mkdir(parents=True, exist_ok=False)
    for f in files + assets:
        (out / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / f, out / f)
    shutil.copyfile(root/'ops/deploy-comic.sh', out/'deploy-comic.sh')
    def write(name, lines): (out/name).write_bytes(''.join(line+'\n' for line in lines).encode('ascii'))
    write('baseline.sha256', [f'{old[f]}  {f}' for f in files if f not in new])
    write('new-files.txt', new)
    inventory = files + assets + ['deploy-comic.sh', 'baseline.sha256', 'new-files.txt']
    write('release.sha256', [f'{digest(out/f)}  {f}' for f in inventory])
    print(f'{len(modules)} modules, {len(assets)} assets, {len(new)} new modules: {out}')


if __name__ == '__main__':
    main()
