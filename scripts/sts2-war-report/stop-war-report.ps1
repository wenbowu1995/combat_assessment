# 停止 WarReport 的三个本地服务：8765 API、8077 自动后端、8078 手动后端。
# 只按本机监听端口找 PID 并结束进程树；不会动 MySQL84。
$ErrorActionPreference = 'SilentlyContinue'

$ports = @(8765, 8077, 8078)
$labels = @{ 8765 = 'WarReport 服务'; 8077 = '自动后端'; 8078 = '手动后端' }

function Test-LocalPort([int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $port)
        if ($task.Wait(300)) { return $client.Connected }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

$rows = & netstat.exe -ano 2>$null
$targets = @{}   # pid -> list of ports
foreach ($line in $rows) {
    $m = [regex]::Match([string]$line, '^\s*TCP\s+127\.0\.0\.1:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$')
    if ($m.Success) {
        $port = [int]$m.Groups[1].Value
        $procId = [int]$m.Groups[2].Value
        if (($ports -contains $port) -and ($procId -gt 0)) {
            if (-not $targets.ContainsKey($procId)) { $targets[$procId] = @() }
            $targets[$procId] += $port
        }
    }
}

if ($targets.Count -eq 0) {
    Write-Host '没有发现运行中的 WarReport 服务（8077 / 8078 / 8765 都未监听）。'
    Write-Host 'MySQL84 是独立的 Windows 服务，不受影响。'
    exit 0
}

foreach ($procId in @($targets.Keys)) {
    $portText = (($targets[$procId] | Sort-Object -Unique) | ForEach-Object { $labels[[int]$_] + ' ' + $_ }) -join '、'
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    $name = if ($proc) { $proc.ProcessName } else { '?' }
    Write-Host "停止 PID $procId（$name，$portText）..."
    & taskkill.exe /PID $procId /T /F 2>$null | Out-Null
    if (Get-Process -Id $procId -ErrorAction SilentlyContinue) {
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    }
}

Start-Sleep -Milliseconds 800

# 等最多 10 秒确认端口都释放
$deadline = (Get-Date).AddSeconds(10)
while ((Get-Date) -lt $deadline) {
    $still = @()
    foreach ($port in $ports) { if (Test-LocalPort $port) { $still += $port } }
    if ($still.Count -eq 0) { break }
    Start-Sleep -Milliseconds 500
}

$remain = @()
foreach ($port in $ports) { if (Test-LocalPort $port) { $remain += $port } }
if ($remain.Count -eq 0) {
    Write-Host '已全部停止：8077 / 8078 / 8765 不再监听。MySQL84 不受影响。'
    exit 0
} else {
    Write-Host ('仍有端口在监听：' + ($remain -join ', ') + '。可能被其他程序占用，或有残留进程。')
    exit 1
}
