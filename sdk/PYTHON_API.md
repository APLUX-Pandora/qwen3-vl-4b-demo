# Python API

`pandora_qwen3_vl` — Multimodal text, image, and video generation on Qualcomm HTP (8192-token Multi-CL context, 5-bucket aspect-ratio ViT, 3-layer DeepStack, and multi-concurrency) with native video preprocessing.

## Quick start

### PNPU backend

```python
from pandora_qwen3_vl import LanguageModel, PnpuOptions, Runtime

with Runtime(pnpu=PnpuOptions(performance_mode="burst", device_id=0)) as runtime:  # or device_id=[0, 1] on dual-NPU QCS9075
    with LanguageModel.from_pretrained(
        backend="pnpu",
        model_file="models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu",
        mmproj_file="models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu",
        context_length="auto",
        kv_cache_type="auto",
        runtime=runtime,
    ) as model:
        result = model.generate(
            [{"role": "user", "content": "What is the capital of France?"}],
            max_new_tokens=64,
            do_sample=True,
            temperature=1.0,
            top_p=1.0,
            top_k=40,
            repetition_penalty=1.0,
            presence_penalty=2.0,
        )
        print(result.text)
```

### QNN backend

```python
from pandora_qwen3_vl import LanguageModel

with LanguageModel.from_pretrained("models", backend="qnn", max_concurrency=1, async_init=True) as model:
    messages = [{"role": "user", "content": "What is the capital of France?"}]
    result = model.generate(
        messages,
        max_new_tokens=64,
        do_sample=True,
        temperature=1.0,
        top_p=1.0,
        top_k=40,
        repetition_penalty=1.0,
        presence_penalty=2.0,
    )
    print(result.text)
```

## API overview

```python
LanguageModel.from_pretrained(
    model_dir=None,
    *,
    backend="pnpu",
    model_file=None,
    mmproj_file=None,
    context_length="auto",
    kv_cache_type="auto",
    max_image_tokens="auto",
    max_video_tokens="auto",
    runtime=None,
    max_concurrency=1,
    async_init=True,
    load_threads=3,
    video_decode_workers=None,
)
```

- `LanguageModel.from_pretrained(...)`: Loads the model via the PNPU backend (`backend="pnpu"`, explicit `model_file`, optional `mmproj_file`, `context_length`, `kv_cache_type`, `max_image_tokens`, `max_video_tokens`) or QNN backend (`backend="qnn"`, `model_dir`), with optional `Runtime`, `max_concurrency` (`1..64`), `async_init` (default `True`), `load_threads` (default `3`, positive integer, effective on PNPU when `async_init=True`), and `video_decode_workers` (default `min(2, max_concurrency)`).
- `model.generate(messages, ...)` / `model.generate_stream(messages, ...)`: Synchronous and streaming text/image/video generation.
- `model.inspect_video(path) -> dict`: Fast container probe (`<20 ms`, no pixel decode) returning `format`, `codec`, `width`, `height`, `fps`, `duration_s`, `frame_count`, `has_audio`, `size_bytes`, `keyframes`.
- `model.preprocess_video(path, *, video_options=None, include_frames=False) -> VideoPreprocessResult`: Native video planning and decoding without running ViT/LM, returning `frame_indices`, `frame_timestamps_s`, `frame_count`, `visual_units`, `estimated_video_tokens`, `statistics`, and (when `include_frames=True`) RGB8 `numpy.ndarray` frames sized to the matched aspect-ratio bucket (`448×448`, `512×384`, `384×512`, `576×320`, or `320×576`).
- `model.count_tokens(messages, *, video_options=None, past_key_values=None, max_new_tokens=None, tools=None) -> dict`: Computes exact `input_tokens` (including tool definitions when `tools` is supplied), `video_frames`, `video_tokens`, and `fits` without decoding pixels.

## Parameters

### Backend & PNPU loading options

`LanguageModel.from_pretrained(...)` supports both the **PNPU** and **QNN** backends:

