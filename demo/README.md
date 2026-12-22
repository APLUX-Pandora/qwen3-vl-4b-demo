# Qwen3-VL-4B Web Demos

This repository provides **three independent, complementary Web Demos**:

| Web Demo | Directory | Purpose | Start Command |
| --- | --- | --- | --- |
| **OpenAI API & Chat Web UI** | `openai/` | Offline text, image, and uploaded video Q&A with multi-turn KV cache & `VIDEO_OPTIONS` controls | `sh openai/start.sh --backend pnpu --model-file models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu --mmproj-file models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu --port 7860` |
| **GStreamer Streaming VLM Web Demo** | `demo/gstreamer/` | Real-time 1–4 stream video understanding with TDMA staggered Sync Delay, bare subtitled RTSP output (`/overview`, `/zoom`, `/live`), live prompt editing, and manual/periodic/YOLO trigger | `bash demo/gstreamer/run.sh --model models --port 8081 --rtsp-port 8554` |
| **GStreamer Live HUD Dashboard Web Demo** | `demo/gstreamer-hud/` | Standalone 1–8 stream (default 4) big-screen / recording dashboard that hardware-composites video + subtitles + real-time telemetry HUD (per-stream FPS / tok/s / TTFT, dynamic N-core CPU bars, memory sparklines, live EN/ZH switch) directly into `1920×1080 @ 25 fps` RTSP (`/overview`) | `bash demo/gstreamer-hud/run.sh --model models --port 8082 --rtsp-port 8554` |

## GStreamer Streaming Web Demos (`demo/gstreamer/` & `demo/gstreamer-hud/`)

- **Zero browser video rendering**: Both GStreamer Web Demos encode video in hardware (`qtic2venc`, zero B-frames) and serve native RTSP (`rtsp://<board-ip>:8554/overview`) for VLC / ffplay viewing or direct `ffmpeg -c copy` recording.
- **Clean separation**: Use `demo/gstreamer/` when you want a bare subtitled video grid + `/zoom` stream; use `demo/gstreamer-hud/` when you want an all-in-one live telemetry dashboard baked into the RTSP output.
- **Live controls**: Switch between `Periodic` (continuous segmented understanding with TDMA staggering) and `External / Manual` (`IDLE` = 0% NPU load), edit per-stream prompts without restarting the stream, trigger immediately, and view timestamped segment history with `finish_ttft_ms` and decode speed.
