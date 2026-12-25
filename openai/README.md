# OpenAI API

Chat with Qwen3-VL-4B about text, images, and videos from any OpenAI client, with `video_options`, server-side multi-turn KV persistence (`conversations`), and multi-concurrency (`--max-concurrency`).
The same server also shows the Web page.

## Quick start

On the device, from the Demo root, after [Install](../README.md#1-install) and [Get the model](../README.md#2-get-the-model):

### PNPU backend

Start the server with the recommended `Q4_0 + Q8_0` `.pnpu` pair (see [Model setup — PNPU backend](../docs/MODEL_SETUP.md#pnpu-backend)):

```bash
sh openai/start.sh --backend pnpu \
  --model-file models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu \
  --mmproj-file models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu
```

### QNN backend

```bash
sh openai/start.sh --model-dir models --backend qnn             # API + Web page
sh openai/start.sh --model-dir models --backend qnn --no-web    # API only
sh openai/start.sh --model-dir models --backend qnn --max-concurrency 4 --async-init
```

Leave it running. In a second terminal on the device, enter the Demo root, activate the environment and call it with curl:

```bash
source .venv/bin/activate
sh openai/examples/curl/text_chat.sh
```

Or with the OpenAI Python client:

```bash
pip install -r openai/requirements.txt
python openai/examples/python/01_text_chat.py
```

Example output:

```text
The capital of France is Paris.
```

## Examples

Each Python example asks the same question, with the same bundled media, as the [SDK example](../examples/README.md) of the same name.
Run them the same way as `01_text_chat.py`.

| Example | Backends | What it does |
| --- | --- | --- |
| [python/01_text_chat.py](examples/python/01_text_chat.py) | PNPU / QNN | Streaming text chat |
| [python/02_image_chat.py](examples/python/02_image_chat.py) | PNPU / QNN | Image understanding (`samples/images/sample_frame.png`) |
| [python/04_video_chat.py](examples/python/04_video_chat.py) | PNPU / QNN | Upload MP4 via `/v1/files`, stream video Q&A, explicit `video_options` time slicing, and unsupported option 400 check |
| [python/05_multi_turn.py](examples/python/05_multi_turn.py) | PNPU / QNN | Multi-turn video conversation with server-side KV persistence, `/context` inspection, and `/reset` |
| [python/06_concurrency.py](examples/python/06_concurrency.py) | PNPU / QNN | Concurrent text and video conversations (start server with `--max-concurrency 2` or `4`) |
| [python/07_tool_calling.py](examples/python/07_tool_calling.py) | PNPU / QNN | Two-turn tool calling (`tools` + `role="tool"`) and `response_format=json_schema` structured output |
| [curl/text_chat.sh](examples/curl/text_chat.sh) | PNPU / QNN | Text chat with curl |

## Video input & `video_options`

Upload MP4/MOV files via `POST /v1/files` (up to 256 MiB) and reference them as:
- Chat Completions: `{"type": "file", "file": {"file_id": "file-..."}}` (or inline `video_url` base64 data URL)
- Responses API: `{"type": "input_video", "file_id": "file-..."}` or `{"type": "input_file", "file_id": "file-..."}`

Pass optional `video_options` in the request body (identical schema & defaults to the Python SDK):
- `mode`: `"frames"` (default)
- `sampling`: `"fps"` (default) | `"uniform"` | `"keyframes"`
- `fps`: `1.0` (default)
- `max_frames`: `16` (default, `2..64`)
- `min_frames`: `2` (default)
- `start_s`, `end_s`: `null` (full video)

Unsupported keys (such as `target_canvases`) return `HTTP 400 unsupported_parameter`.
See [Video Preprocessing Options (`VIDEO_OPTIONS.md`)](../docs/VIDEO_OPTIONS.md) for full parameter ranges.

## Tool calling & structured output

`/v1/chat/completions` and `/v1/responses` (both non-streaming and `stream=true` SSE) support `tools`, `tool_choice` (`"auto"`, `"none"`, `"required"`, or a specific function), `parallel_tool_calls`, and `response_format` (`"text"`, `"json_object"`, `"json_schema"`).

- When a tool is invoked, the response returns `finish_reason: "tool_calls"` with structured `tool_calls` (or streaming `delta.tool_calls` chunks). Pass tool results back in the next turn with `role: "tool"` and matching `tool_call_id`.
- Runnable: [07_tool_calling.py](examples/python/07_tool_calling.py) runs a two-turn tool call (`get_weather({"city":"Beijing"})` → `"The weather in Beijing right now is sunny with a temperature of 18°C."`) and a `json_schema` structured output (`{"city": "Beijing", "sunny": true, "temp_c": 18}`).

## Save and load a conversation

Calls are not saved by default. A request that names a conversation is: the server keeps its messages and KV cache under `run/`, and restores the KV cache by itself, also after a restart.

Runnable: [05_multi_turn.py](examples/python/05_multi_turn.py) runs a multi-turn video conversation, inspects `/context`, and resets KV cache; pass an existing conversation id to resume it, or `<id> --delete` to delete it.

## Web page

Open the printed `https://<device-ip>:7860/?token=…` address on your computer and accept the certificate warning once.
The Web UI supports text, image, and video Q&A with built-in examples covering all three modalities and offline Markdown rendering.
`--max-tokens N` sets the longest reply on the page (`--max-tokens 0` is unlimited, the default).
By default, the Web UI automatically switches between the official Qwen3-VL-4B Vision-Language (VL) preset (`temperature=0.7`, `top_p=0.8`, `top_k=20`, `repetition_penalty=1.0`, `presence_penalty=1.5`) and Text-only preset (`temperature=1.0`, `top_p=1.0`, `top_k=40`, `repetition_penalty=1.0`, `presence_penalty=2.0`) based on whether the active session or input includes images/video (New Chat and Reset Context return to Text-only; manual edits are preserved).

## Sampling defaults & recommended parameters

When serving the PNPU backend, `/v1/chat/completions`, `/v1/responses`, and the Web UI sampling panel also expose `prefill_error_threshold` (integer percentage `0`–`99`, `0` = off / full-speed W8A8 SDK default, dynamically applied per request with zero reload; e.g. `10` for near-FP16 accuracy or `20` for Pareto balance; omitted resets to `0`; rejected with HTTP `400 unsupported_parameter` when serving `--backend qnn`).

Direct HTTP API requests that omit sampling fields use the universal Pandora LM greedy defaults (`do_sample=False`, `temperature=1.0`, `top_p=1.0`, `top_k=0`, `repetition_penalty=1.0`, `presence_penalty=0.0`, unlimited output length). For recommended generation quality and repetition avoidance, pass the official Qwen3-VL-4B sampling parameters explicitly (source: `Qwen/Qwen3-VL-4B-Instruct` `README.md` Generation Hyperparameters + `generation_config.json`, recorded in `models.json` `recommended_generation`; for `/v1/chat/completions` and `/v1/responses`, pass `top_k` and `repetition_penalty` in the JSON body / `extra_body`):

| Profile | `do_sample` | `temperature` | `top_p` | `top_k` | `repetition_penalty` | `presence_penalty` |
| --- | --- | --- | --- | --- | --- | --- |
| HTTP API default (omitted) | `False` (greedy) | `1.0` | `1.0` | `0` | `1.0` | `0.0` |
| Official recommended — Vision-Language (VL, Web UI & examples default) | `True` | `0.7` | `0.8` | `20` | `1.0` | `1.5` |
| Official recommended — Text-only | `True` | `1.0` | `1.0` | `40` | `1.0` | `2.0` |

## Call it from another machine

Start the server with an API key of your choice in a file:

```bash
sh openai/start.sh --backend pnpu \
  --model-file models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu \
  --mmproj-file models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu \
  --api-key-file <key-file>
```

Copy `run/tls/cert.pem` from the device to the other machine, then run any example there:

```bash
export SSL_CERT_FILE=<path-to>/cert.pem
export OPENAI_BASE_URL=https://<device-ip>:7860/v1
export OPENAI_API_KEY=<your-key>
python openai/examples/python/01_text_chat.py
```

## Startup options & system prompt

| Flag | Default | Backend | Description |
| --- | --- | --- | --- |
| `--backend` | `pnpu` | Both | Backend selection (`pnpu` or `qnn`) |
| `--model-dir` | `models` | QNN | Model directory (QNN backend only) |
| `--model-file` | `None` | PNPU | Path to encrypted LM `.pnpu` file (required when `--backend pnpu`) |
| `--mmproj-file` | `None` | PNPU | Optional encrypted multimodal projector `.pnpu` file path |
| `--context-length` | `auto` (`8192`) | PNPU | Context capacity (`auto` → `8192`, or integer `>= 512`) |
| `--kv-cache-type` | `auto` (`q8_0`) | PNPU | KV cache precision (`auto` → `q8_0`, `f16`, or `q8_0`) |
| `--max-image-tokens` | `auto` (`1024`) | PNPU | Per-image visual token cap (`64..4096`) |
| `--max-video-tokens` | `auto` (`1500`) | PNPU | Per-video visual token budget (`128..4096`, `<= context_length - 512`) |
| `--performance-mode` | `None` | Both | Hardware performance mode (`burst`, `balanced`, `power_saver`, etc.) |
| `--device-id` | `0` | Both | NPU / Hexagon HTP device index |
| `--max-concurrency` | `1` | Both | Number of concurrent KV slots |
| `--load-threads` | `3` | PNPU | Parallel initialization thread count when `--async-init` is enabled (positive integer) |


- **`--async-init` / `--no-async-init`** (default: on): Passes `async_init=True` (with `--load-threads 3` by default on PNPU) when opening the model to accelerate parallel NPU context initialization; pass `--no-async-init` to fall back to 1-thread serial initialization.
- **System prompt**: The default system prompt is `""` (empty string). Supply a leading `system` / `developer` message (Chat Completions) or `instructions` (Responses API) on the first turn to customize it; template control tokens are rejected with `HTTP 400`.

## Limits

- Context length: 8192 tokens (configurable via `--context-length` on PNPU); 1 video per message (`.mp4`, `.mov`, up to 256 MiB, supported on both PNPU and QNN). Thinking mode and audio input/output are not supported. Unsupported parameters are rejected with `unsupported_parameter`.
- Up to `--max-concurrency` concurrent sessions; additional requests wait in order.

See [HTTP_API.md](HTTP_API.md) for every endpoint, field and error.
