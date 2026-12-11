#!/bin/bash
# Decodes N copies of a video and mixes them into one grid, then encodes the grid:
# 4 streams -> 2x2 at 1920x1080, 16 streams -> 4x4 at 3840x2160.
#   N x (filesrc -> qtdemux -> h264parse -> decoder) -> composer -> encoder -> mp4
#   usage: ./08_mosaic.sh [N=4|16] [INPUT.mp4=sample.mp4] [OUTPUT.mp4=mosaic.mp4]
#   you should see: `Wrote mosaic.mp4 (2x2, 1920x1080)`, or `(4x4, 3840x2160)` for 16
. "$(dirname "$0")/profile.sh"
N=${1:-4}; IN=${2:-sample.mp4}; OUT=${3:-mosaic.mp4}
case $N in 4) G=2; W=1920; H=1080; BR=8000000 ;; 16) G=4; W=3840; H=2160; BR=16000000 ;; *) echo "N must be 4 or 16" >&2; exit 1 ;; esac
TW=$((W / G)); TH=$((H / G))
ulimit -n 65536   # each decoder opens many file descriptors
P="$COMPOSER name=mix background=0 $COMPOSER_OPTS"
for i in $(seq 0 $((N - 1))); do P="$P sink_$i::position=<$(( (i % G) * TW )),$(( (i / G) * TH ))> sink_$i::dimensions=<$TW,$TH>"; done
P="$P ! $HW_CAPS,width=$W,height=$H,framerate=30/1 ! $QUEUE"
P="$P ! $H264_ENC control-rate=constant target-bitrate=$BR ! h264parse ! mp4mux ! filesink location=$OUT"
for i in $(seq 0 $((N - 1))); do
  P="$P filesrc location=$IN ! qtdemux ! h264parse ! $H264_DEC ! $HW_CAPS ! $QUEUE ! mix.sink_$i"
done
gst-launch-1.0 -e $P && echo "Wrote $OUT (${G}x${G}, ${W}x${H})"
