# Qwen3-VL-4B GStreamer Web Demo

VLM-first Pandora Web UI and hardware-accelerated H.264 RTSP streaming demo for **Qwen3-VL-4B** on Qualcomm QCS8550/QCS8625.

## Two Built-In Modes

1. **Periodic (1–4 Streams — Overview + Dynamic Zoom RTSP)**
   - Freely add/remove **1 to 4 streams** (bundled zero-B-frame samples `home_security_nvr.mp4`, `retail_store_nvr.mp4`, `store_aisle.mp4`, `person_intermittent.mp4`, MP4 uploads, or `rtsp://` camera URLs), each with its own built-in **`[ EN | 中文 ]`** prompt toggle and scrollable all-rounds SSE transcript.
   - **Two crisp HD RTSP outputs** (`idr-interval=25` + instant late-join IDR lock):
     - `rtsp://<device-ip>:8554/overview` — hardware-composed HD grid (`8 Mbps`, or `/live` when running 1 stream)
     - `rtsp://<device-ip>:8554/zoom` — dynamically switchable full-screen 1080p stream (`6 Mbps`, click **Zoom** on any card)
   - **Model-Specific Video Preprocessing (`Frame Sampling`)**: configure `Window` (`5s / 8s / 10s`, default `8s`), `Sample FPS` (`0.5–3.0 fps`, default `1.5 fps`), `Max frames` (`4–24`, default `16`), and `Max tokens` (`64–192`) directly in the Web UI with a live frame & visual-token estimate.
   - **Frame-Exact PTS Subtitle Sync** (`Sync subtitles`, enabled by default): buffers compressed H.264 packets with concurrency-scaled delay `D = window + 3.0 + 2.0 * (K - 1)` and matches subtitles strictly to each decoded buffer's exact PTS at `pandoraoverlay.sink` (`ts <= pt < te`) with top-right `#N · XX.X fps` HUD.

2. **YOLO Trigger (1–4 Streams — Single-Process `YOLOv5s w8a8` + Qwen3-VL)**
   - Runs **`pandorayolov5` (`yolov5s w8a8`, person class)** and **`pandoraqwen3vl`** in **one single OS process** via `pandora-runtime` v1.2.0 QNN Broker.
   - Draws **both green YOLO person bounding boxes and streaming VLM subtitles + dual timestamps** (`pandoraoverlay draw-boxes=true draw-text=true`).
   - Defaults to `samples/videos/person_intermittent.mp4`: VLM sleeps at `IDLE` (0% NPU) when empty and wakes automatically whenever a person enters, with a real-time trigger timeline in each stream card.

## Quick Start

```bash
# Periodic 1–4 streams mode
bash demo/gstreamer/run.sh \
  --model /path/to/Qwen3-VL-4B \
  --port 8081 --rtsp-port 8554
```

### Enabling YOLO Trigger Mode (`YOLOv5s w8a8` via Pandora)

1. Get the Pandora YOLOv5 demo package (`APLUX-Pandora/YOLOv5`) and download the `yolov5s` **`w8a8`** model for your device (`qcs8550` / `qcs8625`) following its README (`models/yolov5s/<soc>/w8a8/yolov5s.bin.aidem`).
2. Start the Web Demo with `YOLO_ROOT` pointing to the unpacked YOLOv5 directory:

```bash
YOLO_ROOT=/path/to/yolov5-demo \
bash demo/gstreamer/run.sh \
  --model /path/to/Qwen3-VL-4B \
  --port 8081 --rtsp-port 8554
```

3. Open `http://<device-ip>:8081` in your browser, click **Start**, and open either RTSP URL in VLC or `ffplay`:
   - Multi-stream: `rtsp://<device-ip>:8554/overview` and `rtsp://<device-ip>:8554/zoom`
   - Single-stream: `rtsp://<device-ip>:8554/live`
