#!/bin/bash
# Checks that this board can run the basics: GStreamer version, the elements and the RTSP server
# tool the scripts use, and the process file-descriptor limit.
#   usage: ./01_check_env.sh
#   you should see: every element `ok`, then `Ready.`
. "$(dirname "$0")/profile.sh"
missing=0
echo "System:    $(. /etc/os-release && echo "$PRETTY_NAME") $(uname -m)"
echo "GStreamer: $(gst-launch-1.0 --version 2>/dev/null | sed -n 's/^GStreamer //p')"
for e in "$H264_DEC" "$H264_ENC" "$JPEG_ENC" "$CONVERTER" "$COMPOSER" \
         qtdemux h264parse mp4mux videotestsrc rtspsrc rtph264depay rtspclientsink videorate multifilesink fpsdisplaysink; do
  if gst-inspect-1.0 "$e" > /dev/null 2>&1; then printf '  %-16s ok\n' "$e"; else printf '  %-16s MISSING\n' "$e"; missing=1; fi
done
if command -v gst-rtsp-server > /dev/null; then printf '  %-16s ok\n' gst-rtsp-server; else printf '  %-16s MISSING\n' gst-rtsp-server; missing=1; fi
echo "File descriptors: $(ulimit -n) (multi-stream scripts raise it to 65536)"
[ $missing = 0 ] && echo "Ready." || { echo "Some elements are missing; check the board image."; exit 1; }
