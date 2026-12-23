# HTTP API

The wire contract of `pandora_openai.serve()`. The Web UI and external OpenAI clients use exactly these endpoints; there is no private backend.

One process serves one model: a `LanguageModel` (chat, responses, conversations, files, Web UI), an `EmbeddingModel` (`POST /v1/embeddings`) or a `RerankerModel` (`POST /v1/rerank`); the kind is told from the model object, and the other kinds' endpoints return 404. Demos use port 7860 for LM, 7861 for embedding and 7862 for reranker models, so all three can run on one device. Requests queue in FIFO order; up to `model.max_concurrency` of them run at once (default 1, see Queue and concurrency below).
All bodies are JSON (UTF-8) unless noted. Errors use the OpenAI shape:

```json
{"error": {"message": "...", "type": "invalid_request_error", "code": "unsupported_parameter", "param": "logprobs"}}
```

| Status | `type` | When |
| --- | --- | --- |
| 400 | `invalid_request_error` | Bad structure or value, unsupported parameter (`code: unsupported_parameter`), unsupported input type (`code: unsupported_content`), over budget (`code: context_length_exceeded`) |
| 401 | `authentication_error` | Missing/invalid API key or Web token when the server requires one |
| 403 | `permission_error` | Plain HTTP from another machine (`code: https_required`) |
| 404 | `not_found_error` | Unknown route, model, response, conversation, item or file |
| 409 | `conflict_error` | Resource state forbids the action (deleting the conversation that is generating) |
| 413 | `invalid_request_error` | Body or file over the limit (`code: payload_too_large`) |
| 429 | `rate_limit_error` | Queue full (`code: queue_full`), with `Retry-After` |
| 503 | `server_error` | Queue wait timed out (`code: queue_timeout`) or server shutting down |
| 500 | `server_error` | SDK resource, backend, inference or internal error; `code` is the SDK exception class name |

## Authentication

The server listens on the LAN (`0.0.0.0`) by default and speaks HTTPS and plain HTTP on the same port.

- This machine (`http://localhost:<port>`): plain HTTP, no credentials; a client's placeholder API key is ignored. Requests that name another host, come from another site's page or were forwarded by a proxy (`X-Forwarded-For`, `Forwarded`) do not count as this machine.
- Other machines: HTTPS only. Plain HTTP requests for the Web page are redirected to HTTPS; `/v1/*` answers 403 `https_required`. Every `/v1/*` request needs `Authorization: Bearer <API key>` (key from `PANDORA_OPENAI_API_KEY` or `--api-key-file`) **or** the Web session cookie. Without an API key only the Web page can be used from other machines.
- Certificate: without `--tls-cert` / `--tls-key` the server creates a self-signed one under its storage folder (`tls/cert.pem`, private key readable only by its user), reuses it, and renews it when the device address changes or it is about to expire. Browsers show a warning once; OpenAI clients on other machines must trust `cert.pem` (e.g. `SSL_CERT_FILE=cert.pem`). Without the `openssl` command the server stays on plain HTTP, and browsers then do not allow the microphone from other machines.
- Web: the server prints `https://<device-ip>:<port>/?token=<access token>` at start. `GET /?token=...` sets an `HttpOnly; SameSite=Strict` cookie `pandora_session` and redirects to `/`. The token works until the server stops and is kept only in memory.
- Loopback bind (`--host 127.0.0.1`): only this machine, no credentials, no certificate.
- `GET /health` is always open (no model or conversation data).

## Common request fields

