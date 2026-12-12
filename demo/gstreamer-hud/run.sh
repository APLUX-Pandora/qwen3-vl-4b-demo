#!/usr/bin/env bash
# Start the Qwen3-VL-4B GStreamer Live HUD Dashboard Web Demo.
# Usage:
#   bash demo/gstreamer-hud/run.sh --model models --port 8082 --rtsp-port 8554
set -euo pipefail

ulimit -n 65536 2>/dev/null || true

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=../../gstreamer/setup_env.sh
source "${REPO_ROOT}/gstreamer/setup_env.sh"

for _sp in "${REPO_ROOT}"/.venv/lib/python*/site-packages; do
    if [[ -d "${_sp}" ]]; then
        export PYTHONPATH="${_sp}${PYTHONPATH:+:${PYTHONPATH}}"
    fi
done
unset _sp

exec /usr/bin/python3 "${SCRIPT_DIR}/server.py" "$@"
