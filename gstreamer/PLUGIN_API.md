# `pandoraqwen3vl` Plugin API Reference

## 1. Element & Pads

- **Element factory**: `pandoraqwen3vl` (`libgstpandoraqwen3vl.so`)
- **Overlay companion**: `pandoraoverlay` (`libgstpandoraoverlay.so`, `pandora-gstreamer` v1.4.0+)
- **Sink / Src pads**: Request `sink_%u` paired with Sometimes `src_%u`
- **Caps**: `video/x-raw(memory:GBM), format=(string)NV12; video/x-raw, format=(string){ NV12, RGB, BGR }`
- **Hardware NV12 Fast Path**: Connects directly after `qtic2vdec` with zero software FFmpeg decode. Do **not** insert `videoconvert ! video/x-raw,format=RGB` before `pandoraqwen3vl`.
- **Overlay Metadata**: Attaches `GstVideoRegionOfInterestMeta` with `PandoraVlmText` structure directly onto passing NV12 frames for `pandoraoverlay`.

## 2. Properties (`gst-inspect-1.0 pandoraqwen3vl`)

### Core & Trigger Properties

| Property | Type | Default | Range / Values | Effective | Description |
| --- | --- | --- | --- | --- | --- |
| `model` | string | `""` | Path | Launch | Model directory path |
| `max-concurrency` | uint | `2` | `1–8` | Launch | Concurrent KV slots shared across streams |
| `performance-mode` | string | `"burst"` | `burst` / `sustained_high_performance` / `high_performance` / `balanced` / `low_balanced` / `high_power_saver` / `power_saver` / `low_power_saver` / `extreme_power_saver` / `system_settings` | Launch | QNN NPU performance profile |
| `priority` | string | `"normal"` | `low` / `normal` / `normal_high` / `high` | Launch | QNN NPU priority |
| `device-id` | uint | `0` | `0+` | Launch | Target NPU device ID (`0` by default; `0` or `1` on dual-NPU QCS9075/IQ9) |
| `async-init` | boolean | `true` | `true`/`false` | Launch | Enable Genie async context initialization |
| `trigger-mode` | string | `"external"` | `external` / `periodic` / `both` | Live | Trigger source policy (`IDLE` runs 0% NPU) |
| `trigger-socket` | string | `""` | Unix socket path | Launch | Unix Domain Socket path for cross-process YOLO/app triggers |
| `interval-seconds` | double | `10.0` | `0.5–3600` | Live | Periodic trigger interval when `trigger-mode` is `periodic` or `both` |
| `window-seconds` | double | `5.0` | `0.2–60` | Live | Capture window duration after trigger (`[T0, T0 + window]`) |
| `pre-roll-seconds` | double | `0.0` | `0–60` | Live | Lookback RAM buffer before trigger (`[T0 - pre_roll, T0]`) |
| `cooldown-seconds` | double | `5.0` | `0–3600` | Live | Minimum interval between triggers on the same stream |
| `busy-policy` | string | `"drop"` | `drop` / `queue-latest` | Live | Behavior when a trigger arrives while stream is active |
| `prompt` | string | `"Describe what happens in this video concisely."` | UTF-8 | Live | Default user prompt for streams without a per-stream override |
| `system-prompt` | string | `""` | UTF-8 | Live | Optional system prompt |
| `max-new-tokens` | uint | `96` | `1–1024` | Live | Maximum generated tokens per trigger |
| `do-sample` | boolean | `true` | `true`/`false` | Live | Enable sampling (defaults to official Qwen3-VL-4B VL recommended profile; unlike the SDK/HTTP API which default to greedy when omitted) |
| `temperature` | double | `0.7` | `0.01–10.0` | Live | Sampling temperature when `do-sample=true` (`>0`; official VL recommended: `0.7`) |
| `top-p` | double | `0.8` | `0.01–1.0` | Live | Nucleus sampling `top-p` when `do-sample=true` (`>0`; official VL recommended: `0.8`) |
| `top-k` | int | `20` | `0–100000` | Live | Top-k sampling when `do-sample=true` (`0`=disabled; official VL recommended: `20`) |
| `repetition-penalty` | double | `1.0` | `0.01–10.0` | Live | Repetition penalty (`>0`; official VL recommended: `1.0`) |
| `presence-penalty` | double | `1.5` | `-2.0–2.0` | Live | Presence penalty in `[-2.0, 2.0]` to prevent repetition (official VL recommended: `1.5`) |
| `attach-meta` | boolean | `true` | `true`/`false` | Live | Deliver live subtitles to downstream `pandoraoverlay` |
| `post-messages` | boolean | `true` | `true`/`false` | Live | Post `pandora-vlm-delta` / `pandora-vlm-result` on `GstBus` |
| `text-ttl-seconds` | double | `15.0` | `0–3600` | Live | Seconds to keep finished subtitle on screen (`0`=forever) |
| `triggers-accepted` | uint64 | `0` | Read-only | Runtime | Count of accepted triggers |
| `triggers-dropped` | uint64 | `0` | Read-only | Runtime | Count of dropped triggers (busy / cooldown / no caps) |
| `completions` | uint64 | `0` | Read-only | Runtime | Count of completed VLM inferences |

