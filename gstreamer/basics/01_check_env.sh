#!/bin/bash
# Checks that this board can run the basics: GStreamer version, the elements and the RTSP server
# tool the scripts use, and the process file-descriptor limit.
#   usage: ./01_check_env.sh
#   you should see: every element `ok`, then `Ready.`
. "$(dirname "$0")/profile.sh"
missing=0
echo "System:    $(. /etc/os-release && echo "$PRETTY_NAME") $(uname -m)"
echo "GStreamer: $(gst-launch-1.0 --version 2>/dev/null | sed -n 's/^GStreamer //p') (stack=$BOARD_STACK)"
for e in "$H264_DEC" "$H264_ENC" "$JPEG_ENC" "$CONVERTER" "$COMPOSER" \
         qtdemux h264parse mp4mux videotestsrc rtspsrc rtph264depay rtspclientsink videorate multifilesink fpsdisplaysink; do
  if gst-inspect-1.0 "$e" > /dev/null 2>&1; then printf '  %-16s ok\n' "$e"; else printf '  %-16s MISSING\n' "$e"; missing=1; fi
done
if command -v gst-rtsp-server > /dev/null; then
  printf '  %-16s ok (cli)\n' gst-rtsp-server
elif /usr/bin/python3 -c 'import gi; gi.require_version("GstRtspServer","1.0"); from gi.repository import GstRtspServer' >/dev/null 2>&1; then
  printf '  %-16s ok (python3-gi)\n' gst-rtsp-server
else
  printf '  %-16s MISSING\n' gst-rtsp-server; missing=1
fi
echo "File descriptors: $(ulimit -n) (multi-stream scripts raise it to 65536)"
if [ $missing = 0 ]; then
  echo "Ready."
else
  echo "Some elements are missing; check the board image."
  if [ "$BOARD_STACK" = "v4l2" ]; then
    echo "On Ubuntu 24.04 (IQ series), install missing GStreamer packages with:"
    echo "  sudo apt-get update && sudo apt-get install -y gstreamer1.0-plugins-bad gstreamer1.0-rtsp gir1.2-gst-rtsp-server-1.0 gir1.2-gst-plugins-base-1.0"
  fi
  exit 1
fi
