"""Run web and railway services in foreground; Ctrl+C stops this process's children."""
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
python = ROOT / '.venv' / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
rail = ROOT / 'services/railway/node_modules/12306-mcp/build/index.js'
if not python.exists() or not rail.exists() or not (ROOT / 'dist/index.html').exists():
    raise SystemExit('Run python scripts/setup.py first.')
if not (ROOT / '.env').exists():
    raise SystemExit('Copy .env.example to .env and fill the service credentials.')
# The railway child receives system variables only, not the application's API keys.
import os
rail_env = {key: value for key, value in os.environ.items() if key in
            ('SystemRoot', 'SYSTEMROOT', 'WINDIR', 'PATH', 'Path', 'TEMP', 'TMP', 'HOME',
             'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'NODE_EXTRA_CA_CERTS')}
children = []
try:
    children.append(subprocess.Popen([shutil.which('node') or 'node', str(rail), '--host', '127.0.0.1', '--port', '12305'], cwd=ROOT, env=rail_env))
    children.append(subprocess.Popen([str(python), '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', '8000'], cwd=ROOT))
    print('Starting http://127.0.0.1:8000 (first startup discovers tools). Ctrl+C to stop.', flush=True)
    while all(child.poll() is None for child in children):
        time.sleep(.5)
    raise SystemExit(next((child.returncode for child in children if child.returncode), 1))
except KeyboardInterrupt:
    pass
finally:
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