| Parameter | Type | Default | Applies to | Meaning |
| --- | --- | --- | --- | --- |
| `backend` | `str` | `"pnpu"` | Both | `"pnpu"` (default) or `"qnn"`. Specify `backend="qnn"` explicitly when loading QNN models; any other value raises `InputError`. |
| `model_file` | `str \| PathLike \| None` | `None` | PNPU | Path to the encrypted LM `.pnpu` file (`general.architecture == "qwen3vl"`). Required for PNPU; `model_dir` is used by QNN only. Plaintext files are rejected. |
| `mmproj_file` | `str \| PathLike \| None` | `None` | PNPU | Optional path to the matching encrypted multimodal projector `.pnpu` file (`general.architecture == "clip"`). Omit for text-only inference. |
| `context_length` | `int \| "auto"` | `"auto"` (`8192`) | PNPU | Context capacity in tokens (`512 .. train_ctx`; `"auto"` defaults to `8192`). |
| `kv_cache_type` | `str` | `"auto"` (`"q8_0"`) | PNPU | KV cache storage precision: `"auto"` (resolves to `"q8_0"`), `"f16"`, or `"q8_0"`. |
| `max_image_tokens` | `int \| "auto"` | `"auto"` (`1024`) | PNPU | Per-image visual token cap (`64 .. 4096`; `"auto"` defaults to `1024`). |
| `max_video_tokens` | `int \| "auto"` | `"auto"` (`1500`) | PNPU | Total visual token budget per video (`128 .. 4096` and `<= context_length - 512`; drives Qwen3-VL `smart_resize` at `max_pixels = max_video_tokens * 2048` with `T=2` temporal merging and Mixed Batch prefill). |
| `async_init` | `bool` | `True` | Both | Enable parallel/async model initialization (`False` falls back to 1-thread serial initialization). |
| `load_threads` | `int` | `3` | PNPU | Parallel initialization thread count (positive integer; effective when `async_init=True`, falls back to `1` when `async_init=False`). |

- **Cross-backend guardrails**: Incompatible parameters are rejected strictly with `UnsupportedFeatureError` (never silently ignored):
  - **PNPU backend** rejects `Runtime(qnn=QnnOptions(...))`. Request-level `generate()` and `video_options` are 100% identical across both backends (text, images, offline video `inspect_video()` / `preprocess_video()` / `count_tokens()`).
  - **QNN backend** rejects explicit `model_file`, `mmproj_file`, `context_length`, `kv_cache_type`, `max_image_tokens`, `max_video_tokens`, and `Runtime(pnpu=PnpuOptions(...))`.
- **Capabilities & auto-managed settings**: Under PNPU, `model.capabilities` reports `backend="pnpu"`, `model_format="pnpu"`, `inputs` (`("text", "image", "video")` when `mmproj_file` is loaded), `video_preprocessing`, `context_capacity`, `context_usable_tokens`, `kv_cache_type`, `max_image_tokens`, `max_video_tokens`, `htp_sessions`, `lms_authorized=True`, `async_init`, `load_threads`, and `max_concurrency`. Low-level NPU execution, memory, and batching settings are managed automatically by the SDK.

### Generation parameters

- **SDK defaults (when omitted or `None`)**: Universal Pandora LM greedy defaults — `do_sample=False`, `temperature=1.0`, `top_p=1.0`, `top_k=0`, `repetition_penalty=1.0`, `presence_penalty=0.0`, `frequency_penalty=0.0`, `seed=42`, `prefill_error_threshold=0` (PNPU only; `0..99`, `0` = off / full-speed W8A8 default), unlimited output length (`max_new_tokens=None`).
- **Supported parameters**: `do_sample`, `temperature`, `top_p`, `top_k`, `repetition_penalty`, `presence_penalty`, `frequency_penalty`, `seed`, `prefill_error_threshold` (PNPU), `max_new_tokens`, `tools`, `tool_choice`, `parallel_tool_calls`, `response_format`.
- **Official Qwen3-VL-4B recommended sampling** (source: `Qwen/Qwen3-VL-4B-Instruct` `README.md` Generation Hyperparameters + `generation_config.json`, recorded in `models.json` `recommended_generation`): Pass the matching profile explicitly for best generation quality and repetition avoidance (OpenAI Web UI automatically switches between VL and Text-only presets per session modality; bundled examples pass VL for image/video and Text-only for text-only sessions; GStreamer plugin/demos default to VL):

