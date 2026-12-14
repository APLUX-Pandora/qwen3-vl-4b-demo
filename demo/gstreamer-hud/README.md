# Qwen3-VL-4B GStreamer Live HUD Dashboard Web Demo

Standalone Web control panel that hardware-composites **1–8 live VLM video streams** (default 4; 3×2 grid for 5–6 streams, 3×3 grid for 7–8 streams) together with a **real-time Pandora Light performance HUD** (per-stream FPS / decode tok/s / TTFT, dynamic N-core CPU bar chart, system memory, Worker RSS, and live rolling sparklines) directly into a single `1920×1080 @ 25 fps` RTSP stream on the device.

## Start

From the repository root:

```bash
bash demo/gstreamer-hud/run.sh --model models --port 8082 --rtsp-port 8554
```

Then:
1. Open the lightweight Web control panel in your browser: `http://<board-ip>:8082` (defaults to **4 streams** and **English** HUD; supports live `EN / 中文` switching and live per-stream prompt updates).
2. Watch the full `1920×1080` dashboard stream in **VLC** or **ffplay** (zero browser video rendering):
   ```bash
   vlc rtsp://<board-ip>:8554/overview
   ffplay -rtsp_transport tcp rtsp://<board-ip>:8554/overview
   ```
3. Or record a lossless 25 fps MP4 directly off the board:
   ```bash
   ffmpeg -rtsp_transport tcp -i rtsp://<board-ip>:8554/overview -t 50 -c copy demo_hud.mp4
   ```

## Design Highlights

- **Independent from `demo/gstreamer/`**: Keeps the bare subtitled RTSP demo (`demo/gstreamer/`) clean while offering a dedicated big-screen / recording HUD dashboard here.
- **Pure `Pillow + numpy` NV12 HUD**: No OpenCV dependency. Right sidebar (`284×926`) and bottom bar (`1920×154`) are rendered on little CPU cores at 4 Hz smooth interpolation (from 2 Hz telemetry) with cached static card bases and mixed into `qtivcomposer (engine=fcv)` as native `NV12` pads.
- **SoC-agnostic**: Automatically detects the board SoC, logical CPU core count, core frequency clusters, and total RAM at runtime.
