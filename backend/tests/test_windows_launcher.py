"""Regression checks for private configuration and incremental Windows setup."""
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from dotenv import dotenv_values
from scripts import windows_prepare as launcher

DEFAULTS = dict(MODEL_BASE_URL='https://example.invalid/v1', MODEL_NAME='test-model',
                MODEL_API_KEY='YOUR_MODEL_API_KEY', AMAP_API_KEY='YOUR_AMAP_API_KEY',
                QWEATHER_API_HOST='', QWEATHER_API_KEY='', QWEATHER_JWT='')


def test_configure_blank_without_terminal_input(tmp_path, monkeypatch):
    monkeypatch.setattr('builtins.input', lambda *_: pytest.fail('Must not request terminal input'))
    (tmp_path/'.env.example').write_text('MODEL_BASE_URL=https://example.invalid/v1\nMODEL_NAME=test-model\nMODEL_API_KEY=\nAMAP_API_KEY=\nQWEATHER_API_KEY=\n',encoding='utf-8')
    result=launcher.configure(tmp_path, DEFAULTS, force=True)
    assert result['MODEL_API_KEY']=='' and result['AMAP_API_KEY']==''
    assert result['QWEATHER_API_KEY']==''
    assert set(launcher.missing_configuration(tmp_path))=={'MODEL_API_KEY','AMAP_API_KEY'}


def test_reconfigure_preserves_env_byte_for_byte(tmp_path):
    path=tmp_path/'.env'
    content=b"# custom settings\r\nMODEL_API_KEY='saved-value'\r\nEXTRA=preserve\r\n"
    path.write_bytes(content)
    launcher.configure(tmp_path,DEFAULTS,force=True)
    assert path.read_bytes()==content


def test_manual_env_allows_start(tmp_path):
    path=tmp_path/'.env'
    path.write_text('MODEL_BASE_URL=https://example.invalid/v1\nMODEL_NAME=test-model\nMODEL_API_KEY=model-test\nAMAP_API_KEY=map-test\n',encoding='utf-8')
    assert launcher.missing_configuration(tmp_path)==[]


def test_placeholder_rejected_on_start(tmp_path):
    (tmp_path/'.env').write_text('MODEL_BASE_URL=https://example.invalid/v1\nMODEL_NAME=test-model\nMODEL_API_KEY=YOUR_MODEL_API_KEY\nAMAP_API_KEY=YOUR_AMAP_API_KEY\n',encoding='utf-8')
    assert set(launcher.missing_configuration(tmp_path))=={'MODEL_API_KEY','AMAP_API_KEY'}


def test_no_template_creates_blank_api_even_if_defaults_contain_value(tmp_path):
    result=launcher.configure(tmp_path,dict(DEFAULTS,MODEL_API_KEY='unexpected-value',AMAP_API_KEY='unexpected-map'))
    assert result['MODEL_API_KEY']=='' and result['AMAP_API_KEY']==''


def test_invalid_model_url_is_rejected(tmp_path):
    (tmp_path/'.env').write_text('MODEL_BASE_URL=https://example.invalid/v1/chat/completions\nMODEL_NAME=test-model\nMODEL_API_KEY=test-value\nAMAP_API_KEY=test-value\n',encoding='utf-8')
    assert launcher.missing_configuration(tmp_path)[0].startswith('MODEL_BASE_URL')


def dependency_fixture(root):
    for name in ('backend/requirements.txt', 'package.json', 'package-lock.json', 'services/railway/package.json',
                 'services/railway/package-lock.json', 'index.html', 'vite.config.js', 'src/main.jsx', 'public/test.txt', '.venv/Scripts/python.exe'):
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{}', encoding='utf-8')
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        if 'pip' in command:
            (root/'.venv/Lib/site-packages/fastapi').mkdir(parents=True, exist_ok=True)
        elif 'build' in command:
            (root/'dist').mkdir(exist_ok=True)
            (root/'dist/index.html').write_text('built', encoding='utf-8')
        else:
            name = 'services/railway/node_modules/12306-mcp/build/index.js' if '--prefix' in command else 'node_modules/vite/bin/vite.js'
            artifact = root/name
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text('installed', encoding='utf-8')
    return calls, run


def test_incremental_install_build_and_recovery(tmp_path):
    calls, run = dependency_fixture(tmp_path)
    with patch.object(launcher.sys, 'executable', str(tmp_path/'.venv/Scripts/python.exe')), \
         patch.object(launcher.shutil, 'which', side_effect=lambda name: name), \
         patch.object(launcher.subprocess, 'check_output', return_value='v22.0.0'), \
         patch.object(launcher.subprocess, 'run', side_effect=run):
        launcher.ensure_dependencies(tmp_path)
        assert len(calls) == 4
        calls.clear()
        launcher.ensure_dependencies(tmp_path)
        assert calls == []
        (tmp_path/'src/main.jsx').write_text('changed', encoding='utf-8')
        launcher.ensure_dependencies(tmp_path)
        assert len(calls) == 1 and 'build' in calls[0]
        calls.clear()
        (tmp_path/'backend/requirements.txt').write_text('changed', encoding='utf-8')
        launcher.ensure_dependencies(tmp_path)
        assert len(calls) == 1 and 'pip' in calls[0]
        calls.clear()
        (tmp_path/'services/railway/node_modules/12306-mcp/build/index.js').unlink()
        launcher.ensure_dependencies(tmp_path)
        assert len(calls) == 1 and '--prefix' in calls[0]


def test_failed_install_is_not_marked_complete(tmp_path):
    calls, run = dependency_fixture(tmp_path)
    def fail(command, **kwargs):
        if 'ci' in command:
            raise launcher.subprocess.CalledProcessError(1, command)
        run(command, **kwargs)
    with patch.object(launcher.sys, 'executable', str(tmp_path/'.venv/Scripts/python.exe')), \
         patch.object(launcher.shutil, 'which', side_effect=lambda name: name), \
         patch.object(launcher.subprocess, 'check_output', return_value='v22.0.0'), \
         patch.object(launcher.subprocess, 'run', side_effect=fail):
        with pytest.raises(launcher.subprocess.CalledProcessError):
            launcher.ensure_dependencies(tmp_path)
    state = json.loads((tmp_path/'backend/data/services/setup-state.json').read_text())
    assert 'python' in state and 'frontend' not in state and 'build' not in state


def test_python_install_prefers_tuna_and_falls_back(tmp_path):
    calls = []
    def attempt(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            raise launcher.subprocess.CalledProcessError(1, command)
    with patch.object(launcher.subprocess, 'run', side_effect=attempt):
        launcher.install_dependency(['python', '-m', 'pip', 'install', '-r', 'requirements.txt'], 'python', tmp_path)
    assert calls[0][calls[0].index('--index-url')+1].startswith('https://mirrors.tuna.tsinghua.edu.cn/')
    assert calls[1][calls[1].index('--index-url')+1].startswith('https://repo.huaweicloud.com/')
    assert all('--trusted-host' not in call for call in calls)


def test_npm_install_falls_back_without_disabling_certificates(tmp_path):
    calls = []
    def attempt(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            raise launcher.subprocess.CalledProcessError(1, command)
    with patch.object(launcher.subprocess, 'run', side_effect=attempt):
        launcher.install_dependency(['npm.cmd', 'ci'], 'frontend', tmp_path)
    assert '--registry' in calls[0]
    assert 'https://registry.npmjs.org' in calls[1]
    assert all('--strict-ssl=false' not in call for call in calls)