### Model-Specific Properties

| Property | Type | Default | Range / Values | Effective | Description |
| --- | --- | --- | --- | --- | --- |
| `sample-fps` | double | `1.0` | `0.1–10.0` | Live | Frame sampling rate during capture window |
| `max-frames` | uint | `16` | `2–64` | Live | Hard cap on sampled frames per trigger window |
| `trigger-class-id` | int | `-1` | `-1–10000` | Live | Upstream `ObjectDetection` `class-id` that auto-triggers VLM (`-1`=disabled) |
| `trigger-min-score` | float | `0.4` | `0.0–1.0` | Live | Minimum detection score for ROI auto-trigger |
| `video-affinity` | string | `"default"` | CPU list or `"default"` | Launch | CPU cores for frame resize/conversion (e.g. `"2,3,4,5,6,7"`) |
| `qnn-dir` | string | `""` | Path | Launch | Optional QNN host library directory override |

## 3. Action Signals

- **`trigger(guint stream_id, gchararray prompt_override) -> gboolean`**
  Triggers inference on `stream_id`. Pass `""` to use the stream's configured prompt (or global `prompt`), or a non-empty UTF-8 string for a one-shot prompt override.
- **`set-stream-prompt(guint stream_id, gchararray prompt)`**
  Updates the persistent prompt for `stream_id` live without restarting the pipeline.

## 4. Unix Domain Socket Trigger Protocol (`trigger-socket`)

Send one newline-terminated UTF-8 JSON line (or `"0"` / `"all"`) to the Unix stream socket:

```json
{"stream": 0, "prompt": "请简洁描述画面中的人员动作。"}
```

Both `"stream"` and `"stream_id"` keys are accepted, as well as standard JSON `\uXXXX` escapes. Omitting `"stream"` (or setting `-1`) triggers all active streams.

## 5. `GstBus` Messages

- **`pandora-vlm-delta`** (emitted per streamed token chunk):
  `stream` (`uint`), `seq` (`uint64`), `delta` (`string`), `text` (`string` accumulated)
- **`pandora-vlm-result`** (emitted on completion):
  `stream` (`uint`), `seq` (`uint64`), `prompt` (`string`), `text` (`string`), `statistics` (`string` JSON containing `finish_ttft_ms`, `decode_tokens_per_second`, etc.)

## 6. `pandoraoverlay` Subtitle Properties (`v1.4.0+`)

| Property | Type | Default | Range | Description |
| --- | --- | --- | --- | --- |
| `draw-text` | boolean | `true` | — | Render `PandoraVlmText` / `pandora-vlm-text` subtitle bar |
| `text-position` | int | `0` | `0–1` | `0`=bottom bar, `1`=top bar |
| `font-size` | uint | `22` | `10–64` | Font size in points (supports Chinese & English via Pango/Cairo) |
| `max-text-lines` | uint | `3` | `1–8` | Maximum wrapped lines in the subtitle bar |
| `overlay-text` | string | `""` | UTF-8 | Optional explicit subtitle override |
| `overlay-state` | string | `""` | UTF-8 | Optional explicit state badge override |

