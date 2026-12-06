param([ValidateSet('start','stop','status')][string]$Action='start',[switch]$NoBrowser)
$ErrorActionPreference='Stop'
$projectRoot=Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$runtime=Join-Path $projectRoot 'backend/data/services'
$portable=Test-Path -LiteralPath (Join-Path $projectRoot '.runtime/portable')
$python=Join-Path $projectRoot '.venv/Scripts/python.exe'
$node='node'
if ($portable) {
    $python=Join-Path $projectRoot '.runtime/python/python.exe'
    $node=Join-Path $projectRoot '.runtime/node/node.exe'
}
$railwayEntry=Join-Path $projectRoot 'services/railway/node_modules/12306-mcp/build/index.js'
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
function Listener($port) { @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique) }
function Owned($process) {
    $line=[string]$process.CommandLine
    $exe=[string]$process.ExecutablePath
    return (($exe -eq $python.Replace('/','\') -and $line -match 'uvicorn\s+backend\.app\.main:app') -or ($line.Contains($railwayEntry.Replace('/','\')) -or $line.Contains($railwayEntry.Replace('\','/'))))
}
$operationLock=$null
try {
    $operationLock=[IO.File]::Open((Join-Path $runtime 'launcher.lock'),'OpenOrCreate','ReadWrite','None')
    if ($Action -eq 'stop') {
        $processes=@(Get-CimInstance Win32_Process)
        $ownedIds=@($processes | Where-Object { Owned $_ } | Select-Object -ExpandProperty ProcessId)
        do {
            $children=@($processes | Where-Object { $_.ParentProcessId -in $ownedIds -and $_.ProcessId -notin $ownedIds } | Select-Object -ExpandProperty ProcessId)
            $ownedIds+=$children
        } while ($children.Count)
        foreach ($servicePid in ($ownedIds | Select-Object -Unique)) { Stop-Process -Id $servicePid -Force -ErrorAction SilentlyContinue }
        Write-Host '衡行未来及铁路服务已关闭，记录和配置已保留。'
        exit 0
    }
    if ($Action -eq 'status') {
        foreach ($port in @(8000,12305)) { Write-Host ("Port {0}: {1}" -f $port,($(if (Listener $port) {'running'} else {'stopped'}))) }
        exit 0
    }
    foreach ($port in @(8000,12305)) {
        foreach ($servicePid in (Listener $port)) {
            if (-not (Owned (Get-CimInstance Win32_Process -Filter "ProcessId=$servicePid"))) { throw "端口 $port 被其他程序占用。" }
        }
    }
    if (-not (Test-Path -LiteralPath $python)) { throw '请先按照 README 安装后端依赖。' }
    if (-not (Test-Path -LiteralPath '.env')) { throw '请按 .env.example 配置 .env。' }
    if ($portable) {
        foreach ($component in @($node, $railwayEntry, (Join-Path $projectRoot 'dist/index.html'))) {
            if (-not (Test-Path -LiteralPath $component)) { throw '交付包缺少运行文件，请完整解压后再启动。' }
        }
        & $python -B -s (Join-Path $PSScriptRoot 'windows_prepare.py') --check-config
        if ($LASTEXITCODE -ne 0) { throw '请保存 .env 配置后重新启动。' }
    }
    if (-not $portable -and -not (Listener 8000)) {
        if (-not (Test-Path -LiteralPath 'node_modules')) { & npm.cmd ci; if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败。' } }
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw '前端构建失败。' }
    }
    if (-not (Listener 12305)) {
        if (-not (Test-Path -LiteralPath $railwayEntry)) {
            & npm.cmd ci --prefix services/railway --ignore-scripts
            if ($LASTEXITCODE -ne 0) { throw '铁路依赖安装失败。' }
        }
        & $node scripts/start-railway.mjs
        if ($LASTEXITCODE -ne 0) { throw '铁路启动失败，请查看上方提示或运行日志。' }
        $deadline=(Get-Date).AddSeconds(30)
        while (-not (Listener 12305)) {
            if ((Get-Date) -gt $deadline) { throw '铁路启动超时，请查看 backend/data/services/railway.stderr.log。' }
            Start-Sleep -Milliseconds 400
        }
    }
    if (-not (Listener 8000)) {
        Start-Process -FilePath $python -ArgumentList '-B','-s','-m','uvicorn','backend.app.main:app','--app-dir','.','--host','127.0.0.1','--port','8000' -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtime 'app.stdout.log') -RedirectStandardError (Join-Path $runtime 'app.stderr.log') | Out-Null
    }
    $deadline=(Get-Date).AddSeconds(60)
    do {
        try { $ready=(Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 2).status -eq 'ok' } catch { $ready=$false }
        if (-not $ready) { Start-Sleep -Milliseconds 500 }
    } until ($ready -or (Get-Date) -gt $deadline)
    if (-not $ready) { throw '网站启动超时，请查看 backend/data/services/app.stderr.log。' }
    Write-Host '衡行未来已启动：http://127.0.0.1:8000'
    if (-not $NoBrowser) {
        try { Start-Process 'http://127.0.0.1:8000' }
        catch { Write-Host '请在浏览器中手动打开 http://127.0.0.1:8000。' }
    }
} catch { Write-Host ('操作失败：'+$_.Exception.Message) -ForegroundColor Red; exit 1 }
finally { if ($operationLock) { $operationLock.Dispose() } }
