#!/bin/bash
# Encodes a test pattern with the hardware encoder into an H.264 mp4. The other scripts use it
# as their input, so no sample video needs to be downloaded.
#   videotestsrc -> NV12 1920x1080 30 fps -> H.264 encoder -> h264parse -> mp4mux -> file
#   usage: ./02_make_sample.sh [OUTPUT.mp4=sample.mp4] [SECONDS=10]
#   you should see: `Wrote sample.mp4`
. "$(dirname "$0")/profile.sh"
OUT=${1:-sample.mp4}; SECONDS_=${2:-10}
gst-launch-1.0 -e \
  videotestsrc pattern=ball num-buffers=$((SECONDS_ * 30)) \
  ! video/x-raw,format=NV12,width=1920,height=1080,framerate=30/1 \
  ! "$H264_ENC" control-rate=constant target-bitrate=6000000 ! h264parse ! mp4mux ! filesink location="$OUT" \
  && echo "Wrote $OUT"