| Profile | `do_sample` | `temperature` | `top_p` | `top_k` | `repetition_penalty` | `presence_penalty` |
| --- | --- | --- | --- | --- | --- | --- |
| SDK default (omitted) | `False` (greedy) | `1.0` | `1.0` | `0` | `1.0` | `0.0` |
| Vision-Language (VL, Demo default) | `True` | `0.7` | `0.8` | `20` | `1.0` | `1.5` |
| Text-only | `True` | `1.0` | `1.0` | `40` | `1.0` | `2.0` |

- **PNPU `prefill_error_threshold` (`int | None`, default `0`, range `0..99`)**: Placed alongside sampling parameters in `generate()` / `generate_stream()`. Controls the adaptive W8A16 2-slice residual quantization L1 relative error threshold (%) during Hexagon prefill (`0` = off / pure single-pass W8A8 full-speed default; lower `1..99` = stricter accuracy recovery, higher = faster, e.g. `10` for near-FP16 precision or `20` for Pareto balance). Applied dynamically per request with zero model reload and stateless reset (omitted/`None` resets to `0`); works with both greedy (`do_sample=False`) and sampling; reported in `GenerationResult.statistics["prefill_error_threshold"]`. Passing a non-`None` value on `backend="qnn"` raises `UnsupportedFeatureError`.

### System prompt

- **Default**: `""` (empty string; exposed via `model.capabilities["default_system_prompt"]`). When no `system` message is supplied on the first turn, the prompt starts directly with the user turn.
- **Customization**: A leading `{"role": "system", "content": "..."}` (or `"developer"`) message is only accepted on the first turn of a conversation; leading/trailing whitespace is trimmed and template control tokens (e.g. `<|im_start|>`, `<|im_end|>`) are rejected with `InputError`.

### Video input & `video_options`

```python
messages = [
    {
        "role": "user",
        "content": [
            {"type": "video", "video": "samples/videos/home_security_nvr.mp4"},
            {"type": "text", "text": "Describe the main activity in this video."},
        ],
    }
]
result = model.generate(messages)
```

Supported containers: `.mp4`, `.mov` (up to 256 MiB, 1 video per message). Qwen3-VL-4B automatically selects the closest aspect-ratio bucket (`448×448`, `512×384`, `384×512`, `576×320`, or `320×576`) and packs every 2 sampled frames into 1 `T=2` ViT unit (`180`–`196` visual tokens + 3 DeepStack tensors).

Pass `video_options` to `generate()`, `generate_stream()`, `count_tokens()`, or `preprocess_video()` (or override per-item via `{"type": "video", "video": path, "video_options": {...}}`):

| Key | Type | Default (`cl8192`) | Valid range / rule |
| --- | --- | --- | --- |
| `mode` | `str \| None` | `"frames"` | Only `"frames"` is supported; other values (e.g. `"codec"`) raise `UnsupportedFeatureError`. |
| `sampling` | `str \| None` | `"fps"` | `"fps"`, `"uniform"`, or `"keyframes"`. |
| `fps` | `float \| None` | `1.0` | `(0, 30]`. Cannot be combined explicitly with `sampling="uniform"` (`InputError`). |
| `max_frames` | `int \| None` | `16` | `2..64`. 16 frames = 8 ViT calls = `1440`–`1568` tokens (leaving `>6500` tokens in `cl8192`). Odd counts are aligned to `T=2`. |
| `min_frames` | `int \| None` | `2` | `2..max_frames`. Guarantees at least 2 frames for short clips. |
| `start_s` | `float \| None` | `None` (`0.0`) | `>= 0` and `< duration_s`. Slice start time in seconds. |
| `end_s` | `float \| None` | `None` (end) | `> start_s`. Slice end time in seconds. |

