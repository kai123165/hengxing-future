# Windows PowerShell 5.1 compatible. Keep UTF-8 with BOM.
function Get-CompatiblePython([string]$Candidate) {
    if (-not $Candidate -or -not (Test-Path -LiteralPath $Candidate)) { return $null }
    if ($Candidate -match '\\WindowsApps\\') { return $null }
    try {
        $result = & $Candidate -c "import sys,struct; print('ok' if (3,11)<=sys.version_info[:2]<(3,13) and struct.calcsize('P')==8 else 'no')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $result -eq 'ok') { return $Candidate }
    } catch {}
    return $null
}
function Get-CompatibleNode([string]$Candidate) {
    if (-not $Candidate -or -not (Test-Path -LiteralPath $Candidate)) { return $null }
    try {
        $version = & $Candidate --version 2>$null
        if ($LASTEXITCODE -eq 0 -and $version -match '^v(22|24)\.') {
            if (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $Candidate) 'npm.cmd')) { return $Candidate }
        }
    } catch {}
    return $null
}
function Get-TravelArtifact($Spec,[string]$Destination) {
    if (Test-Path -LiteralPath $Destination) {
        if ((Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash -eq $Spec.sha256) {
            Write-Host ('复用已校验的本地运行环境：'+$Spec.file)
            return
        }
    }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $oldProgress=$ProgressPreference
    try {
        $ProgressPreference='SilentlyContinue'
        foreach ($url in $Spec.urls) {
            Write-Host ('下载来源：'+([Uri]$url).Host)
            try {
                Invoke-WebRequest -Uri $url -OutFile $Destination -UseBasicParsing -TimeoutSec 60
                if ((Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash -ne $Spec.sha256) { throw '文件 SHA256 不匹配' }
                return
            } catch {
                Write-Host ('当前来源不可用，切换备用来源：'+$_.Exception.Message) -ForegroundColor Yellow
            }
        }
        throw '运行环境下载失败。请核对系统日期时间、网络和根证书；也可使用附带运行环境的启动包，避免首次联网下载。'
    } finally { $ProgressPreference=$oldProgress }
}
function Initialize-TravelEnvironment {
    param([System.Collections.IDictionary]$Settings,[switch]$Configure)
    $root = Split-Path -Parent $PSScriptRoot
    Set-Location -LiteralPath $root
    if (-not [Environment]::Is64BitOperatingSystem) { throw '需要 64 位 Windows。' }
    $runtime = Join-Path $root '.runtime'
    $stateDir = Join-Path $root 'backend/data/services'
    New-Item -ItemType Directory -Force -Path $runtime,$stateDir | Out-Null
    $lock = $null
    $oldSettings = [Environment]::GetEnvironmentVariable('TRAVEL_LAUNCH_SETTINGS','Process')
    try {
        try { $lock=[IO.File]::Open((Join-Path $stateDir 'bootstrap.lock'),'OpenOrCreate','ReadWrite','None') }
        catch { throw '另一启动窗口正在准备环境，请等待其完成。' }
        Write-Host '[1/4] 检查运行环境…'
        $python = Get-CompatiblePython (Join-Path $root '.venv/Scripts/python.exe')
        if (-not $python) { $python=Get-CompatiblePython (Join-Path $runtime 'python/python.exe') }
        foreach ($name in @('python.exe','python3.exe')) {
            if (-not $python) {
                $command=Get-Command $name -ErrorAction SilentlyContinue
                if ($command) { $python=Get-CompatiblePython $command.Source }
            }
        }
        if (-not $python) {
            foreach ($version in @('312','311')) {
                $candidate=Join-Path $env:LOCALAPPDATA ('Programs/Python/Python'+$version+'/python.exe')
                $python=Get-CompatiblePython $candidate
                if ($python) { break }
            }
        }
        if (-not $python) {
            foreach ($key in @('HKCU:\Software\Python\PythonCore','HKLM:\Software\Python\PythonCore','HKLM:\Software\WOW6432Node\Python\PythonCore')) {
                foreach ($entry in (Get-ChildItem -LiteralPath $key -ErrorAction SilentlyContinue)) {
                    $installKey=Get-Item -LiteralPath ($entry.PSPath+'\InstallPath') -ErrorAction SilentlyContinue
                    if ($installKey) {
                        $python=Get-CompatiblePython (Join-Path ([string]$installKey.GetValue('')) 'python.exe')
                        if ($python) { break }
                    }
                }
                if ($python) { break }
            }
        }
        $manifestPath=Join-Path $root 'scripts/runtime-manifest.json'
        $manifest=Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $python) {
            Write-Host '准备 Python 安装程序（仅当前用户，不修改 PATH）…'
            $installer=Join-Path $runtime $manifest.python.file
            Get-TravelArtifact $manifest.python $installer
            $target=Join-Path $runtime 'python'
            $arguments='/quiet InstallAllUsers=0 Include_launcher=0 Include_test=0 Include_doc=0 Include_pip=1 PrependPath=0 Shortcuts=0 TargetDir="'+$target+'"'
            $process=Start-Process -FilePath $installer -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
            if ($process.ExitCode -notin @(0,3010)) { throw ('Python 安装失败，退出码 '+$process.ExitCode) }
            $python=Get-CompatiblePython (Join-Path $target 'python.exe')
            if (-not $python) { throw 'Python 安装后不可用，请重试或安装 Python 3.11/3.12（64 位）。' }
        }
        $node=$null
        $command=Get-Command 'node.exe' -ErrorAction SilentlyContinue
        if ($command) { $node=Get-CompatibleNode $command.Source }
        if (-not $node -and (Test-Path -LiteralPath (Join-Path $runtime 'node'))) {
            foreach ($candidate in (Get-ChildItem -LiteralPath (Join-Path $runtime 'node') -Recurse -File | Where-Object { $_.Name -eq 'node.exe' })) {
                $node=Get-CompatibleNode $candidate.FullName
                if ($node) { break }
            }
        }
        if (-not $node) {
            Write-Host '准备 Node.js 便携运行环境…'
            $archive=Join-Path $runtime $manifest.node.file
            Get-TravelArtifact $manifest.node $archive
            $nodeDir=Join-Path $runtime 'node'
            Expand-Archive -LiteralPath $archive -DestinationPath $nodeDir -Force
            $node=Get-CompatibleNode (Join-Path $nodeDir ($manifest.node.file.Replace('.zip','')+'/node.exe'))
            if (-not $node) { throw 'Node.js 解压后不可用。' }
        }
        $env:PATH=(Split-Path -Parent $node)+';'+$env:PATH
        Write-Host '[2/4] 检查依赖、构建和本地配置…'
        $env:TRAVEL_LAUNCH_SETTINGS=ConvertTo-Json -InputObject $Settings -Compress
        $prepareArgs=@((Join-Path $root 'scripts/windows_prepare.py'))
        if ($Configure) { $prepareArgs+='--configure' }
        & $python @prepareArgs
        if ($LASTEXITCODE -ne 0) { throw '环境准备未完成。处理上方提示后再次双击即可继续。' }
    } finally {
        [Environment]::SetEnvironmentVariable('TRAVEL_LAUNCH_SETTINGS',$oldSettings,'Process')
        if ($lock) { $lock.Dispose() }
    }
}
