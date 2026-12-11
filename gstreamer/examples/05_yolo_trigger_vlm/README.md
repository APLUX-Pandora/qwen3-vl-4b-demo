# 05. Single-Process YOLOv5s (`w8a8`) -> Qwen3-VL-4B (`5.0s`) Trigger Example

Powered by the `pandora-runtime` process-wide QNN Broker, both `pandorayolov5` and `pandoraqwen3vl` run inside **one single GStreamer process** sharing a single QNN runtime — zero `shmsink`, zero IPC overhead, single video/RTSP pull, and **0% VLM NPU load while the scene is empty**:

```text
Single OS Process (Process-Wide QNN Broker — 1 hardware decode total)
  filesrc / rtspsrc -> h264parse -> qtic2vdec (NV12 GBM)
    -> pandorayolov5 (w8a8, class-id=0, attaches person boxes)
    -> pandoraqwen3vl (window=5.0s, IDLE=0% NPU, attaches live subtitles)
    -> pandoraoverlay (renders BOTH YOLO boxes AND VLM subtitles on the same frame) -> RTSP /live
```

## Run

```bash
# Combine both plugin & SDK library paths (both share the same libpandora_runtime.so.5)
source gstreamer/setup_env.sh
export GST_PLUGIN_PATH="${GST_PLUGIN_PATH}:/path/to/yolov5-demo/gstreamer/plugins"
export LD_LIBRARY_PATH="/path/to/yolov5-demo/sdk/lib:${LD_LIBRARY_PATH}"

/usr/bin/python3 gstreamer/examples/05_yolo_trigger_vlm/yolo_trigger_vlm.py \
  --video samples/videos/person_intermittent.mp4 \
  --yolo-model /path/to/yolov5-demo/models/yolov5s \
  --vlm-model models \
  --precision w8a8 \
  --window 5.0 \
  --rtsp-port 8554
# Open in VLC: rtsp://<board-ip>:8554/live
```
