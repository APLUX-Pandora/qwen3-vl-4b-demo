#!/bin/bash
# Saves one JPEG every few seconds from a video.
#   filesrc -> qtdemux -> h264parse -> decoder -> videorate (1 frame per INTERVAL s) -> JPEG encoder -> files
#   usage: ./09_snapshot.sh [INPUT.mp4=sample.mp4] [OUTPUT_DIR=snapshots] [INTERVAL_SECONDS=2]
#   you should see: `Wrote 5 images to snapshots/`
. "$(dirname "$0")/profile.sh"
IN=${1:-sample.mp4}; DIR=${2:-snapshots}; EVERY=${3:-2}
mkdir -p "$DIR"
gst-launch-1.0 -e \
  filesrc location="$IN" ! qtdemux ! h264parse ! "$H264_DEC" ! "$HW_CAPS" \
  ! videorate drop-only=true ! "video/x-raw(memory:GBM),framerate=1/$EVERY" \
  ! "$JPEG_ENC" ! multifilesink location="$DIR/frame-%05d.jpg" \
  && echo "Wrote $(ls "$DIR" | wc -l) images to $DIR/"
