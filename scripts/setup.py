"""Install the project from repository root: python scripts/setup.py."""
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
if sys.version_info < (3, 11):
    raise SystemExit('Python 3.11 or newer is required.')
npm = shutil.which('npm.cmd' if sys.platform == 'win32' else 'npm')
node = shutil.which('node')
if not npm or not node:
    raise SystemExit('Install Node.js 22 or 24 LTS and add it to PATH first.')
major = int(subprocess.check_output([node, '--version'], text=True).strip().lstrip('v').split('.')[0])
if major < 22:
    raise SystemExit('Node.js 22 or newer is required.')
target = ROOT / '.venv'
if not target.exists():
    venv.EnvBuilder(with_pip=True).create(target)
python = target / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
from windows_prepare import install_dependency
for name, command in (
    ('python', [str(python), '-m', 'pip', 'install', '-r', 'backend/requirements.txt']),
    ('frontend', [npm, 'ci']),
    ('railway', [npm, 'ci', '--prefix', 'services/railway', '--ignore-scripts']),
):
    install_dependency(command, name, ROOT)
subprocess.run([npm, 'run', 'build'], cwd=ROOT, check=True)
if not (ROOT / '.env').exists():
    shutil.copyfile(ROOT / '.env.example', ROOT / '.env')
print('Installed. Fill .env, then run: python scripts/run.py')
