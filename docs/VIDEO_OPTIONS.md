# Video Preprocessing Options (`video_options`)

`pandora_qwen3_vl` uses the native C++ video preprocessing module to probe, plan, decode, and scale local MP4/MOV video files. The same `video_options` schema is accepted by:

- Python SDK: `model.generate(..., video_options={...})`, `model.generate_stream(...)`, `model.preprocess_video(path, video_options={...})`, `model.count_tokens(messages, video_options={...})`, and per-video content items `{"type": "video", "video": path, "video_options": {...}}`.
- OpenAI HTTP API (`pandora-openai >= 0.8.0`): `POST /v1/chat/completions` and `POST /v1/responses` (`video_options` request field or per-part override).
- Web UI: Video Preprocessing controls (rendered automatically from `capabilities.video_preprocessing`).

---

## 1. Parameters & Defaults (`mode = "frames"`)

| Key | Type | Default | Valid Range | Meaning |
| --- | --- | --- | --- | --- |
| `sampling` | `str` | `"fps"` | `"fps"`, `"uniform"`, `"keyframes"` | Frame selection policy across `[start_s, end_s]`. |
| `fps` | `float` | `1.0` | `(0, 30]` | Target sampling rate when `sampling="fps"`. Combining `fps` with `sampling="uniform"` raises `InputError`. |
| `max_frames` | `int` | `16` | `2 .. 64` | Hard upper cap on extracted frames (aligned up/down to temporal patch multiple `2`). |
| `min_frames` | `int` | `2` | `2 .. max_frames` | Lower bound on extracted frames (short clips are padded/repeated to at least `2` frames for `T=2` temporal patch). |
| `start_s` | `float \| None` | `None` | `>= 0.0` | Optional start timestamp in seconds (`None` = start of video `0.0`). |
| `end_s` | `float \| None` | `None` | `> start_s` | Optional end timestamp in seconds (`None` = full video duration). |

> **Strict validation**: Passing unsupported cross-mode keys (such as `target_canvases`, `group_size`, `images_per_group`, or `mode="codec"`) raises `UnsupportedFeatureError` (HTTP `400`). Out-of-range values or wrong types raise `InputError` (HTTP `400`).

---

## 2. How Short Videos vs. Long Videos Are Handled (Context Budget Protection)

Qwen3-VL-4B merges every **2 frames** into 1 temporal visual unit (`180`–`196` visual tokens per unit depending on aspect-ratio bucket: `1:1` 448×448 → `196`, `4:3`/`3:4` 512×384 / 384×512 → `192`, `16:9`/`9:16` 576×320 / 320×576 → `180`) inside an `8192`-token Multi-CL context window (`CL8192`):

- **Short videos** (e.g., `10 s` 16:9 clip at default `sampling="fps"`, `fps=1.0`, `max_frames=16`):
  - `10 s × 1.0 fps = 10 frames <= max_frames (16)` → extracts **10 frames** (`5` visual units = **`900`–`980` visual tokens**). No redundant oversampling.
- **Long videos** (e.g., `60 s`, `5 min`, or `10 min` at default `sampling="fps"`, `fps=1.0`, `max_frames=16`):
  - `duration × fps > max_frames` → the native video preprocessor **automatically switches to uniform downsampling across the full `[start_s, end_s]` span, capped strictly at `max_frames=16` frames** (`8` visual units = **`1,440`–`1,568` visual tokens**).
  - Even for a 10-minute video with default options, prompt tokens stay comfortably under `CL8192` (leaving **`> 6,500` tokens** for system prompt, multi-turn history, and assistant reply) and will **never** overflow the context window by default.
- **Inspecting fine-grained segments of long videos**:
  - Use `start_s` and `end_s` to zoom into a specific time window at higher frame rate, e.g. `{"sampling": "fps", "fps": 2.0, "max_frames": 16, "start_s": 120.0, "end_s": 128.0}`.
- **Explicit budget check before NPU execution**:
  - Call `model.count_tokens(messages, video_options=...)` (probe + plan only, zero pixel decode) to inspect exact `video_tokens`, `video_frames`, `input_tokens`, `context_usable_tokens`, and `fits`. If user-raised `max_frames` + conversation KV history exceeds `context_usable_tokens`, the SDK rejects it upfront before running ViT/NPU.

---

## 3. Sampling Modes Explained

- **`"fps"` (default)**: Sample at `fps` frames/sec; if the planned count exceeds `max_frames`, uniformly downsample across `[start_s, end_s]` to `max_frames`. Best general-purpose default.
- **`"uniform"`**: Always distribute `max_frames` evenly from `start_s` to `end_s`, regardless of duration. Best when you want fixed compute/token budget on every clip.
- **`"keyframes"`**: Prefer IDR/keyframes across `[start_s, end_s]` (capped at `max_frames`) for fastest GOP-seek decoding on long surveillance/recorded footage.

---

## 4. CPU Affinity Tuning for Concurrent Video (`pandora-runtime >= 1.1.0`)

By default (`Runtime()` with `video_affinity=None`), video decoding and host preprocessing inherit the model's `affinity` CPUs. On multi-core SoCs running concurrent video streams (`max_concurrency >= 2`), you can isolate or widen video decoding cores without affecting NPU worker affinity:

```python
from pandora_qwen3_vl import CpuOptions, LanguageModel, Runtime

# Example for 8-core QCS8625 (default model cores [2,3,7]): widen video decode to all big/med cores
rt = Runtime(cpu=CpuOptions(affinity="default", video_affinity=[2, 3, 4, 5, 6, 7]))
with LanguageModel.from_pretrained("models", runtime=rt, max_concurrency=2) as model:
    ...
```

- Widen `video_affinity` to include performance/medium cores when running multiple concurrent video streams; avoid pinning video decode exclusively to little cores.
