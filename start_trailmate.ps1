# ==============================================================================
# TrailMate V4 一键启动脚本 (通用自驾 AI 具身数字人旅伴 · 车载主机自启 / 桌面一键体验)
# 启动后浏览器访问 http://127.0.0.1:8000 (副驾平板无线直连访问 https://<主机局域网IP>:8443)
# ==============================================================================

$ErrorActionPreference = "Stop"
$RootDir = $PSScriptRoot

$DistIndex = Join-Path $RootDir "frontend\dist\index.html"
$NeedBuild = -not (Test-Path $DistIndex)
if (-not $NeedBuild) {
    $DistTime = (Get-Item $DistIndex).LastWriteTime
    $LatestSrc = Get-ChildItem -Recurse -File (Join-Path $RootDir "frontend\src") | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($LatestSrc -and ($LatestSrc.LastWriteTime -gt $DistTime)) {
        $NeedBuild = $true
    }
}

if ($NeedBuild) {
    Write-Host "[初始化] 编译零外部 CDN 离线副驾 OLED 大屏前端..." -ForegroundColor Cyan
    Push-Location (Join-Path $RootDir "frontend")
    if (-not (Test-Path "node_modules")) { npm install }
    npm run build
    Pop-Location
}

if (-not $env:OLLAMA_MODELS -and (Test-Path "D:\ProgramData\ollama\manifests")) {
    $env:OLLAMA_MODELS = "D:\ProgramData\ollama"
}
$Port = if ($env:TRAILMATE_PORT) { [int]$env:TRAILMATE_PORT } elseif ($env:COPILOT_PORT) { [int]$env:COPILOT_PORT } else { 8000 }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "[提示] 端口 $Port 已被本机其他服务占用，自动切换至空闲端口 8090..." -ForegroundColor Yellow
    $Port = 8090
}

$HttpsPort = if ($env:TRAILMATE_HTTPS_PORT) { [int]$env:TRAILMATE_HTTPS_PORT } elseif ($env:COPILOT_HTTPS_PORT) { [int]$env:COPILOT_HTTPS_PORT } else { 8443 }
$CertPem = Join-Path $RootDir "data\certs\lan_cert.pem"
$KeyPem = Join-Path $RootDir "data\certs\lan_key.pem"

$serveArgs = @("run", "python", "-m", "app.serve", "--port", $Port)
Write-Host "TrailMate HTTP http://127.0.0.1:$Port" -ForegroundColor Green
if ((Test-Path $CertPem) -and (Test-Path $KeyPem) -and -not (Get-NetTCPConnection -LocalPort $HttpsPort -State Listen -ErrorAction SilentlyContinue)) {
    $serveArgs += @("--https-port", $HttpsPort, "--cert", $CertPem, "--key", $KeyPem)
    Write-Host "TrailMate HTTPS https://<LAN-IP>:$HttpsPort/?autogps=1" -ForegroundColor Cyan
}
Push-Location (Join-Path $RootDir "backend")
try {
    uv @serveArgs
} finally {
    Pop-Location
}
