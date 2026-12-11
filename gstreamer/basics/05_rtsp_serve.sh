#!/bin/bash
# Serves RTSP from this board with gst-rtsp-server (from the Qualcomm IM SDK tools), so the pull
# and push scripts have a camera and a server without any other machine. Stop with Ctrl-C.
#   play:    ./05_rtsp_serve.sh               live test pattern, encoded in hardware, at rtsp://<board>:8554/live
#            ./05_rtsp_serve.sh sample.mp4    the file at rtsp://<board>:8554/live (from the start for each client)
#   record:  ./05_rtsp_serve.sh --record [OUTPUT.ts=received.ts]
#            accepts publishing at rtsp://<board>:8555/live and writes what it receives to OUTPUT.ts
#   PORT=... changes the port. Run play and record in two terminals to use both.
#   you should see: `Serving rtsp://127.0.0.1:8554/live …`; it keeps running until Ctrl-C
. "$(dirname "$0")/profile.sh"
if [ "${1:-}" = "--record" ]; then
  PORT=${PORT:-8555}; OUT=$(realpath -m "${2:-received.ts}")
  echo "Accepting publishing at rtsp://127.0.0.1:$PORT/live (from other machines: rtsp://<board-ip>:$PORT/live); writing $OUT"
  exec gst-rtsp-server -a 0.0.0.0 -p "$PORT" -m /live -r \
    "( rtph264depay name=depay0 ! h264parse ! mpegtsmux ! filesink location=$OUT )"
fi
PORT=${PORT:-8554}; IN=${1:-}
if [ -n "$IN" ]; then
  SRC="filesrc location=$(realpath "$IN") ! qtdemux ! h264parse"
else
  SRC="videotestsrc is-live=true pattern=ball ! video/x-raw,format=NV12,width=1920,height=1080,framerate=30/1"
  SRC="$SRC ! $H264_ENC control-rate=constant target-bitrate=4000000 ! h264parse"
fi
echo "Serving rtsp://127.0.0.1:$PORT/live (from other machines: rtsp://<board-ip>:$PORT/live)"
exec gst-rtsp-server -a 0.0.0.0 -p "$PORT" -m /live "( $SRC ! rtph264pay name=pay0 pt=96 config-interval=1 )"
