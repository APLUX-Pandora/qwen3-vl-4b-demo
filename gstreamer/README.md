# Qwen3-VL-4B GStreamer Plugin (`pandoraqwen3vl`)

Trigger-driven, asynchronous, multi-stream VLM GStreamer element built on incremental KV prefill and `pandora-gstreamer`.

## Key Capabilities

- **Zero-blocking passthrough & 0% NPU load in `IDLE`**: Video streams pass through at full camera frame rate. When untriggered, `pandoraqwen3vl` performs **zero** ViT and **zero** LLM work.
- **Streaming Incremental ViT + KV Prefill**: Upon trigger, frames arriving during `[T0 - pre_roll, T0 + window_seconds]` are encoded and prefilled incrementally in the background to minimize post-window time-to-first-token.
- **Multi-Stream Concurrency (`max-concurrency >= 2`)**: A single `pandoraqwen3vl` instance shares one NPU model across multiple streams (`sink_%u` / `src_%u`) with independent prompts and interleaved token streaming.
- **Live UTF-8 Subtitle Rendering (`pandoraoverlay`)**: Renders multi-line Chinese/English subtitles and colored state badges (`IDLE` / `CAPTURING` / `GENERATING` / `DONE`) directly onto NV12 frames via cached Pango/Cairo.
- **Live Dynamic Control**: Switch per-stream prompts (`set-stream-prompt`) or trigger via GObject signal, Unix Domain Socket JSON (`trigger-socket`), custom `GstEvent`, periodic timer, or upstream ROI meta without restarting the pipeline.

## Pipeline Topology

```text
filesrc / rtspsrc -> h264parse -> ${H264_DEC} (qtic2vdec / v4l2h264dec) -> ${HW_CAPS} (NV12 GBM / DMA-BUF)
                                                   ▼
                                               pandoraqwen3vl (NV12 direct fast path, zero FFmpeg SW decode)
                                                   ▼
                                               pandoraoverlay (UTF-8 subtitles + state badge) -> sink / ${H264_ENC}
```

- **Hardware NV12 fast path (dual-stack auto-detected via `basics/profile.sh`)**: `pandoraqwen3vl` directly accepts Qualcomm IM SDK `qtic2vdec` (`video/x-raw(memory:GBM),format=NV12`) and mainline Linux V4L2 `v4l2h264dec` (`video/x-raw,format=NV12` with `GstDmabufMemory`), as well as system memory `NV12`/`RGB`/`BGR`. **Do NOT insert `videoconvert ! video/x-raw,format=RGB` before `pandoraqwen3vl`**, as that adds unnecessary CPU color-space conversion.

## Quick Start

```bash
source gstreamer/setup_env.sh
gst-inspect-1.0 pandoraqwen3vl
gst-inspect-1.0 pandoraoverlay

MODEL=models bash gstreamer/examples/01_quick_start.sh
# Then open in VLC or ffplay on your PC:
#   vlc rtsp://<board-ip>:8554/live
#   ffplay -rtsp_transport tcp rtsp://<board-ip>:8554/live
```

## Examples

| Example | Description |
| --- | --- |
| [`examples/01_quick_start.sh`](examples/01_quick_start.sh) | Single-stream periodic trigger with live `pandoraoverlay` subtitle rendering (`OUTPUT=rtsp`, `file`, or `fakesink`) |
| [`examples/02_multi_stream_concurrent.py`](examples/02_multi_stream_concurrent.py) | 2-way concurrent streams (`sink_0` English + `sink_1` Chinese) triggered simultaneously via signal & Unix Socket |
| [`examples/03_dynamic_prompt_trigger.py`](examples/03_dynamic_prompt_trigger.py) | Live prompt switching (`set-stream-prompt` + per-trigger JSON override) without pipeline restart |
| [`examples/04_read_results.py`](examples/04_read_results.py) | Reading `pandora-vlm-delta` streaming tokens and `pandora-vlm-result` JSON stats from `GstBus` |
| [`examples/05_yolo_trigger_vlm/`](examples/05_yolo_trigger_vlm/README.md) | Single-process `YOLO -> VLM` pipeline powered by the process-wide QNN Broker (`pandorayolov5` + `pandoraqwen3vl` + `pandoraoverlay`, zero `shmsink`/IPC) |
| [`examples/06_multi_stream_hud_rtsp.py`](examples/06_multi_stream_hud_rtsp.py) | Standalone 1–8 stream (default 4, default `en`, switchable `zh`) hardware-composited `1920×1080 @ 25 fps` NVR dashboard over RTSP (`rtsp://<board-ip>:8554/overview`) with live subtitles, per-stream tok/s & TTFT, dynamic N-core CPU bars, memory sparklines, and optional lossless `--record out.mp4` |

