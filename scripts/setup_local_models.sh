#!/usr/bin/env bash
# ==============================================================================
# TrailMate V4 Linux / Docker 离线语音模型一键拉取脚本
# 下载 sherpa-onnx 全套车规离线语音模型至 /app/data/models (或项目 ./data/models):
# - SenseVoice-Small 多语种离线极速 ASR
# - Kokoro v1.0 中英多音色离线拟真神经 TTS
# - Zipformer KWS 3M 中英双语开放词汇语音唤醒
# - Silero-VAD / TEN-VAD / GTCRN 降噪 / 3D-Speaker 声纹核验 ONNX
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
MODELS_DIR="${MODELS_DIR:-${ROOT_DIR}/data/models}"
mkdir -p "${MODELS_DIR}"

echo "=== [TrailMate] 准备离线语音模型目录: ${MODELS_DIR} ==="

# 1. SenseVoice-Small 多语种离线 ASR
ASR_TARGET="${MODELS_DIR}/sherpa-onnx-sense-voice-zh-en-ja-ko-yue"
if [ ! -f "${ASR_TARGET}/tokens.txt" ]; then
    echo "[1/4] 下载 SenseVoice ASR 离线识别模型..."
    ASR_ARCHIVE="${MODELS_DIR}/sense-voice.tar.bz2"
    curl -L --fail --retry 3 -o "${ASR_ARCHIVE}" \
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2"
    tar -xjf "${ASR_ARCHIVE}" -C "${MODELS_DIR}"
    if [ -d "${MODELS_DIR}/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17" ]; then
        rm -rf "${ASR_TARGET}"
        mv "${MODELS_DIR}/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17" "${ASR_TARGET}"
    fi
    rm -f "${ASR_ARCHIVE}"
fi

# 2. Kokoro v1.0 中英多音色离线 TTS
KOKORO_TARGET="${MODELS_DIR}/kokoro-multi-lang-v1_0"
if [ ! -f "${KOKORO_TARGET}/model.onnx" ]; then
    echo "[2/4] 下载 Kokoro v1.0 多音色离线 TTS 模型..."
    KOKORO_ARCHIVE="${MODELS_DIR}/kokoro-multi-lang-v1_0.tar.bz2"
    curl -L --fail --retry 3 -o "${KOKORO_ARCHIVE}" \
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2"
    tar -xjf "${KOKORO_ARCHIVE}" -C "${MODELS_DIR}"
    rm -f "${KOKORO_ARCHIVE}"
fi

# 3. Zipformer KWS 中英开放词汇唤醒
KWS_TARGET="${MODELS_DIR}/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
if [ ! -f "${KWS_TARGET}/tokens.txt" ]; then
    echo "[3/4] 下载 Zipformer KWS 语音唤醒模型..."
    KWS_ARCHIVE="${MODELS_DIR}/kws-zh-en.tar.bz2"
    curl -L --fail --retry 3 -o "${KWS_ARCHIVE}" \
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2"
    tar -xjf "${KWS_ARCHIVE}" -C "${MODELS_DIR}"
    rm -f "${KWS_ARCHIVE}"
fi

# 4. 单文件 ONNX (Silero-VAD / TEN-VAD / GTCRN / 3D-Speaker)
echo "[4/4] 检查 VAD / 降噪 / 声纹单文件 ONNX 模型..."
download_onnx() {
    local fname="$1"
    local url="$2"
    if [ ! -f "${MODELS_DIR}/${fname}" ]; then
        echo "  -> 下载 ${fname}..."
        curl -L --fail --retry 3 -o "${MODELS_DIR}/${fname}" "${url}"
    fi
}

download_onnx "silero_vad.onnx" \
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
download_onnx "ten-vad.onnx" \
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/ten-vad.onnx"
download_onnx "gtcrn_simple.onnx" \
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/gtcrn_simple.onnx"
download_onnx "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx" \
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"

echo "=== [TrailMate] 全部离线语音模型准备完毕 ==="
