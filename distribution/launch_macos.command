#!/bin/bash
set -eu
umask 077
bundle_dir="$(cd "$(dirname "$0")" && pwd)"
export DEMO_DATA_DIR="${DEMO_DATA_DIR:-$HOME/Library/Application Support/ResearchAgentDemo/data}"
export NB_DEMO_PORT="${NB_DEMO_PORT:-8765}"

echo '科研 Agent 本地演示（仅监听 127.0.0.1）'
echo '问题及提取文字会发送给你配置的模型服务，请勿上传不愿共享的内容。'
if [ -z "${NB_API_KEY:-}" ] && [ -z "${OPENAI_API_KEY:-}" ]; then
  printf '请输入模型 API Key（输入不显示，不写入文件；直接回车则不配置）：'
  IFS= read -r -s NB_API_KEY || true
  printf '\n'
  export NB_API_KEY
fi
if [ -z "${NB_API_BASE:-}" ]; then
  printf '模型 API Base（回车使用 https://api.openai.com/v1）：'
  IFS= read -r NB_API_BASE || true
  export NB_API_BASE="${NB_API_BASE:-https://api.openai.com/v1}"
fi
if [ -z "${NB_MODEL:-}" ]; then
  printf '模型名称（回车使用 gpt-4o-mini）：'
  IFS= read -r NB_MODEL || true
  export NB_MODEL="${NB_MODEL:-gpt-4o-mini}"
fi
if [ -z "${TESSDATA_PREFIX:-}" ] && [ -d /opt/homebrew/share/tessdata ]; then
  export TESSDATA_PREFIX=/opt/homebrew/share/tessdata
fi
if [ -z "${TESSDATA_PREFIX:-}" ] || [ ! -f "$TESSDATA_PREFIX/eng.traineddata" ] || [ ! -f "$TESSDATA_PREFIX/chi_sim.traineddata" ]; then
  echo '提示：未发现中英文 OCR 语言包；扫描 PDF 和图片识别可能不可用。'
fi
echo "本机地址：http://127.0.0.1:$NB_DEMO_PORT/demo/"
echo '关闭此终端或按 Ctrl-C 可停止服务。'
if [ "${NB_DEMO_NO_BROWSER:-0}" != 1 ]; then
  (sleep 2; open "http://127.0.0.1:$NB_DEMO_PORT/demo/") &
fi
exec "$bundle_dir/agent-backend/agent-backend"
