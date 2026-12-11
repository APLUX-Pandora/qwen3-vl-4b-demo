#!/usr/bin/env bash
# Start the Qwen3-VL-4B GStreamer Streaming VLM Web Demo (Periodic 1-4 streams + YOLO Trigger mode).
# Usage:
#   bash demo/gstreamer/run.sh --model /path/to/Qwen3-VL-4B --port 8081 --rtsp-port 8554
# Optional YOLO Trigger mode (YOLOv5s w8a8 from APLUX-Pandora/YOLOv5):
#   YOLO_ROOT=/path/to/yolov5 bash demo/gstreamer/run.sh --model /path/to/Qwen3-VL-4B --port 8081 --rtsp-port 8554
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=../../gstreamer/setup_env.sh
source "${REPO_ROOT}/gstreamer/setup_env.sh"

# Append YOLOv5 plugins AFTER VLM plugins so pandoraoverlay v1.4.0 (boxes + UTF-8 subtitles) always takes precedence.
if [[ -n "${YOLO_ROOT:-}" && -d "${YOLO_ROOT}" ]]; then
    if [[ -d "${YOLO_ROOT}/gstreamer/plugins" ]]; then
        export GST_PLUGIN_PATH="${GST_PLUGIN_PATH}:${YOLO_ROOT}/gstreamer/plugins"
    fi
    if [[ -d "${YOLO_ROOT}/sdk/lib" ]]; then
        export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}:${YOLO_ROOT}/sdk/lib"
    fi
    if [[ -z "${PANDORA_YOLO_MODEL:-}" && -d "${YOLO_ROOT}/models/yolov5s" ]]; then
        export PANDORA_YOLO_MODEL="${YOLO_ROOT}/models/yolov5s"
    fi
fi

exec /usr/bin/python3 "${SCRIPT_DIR}/server.py" "$@"
