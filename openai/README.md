# OpenAI API

Chat with Qwen3-VL-4B about text, images, and videos from any OpenAI client, with `video_options`, server-side multi-turn KV persistence (`conversations`), and multi-concurrency (`--max-concurrency`).
The same server also shows the Web page.

## Quick start

On the device, from the Demo root, after [Install](../README.md#1-install) and [Get the model](../README.md#2-get-the-model):

```bash
sh openai/start.sh --model-dir models             # API + Web page (default)
sh openai/start.sh --model-dir models --no-web    # API only
sh openai/start.sh --model-dir models --max-concurrency 4 --async-init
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

| Example | What it does |
| --- | --- |
| [python/01_text_chat.py](examples/python/01_text_chat.py) | Streaming text chat |
| [python/02_image_chat.py](examples/python/02_image_chat.py) | Image understanding (`samples/images/sample_frame.png`) |
| [python/04_video_chat.py](examples/python/04_video_chat.py) | Upload MP4 via `/v1/files`, stream video Q&A, explicit `video_options` time slicing, and unsupported option 400 check |
| [python/05_multi_turn.py](examples/python/05_multi_turn.py) | Multi-turn video conversation with server-side KV persistence, `/context` inspection, and `/reset` |
| [python/06_concurrency.py](examples/python/06_concurrency.py) | Concurrent text and video conversations (start server with `--max-concurrency 4`) |
| [curl/text_chat.sh](examples/curl/text_chat.sh) | Text chat with curl |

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

## Save and load a conversation

Calls are not saved by default. A request that names a conversation is: the server keeps its messages and KV cache under `run/`, and restores the KV cache by itself, also after a restart.

Runnable: [05_multi_turn.py](examples/python/05_multi_turn.py) runs a multi-turn video conversation, inspects `/context`, and resets KV cache; pass an existing conversation id to resume it, or `<id> --delete` to delete it.

## Web page

Open the printed `https://<device-ip>:7860/?token=…` address on your computer and accept the certificate warning once.
The Web UI supports text, image, and video Q&A with built-in examples covering all three modalities and offline Markdown rendering.
`--max-tokens N` sets the longest reply on the page (`--max-tokens 0` is unlimited, the default).

## Call it from another machine

Start the server with an API key of your choice in a file:

```bash
sh openai/start.sh --model-dir models --api-key-file <key-file>
```

Copy `run/tls/cert.pem` from the device to the other machine, then run any example there:

```bash
export SSL_CERT_FILE=<path-to>/cert.pem
export OPENAI_BASE_URL=https://<device-ip>:7860/v1
export OPENAI_API_KEY=<your-key>
python openai/examples/python/01_text_chat.py
```

## Startup options & system prompt

- **`--async-init`** (default: off): Passes `async_init=True` when opening the model to accelerate multi-shard NPU context initialization on supported SoCs.
- **System prompt**: The default system prompt is `""` (empty string). Supply a leading `system` / `developer` message (Chat Completions) or `instructions` (Responses API) on the first turn to customize it; template control tokens are rejected with `HTTP 400`.

## Limits

- Context length: 8192 tokens; 1 video per message (`.mp4`, `.mov`, up to 256 MiB). Thinking mode and audio input/output are not supported. Unsupported parameters are rejected with `unsupported_parameter`.
- Up to `--max-concurrency` concurrent sessions; additional requests wait in order.

See [HTTP_API.md](HTTP_API.md) for every endpoint, field and error.
