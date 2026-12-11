#!/usr/bin/env bash
# Source this file to add the Qwen3-VL-4B GStreamer plugins and SDK libraries to the environment:
#   source gstreamer/setup_env.sh

_PANDORA_GST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_PANDORA_REPO_ROOT="$(cd "${_PANDORA_GST_DIR}/.." && pwd)"
_PANDORA_SDK_LIB="${_PANDORA_REPO_ROOT}/sdk/lib"
_PANDORA_QNN_ROOT="${PANDORA_QNN_ROOT:-${_PANDORA_SDK_LIB}/qnn248}"

_PANDORA_RT_DIR=""
if command -v python3 >/dev/null 2>&1; then
    _PANDORA_RT_DIR="$(python3 -c 'import os, pandora_runtime; print(os.path.dirname(pandora_runtime.__file__))' 2>/dev/null || true)"
fi
if [ -z "${_PANDORA_RT_DIR}" ] && [ -x "${_PANDORA_REPO_ROOT}/.venv/bin/python3" ]; then
    _PANDORA_RT_DIR="$("${_PANDORA_REPO_ROOT}/.venv/bin/python3" -c 'import os, pandora_runtime; print(os.path.dirname(pandora_runtime.__file__))' 2>/dev/null || true)"
fi
if [ -z "${_PANDORA_RT_DIR}" ]; then
    for _PANDORA_RT_CAND in "${_PANDORA_REPO_ROOT}"/.venv/lib/python*/site-packages/pandora_runtime; do
        if [ -d "${_PANDORA_RT_CAND}" ]; then
            _PANDORA_RT_DIR="${_PANDORA_RT_CAND}"
            break
        fi
    done
    unset _PANDORA_RT_CAND
fi

export GST_PLUGIN_PATH="${_PANDORA_GST_DIR}/plugins${GST_PLUGIN_PATH:+:${GST_PLUGIN_PATH}}"
export LD_LIBRARY_PATH="${_PANDORA_SDK_LIB}${_PANDORA_RT_DIR:+:${_PANDORA_RT_DIR}}:${_PANDORA_QNN_ROOT}/host:/usr/local/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
export PANDORA_QNN_DIR="${PANDORA_QNN_DIR:-${_PANDORA_QNN_ROOT}/host}"

if [ -z "${ADSP_LIBRARY_PATH:-}" ]; then
    _SOC_ID=""
    [ -r /sys/devices/soc0/soc_id ] && _SOC_ID="$(cat /sys/devices/soc0/soc_id 2>/dev/null || true)"
    case "${_SOC_ID}" in
        603|676|519) _DSP_ARCH="v73" ;;
        675|702)     _DSP_ARCH="v75" ;;
        *)           _DSP_ARCH="v73" ;;
    esac
    if [ -d "${_PANDORA_QNN_ROOT}/dsp/${_DSP_ARCH}" ]; then
        export ADSP_LIBRARY_PATH="${_PANDORA_QNN_ROOT}/dsp/${_DSP_ARCH};/usr/lib/rfsa/adsp;/dsp"
    else
        export ADSP_LIBRARY_PATH="/usr/lib/rfsa/adsp;/dsp"
    fi
fi
