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
    if (Get-Service -Name $svc -ErrorAction SilentlyContinue) {
        if (Test-Path -LiteralPath $nssm) {
            & $nssm stop $svc 2>$null | Out-Null
            Start-Sleep -Milliseconds 800
            & $nssm remove $svc confirm 2>$null | Out-Null
        } else {
            Stop-Service -Name $svc -Force -ErrorAction SilentlyContinue
            sc.exe delete $svc | Out-Null
        }
        Start-Sleep -Milliseconds 800
        Write-Host ''
        Write-Host '✔ 已停止并卸载系统服务：本地影院' -ForegroundColor Green
    } else {
        Write-Host ''
        Write-Host '系统服务「本地影院」未安装，无需卸载。' -ForegroundColor Yellow
    }

    # 清理残留的手动启动进程
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -match 'server\.py' } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
} catch {
    Write-Host ('卸载失败：' + $_.Exception.Message) -ForegroundColor Red
}

Write-Host ''
Read-Host '按回车键退出'