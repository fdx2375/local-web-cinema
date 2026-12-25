$ErrorActionPreference = 'Stop'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File', "`"$PSCommandPath`"")
    exit
}

$dir = $PSScriptRoot
$svc = 'LocalCinema'
$nssm = Join-Path $dir 'tools\nssm.exe'

try {
    $python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($cmd) { $python = $cmd.Source } else { throw '未找到 python.exe，请确认已安装 Python。' }
    }
    if (-not (Test-Path -LiteralPath $nssm)) { throw "未找到 $nssm" }

    $port = 8765
    try {
        $cfg = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $dir 'config.json') | ConvertFrom-Json
        if ($cfg.port) { $port = [int]$cfg.port }
        elseif ($cfg.'端口') { $port = [int]$cfg.'端口' }
    } catch {}

    # 如果已经装过同名的旧服务，先移除
    if (Get-Service -Name $svc -ErrorAction SilentlyContinue) {
        & $nssm stop $svc 2>$null | Out-Null
        Start-Sleep -Milliseconds 800
        & $nssm remove $svc confirm 2>$null | Out-Null
        Start-Sleep -Milliseconds 800
    }

    # 结束手动启动的 python server.py 进程，避免端口被占
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -match 'server\.py' } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 600

    New-Item -ItemType Directory -Force -Path (Join-Path $dir 'logs') | Out-Null

    & $nssm install $svc $python 'server.py --no-browser' | Out-Null
    & $nssm set $svc AppDirectory $dir | Out-Null
    & $nssm set $svc DisplayName '本地影院' | Out-Null
    & $nssm set $svc Description '本地影院：本地网页视频播放器' | Out-Null
    & $nssm set $svc Start SERVICE_AUTO_START | Out-Null
    & $nssm set $svc AppStdout (Join-Path $dir 'logs\server.log') | Out-Null
    & $nssm set $svc AppStderr (Join-Path $dir 'logs\server.log') | Out-Null
    & $nssm set $svc AppStdoutCreationDisposition 4 | Out-Null
    & $nssm set $svc AppStderrCreationDisposition 4 | Out-Null
    & $nssm start $svc | Out-Null

    $ok = $false
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/list" -UseBasicParsing -TimeoutSec 2
            if ($r.StatusCode -eq 200) { $ok = $true; break }
        } catch {}
    }

    Write-Host ''
    if ($ok) {
        Write-Host '✔ 已安装并启动系统服务：本地影院（开机自动启动）' -ForegroundColor Green
        Write-Host "  访问地址：http://127.0.0.1:$port/"
        Write-Host '  以后无需再点启动批处理，可在「服务」中查看/启停它。'
    } else {
        Write-Host '服务已注册，但暂时没有响应，请查看 logs\server.log' -ForegroundColor Yellow
    }
} catch {
    Write-Host ('安装失败：' + $_.Exception.Message) -ForegroundColor Red
}

Write-Host ''
Read-Host '按回车键退出'