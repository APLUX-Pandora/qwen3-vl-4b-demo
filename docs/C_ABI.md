# C ABI

`sdk/include/qwen3_vl.h` · `sdk/lib/libqwen3_vl.so` · Multimodal text, image, and video inference on Qualcomm HTP.

## Build and link

First install the shipped Pandora Runtime wheel into your Python environment (required to provide `libpandora_runtime.so.5`):

```bash
python -m pip install sdk/wheels/pandora_runtime-*.whl
```

From the Demo root, compile against the shipped header and library; the library carries its QNN runtime:

```bash
runtime_dir=$(python -c "import pathlib,pandora_runtime; print(pathlib.Path(pandora_runtime.__file__).parent)")
cc -std=c99 -I sdk/include your_app.c -L sdk/lib -L"$runtime_dir" -Wl,--no-as-needed -l:libpandora_runtime.so.5 -Wl,--as-needed -Wl,-rpath,"$runtime_dir" -lqwen3_vl -Wl,-rpath,'$ORIGIN/sdk/lib' -o your_app
```

`libqwen3_vl.so` is a thin ABI dispatcher that loads `sdk/lib/pnpu/libqwen3_vl_pnpu.so` (PNPU, self-contained with bundled Hexagon DSP kernels) or `sdk/lib/qnn248/libqwen3_vl_qnn.so` (QNN) on demand via `dlopen()`, keeping PNPU and QNN FastRPC/CDSP runtimes isolated without changing the C link command above.

## Lifecycle

```text
qwen3_vl_model_open -> qwen3_vl_cache_create -> qwen3_vl_request_submit -> qwen3_vl_request_wait -> qwen3_vl_request_destroy -> qwen3_vl_cache_destroy -> qwen3_vl_model_close
```

## Functions

| Function | Purpose | Returns |
| --- | --- | --- |
| `qwen3_vl_model_open(model_dir, options_json, &model)` | Open model with default Runtime (`max_concurrency`, `async_init` (defaults to `true`; pass `"async_init": false` for 1-thread serial init), `load_threads` (defaults to `3`, positive integer, effective on PNPU when `async_init=true`), `video_decode_workers`) | `qwen3_vl_status_t` |
| `qwen3_vl_model_open_with_runtime(model_dir, options_json, runtime, &model)` | Open model bound to an explicit `pandora_runtime_t*` handle (`pandora_runtime_create_v7` supports multi-NPU `device_ids` for PNPU; `NULL` for default single-NPU `0`) | `qwen3_vl_status_t` |
| `qwen3_vl_last_error()` | Return thread-local diagnostic message for the last failed call | `const char*` |
| `qwen3_vl_model_query(model, &caps_json)` | Query capabilities JSON (`video_preprocessing`, `max_concurrency`, `async_init`, `load_threads`, `cache_snapshot`, `tools`, `parallel_tool_calls`, `tool_format`, `response_format`) | `qwen3_vl_status_t` |
| `qwen3_vl_model_close(model)` | Release model resources | `void` |
| `qwen3_vl_inspect_video(model, video_path, &meta_json)` | Probe MP4/MOV metadata without pixel decoding | `qwen3_vl_status_t` |
| `qwen3_vl_preprocess_video(model, video_path, video_options_json, include_frames, &meta_json, &rgb_buf, &rgb_bytes)` | Decode planned RGB8 frames via the native video decoder | `qwen3_vl_status_t` |
| `qwen3_vl_count_tokens(model, cache, request_json, &plan_json)` | Compute exact prompt + visual token budget | `qwen3_vl_status_t` |
| `qwen3_vl_cache_create` / `qwen3_vl_cache_destroy` | Create / destroy a `DynamicCache` KV lease | `qwen3_vl_status_t` / `void` |
| `qwen3_vl_cache_query` / `qwen3_vl_cache_reset` | Query `system_tokens`/`turn_tokens` or reset KV cache | `qwen3_vl_status_t` |
| `qwen3_vl_cache_save` / `qwen3_vl_cache_load` | Save / restore atomic KV snapshot directory | `qwen3_vl_status_t` |
| `qwen3_vl_request_submit` / `qwen3_vl_request_submit_v2` / `qwen3_vl_request_wait` / `qwen3_vl_request_cancel` / `qwen3_vl_request_destroy` | Async streaming inference (`_v2` adds structured `qwen3_vl_event_cb` for `text_delta` / `tool_call_delta` / `done`; K=1 & K>=2) | `qwen3_vl_status_t` / `void` |
| `qwen3_vl_free_string` / `qwen3_vl_free_buffer` | Free library-allocated strings and frame buffers | `void` |

