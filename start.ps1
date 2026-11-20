param([switch]$NoBrowser,[switch]$Configure)
$ErrorActionPreference='Stop'
# 环境准备不询问密钥。点击一键配置后，在项目根目录 .env 填写自己的 API。
# .env 已有内容不会被覆盖。分发文件中的 API 默认留空。
$StartupSettings = [ordered]@{
    INSTALL_PYPI_INDEX_URL = 'https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple/'
    INSTALL_NPM_REGISTRY = 'https://registry.npmmirror.com'
    MODEL_BASE_URL = 'https://api.deepseek.com/v1'
    MODEL_NAME = 'deepseek-flash'
    MODEL_API_KEY = ''
    AMAP_API_KEY = ''
    MODEL_THINKING = 'disabled'
    QUALITY_IMPROVEMENTS_ENABLED = '1'
    CHAT_MEMORY_TURNS = '20'
    CHAT_MEMORY_MAX_CHARS = '24000'
    RAIL_TOKEN = ''
    SEARCH_TOKEN = ''
    CITY_KNOWLEDGE_FILE = ''
    TRAVEL_DATA_DIR = ''
    QWEATHER_API_HOST = ''
    QWEATHER_JWT = ''
    QWEATHER_API_KEY = ''
}
try {
    . "$PSScriptRoot/scripts/windows-bootstrap.ps1"
    Initialize-TravelEnvironment -Settings $StartupSettings -Configure:$Configure
    if ($Configure) {
        Write-Host '环境配置完成。请编辑根目录 .env，填写自己的 API 后，再双击一键启动.cmd。'
        exit 0
    }
    & "$PSScriptRoot/.venv/Scripts/python.exe" "$PSScriptRoot/scripts/windows_prepare.py" --check-config
    if ($LASTEXITCODE -ne 0) { throw 'API 尚未填写完整。请编辑根目录 .env；填写完成后再启动。' }
    & "$PSScriptRoot/scripts/service-control.ps1" -Action start -NoBrowser:$NoBrowser
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} catch {
    Write-Host ('启动失败：' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}