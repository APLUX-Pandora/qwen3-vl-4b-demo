#!/bin/bash
# Decodes an H.264 mp4 with the hardware decoder as fast as possible and prints the decoding speed.
#   filesrc -> qtdemux -> h264parse -> H.264 decoder -> fakesink (frames are dropped, nothing is shown)
#   usage: ./03_decode_file.sh [INPUT.mp4=sample.mp4]
#   you should see: `Decoded 300 frames in … s: … frames per second, start-up included`
. "$(dirname "$0")/profile.sh"
IN=${1:-sample.mp4}
start=$(date +%s.%N)
# -v with a non-silent fakesink prints one "chain" line per decoded frame; count them.
frames=$(gst-launch-1.0 -v \
  filesrc location="$IN" ! qtdemux ! h264parse ! "$H264_DEC" ! "$HW_CAPS" \
  ! fakesink name=out silent=false sync=false 2> /dev/null | grep -c "out: last-message = chain")
end=$(date +%s.%N)
awk -v n="$frames" -v s="$start" -v e="$end" \
  'BEGIN { printf "Decoded %d frames in %.2f s: %.0f frames per second, start-up included\n", n, e - s, n / (e - s) }'
