"""Build the preinstalled Windows x64 review ZIP from the current working tree."""

import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[1]
TITLE = '衡行未来'
ARCHIVE_NAME = f'{TITLE}_Windows_x64_评审包.zip'
EXCLUDED_DIRS = {'__pycache__', '.pytest_cache', '.git', '.github', 'test', 'tests', '__tests__', '.bin'}
EXCLUDED_EXTENSIONS = {'.log', '.pyc', '.pyo', '.sqlite', '.sqlite3', '.db', '.tmp'}
PYTHON_DEV_PACKAGES = {'pytest', 'pytest-asyncio', 'iniconfig', 'pluggy'}


def excluded(path):
    return (not EXCLUDED_DIRS.isdisjoint(part.lower() for part in path.parts)
            or path.suffix.lower() in EXCLUDED_EXTENSIONS
            or '.sqlite3-' in path.name.lower()
            or path.name.lower().startswith('.env'))


def copy_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_tree(source, destination):
    def ignore(directory, names):
        return {name for name in names if excluded(Path(name)) or (Path(directory) / name).is_symlink()}

    shutil.copytree(source, destination, dirs_exist_ok=True, ignore=ignore)


def copy_project(stage):
    for directory in ('src', 'public', 'functions', 'backend/app', 'backend/knowledge'):
        copy_tree(ROOT / directory, stage / directory)
    for filename in (
        'index.html', 'vite.config.js', 'package.json', 'package-lock.json', 'backend/requirements.txt',
        'services/railway/package.json', 'services/railway/package-lock.json',
        'services/railway/README.md', 'services/railway/tools.schema.json',
        'scripts/service-control.ps1', 'scripts/start-railway.mjs', 'scripts/windows_prepare.py',
        'scripts/setup.py', 'scripts/run.py', '一键启动.cmd', '一键关闭.cmd',
        'docs/current-release.md',
    ):
        copy_file(ROOT / filename, stage / filename)


def install_python(stage):
    base = Path(sys.base_prefix)
    runtime = stage / '.runtime/python'
    for filename in ('python.exe', 'python3.dll', f'python{sys.version_info.major}{sys.version_info.minor}.dll',
                     'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt'):
        copy_file(base / filename, runtime / filename)
    copy_tree(base / 'DLLs', runtime / 'DLLs')
    shutil.copytree(base / 'Lib', runtime / 'Lib', ignore=shutil.ignore_patterns(
        *EXCLUDED_DIRS, '*.pyc', 'site-packages', 'ensurepip', 'idlelib', 'tkinter', 'turtledemo'))
    # Only bundled paths are searched, even when the evaluator has another Python installation.
    (runtime / f'python{sys.version_info.major}{sys.version_info.minor}._pth').write_text(
        '.\nDLLs\nLib\nLib\\site-packages\nimport site\n', encoding='ascii')
    for line in (ROOT / 'backend/requirements.txt').read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        requirement = Requirement(line)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        if canonicalize_name(requirement.name) in PYTHON_DEV_PACKAGES:
            continue
        distribution = metadata.distribution(requirement.name)
        if distribution.version not in requirement.specifier:
            raise RuntimeError(f'Installed {requirement.name} {distribution.version} does not match {requirement}')
        for file in distribution.files:
            if '..' not in file.parts and not excluded(file):
                copy_file(file.locate(), runtime / 'Lib/site-packages' / file)


def install_railway(stage):
    service = Path('services/railway')
    installed = ROOT / service
    lock = json.loads((installed / 'package-lock.json').read_text(encoding='utf-8'))
    for name, package in lock['packages'].items():
        if not name or package.get('dev'):
            continue
        source = installed / name
        manifest = source / 'package.json'
        if package.get('optional') and not manifest.is_file():
            continue
        actual = json.loads(manifest.read_text(encoding='utf-8'))
        if package['version'] != actual['version']:
            raise RuntimeError(f'Installed {name} does not match the railway lockfile')
        # The lock lists nested dependencies separately, so copy each one only once.
        shutil.copytree(source, stage / service / name, dirs_exist_ok=True,
                        ignore=lambda _, names: {item for item in names if item == 'node_modules' or excluded(Path(item))})


def build_frontend(stage, node):
    # The staging directory is under ROOT so Vite can resolve the installed frontend packages.
    # Build before creating the template and keep both local and process-level Vite settings out.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('VITE_')}
    subprocess.run([node, str(ROOT / 'node_modules/vite/bin/vite.js'), 'build'], cwd=stage, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node-license', required=True, type=Path, help='License from the installed Node.js distribution (text or RTF)')
    args = parser.parse_args()
    if sys.platform != 'win32' or struct.calcsize('P') != 8 or sys.prefix == sys.base_prefix:
        raise SystemExit('Use the project .venv 64-bit Windows Python to build this distribution.')
    node = shutil.which('node.exe')
    if not node:
        raise SystemExit('Node.js is required on the build machine.')
    node_runtime = subprocess.check_output([node, '-p', '`${process.platform}-${process.arch} ${process.version}`'], text=True).strip()
    if not node_runtime.startswith(('win32-x64 v22.', 'win32-x64 v24.')):
        raise SystemExit(f'Expected Windows x64 Node.js 22 or 24, found {node_runtime}.')

    out = ROOT / '发布包'
    out.mkdir(exist_ok=True)
    archive = out / ARCHIVE_NAME
    with tempfile.TemporaryDirectory(prefix='.build-', dir=out) as workdir:
        work = Path(workdir)
        stage = work / TITLE
        copy_project(stage)
        build_frontend(stage, node)
        install_python(stage)
        install_railway(stage)
        copy_file(Path(node), stage / '.runtime/node/node.exe')
        copy_file(args.node_license, stage / '.runtime/node' / f'LICENSE{args.node_license.suffix}')
        (stage / '.runtime/portable').write_text(
            f'Windows x64\nPython {sys.version.split()[0]}\nNode.js {node_runtime.split()[-1]}\n', encoding='ascii')
        template = (ROOT / '.env.example').read_bytes()
        for name in ('.env', '.env.example'):
            (stage / name).write_bytes(template)
        guide = (ROOT / 'docs/WINDOWS_JUDGE_GUIDE.txt').read_text(encoding='utf-8')
        (stage / '使用说明.txt').write_text(guide, encoding='utf-8-sig')
        candidate = work / archive.name
        with zipfile.ZipFile(candidate, 'w', zipfile.ZIP_DEFLATED, compresslevel=5) as package:
            for file in sorted(stage.rglob('*')):
                if file.is_file():
                    package.write(file, (Path(TITLE) / file.relative_to(stage)).as_posix())
        with candidate.open('rb') as stream:
            checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
        candidate.replace(archive)
    (out / 'SHA256.txt').write_text(f'{checksum}  {archive.name}\n', encoding='utf-8')
    print(f'{archive}\n{archive.stat().st_size:,} bytes\nSHA256 {checksum}')


if __name__ == '__main__':
    main()