> **Note**: Python GStreamer examples use system `python3-gi`. Run examples `02`–`04` with `/usr/bin/python3` after `source gstreamer/setup_env.sh` (e.g., `/usr/bin/python3 gstreamer/examples/02_multi_stream_concurrent.py`). Example `06` supports both an activated `.venv` `python3` and `/usr/bin/python3`.

### Running Example 06 (Multi-Stream Live HUD RTSP)

```bash
source gstreamer/setup_env.sh
# Default: 4 bundled NVR clips, English HUD, TDMA staggered Sync Delay, 1920x1080@25fps RTSP
python3 gstreamer/examples/06_multi_stream_hud_rtsp.py

# Or 2 streams with Chinese HUD + direct lossless MP4 recording:
python3 gstreamer/examples/06_multi_stream_hud_rtsp.py --streams 2 --lang zh --record demo_hud.mp4

# Open on your PC:
#   vlc rtsp://<board-ip>:8554/overview
#   ffplay -rtsp_transport tcp rtsp://<board-ip>:8554/overview
```

## API Reference

See [`PLUGIN_API.md`](PLUGIN_API.md) for the complete property table, action signals, Unix Socket protocol, and Bus messages.

## Web Demos (`demo/gstreamer/` & `demo/gstreamer-hud/`)

- **Bare Subtitled RTSP Control Panel (`demo/gstreamer/`)**: Serves subtitled `/overview` and `/zoom` RTSP streams for VLC/ffplay with live prompt editing, manual/periodic/YOLO trigger, and segment history:
  ```bash
  bash demo/gstreamer/run.sh --model models --port 8081 --rtsp-port 8554
  ```
- **Live HUD Dashboard Web Demo (`demo/gstreamer-hud/`)**: Independent Web control panel (default 4 streams, live `EN / 中文` switch) that hardware-composites video + subtitles + real-time performance telemetry HUD directly into `rtsp://<board-ip>:8554/overview`:
  ```bash
  bash demo/gstreamer-hud/run.sh --model models --port 8082 --rtsp-port 8554
  ```

## Sample Videos (`samples/videos/`)

Four bundled 1280×720@25fps H.264 clips are included and shared across CLI examples and the Web Demo:

- `samples/videos/home_security_nvr.mp4` — Smart Home & Building NVR CCTV (40 s: delivery, front door, living room, server room)
- `samples/videos/retail_store_nvr.mp4` — Smart Retail NVR (40 s: convenience-store coolers, POS checkout, bag handoff)
- `samples/videos/store_aisle.mp4` — Retail store aisle from empty scene to customers entering and browsing shelves (45 s)
- `samples/videos/person_intermittent.mp4` — Intermittent person-entry clip for `YOLO -> VLM` trigger demonstrations (65 s)

## GStreamer Basics

For board hardware video pipelines without AI (auto-detecting QTI `qtic2vdec`/`qtic2venc`/`qtivcomposer` or mainline V4L2 `v4l2h264dec`/`v4l2h264enc`/`compositor` via `basics/profile.sh`), see [`basics/README.md`](basics/README.md).
