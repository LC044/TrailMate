# ==============================================================================
# TrailMate Agent 2.0 本地离线模型一键准备脚本
# 1. 拉取 Ollama 本地统一多模态大模型 (默认 qwen3.5:9b，轻薄迷你主机可设 $env:OLLAMA_MODEL="qwen3.5:4b")
# 2. 安装 Python 后端与实车音视频/语音推理依赖
# 3. 下载 sherpa-onnx 全套车规离线语音模型 (SenseVoice + Kokoro v1.0 + Silero/TEN-VAD + GTCRN 降噪 + 3D-Speaker 声纹)
# ==============================================================================

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $PSScriptRoot
$ModelsDir = Join-Path $RootDir "data\models"
New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null

$TargetOllamaModel = if ($env:OLLAMA_MODEL) { $env:OLLAMA_MODEL } else { "qwen3.5:9b" }

Write-Host "=== [1/3] 检查并拉取 Ollama 本地统一多模态模型 ($TargetOllamaModel) ===" -ForegroundColor Cyan
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    $ollamaListening = Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue
    if (-not $ollamaListening) {
        Start-Process -FilePath (Get-Command ollama).Source -ArgumentList "serve" -WindowStyle Hidden
        Start-Sleep -Seconds 2
    }
    ollama pull $TargetOllamaModel
} else {
    Write-Host "[提示] 未检测到 ollama 命令，请先从 https://ollama.com 安装 Ollama 并执行: ollama pull $TargetOllamaModel" -ForegroundColor Yellow
}

Write-Host "=== [2/3] 安装后端与实车音视频推理依赖 ===" -ForegroundColor Cyan
Push-Location (Join-Path $RootDir "backend")
uv sync --extra hardware --extra dev
Pop-Location

Write-Host "=== [3/3] 下载 sherpa-onnx 离线语音识别、合成、降噪与声纹模型 ===" -ForegroundColor Cyan

# 1. SenseVoice-Small 多语种离线极速 ASR
$AsrTarget = Join-Path $ModelsDir "sherpa-onnx-sense-voice-zh-en-ja-ko-yue"
if (-not (Test-Path (Join-Path $AsrTarget "tokens.txt"))) {
    $AsrArchive = Join-Path $ModelsDir "sense-voice.tar.bz2"
    $AsrUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2"
    Write-Host "Downloading SenseVoice ASR model..."
    curl.exe -L --fail --retry 3 -o $AsrArchive $AsrUrl
    tar.exe -xjf $AsrArchive -C $ModelsDir
    if (Test-Path (Join-Path $ModelsDir "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17")) {
        Rename-Item (Join-Path $ModelsDir "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17") "sherpa-onnx-sense-voice-zh-en-ja-ko-yue"
    }
    Remove-Item $AsrArchive -Force -ErrorAction SilentlyContinue
}

# 2. Kokoro v1.0 中英多音色离线拟真神经 TTS
$KokoroTarget = Join-Path $ModelsDir "kokoro-multi-lang-v1_0"
if (-not (Test-Path (Join-Path $KokoroTarget "model.onnx"))) {
    $KokoroArchive = Join-Path $ModelsDir "kokoro-multi-lang-v1_0.tar.bz2"
    $KokoroUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2"
    Write-Host "Downloading Kokoro v1.0 Multi-Lang Offline TTS model..."
    curl.exe -L --fail --retry 3 -o $KokoroArchive $KokoroUrl
    tar.exe -xjf $KokoroArchive -C $ModelsDir
    Remove-Item $KokoroArchive -Force -ErrorAction SilentlyContinue
}

# 3. sherpa-onnx 中英双语开放词汇语音唤醒模型 (Zipformer KWS 3M, 支持免重训任意自定义中英唤醒词)
$KwsTarget = Join-Path $ModelsDir "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
if (-not (Test-Path (Join-Path $KwsTarget "tokens.txt"))) {
    $KwsArchive = Join-Path $ModelsDir "kws-zh-en.tar.bz2"
    $KwsUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2"
    Write-Host "Downloading sherpa-onnx Bilingual KWS Wake-Word model..."
    curl.exe -L --fail --retry 3 -o $KwsArchive $KwsUrl
    tar.exe -xjf $KwsArchive -C $ModelsDir
    Remove-Item $KwsArchive -Force -ErrorAction SilentlyContinue
}

# 4. Silero-VAD / TEN-VAD / GTCRN 语音降噪 / 3D-Speaker 声纹核验单文件 ONNX 模型
$SingleOnnxAssets = @(
    @{
        File = "silero_vad.onnx"
        Url  = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
    },
    @{
        File = "ten-vad.onnx"
        Url  = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/ten-vad.onnx"
    },
    @{
        File = "gtcrn_simple.onnx"
        Url  = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/gtcrn_simple.onnx"
    },
    @{
        File = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
        Url  = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
    }
)

foreach ($asset in $SingleOnnxAssets) {
    $dest = Join-Path $ModelsDir $asset.File
    if (-not (Test-Path $dest)) {
        Write-Host "Downloading $($asset.File)..."
        curl.exe -L --fail --retry 3 -o $dest $asset.Url
    }
}

Write-Host "=== 全部车载离线模型准备完毕！无人区 100% 断网可运行 ===" -ForegroundColor Green