**Backend & PNPU `options_json`:** In addition to `max_concurrency`, `async_init` (defaults to `true`; pass `"async_init": false` to fall back to 1-thread serial initialization), `load_threads` (defaults to `3`, positive integer, effective on PNPU when `async_init=true`), and `video_decode_workers`, `options_json` accepts `backend` (`"pnpu"` | `"qnn"`, default `"pnpu"`), `model_file`, `mmproj_file`, `context_length` (`"auto"` or integer `>= 512`), `kv_cache_type` (`"auto"` → `"q8_0"`, `"f16"` | `"q8_0"`), and `max_image_tokens` (`"auto"` → `1024`, `64..4096`), and `max_video_tokens` (`"auto"` → `1500`, `128..4096`). When `model_file` is supplied (encrypted `.pnpu` only; unencrypted files are rejected with `QWEN3_VL_ERR_INPUT`), `model_dir` may be `NULL` or `""`. Both backends verify live Aidlux LMS activation (returning `QWEN3_VL_ERR_AUTH` if not activated), and cross-backend option mismatches return `QWEN3_VL_ERR_UNSUPPORTED`.

**PNPU `prefill_error_threshold` (`request_json`):** Alongside sampling parameters (`do_sample`, `temperature`, `top_p`, `top_k`, `repetition_penalty`, `presence_penalty`, `frequency_penalty`, `seed`), PNPU accepts optional integer `prefill_error_threshold` (`0..99`, `0` = off / full-speed W8A8 default; `1..99` enables adaptive W8A16 residual recovery, e.g. `10` for near-FP16 accuracy or `20` for Pareto balance; omitted or `null` resets to `0` per request without reloading; reported in `statistics.prefill_error_threshold`). Non-integer or out-of-range values return `QWEN3_VL_ERR_INPUT`; passing a non-null value on the QNN backend returns `QWEN3_VL_ERR_UNSUPPORTED`.

**System prompt:** The default system prompt is `""` (empty string; reported in `qwen3_vl_model_query` as `default_system_prompt`). To customize it, pass a leading `{"role": "system", "content": "..."}` (or `"developer"`) entry in the `messages` array of `request_json` on the first turn of a conversation. Leading/trailing whitespace is trimmed and template control tokens are rejected with `QWEN3_VL_ERR_INPUT`.

**Tool calling & structured output:** `request_json` optionally accepts `tools`, `tool_choice` (`"auto"` / `"none"` / `"required"` / function selector), `parallel_tool_calls` (`bool`), and `response_format` (`text` / `json_object` / `json_schema`). `messages` accepts `role="tool"` entries and `assistant.tool_calls` (both flat and OpenAI-nested formats). Use `qwen3_vl_request_submit_v2` with `qwen3_vl_event_cb` to receive structured `tool_call_delta` JSON events during streaming; `out_result_json` includes `"tool_calls"` and `"finish_reason": "tool_calls"`. The legacy `qwen3_vl_request_submit` entry point remains 100% backward-compatible.

## Error codes

| Code | Meaning | What the caller should do |
| --- | --- | --- |
| `QWEN3_VL_OK` (0) | Success | Continue normally |
| `QWEN3_VL_ERR_INPUT` (1) | Invalid argument, malformed JSON, out-of-range `video_options`, or `context_length_exceeded` | Fix request inputs or reduce frame budget |
| `QWEN3_VL_ERR_UNSUPPORTED` (2) | Unsupported feature or model-incompatible `video_options` key | Remove unsupported parameter |
| `QWEN3_VL_ERR_BUSY` (3) | Cache or all concurrency slots busy | Wait for in-flight request to finish or retry |
| `QWEN3_VL_ERR_CLOSED` (4) | Model or cache already closed | Re-open before issuing new calls |
| `QWEN3_VL_ERR_RESOURCE` (5) | Allocation or I/O failure | Free memory / verify file paths and permissions |
| `QWEN3_VL_ERR_AUTH` (6) | LMS / AIDEM / PNPU authorization failure | Verify `sudo lms check` |
| `QWEN3_VL_ERR_BACKEND` (7) | QNN / Genie backend error | Check device NPU availability and model target |
| `QWEN3_VL_ERR_INTERNAL` (8) | Unexpected server/library error | Inspect error message and reopen model |

## Threads and ownership

Models and caches are process-local. Up to `max_concurrency` concurrent requests may run across separate `DynamicCache` handles; a single cache may serve one active request at a time. Callers own all returned JSON strings and frame buffers and must release them with `qwen3_vl_free_string` / `qwen3_vl_free_buffer`.

## Example

See the Python binding in [sdk/python/pandora_qwen3_vl](../sdk/python/pandora_qwen3_vl/) and runnable scripts in [examples/README.md](../examples/README.md).
