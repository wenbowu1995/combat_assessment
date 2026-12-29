# WarReport 隐藏后台启动：8077 自动后端(8 workers)、8078 快速后端(16 workers)、8765 API。
# 启动后服务进程没有窗口，关闭启动用 CMD 窗口不会影响它们。
$ErrorActionPreference = 'Stop'

$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$app = Join-Path $root 'tools\spire-mentor\sts2-pycli'
$py = Join-Path $app '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "找不到 Python：$py" }

$logDir = Join-Path $root 'tmp\sts2-war-report\logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }

$envNames = @('PYTHONPATH', 'STS2_SERVE_SPA', 'STS2_RELOAD', 'STS2_HOST', 'STS2_PORT', 'SIMLAB_JOBS')
$saved = @{}
foreach ($n in $envNames) { $saved[$n] = [Environment]::GetEnvironmentVariable($n, 'Process') }

function Set-ProcEnv([string]$name, [string]$value) {
    [Environment]::SetEnvironmentVariable($name, $value, 'Process')
}

function Test-LocalPort([int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $port)
        if ($task.Wait(350)) { return $client.Connected }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Wait-LocalPort([int]$port, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-LocalPort $port) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

try {
    if (-not (Test-LocalPort 8077)) {
        Set-ProcEnv 'PYTHONPATH' (Join-Path $app 'python')
        Set-ProcEnv 'STS2_SERVE_SPA' '1'
        Set-ProcEnv 'STS2_RELOAD' '0'
        Set-ProcEnv 'STS2_HOST' '127.0.0.1'
        Set-ProcEnv 'STS2_PORT' '8077'
        Set-ProcEnv 'SIMLAB_JOBS' '8'
        $p = Start-Process -FilePath $py -ArgumentList @('-m', 'workbench') -WorkingDirectory $app `
            -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $logDir 'backend-8077.out.log') `
            -RedirectStandardError (Join-Path $logDir 'backend-8077.err.log')
        Write-Host "已启动自动后端 8077（8 workers，PID $($p.Id)）"
    } else {
        Write-Host '自动后端 8077 已在运行，跳过'
    }

    if (-not (Test-LocalPort 8078)) {
        Set-ProcEnv 'PYTHONPATH' (Join-Path $app 'python')
        Set-ProcEnv 'STS2_SERVE_SPA' '1'
        Set-ProcEnv 'STS2_RELOAD' '0'
        Set-ProcEnv 'STS2_HOST' '127.0.0.1'
        Set-ProcEnv 'STS2_PORT' '8078'
        Set-ProcEnv 'SIMLAB_JOBS' '16'
        $p = Start-Process -FilePath $py -ArgumentList @('-m', 'workbench') -WorkingDirectory $app `
            -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $logDir 'backend-8078.out.log') `
            -RedirectStandardError (Join-Path $logDir 'backend-8078.err.log')
        Write-Host "已启动快速后端 8078（16 workers，PID $($p.Id)）"
    } else {
        Write-Host '手动后端 8078 已在运行，跳过'
    }

    if (-not (Test-LocalPort 8765)) {
        $p = Start-Process -FilePath $py -ArgumentList @((Join-Path $PSScriptRoot 'war_server.py'), '8765') `
            -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $logDir 'war_server.out.log') `
            -RedirectStandardError (Join-Path $logDir 'war_server.err.log')
        Write-Host "已启动 WarReport 服务 8765（PID $($p.Id)）"
    } else {
        Write-Host 'WarReport 服务 8765 已在运行，跳过'
    }
} finally {
    foreach ($n in $envNames) {
        [Environment]::SetEnvironmentVariable($n, $saved[$n], 'Process')
    }
}

$ok = $true
foreach ($item in @(@(8077, '自动后端'), @(8078, '手动后端'), @(8765, 'WarReport 服务'))) {
    $port = [int]$item[0]
    $label = $item[1]
    if (Wait-LocalPort $port 45) {
        Write-Host "$label $port 已就绪"
    } else {
        Write-Host "启动失败：$label $port 未监听（看 $logDir 下的日志）"
        $ok = $false
    }
}

if ($ok) {
    Write-Host "全部就绪（后台隐藏运行，可以关闭本窗口）：8077 / 8078 / 8765"
    Write-Host "日志目录：$logDir"
    exit 0
} else {
    exit 1
}
