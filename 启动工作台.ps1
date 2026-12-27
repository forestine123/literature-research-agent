[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$Status,
    [switch]$Follow,
    [switch]$Reinstall
)

$ErrorActionPreference = 'Stop'
if ($Follow) { $Status = $true }
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

function Write-WorkbenchStep([string]$Message) {
    Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Message) -ForegroundColor Cyan
}

function Get-WorkbenchHealth([string]$Address) {
    $request = [System.Net.WebRequest]::Create("$Address/api/health")
    $request.Proxy = $null
    $request.Timeout = 1500
    $request.AllowAutoRedirect = $false
    try {
        $response = $request.GetResponse()
        try {
            $reader = [System.IO.StreamReader]::new($response.GetResponseStream(), [System.Text.Encoding]::UTF8)
            try { return ($reader.ReadToEnd() | ConvertFrom-Json) } finally { $reader.Dispose() }
        } finally { $response.Dispose() }
    } catch { return $null }
}

Push-Location -LiteralPath $PSScriptRoot
$oldEncoding = $env:PYTHONUTF8
try {
    $env:PYTHONUTF8 = '1'
    $port = if ($env:LITRESEARCH_PORT) { [int]$env:LITRESEARCH_PORT } else { 8765 }
    if ($port -lt 1 -or $port -gt 65535) { throw 'LITRESEARCH_PORT 必须在 1 到 65535 之间' }
    $url = "http://127.0.0.1:$port"
    $data = if ($env:LITRESEARCH_DATA) { $env:LITRESEARCH_DATA } else { 'data' }
    $data = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($data)
    $log = Join-Path $data 'logs\workbench.log'
    Write-Host ''
    Write-Host "知序 · 文献调研工作台    $url" -ForegroundColor Green
    Write-Host "数据目录    $data"
    Write-Host "运行日志    $log"
    $listening = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        Where-Object { $_.Port -eq $port -and $_.Address.ToString() -in @('127.0.0.1','0.0.0.0','::') }
    if ($listening) {
        $health = Get-WorkbenchHealth $url
        if (-not $health.ok -or $health.service -ne 'litresearch') {
            throw "端口 $port 已占用，未启动第二个服务。请检查原窗口，或设置 LITRESEARCH_PORT。"
        }
        Write-WorkbenchStep "已运行    调研 $($health.running_tasks) 个    对话 $($health.running_chats) 个"
        if ($Reinstall) { throw '更新前请先在原窗口按 Ctrl+C 停止服务。' }
        if (-not $Status -and -not $NoBrowser) {
            Start-Process -FilePath $url
        }
        if (-not $Status) { Write-Host '已复用现有服务。更新代码后，请先在原窗口按 Ctrl+C，再重新启动。' }
    } elseif ($Status) {
        Write-WorkbenchStep '工作台未运行'
    }
    if ($Status) {
        if ($Follow -and $listening -and (Test-Path -LiteralPath $log)) {
            Write-Host '正在查看实时日志。按 Ctrl+C 退出查看，工作台会继续运行。'
            Get-Content -LiteralPath $log -Encoding UTF8 -Tail 20 -Wait
        } elseif (Test-Path -LiteralPath $log) {
            Get-Content -LiteralPath $log -Encoding UTF8 -Tail 15
        }
        return
    }
    if ($listening) { return }
    foreach ($command in @('uv.exe','node.exe','npm.cmd')) {
        if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
            throw "找不到 $command，请安装 uv 和 Node.js 并重新打开 PowerShell。"
        }
    }
    Write-WorkbenchStep '[1/4] 核对 Python 环境'
    & uv.exe sync --locked
    if ($LASTEXITCODE -ne 0) { throw 'Python 依赖安装失败，请检查上方 uv 输出' }
    Push-Location -LiteralPath (Join-Path $PSScriptRoot 'frontend')
    try {
        $digest = [System.Security.Cryptography.SHA256]::Create()
        try {
            $hashes = foreach ($name in @('package.json','package-lock.json')) {
                $bytes = [System.IO.File]::ReadAllBytes((Join-Path $PSScriptRoot "frontend\$name"))
                [System.BitConverter]::ToString($digest.ComputeHash($bytes)).Replace('-', '')
            }
        } finally { $digest.Dispose() }
        $fingerprint = ($hashes -join '-') + (& node.exe --version)
        $marker = 'node_modules\.litresearch-deps'
        $ready = (Test-Path -LiteralPath $marker) -and (Test-Path -LiteralPath 'node_modules\.bin\vue-tsc.cmd') -and (Test-Path -LiteralPath 'node_modules\.bin\vite.cmd')
        if ($Reinstall -or -not $ready -or ((Get-Content -LiteralPath $marker -Raw -Encoding UTF8).Trim() -ne $fingerprint)) {
            Write-WorkbenchStep '[2/4] 按锁文件安装前端依赖'
            & npm.cmd ci --prefer-offline --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败，请检查上方 npm 输出' }
            Set-Content -LiteralPath $marker -Value $fingerprint -Encoding UTF8
        } else { Write-WorkbenchStep '[2/4] 前端依赖已就绪' }
        Write-WorkbenchStep '[3/4] 检查类型并构建最新页面'
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw '前端构建失败。依赖损坏可使用 -Reinstall 重装。' }
    } finally { Pop-Location }
    Write-WorkbenchStep '[4/4] 启动服务，等待健康检查'
    $arguments = @('run','--no-sync','litresearch-web')
    if (-not $NoBrowser) { $arguments += '--open-browser' }
    & uv.exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "工作台退出，退出码 $LASTEXITCODE。请查看上方日志。" }
} finally {
    $env:PYTHONUTF8 = $oldEncoding
    Pop-Location
}