| Field | Endpoints | Mapping |
| --- | --- | --- |
| `model` | all generation | Must equal the served model id (`GET /v1/models`), else 404 `model_not_found` |
| `max_tokens` / `max_completion_tokens` / `max_output_tokens` | chat / chat / responses | `max_new_tokens`. Omitted: up to EOS or the remaining context (`context_usable_tokens − input_tokens` from `count_tokens`). With speech output it limits the text; the speech of that text is finished |
| `temperature` | both | `0` → greedy (`do_sample=False`); other values → `do_sample=True` + value |
| `top_p` | both | `do_sample=True` + value |
| `top_k` (extension) | both | Positive integer: `do_sample=True` + value |
| `repetition_penalty` (extension) | both | Number above 0 (1.0 = none), passed on; also with greedy decoding |
| `seed` | both | Integer, passed on. Accepted with greedy decoding too, where it has no effect |
| `presence_penalty`, `frequency_penalty` | both | Number from −2 to 2 (0 = none, OpenAI meaning), passed on; also with greedy decoding. A model that does not declare them accepts only `0` (not passed) |
| `prefill_error_threshold` (extension) | both | Integer percentage `0`–`99` (PNPU adaptive prefill W8A16 2-slice residual quantization L1 error threshold: `0` = off / full-speed W8A8 SDK default, `1`–`99` = lower is stricter/more accurate, higher is faster; e.g. `10` for near-FP16 accuracy or `20` for balanced Pareto), passed on per request without model reload; works with both greedy (`temperature: 0`) and sampling. Models that do not declare `"prefill_error_threshold"` in `capabilities.generation_parameters` reject any non-null value with 400 `unsupported_parameter` |
| Any of these left out | both | Not passed: the SDK's default, the same for every model and not read from the model package: greedy decoding, `seed` 42, no penalties. A sampling parameter the request does not give is neutral; nothing carries over from an earlier request. A parameter the model does not declare (`capabilities.generation_parameters`) gives 400 `unsupported_parameter`; `top_p` or `top_k` with `temperature: 0` gives 400. With speech output they act on the text part only; the speech keeps the SDK's own sampling, and there are no `audio_*` parameters |
| `tools`, `tool_choice`, `parallel_tool_calls` | both | Same-name SDK parameters. Requires `capabilities.tools` |
| `response_format` (chat) / `text.format` (responses) | both | `text` (default), `json_object`, `json_schema`. Requires `capabilities.response_format` to list the type |
| `stream` | both | SSE (below) |
| `stream_options.include_usage` | chat | Adds a final usage chunk |
| `timings` | both | Extension. `true` adds a `timings` object (below) |
| `n` | chat | Only `1` |
| `user`, `metadata` | both | Accepted, not used for generation |
| `reasoning_effort` (chat) / `reasoning.effort` (responses) | both | `thinking`: omitted or `none` → off; `minimal`/`low`/`medium`/`high` → on (the models have only on/off). Requires `capabilities.thinking`. `reasoning.summary` only `auto`/`none` (reasoning is returned in full) |
| `modalities`, `audio` | both | Speech output: `modalities: ["text","audio"]` with `audio: {"format": "wav"\|"pcm16", "voice": "default"?}` → `return_audio`; streaming uses `pcm16`. Requires `audio` in `capabilities.outputs`. Omitted or `["text"]` → text only |
| `logprobs`, `top_logprobs`, `stop`, `logit_bias`, `prediction`, `service_tier`, `web_search_options` | chat | Only omitted/null/default; otherwise 400 `unsupported_parameter` |
| any other field | both | 400 `unsupported_parameter` |

## Messages and content (chat)

