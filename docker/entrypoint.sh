#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="/app"
DATA_DIR="${ROOT_DIR}/data"
PORT="${TRAILMATE_PORT:-${COPILOT_PORT:-8000}}"
HTTPS_PORT="${TRAILMATE_HTTPS_PORT:-${COPILOT_HTTPS_PORT:-8443}}"
ENABLE_HTTPS="${ENABLE_HTTPS:-true}"
AUTO_DOWNLOAD_OFFLINE_MODELS="${AUTO_DOWNLOAD_OFFLINE_MODELS:-false}"

mkdir -p "${DATA_DIR}/certs" "${DATA_DIR}/models" "${DATA_DIR}/trips"

# 可选：启动时自动拉取 sherpa-onnx 全套离线语音模型
if [ "${AUTO_DOWNLOAD_OFFLINE_MODELS}" = "true" ]; then
    bash "${ROOT_DIR}/scripts/setup_local_models.sh" || echo "[提示] 离线模型自动下载部分失败，继续以在线/混合模式启动"
fi

CERT_PEM="${DATA_DIR}/certs/lan_cert.pem"
KEY_PEM="${DATA_DIR}/certs/lan_key.pem"

if [ "${ENABLE_HTTPS}" = "true" ]; then
    if [ ! -f "${CERT_PEM}" ] || [ ! -f "${KEY_PEM}" ]; then
        SAN_LIST="DNS:localhost,DNS:trailmate.local,IP:127.0.0.1"
        if [ -n "${HOST_LAN_IP:-}" ]; then
            SAN_LIST="${SAN_LIST},IP:${HOST_LAN_IP}"
        fi
        echo "[TrailMate] 生成局域网自签名 HTTPS 证书 (${SAN_LIST}) 以支持副驾平板无线麦克风与北斗 GPS..."
        openssl req -x509 -newkey rsa:2048 -nodes \
            -keyout "${KEY_PEM}" \
            -out "${CERT_PEM}" \
            -days 3650 \
            -subj "/CN=TrailMate-LAN" \
            -addext "subjectAltName=${SAN_LIST}" >/dev/null 2>&1
    fi
fi

cd "${ROOT_DIR}/backend"

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

if [ "${ENABLE_HTTPS}" = "true" ] && [ -f "${CERT_PEM}" ] && [ -f "${KEY_PEM}" ]; then
    DISPLAY_IP="${HOST_LAN_IP:-<NAS局域网IP>}"
    echo "=== TrailMate V4 容器主控已启动 ==="
    echo "  - HTTP 桌面/局域网访问 : http://${DISPLAY_IP}:${PORT}"
    echo "  - HTTPS 副驾平板全功能  : https://${DISPLAY_IP}:${HTTPS_PORT}/?autogps=1"
    exec /app/backend/.venv/bin/python -m app.serve --port "$PORT" --https-port "$HTTPS_PORT" --cert "$CERT_PEM" --key "$KEY_PEM"
else
    exec /app/backend/.venv/bin/python -m app.serve --port "$PORT"
fi
