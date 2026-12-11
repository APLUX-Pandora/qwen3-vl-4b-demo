#!/bin/bash
# Pulls an H.264 RTSP stream (an IP camera, or ./05_rtsp_serve.sh on this board), decodes it,
# re-encodes it and records it to mp4 for a number of seconds. Swap the encoder and mp4 for your
# own processing.
#   rtspsrc -> rtph264depay -> h264parse -> decoder -> encoder -> mp4
#   usage: ./06_rtsp_pull.sh [URL=rtsp://127.0.0.1:8554/live] [OUTPUT.mp4=pulled.mp4] [SECONDS=10]
#   you should see: `Wrote pulled.mp4`
. "$(dirname "$0")/profile.sh"
URL=${1:-rtsp://127.0.0.1:8554/live}; OUT=${2:-pulled.mp4}; SECONDS_=${3:-10}
# SIGINT makes gst-launch -e send end-of-stream, so the mp4 is finalized.
timeout -s INT "$SECONDS_" gst-launch-1.0 -e \
  rtspsrc location="$URL" protocols=tcp latency=200 ! rtph264depay ! h264parse ! "$H264_DEC" ! "$HW_CAPS" ! $QUEUE \
  ! "$H264_ENC" control-rate=constant target-bitrate=4000000 ! h264parse ! mp4mux ! filesink location="$OUT"
[ -s "$OUT" ] && echo "Wrote $OUT"
