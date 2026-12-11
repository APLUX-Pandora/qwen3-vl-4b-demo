#!/bin/bash
# Decodes, scales and re-encodes a video: a new resolution and bit rate, all in hardware.
#   filesrc -> qtdemux -> h264parse -> decoder -> converter (scale) -> encoder -> mp4
#   usage: ./04_transcode.sh [INPUT.mp4=sample.mp4] [OUTPUT.mp4=transcoded.mp4] [WIDTH=1280] [HEIGHT=720] [BITRATE=2000000]
#   you should see: `Wrote transcoded.mp4 (1280x720, 2000000 bit/s)`
. "$(dirname "$0")/profile.sh"
IN=${1:-sample.mp4}; OUT=${2:-transcoded.mp4}; W=${3:-1280}; H=${4:-720}; BR=${5:-2000000}
gst-launch-1.0 -e \
  filesrc location="$IN" ! qtdemux ! h264parse ! "$H264_DEC" ! "$HW_CAPS" \
  ! "$CONVERTER" $CONVERTER_OPTS ! "$HW_CAPS,width=$W,height=$H" \
  ! "$H264_ENC" control-rate=constant target-bitrate="$BR" ! h264parse ! mp4mux ! filesink location="$OUT" \
  && echo "Wrote $OUT (${W}x${H}, $BR bit/s)"
