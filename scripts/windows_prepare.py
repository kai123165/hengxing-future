"""Prepare Windows dependencies and create a blank private configuration without prompts."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ('MODEL_BASE_URL', 'MODEL_NAME', 'MODEL_API_KEY', 'AMAP_API_KEY')


def is_missing(value):
    value = (value or '').strip()
    return not value or value.upper().startswith(('YOUR_', 'REPLACE_', 'PLACEHOLDER', '<YOUR_'))


def fingerprint(root, paths):
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(root)).encode('utf-8'))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def install_dependency(command, name, root, settings=None):
    settings = settings or {}
    if name == 'python':
        sources = [settings.get('INSTALL_PYPI_INDEX_URL') or 'https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple/',
                   'https://repo.huaweicloud.com/repository/pypi/simple/', 'https://pypi.org/simple/']
    else:
        # TUNA provides Node.js binaries; npm packages use the npm mirror separately.
        sources = [settings.get('INSTALL_NPM_REGISTRY') or 'https://registry.npmmirror.com', 'https://registry.npmjs.org']
    error = None
    for source in dict.fromkeys(sources):
        print('依赖下载来源：'+source, flush=True)
        flags = ['--index-url', source, '--timeout', '20', '--retries', '1'] if name == 'python' else [
            '--registry', source, '--fetch-retries=1', '--fetch-timeout=60000', '--no-audit', '--no-fund']
        try:
            subprocess.run([str(part) for part in command] + flags, cwd=root, check=True)
            return
        except subprocess.CalledProcessError as exc:
            error = exc
            print('当前依赖源失败，尝试备用来源。', flush=True)
    raise error


def ensure_dependencies(root=ROOT, settings=None):
    python = root / '.venv/Scripts/python.exe'
    compatible = python.is_file()
    if compatible and Path(sys.executable).resolve() != python.resolve():
        try:
            subprocess.run([str(python), '-c', "import sys,struct; sys.exit(0 if (3,11)<=sys.version_info[:2]<(3,13) and struct.calcsize('P')==8 else 1)"], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            compatible = False
    if not compatible:
        print('创建项目 Python 虚拟环境…', flush=True)
        venv.EnvBuilder(with_pip=True).create(root / '.venv')
    if Path(sys.executable).resolve() != python.resolve():
        result = subprocess.run([str(python), str(Path(__file__).resolve()), *sys.argv[1:]], cwd=root)
        raise SystemExit(result.returncode)
    state_path = root / 'backend/data/services/setup-state.json'
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        state = json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    npm = shutil.which('npm.cmd')
    node = shutil.which('node.exe')
    if not npm or not node:
        raise RuntimeError('未找到启动器选择的 Node.js/npm。')
    identity = str(python.resolve()) + sys.version + subprocess.check_output([node, '--version'], text=True).strip()
    jobs = [
        ('python', [root/'backend/requirements.txt'], [python, '-m', 'pip', 'install', '-r', 'backend/requirements.txt'], root/'.venv/Lib/site-packages/fastapi'),
        ('frontend', [root/'package.json', root/'package-lock.json'], [npm, 'ci'], root/'node_modules/vite/bin/vite.js'),
        ('railway', [root/'services/railway/package.json', root/'services/railway/package-lock.json'], [npm, 'ci', '--prefix', 'services/railway', '--ignore-scripts'], root/'services/railway/node_modules/12306-mcp/build/index.js'),
    ]
    for name, paths, command, artifact in jobs:
        expected = hashlib.sha256((identity+fingerprint(root, paths)).encode()).hexdigest()
        if state.get(name) != expected or not artifact.exists():
            print('安装或更新依赖：'+name, flush=True)
            install_dependency(command, name, root, settings)
            state[name] = expected
            state_path.write_text(json.dumps(state, indent=2), encoding='utf-8')
    sources = [root/'index.html', root/'vite.config.js', root/'package.json', root/'package-lock.json']
    for folder in ('src', 'public'):
        sources.extend(p for p in (root/folder).rglob('*') if p.is_file())
    expected = hashlib.sha256((identity+fingerprint(root, sources)).encode()).hexdigest()
    if state.get('build') != expected or not (root/'dist/index.html').is_file():
        print('构建网页…', flush=True)
        subprocess.run([npm, 'run', 'build'], cwd=root, check=True)
        state['build'] = expected
        state_path.write_text(json.dumps(state, indent=2), encoding='utf-8')
    else:
        print('依赖与网页已就绪，跳过重复安装和构建。', flush=True)


def configure(root=ROOT, defaults=None, force=False):
    """Create a blank template once; never prompt or overwrite existing user settings."""
    from dotenv import dotenv_values, set_key
    env_file = root / '.env'
    if env_file.exists():
        return dict(dotenv_values(env_file))
    template = root / '.env.example'
    if template.exists():
        shutil.copyfile(template, env_file)
    else:
        env_file.write_text('# 本机私有配置，请勿上传 GitHub。\n', encoding='utf-8')
    values = dict(dotenv_values(env_file))
    for key, default in dict(defaults or {}).items():
        if key not in values:
            values[key] = str(default or '')
    import re
    for key in values:
        if re.search(r'API_KEY|TOKEN|JWT|SECRET|PASSWORD', key, re.I):
            values[key] = ''
    for key, value in values.items():
        if value is not None:
            set_key(str(env_file), key, str(value), quote_mode='always')
    print('已生成 .env，API 保持为空。请用记事本填写自己的模型与高德 API 后，再双击一键启动.cmd。', flush=True)
    return values


def missing_configuration(root=ROOT):
    from dotenv import dotenv_values
    values = dotenv_values(root / '.env') if (root / '.env').exists() else {}
    missing = [key for key in REQUIRED if is_missing(values.get(key))]
    if not missing:
        from urllib.parse import urlparse
        parsed = urlparse(values['MODEL_BASE_URL'])
        if parsed.scheme not in ('http','https') or not parsed.netloc or parsed.path.rstrip('/').endswith('/chat/completions'):
            missing.append('MODEL_BASE_URL（请填写基础地址，不含 /chat/completions）')
    return missing


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--configure', action='store_true')
    parser.add_argument('--check-config', action='store_true')
    args = parser.parse_args()
    if args.check_config:
        missing = missing_configuration()
        if missing:
            print('请先在项目根目录 .env 中填写：'+', '.join(missing), flush=True)
            raise SystemExit(2)
        return
    settings = json.loads(os.environ.get('TRAVEL_LAUNCH_SETTINGS', '{}'))
    ensure_dependencies(settings=settings)
    configure(defaults=settings, force=args.configure)


if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print('\n已取消安装，下次双击可继续。', file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print('准备失败：'+str(exc), file=sys.stderr)
        raise SystemExit(1)