Roles: `system` / `developer` (same as system, first only; left out: the model's default system prompt; an empty string: an empty system prompt), `user`, `assistant` (with optional `tool_calls`), `tool` (with `tool_call_id`).
Content is a string or a list of parts:

| Part | Shape | SDK item |
| --- | --- | --- |
| text | `{"type":"text","text":"..."}` | `text` |
| image | `{"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}` | `image` |
| audio | `{"type":"input_audio","input_audio":{"data":"<base64>","format":"wav"\|"mp3"\|"flac"}}` | `audio` |
| video | `{"type":"video_url","video_url":{"url":"data:video/mp4;base64,..."}}` | `video` |
| uploaded file | `{"type":"file","file":{"file_id":"file-..."}}` | `image`/`audio`/`video` by the file's media type |

Remote `http(s)://` and `file://` URLs are rejected (`unsupported_content`). Media types not in `capabilities.input_types` are rejected.

## POST /v1/chat/completions

Stateless: the client sends the whole history. Non-streaming response:

```json
{"id":"chatcmpl-...","object":"chat.completion","created":1764300000,"model":"<id>",
 "choices":[{"index":0,"finish_reason":"stop|length|tool_calls",
   "message":{"role":"assistant","content":"...","reasoning_content":"...",
              "tool_calls":[{"id":"call_...","type":"function","function":{"name":"...","arguments":"{...}"}}]}}],
 "usage":{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0,"prompt_tokens_details":{"cached_tokens":0}},
 "timings":{...}}
```

`reasoning_content` and `tool_calls` appear only when present; `content` is `null` when the turn only calls tools.

Streaming: `Content-Type: text/event-stream`, each event `data: <chunk JSON>\n\n`, ending with `data: [DONE]\n\n`.
First chunk `delta: {"role":"assistant"}`; then `delta.content`, `delta.reasoning_content`, or
`delta.tool_calls: [{"index":0,"id":"call_...","type":"function","function":{"name":"...","arguments":""}}]` followed by
`{"index":0,"function":{"arguments":"<piece>"}}`; the last choice chunk carries `finish_reason`; with `include_usage` a final chunk has `choices: []` and `usage` (and `timings` when requested).
An error after the stream started is sent as `data: {"error":{...}}` then the stream closes without `[DONE]`.
Closing the connection cancels the request.

Speech output (`modalities: ["text","audio"]`): `message.content` is `null` and `message.audio` is
`{"id","data" (base64 wav or pcm16),"transcript","expires_at"}`. Streaming sends `delta.audio` chunks with
`transcript` pieces and/or `data` (base64 PCM16 at `capabilities.audio_output_sample_rate`); the last choice chunk
carries `audio: {"id","expires_at"}`.

## Responses API

| Endpoint | Notes |
| --- | --- |
| `POST /v1/responses` | `input` (string or items), `instructions`, `previous_response_id` **or** `conversation`, `store` (default `false`, unlike OpenAI; `true` when `previous_response_id` or `conversation` is given), `truncation` (`disabled` default: over the context → 400 `context_length_exceeded`; `auto`: the oldest whole turns are left out of the model input until the turn fits, no summary; they stay in the conversation), tools, `text.format`, `max_output_tokens`, `temperature`, `top_p`, `stream`, `timings` |
| `GET /v1/responses/{id}` | Stored response object |
| `DELETE /v1/responses/{id}` | Deletes the stored response record (the conversation keeps its turns) |
| `GET /v1/responses/{id}/input_items` | Input items of that turn |

Input items: `{"type":"message","role":"user|system|developer|assistant","content":[{"type":"input_text"|"output_text","text":...},{"type":"input_image","image_url":"data:..."|"file_id":...},{"type":"input_file","file_id":...}]}`,
`{"type":"function_call","call_id":...,"name":...,"arguments":...}`, `{"type":"function_call_output","call_id":...,"output":"..."}`.
Output items: `message` (`output_text` content), `function_call`, `reasoning` (`summary` empty, `content: [{"type":"reasoning_text","text":...}]`).
Streaming events: `response.created`, `response.in_progress`, `response.output_item.added`, `response.content_part.added`, `response.output_text.delta`, `response.output_text.done`, `response.reasoning_text.delta`, `response.function_call_arguments.delta`, `response.function_call_arguments.done`, `response.output_item.done`, `response.completed` (or `response.incomplete` for `length`, `response.failed`). Each SSE event has `event: <type>` and `data: <json with "type">`.
Reasoning (`reasoning.effort`) adds a `reasoning` output item and `response.reasoning_text.delta` events. Speech output
(`modalities: ["text","audio"]`, `audio.format`) makes the message content an `output_audio` part
(`data` base64, `format`, `transcript`); streaming adds `response.output_audio.delta` (base64 PCM16),
`response.output_audio_transcript.delta`, `response.output_audio.done` and `response.output_audio_transcript.done`.
A conversation keeps the output mode of its first turn (text or speech); another mode gives 400 `output_mode_mismatch`.

System prompt: `instructions` (or a leading `system`/`developer` item) on the first turn. Left out: the model's default; an empty string: an empty system prompt. Both given: joined, empty parts left out. It stays the same for the whole conversation, also after a restart, a fork or truncation.

Over the context: 400 `context_length_exceeded`, or with `truncation: auto` the oldest whole turns are left out. An answer that reaches the end of the context ends as `incomplete` / `max_output_tokens`. The Web page never drops or rewrites anything: a full conversation stays readable and asks for a new chat.

The Web page sends the Demo's recommended values (`web.generation`, `web.generation_presets`, `web.voice_generation`) with the changes made in its parameters panel: temperature, top_p, top_k, repetition_penalty, presence_penalty, frequency_penalty, seed and prefill_error_threshold, as far as the model declares them; an emptied field is not sent. When a Demo supplies optional presets in `WebConfig` (`text_generation`, `audio_generation`, `thinking_generation`, `text_thinking_generation`, `audio_thinking_generation`), the Web page dynamically switches the active preset by session-level input modality (pure text vs. audio vs. image/video in the active context or composer; reset on New Chat / Reset Context) and the Thinking toggle, while keeping any user-edited fields in the parameters panel intact until Reset. The changes are remembered per model in that browser, for text and voice; in Voice Mode they act on the text part only. Voice Mode has its own limit, `WebConfig(voice_max_tokens=N)` (default none): it limits the text of the reply, and the speech of that text is finished. A `max_output_tokens` limit that is longer than the room is cut to the room (`count_tokens`).

Saving: nothing is written to disk unless the request asks for it, with `store: true`, a `conversation`, or a
`previous_response_id` (chat/completions never saves). A saved conversation keeps its text, media and, when the model
supports it, the KV cache after the latest turns, in the server's storage folder. To load it, also after a server
restart, send the next turn with its `conversation` id or the last `previous_response_id`: the server restores the KV
cache by itself. `GET /v1/conversations/{id}/items` returns the saved messages and `DELETE /v1/conversations/{id}` removes everything.

Statefulness: a stored response is a turn of a conversation (`sessions`). `previous_response_id` that is the latest turn continues the conversation's KV; an older one forks a new conversation that runs uncached with the replayed history; one that `truncation: auto` has left out gives 400 `response_truncated`.

Interrupted turns: when the model declares `capabilities.cache_turn_rollback`, a turn that ends at the output limit
(`incomplete`) or is cancelled (connection closed) stays in the conversation with the partial answer, and the next turn
continues from it; a failed turn is dropped and the conversation stays at the previous turn. Without that capability an
`incomplete` or cancelled turn is not stored, and `previous_response_id` must name a completed response.

## Conversations API

| Endpoint | Notes |
| --- | --- |
| `POST /v1/conversations` | `{"items":[...]?, "metadata":{...}?}` → `{"id":"conv_...","object":"conversation","created_at":...,"metadata":{...}}` |
| `GET /v1/conversations/{id}` | Conversation object |
| `POST /v1/conversations/{id}` | Update `metadata` (e.g. `{"title": "..."}`) |
| `DELETE /v1/conversations/{id}` | Deletes history, snapshots and retained media |
| `GET /v1/conversations/{id}/items` | `limit`, `after`, `order` (`asc`/`desc`), list object with items |
| `POST /v1/conversations/{id}/items` | Append items without generating; they are prefilled with the next turn |
| `GET /v1/conversations/{id}/items/{item_id}`, `DELETE ...` | Single item; deleting is allowed only for items not yet prefilled |

## Files

| Endpoint | Notes |
| --- | --- |
| `POST /v1/files` | `multipart/form-data` with `file` and `purpose` (`user_data` or `vision`); media type from the part header or file name. Size limit from capabilities (default 256 MiB) |
| `GET /v1/files/{id}`, `DELETE /v1/files/{id}`, `GET /v1/files/{id}/content` | Metadata, delete, bytes |

Files referenced by a stored conversation are retained in that conversation; unreferenced files expire after 24 h.

## Models

`GET /v1/models` → `{"object":"list","data":[{"id":"<id>","object":"model","created":...,"owned_by":"pandora"}]}`; `GET /v1/models/{id}`.

## POST /v1/embeddings

Exposed only when serving an `EmbeddingModel` (LM endpoints return 404, and `web` is disallowed; `POST /v1/embeddings` returns 404 when serving a `LanguageModel`). Stateless: nothing is written to disk.

| Field | Required | Mapping |
| --- | --- | --- |
| `model` | yes | Must equal the served model id (`GET /v1/models`), else 404 `model_not_found` |
| `input` | yes | Non-empty string or non-empty list of strings (token ID arrays are rejected with 400 `unsupported_content`) |
| `encoding_format` | no | `"float"` (default) or `"base64"` (little-endian IEEE-754 float32 bytes) |
| `dimensions` | no | Positive integer; supported only when `capabilities.variable_dimensions` is true (truncates and L2-normalizes), else 400 `unsupported_parameter` |
| `user` | no | Accepted, not used for encoding |
| `prompt_name` (extension) | no | Forwarded to SDK `prompt_name` (e.g. `"query"`). Mutually exclusive with `prompt`; unknown names give 400 |
| `prompt` (extension) | no | Custom prefix string forwarded to SDK `prompt`. Mutually exclusive with `prompt_name` |
| `timings` (extension) | no | `true` adds a `timings` object (`source`, `queue_ms`, `encode_ms`, `prompt_tokens`, `tokens_per_second`, `total_ms`, `http_overhead_ms`) |
| any other field | — | 400 `unsupported_parameter` |

Response:

```json
{"object":"list",
 "data":[{"object":"embedding","index":0,"embedding":[0.0123,-0.0456]}],
 "model":"<id>",
 "usage":{"prompt_tokens":18,"total_tokens":18}}
```

Input exceeding `capabilities.max_input_tokens` returns 400 `context_length_exceeded`.

## POST /v1/rerank

Exposed only when serving a `RerankerModel` (default Demo port 7862). Only `POST /v1/rerank`, `GET /v1/models`, `GET /v1/models/{id}`, `GET /v1/edge_extension/model` and `GET /health` exist; LM and embedding endpoints return 404, and `web` is disallowed. OpenAI has no rerank endpoint: this is the Cohere / Jina format that vLLM, llama.cpp, LiteLLM, Dify and RAGFlow use. Stateless: nothing is written to disk.

| Field | Required | Mapping |
| --- | --- | --- |
| `model` | yes | Must equal the served model id, else 404 `model_not_found` |
| `query` | yes | Non-empty string (not only whitespace) |
| `documents` | yes | Non-empty list of strings or `{"text": "..."}` objects (mixed is fine) |
| `top_n` | no | Positive integer: return only the best N (all of them when N is larger). Omitted: every document |
| `return_documents` | no | Boolean, default `false`; `true` adds `"document": {"text": ...}` to each result |
| `instruction` (extension) | no | Replaces the model's default instruction (`capabilities.default_instruction`); empty or whitespace-only gives 400 |
| `timings` (extension) | no | `true` adds `timings` (`source`, `queue_ms`, `score_ms`, `prompt_tokens`, `tokens_per_second`, `total_ms`, `http_overhead_ms`) |
| any other field | — | 400 `unsupported_parameter` |

Response:

```json
{"id":"rerank-…","model":"<id>",
 "results":[{"index":1,"relevance_score":0.9821,"document":{"text":"…"}},{"index":0,"relevance_score":0.0132}],
 "usage":{"prompt_tokens":312,"total_tokens":312}}
```

`results` are sorted by `relevance_score` (within `capabilities.score_range`, 0 to 1 for Qwen3-Reranker), highest first, equal scores by `index`; `index` is the document's position in the request. `prompt_tokens` counts every query + document pair with its template. A pair over `capabilities.max_input_tokens` (template and instruction included) rejects the whole request with 400 `context_length_exceeded` (`param: documents`; the message names the document); nothing is truncated. Other capabilities: `inputs`, `default_instruction`, `encoding_statistics`, `max_concurrency` (1).

## Extensions (`/v1/edge_extension/...`)

| Endpoint | Notes |
| --- | --- |
| `GET /v1/edge_extension/model` | `{"id", "task": "lm"\|"embedding"\|"reranker", "capabilities": {...}, "web": {display name, examples, generation parameters} \| null}` |
| `GET /v1/edge_extension/conversations` | Conversations of the caller, newest first: `id`, `title`, `updated_at`, `turns` |
| `GET /v1/edge_extension/conversations/{id}/context` | Context usage: `used_tokens`, `usable_tokens`, `capacity`, `system_tokens`, `turn_tokens`, `turns`, `truncations` (turns dropped by `truncation: auto`), `resets`, `reset_after_item_ids`, `active` |
| `POST /v1/edge_extension/conversations/{id}/reset` | Clear the conversation's model KV cache and model-visible context (`cache.reset()` when live; drops stored KV snapshots) while keeping prior chat items visible in `/v1/conversations/{id}/items` and recording the reset boundary in `reset_after_item_ids`. Next `/v1/responses` starts a fresh first turn (accepting new `instructions`). Returns `409 conversation_busy` while generating |
| `POST /v1/edge_extension/conversations/{id}/count_tokens` | `{"input", "instructions"?, "modalities"?, "audio"?, "reasoning"?, "tools"?}` as the next turn would send them; generates and saves nothing. `fits`: the input fits the usable context (nothing is reserved for the answer); `fits_alone`: it would fit a new conversation; `input_tokens`, `cached_tokens`, `usable_tokens`, `room_tokens` (the longest possible answer). `counted: false` and `fits: null` when the model has no `token_count` |
| `POST /v1/edge_extension/apply-template` | `{"model","messages","tools"?}` → `{"prompt": "..."}` when the SDK offers prompt rendering; else 400 `unsupported_parameter` |

### `timings`

`{"queue_ms", "ttft_ms", "prefill_tokens", "prefill_tokens_per_second", "decode_tokens", "decode_tokens_per_second", "vision_ms", "audio_ms", "cached_tokens", "total_ms", "http_overhead_ms"}` (plus `"prefill_error_threshold"` when reported by a PNPU backend).
Values come from the SDK `statistics` (timed natively by the SDK; prefill tokens round up to 128); unavailable values are `null`.

## Health and queue

`GET /health` → `{"status":"ok"|"loading"|"closing","model":"<id>","active":bool,"queue_depth":n,"uptime_seconds":s}`.

Queue and concurrency: aligned with `model.max_concurrency` (default `1`; `K > 1` when the model supports it and the server is started with `--max-concurrency K`). Up to `K` independent requests run concurrently (interleaved streaming); requests targeting the same `conversation` serialize in FIFO order; excess requests wait FIFO (default depth 16, beyond → 429 `queue_full`; wait timeout 300 s → 503 `queue_timeout`). Active conversations share a `K`-slot LRU hot KV pool, transparently spilling to and reloading from disk snapshots beyond `K`. A client that disconnects while waiting leaves the queue.


## Video Inputs & `video_options` (v0.8.0)

Models declaring `"video"` in `capabilities.inputs` and a `capabilities.video_preprocessing` schema accept video files via:

- `POST /v1/chat/completions`: `{"type": "file", "file": {"file_id": "file-..."}}` (uploaded through `POST /v1/files`) or `{"type": "video_url", "video_url": {"url": "data:video/mp4;base64,..."}}`.
- `POST /v1/responses`: `{"type": "input_video", "file_id": "file-..."}`, `{"type": "input_video", "video_url": "data:video/mp4;base64,..."}`, or `{"type": "input_file", "file_id": "file-..."}`.

Optional request field `video_options` (JSON object) is validated against `capabilities.video_preprocessing.supported_options` (or `parameters`) and forwarded to the model SDK (including `count_tokens`). Unsupported keys or video/options requests sent to non-video models (e.g. text-only LMs such as LFM3) return HTTP `400` (`unsupported_parameter` / `unsupported_content`).

When `timings: true` is requested and the SDK reports video preprocessing time, `timings.video_preprocess_ms` is returned alongside `vision_ms`. The Web UI hides video upload and `video_options` controls automatically when the model does not declare video capability, and dynamically renders only the supported `video_options` fields declared by the active model.