Parameters belonging to Mage-VL Codec mode (`target_canvases`, `group_size`, `images_per_group`) raise `UnsupportedFeatureError`. Every call is stateless with respect to `video_options`.

### Tool calling & structured output

`model.capabilities` advertises `tools: True`, `parallel_tool_calls: True`, `tool_format: "qwen3"`, and `response_format: ["text", "json_object", "json_schema"]`.

| Parameter | Type | Default | Behavior |
| --- | --- | --- | --- |
| `tools` | `list[dict] \| None` | `None` | OpenAI-compatible function tool definitions (`[{"type": "function", "function": {"name", "description", "parameters"}}]`). |
| `tool_choice` | `str \| dict \| None` | `"auto"` | `"auto"`, `"none"`, `"required"`, or `{"type": "function", "function": {"name": "..."}}`. |
| `parallel_tool_calls` | `bool` | `True` | When `False`, grammar-constrained decoding stops immediately after the first tool call. |
| `response_format` | `dict \| None` | `None` | `{"type": "text"}`, `{"type": "json_object"}`, or `{"type": "json_schema", "json_schema": {"name": "...", "schema": {...}}}` (grammar-constrained JSON output). |

- **Tool responses**: Pass tool execution results back in subsequent turns with `{"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": "..."}`. When using a `DynamicCache`, a `finish_reason == "tool_calls"` turn commits its KV state so the follow-up `role="tool"` turn reuses the prefix cache (`cached_tokens > 0`).
- **Results**: `GenerationResult.tool_calls` returns a list of flat dicts `[{"id": str, "name": str, "arguments": str}]` (empty list when no tool was called) with `finish_reason == "tool_calls"`. `GenerationUpdate.tool_call_deltas` yields streaming deltas `[{"index", "id", "name", "arguments"}]`.

## Results and cleanup

`generate()` returns a `GenerationResult` with `.text`, `.thinking`, `.tool_calls`, `.audio`, `.finish_reason`, and `.statistics` (including `lm_ttft_ms`, `prefill_ms`, `decode_ms`, `prefill_tokens_per_second`, `decode_tokens_per_second`, `video_preprocess_ms`, `vision_host_ms`, `vision_ms`, `context_tokens`, `prompt_tokens`, `cached_tokens`, `new_prefill_tokens`, `generated_tokens`, `tokens_per_second`, and `total_native_request_ms`).

### Errors

`InputError` reports invalid message structures, media paths, or out-of-range `video_options`. `UnsupportedFeatureError` reports unsupported capabilities or incompatible options. `BusyError`, `ClosedError`, and `InferenceError` report slot contention, closed handles, and backend failures.

### Lifecycle

Always release models and caches with context managers (`with LanguageModel.from_pretrained(...) as model:`) or `.close()`. Models and caches are process-local and must not be reused across `fork()`.

## Advanced

### Multi-turn KV cache (`DynamicCache`)

- `cache.query()`: Returns `turns`, `system_tokens`, `turn_tokens`, `logical_history_tokens`, `context_capacity`, `context_usable_tokens`, `remaining_tokens`, `valid`.
- `cache.reset()`: Clears the KV cache immediately (and recovers `valid=False` caches) without affecting other concurrent slots.
- `cache.save(dir_path)` / `DynamicCache.load(dir_path, model)`: Persists and restores KV state + metadata atomically to disk (works under both `max_concurrency=1` and `max_concurrency >= 2`).

See also: [Model Setup (`MODEL_SETUP.md`)](../docs/MODEL_SETUP.md), [Examples](../examples/README.md), [Video Preprocessing Options (`VIDEO_OPTIONS.md`)](../docs/VIDEO_OPTIONS.md), and [Runtime API](RUNTIME_API.md).
