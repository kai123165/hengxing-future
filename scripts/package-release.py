"""Build a source distribution using Git's ignore rules, without committing or publishing."""
from pathlib import Path
import hashlib
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
git = shutil.which('git')
if not git:
    raise SystemExit('Git is required to collect the source files.')
result = subprocess.check_output([git, 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT)
files = sorted(set(name for name in result.decode('utf-8').split('\0') if name))
excluded = {'.git', '.venv', 'node_modules', '.qa', '.local', 'output', 'tmp', '发布包', 'dist'}
selected = []
for name in files:
    p = Path(name)
    if excluded.intersection(p.parts) or ('backend', 'data') == p.parts[:2]:
        continue
    if p.name.startswith('.env') and p.name != '.env.example':
        continue
    if p.suffix in ('.log', '.sqlite3', '.zip', '.pyc') or '.sqlite3-' in p.name:
        continue
    if (ROOT / p).is_file():
        selected.append(name)
out = ROOT / '发布包'
out.mkdir(exist_ok=True)
archive = out / '衡行未来_源码部署包.zip'
with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
    for name in selected:
        z.write(ROOT / name, '衡行未来/' + name)
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
(out / 'SHA256.txt').write_text(digest + '  ' + archive.name + '\n', encoding='utf-8')
print(f'{archive}\nFiles: {len(selected)}; bytes: {archive.stat().st_size}\nSHA256: {digest}')
