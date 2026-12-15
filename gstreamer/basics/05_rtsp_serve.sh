#!/bin/bash
# Serves RTSP from this board with gst-rtsp-server (CLI on Qualcomm IM SDK images, or python3-gi
# GstRtspServer on standard Ubuntu / IQ-series images), so the pull and push scripts have a camera
# and a server without any other machine. Stop with Ctrl-C.
#   play:    ./05_rtsp_serve.sh               live test pattern, encoded in hardware, at rtsp://<board>:8554/live
#            ./05_rtsp_serve.sh sample.mp4    the file at rtsp://<board>:8554/live (from the start for each client)
#   record:  ./05_rtsp_serve.sh --record [OUTPUT.ts=received.ts]
#            accepts publishing at rtsp://<board>:8555/live and writes what it receives to OUTPUT.ts
#   PORT=... changes the port. Run play and record in two terminals to use both.
#   you should see: `Serving rtsp://127.0.0.1:8554/live …`; it keeps running until Ctrl-C
. "$(dirname "$0")/profile.sh"

run_rtsp_py() {
  local mode="$1" port="$2" launch="$3"
  exec /usr/bin/python3 - "$mode" "$port" "$launch" << 'PY'
import signal, sys, gi
gi.require_version("Gst", "1.0")
gi.require_version("GstRtspServer", "1.0")
from gi.repository import GLib, Gst, GstRtspServer
Gst.init(None)
mode, port, launch = sys.argv[1], sys.argv[2], sys.argv[3]
server = GstRtspServer.RTSPServer()
server.set_address("0.0.0.0")
server.set_service(port)
factory = GstRtspServer.RTSPMediaFactory()
factory.set_launch(launch)
if mode == "record":
    factory.set_transport_mode(GstRtspServer.RTSPTransportMode.RECORD)
else:
    factory.set_shared(True)
server.get_mount_points().add_factory("/live", factory)
server.attach(None)
loop = GLib.MainLoop()
signal.signal(signal.SIGINT, lambda *_: loop.quit())
signal.signal(signal.SIGTERM, lambda *_: loop.quit())
loop.run()
PY
}

if [ "${1:-}" = "--record" ]; then
  PORT=${PORT:-8555}; OUT=$(realpath -m "${2:-received.ts}")
  LAUNCH="( rtph264depay name=depay0 ! h264parse ! mpegtsmux ! filesink location=$OUT )"
  echo "Accepting publishing at rtsp://127.0.0.1:$PORT/live (from other machines: rtsp://<board-ip>:$PORT/live); writing $OUT"
  if command -v gst-rtsp-server >/dev/null; then
    exec gst-rtsp-server -a 0.0.0.0 -p "$PORT" -m /live -r "$LAUNCH"
  fi
  run_rtsp_py record "$PORT" "$LAUNCH"
fi

PORT=${PORT:-8554}; IN=${1:-}
if [ -n "$IN" ]; then
  SRC="filesrc location=$(realpath "$IN") ! qtdemux ! h264parse"
else
  SRC="videotestsrc is-live=true pattern=ball ! video/x-raw,format=NV12,width=1920,height=1080,framerate=30/1"
  SRC="$SRC ! $H264_ENC $(h264_enc_opts 4000000) ! h264parse"
fi
LAUNCH="( $SRC ! rtph264pay name=pay0 pt=96 config-interval=1 )"
echo "Serving rtsp://127.0.0.1:$PORT/live (from other machines: rtsp://<board-ip>:$PORT/live)"
if command -v gst-rtsp-server >/dev/null; then
  exec gst-rtsp-server -a 0.0.0.0 -p "$PORT" -m /live "$LAUNCH"
fi
run_rtsp_py play "$PORT" "$LAUNCH"
