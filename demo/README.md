# Qwen3-VL-4B Web Demos

This repository provides **two independent, complementary Web Demos**:

| Web Demo | Directory | Purpose | Start Command |
| --- | --- | --- | --- |
| **OpenAI API & Chat Web UI** | `openai/` | Offline text, image, and uploaded video Q&A with multi-turn KV cache & `VIDEO_OPTIONS` controls | `sh openai/start.sh --model-dir models --port 7860` |
| **GStreamer Streaming VLM Web Demo** | `demo/gstreamer/` | Real-time 1–4 stream video understanding with TDMA staggered Sync Delay, subtitled RTSP output (`pandoraqwen3vl` + `pandoraoverlay`), live prompt editing, manual/periodic trigger, and VLC/ffplay viewing | `bash demo/gstreamer/run.sh --model models --port 8081 --rtsp-port 8554` |

## GStreamer Streaming Web Demo (`demo/gstreamer/`)

- **Zero browser video rendering**: The board encodes the subtitled video stream in hardware (`qtic2venc`) and serves RTSP (`rtsp://<board-ip>:8554/overview`, `/zoom`, or `/live`) for VLC / ffplay.
- **Default segment window**: `8.0 s` (live switchable across `[5, 8, 10]` s).
- **Live controls**: Switch between `Periodic` (continuous segmented understanding) and `External / Manual` (`IDLE` = 0% NPU load), edit per-stream prompts without restarting the stream, trigger immediately, and view timestamped segment history with `finish_ttft_ms` and decode speed.
