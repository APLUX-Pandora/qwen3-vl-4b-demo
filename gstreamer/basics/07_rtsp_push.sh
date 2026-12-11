#!/bin/bash
# Pushes H.264 video to an RTSP server that accepts publishing (RECORD): ./05_rtsp_serve.sh --record
# on this board, or a server such as MediaMTX.
# With an mp4, the file is sent as is, in real time. Without one, a live test pattern is
# encoded with the hardware encoder, standing in for a camera. Stop with Ctrl-C.
#   file:  filesrc -> qtdemux -> h264parse -> rtspclientsink
#   live:  videotestsrc (live) -> encoder -> h264parse -> rtspclientsink
#   usage: ./07_rtsp_push.sh [URL=rtsp://127.0.0.1:8555/live] [INPUT.mp4]
#   you should see: `Publishing to rtsp://127.0.0.1:8555/live`; the --record side writes received.ts
. "$(dirname "$0")/profile.sh"
URL=${1:-rtsp://127.0.0.1:8555/live}; IN=${2:-}
if [ -n "$IN" ]; then
  SRC="filesrc location=$IN ! qtdemux ! h264parse"
else
  SRC="videotestsrc is-live=true pattern=ball ! video/x-raw,format=NV12,width=1920,height=1080,framerate=30/1"
  SRC="$SRC ! $H264_ENC control-rate=constant target-bitrate=4000000 ! h264parse"
fi
echo "Publishing to $URL"
gst-launch-1.0 -e $SRC ! rtspclientsink location="$URL" protocols=tcp
