# ==============================================================================
# TrailMate V4 一键启动脚本 (通用自驾 AI 具身数字人旅伴 · 车载主机自启 / 桌面一键体验)
# 启动后浏览器访问 http://127.0.0.1:8000 (副驾平板无线直连访问 https://<主机局域网IP>:8443)
# 仅启动本地 CosyVoice TTS 服务: .\start_trailmate.ps1 -TtsOnly [-TtsPort 9880]
# ==============================================================================

param(
    [switch]$TtsOnly,
    [switch]$SlowAgent,
    [int]$TtsPort = 9880,
    [string]$CosyV3RLDir = $env:COSY_V3_RL_DIR
)

$ErrorActionPreference = "Stop"
$RootDir = $PSScriptRoot
if ($CosyV3RLDir) {
    $CosyV3RLDir = (Resolve-Path -LiteralPath $CosyV3RLDir).Path
}

if ($TtsOnly) {
    $CosyPython = Join-Path $RootDir "data\models\cosyvoice_engine\.venv\Scripts\python.exe"
    $CosyScript = Join-Path $RootDir "scripts\cosyvoice_server.py"
    $CosyModel = Join-Path $RootDir "data\models\CosyVoice2-0.5B\cosyvoice2.yaml"
    $DefaultRL = Join-Path $RootDir "data\models\Fun-CosyVoice3-0.5B\llm.rl.pt"
    if (Test-Path -LiteralPath $DefaultRL) { $CosyModel = $DefaultRL }
    $ModelArgs = @()
    if ($CosyV3RLDir) {
        $CosyModel = Join-Path $CosyV3RLDir "llm.rl.pt"
        $ModelArgs = @("--model-dir", $CosyV3RLDir, "--rl")
    }
    $Missing = @($CosyPython, $CosyScript, $CosyModel) | Where-Object { -not (Test-Path -LiteralPath $_) }
    if ($Missing) {
        throw "缺少 CosyVoice 运行文件: $($Missing -join ', ')"
    }
    if (Get-NetTCPConnection -LocalPort $TtsPort -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "[提示] 端口 $TtsPort 已有服务在监听，CosyVoice TTS 可能已启动: http://127.0.0.1:$TtsPort/health" -ForegroundColor Yellow
        exit 0
    }
    Write-Host "[CosyVoice TTS] http://127.0.0.1:$TtsPort (首次加载模型与预热需等待片刻)" -ForegroundColor Green
    Set-Location -LiteralPath $RootDir
    & $CosyPython -u $CosyScript --port $TtsPort @ModelArgs
    exit $LASTEXITCODE
}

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
$previousCosyDir = $env:COSY_V3_RL_DIR
$previousAgentMode = $env:SLOW_AGENT_MODE
try {
    if ($SlowAgent) {
        if (-not (Test-Path -LiteralPath (Join-Path $RootDir "agent_worker\.venv\Scripts\python.exe"))) {
            Write-Host "[旅伴委托] 正在安装独立运行环境..." -ForegroundColor Cyan
            uv sync --directory (Join-Path $RootDir "agent_worker") --frozen --python 3.12
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "慢脑环境安装失败，座舱继续启动。"
            }
        }
        $env:SLOW_AGENT_MODE = "active"
    }
    if ($CosyV3RLDir) { $env:COSY_V3_RL_DIR = $CosyV3RLDir }
    uv @serveArgs
} finally {
    $env:COSY_V3_RL_DIR = $previousCosyDir
    $env:SLOW_AGENT_MODE = $previousAgentMode
    Pop-Location
}
