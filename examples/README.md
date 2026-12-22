# Examples

## Overview

### PNPU backend

All PNPU examples default to **LM `Q4_0` + ViT `Q8_0`** (`models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu` and `models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu`):

| Example | What it shows |
| --- | --- |
| [python/01_text_chat_pnpu.py](python/01_text_chat_pnpu.py) | Streaming text chat with `Runtime(pnpu=PnpuOptions(...))`, `--kv-cache-type`, and `--context-length` |
| [python/02_image_chat_pnpu.py](python/02_image_chat_pnpu.py) | Image understanding (`samples/images/sample_frame.png`) with `--max-image-tokens` |
| [python/04_video_chat_pnpu.py](python/04_video_chat_pnpu.py) | Video understanding (`T=2` + `smart_resize` + Mixed Batch), `inspect_video`, `preprocess_video`, `count_tokens`, `video_options`, and `--max-video-tokens` |
| [python/05_multi_turn_pnpu.py](python/05_multi_turn_pnpu.py) | Multi-turn video `DynamicCache` reuse, `save()` / `DynamicCache.load()`, `cache.query()`, and `cache.reset()` |
| [python/06_concurrency_pnpu.py](python/06_concurrency_pnpu.py) | Concurrent text and video sessions with isolated `DynamicCache`s (`--max-concurrency 2`) |
| [python/07_tool_calling_pnpu.py](python/07_tool_calling_pnpu.py) | Two-turn tool calling with `DynamicCache` reuse (`role="tool"`) and `response_format=json_schema` structured output |

### QNN backend

| Example | What it shows |
| --- | --- |
| [python/01_text_chat.py](python/01_text_chat.py) | Streaming text chat (`--async-init` on by default; `--no-async-init` to disable) |
| [python/02_image_chat.py](python/02_image_chat.py) | Image understanding with 3-layer DeepStack injection |
| [python/04_video_chat.py](python/04_video_chat.py) | Video understanding, `inspect_video`, `preprocess_video`, `count_tokens`, and time-sliced `video_options` |
| [python/05_multi_turn.py](python/05_multi_turn.py) | Multi-turn `DynamicCache` reuse, `save()` / `DynamicCache.load()`, `cache.query()`, and `cache.reset()` |
| [python/06_concurrency.py](python/06_concurrency.py) | Concurrent text and video sessions with isolated `DynamicCache`s (`max_concurrency=4`) |
| [python/07_tool_calling.py](python/07_tool_calling.py) | Two-turn tool calling with `DynamicCache` reuse (`role="tool"`) and `response_format=json_schema` structured output |

## Before you run

Complete [Install](../README.md#1-install) and [Get the model](../README.md#2-get-the-model). Run every command from the Demo root in the activated environment. Stop the Web Demo first; examples and the Web Demo share the NPU.

## Python examples

### 01_text_chat_pnpu.py

Run streaming text generation with `PnpuOptions` (download the default `Q4_0 + Q8_0` `.pnpu` pair first per [Get the model](../README.md#pnpu-backend)):

```bash
python examples/python/01_text_chat_pnpu.py
```

| Option | Default | Effect |
| --- | --- | --- |
| `--model-file` | `models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu` | Path to the encrypted LM `.pnpu` file (env: `QWEN3_VL_PNPU_MODEL`) |
| `--context-length` | `auto` | Context capacity (`auto` → `8192`, or integer `>= 512`) |
| `--kv-cache-type` | `auto` | KV cache precision (`auto` → `q8_0`, `f16`, or `q8_0`) |
| `--performance-mode` | `burst` | `PnpuOptions` hardware performance mode |
| `--device-id` | `0` | Hexagon HTP device index |

Example output:

```text
The capital of France is Paris.
finish_reason: stop
```

### 02_image_chat_pnpu.py

Describe the bundled sample frame (`samples/images/sample_frame.png`) using `Q4_0 + mmproj-Q8_0`:

```bash
python examples/python/02_image_chat_pnpu.py
```

| Option | Default | Effect |
| --- | --- | --- |
| `--model-file` | `models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu` | Path to the encrypted LM `.pnpu` file (env: `QWEN3_VL_PNPU_MODEL`) |
| `--mmproj-file` | `models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu` | Path to the encrypted projector `.pnpu` file (env: `QWEN3_VL_PNPU_MMPROJ`) |
| `--image` | `samples/images/sample_frame.png` | Sample image path (env: `QWEN3_VL_IMAGE`) |
| `--max-image-tokens` | `auto` | Per-image visual token cap (`auto` → `1024`, `64..4096`) |

Example output:

```text
A man in a light blue polo shirt stands with his back to the camera, facing a wooden door. He appears to be about to enter or is in the process of opening the door, which has a modern silver handle and lock. The door is set into a wall with stone and wood paneling.
```

### 04_video_chat_pnpu.py

Inspect container metadata, summarize `samples/videos/home_security_nvr.mp4` (`T=2` temporal frame pairs + `smart_resize` + Mixed Batch prefill), preview preprocessing, count tokens, and query a time-sliced segment with `video_options`:

```bash
python examples/python/04_video_chat_pnpu.py
```

| Option | Default | Effect |
| --- | --- | --- |
| `--model-file` | `models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu` | Path to the encrypted LM `.pnpu` file (env: `QWEN3_VL_PNPU_MODEL`) |
| `--mmproj-file` | `models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu` | Path to the encrypted projector `.pnpu` file (env: `QWEN3_VL_PNPU_MMPROJ`) |
| `--video` | `samples/videos/home_security_nvr.mp4` | Sample video path (env: `QWEN3_VL_VIDEO`) |
| `--max-video-tokens` | `auto` | Video visual token budget (`auto` → `1500`, `128..4096`) |

Example output:

```text
Container metadata: {'codec': 'h264', 'duration_s': 39.96, 'format': 'mp4', 'fps': 25.0, 'frame_count': 999, 'has_audio': False, 'height': 720, 'keyframes': 40, 'path': 'samples/videos/home_security_nvr.mp4', 'size_bytes': 16875929, 'width': 1280}
Full video answer: A man in a blue shirt is seen walking towards a door and then he walks into a house. A woman opens the door to him and he walks inside. The scene then cuts to a man in a black hoodie walking through a server room.
[stats] video_preprocess_ms=329.1 vision_ms=1471.9 ttft_ms=3072.5 decode_tps=9.9
Preprocessed: mode=frames frames=8 units=4 est_tokens=1400 timestamps=[2.0, 3.44, 4.84, 6.28, 7.72, 9.16, 10.56, 12.0] frame_shape=(448, 800, 3) total_ms=171.9
Token plan: {'cached_tokens': 0, 'context_capacity': 8192, 'context_usable_tokens': 8190, 'fits': True, 'image_count': 0, 'image_tokens': 0, 'input_tokens': 1465, 'media_tokens': 1400, 'new_prefill_tokens': 1465, 'new_tokens': 1465, 'remaining_tokens': 6725, 'reserved_output_tokens': 64, 'video_count': 1, 'video_frames': 8, 'video_tokens': 1400}
Sliced segment answer: A man in a blue shirt and cap approaches a wooden door, opens it, and enters. The scene transitions to a different setting where a man in a red shirt and black pants is holding a phone while standing next to a woman in a green shirt near some bushes.
```

### 05_multi_turn_pnpu.py

Run multi-turn video Q&A with `DynamicCache.save()` / `DynamicCache.load()`, inspect `system_tokens` / `turn_tokens` via `cache.query()`, and clear KV state with `cache.reset()`:

```bash
python examples/python/05_multi_turn_pnpu.py
```

Example output:

```text
Video Turn 1: The video shows a man entering a house, followed by scenes of a person in a hoodie inside a home and then a person walking through a server room.
Saved KV snapshot: {'logical_history_tokens': 1493, 'milliseconds': 182.1, 'path': '/tmp/qwen3_vl_pnpu_kv_...', 'total_bytes': 220188536, 'turns': 1}
Video Turn 2 (restored, cached_tokens=1493): The scene is indoors, as it features a house interior with a living room and a server room.
Context Turn 1: OK. | cache: {'context_capacity': 8192, 'context_usable_tokens': 8190, 'logical_history_tokens': 33, 'remaining_tokens': 8157, 'system_tokens': 11, 'turn_tokens': [22], 'turns': 1, 'valid': True}
Context Turn 2: Your favorite city is Chengdu. | cache: {'context_capacity': 8192, 'context_usable_tokens': 8190, 'logical_history_tokens': 59, 'remaining_tokens': 8131, 'system_tokens': 11, 'turn_tokens': [22, 26], 'turns': 2, 'valid': True}
After reset: {'context_capacity': 8192, 'context_usable_tokens': 8190, 'logical_history_tokens': 0, 'remaining_tokens': 8190, 'system_tokens': 0, 'turn_tokens': [], 'turns': 0, 'valid': True}
After reset Turn 1: Actually, I don’t know your favorite city — since you’re the one who gets to choose it!
```

### 06_concurrency_pnpu.py

Run concurrent multi-turn text and video sessions with isolated `DynamicCache`s:

```bash
python examples/python/06_concurrency_pnpu.py
```

| Option | Default | Effect |
| --- | --- | --- |
| `--max-concurrency` | `2` | Number of concurrent KV slots (`1..64`) |

Example output:

```text
[Text session] turn1='OK.'
  turn2(cached=33)='Orion.'
[Video session] turn1='The video shows a man in a blue shirt and cap pressing a button on a stone wall, followed by scenes of a woman standing at a door, a thief inside a house, and a person working in a server room.'
  turn2(cached=1508)='The scenes are a mix of indoors and outdoors, with the man pressing a button indoors, the woman at a door outdoors, and the thief and server room scenes'
```

### 07_tool_calling_pnpu.py

Run a two-turn function calling loop (`tools` + `role="tool"` with `DynamicCache` reuse) and `response_format=json_schema` structured output:

```bash
python examples/python/07_tool_calling_pnpu.py
```

Example output:

```text
=== 1. Two-turn Tool Calling (DynamicCache) ===
Round 1 finish_reason: tool_calls
Tool call: get_weather({"city":"Beijing"}) [id=call_90a1b2c30001]
Round 2 answer: The weather in Beijing right now is sunny with a temperature of 18°C.
Round 2 cached_tokens: 172

=== 2. Structured Output (response_format=json_schema) ===
JSON output: {
  "city": "Beijing",
  "sunny": true,
  "temp_c": 18
}
```

### 01_text_chat.py

Run streaming text generation:

```bash
python examples/python/01_text_chat.py
```

| Option | Default | Effect |
| --- | --- | --- |
| `--async-init` / `--no-async-init` | on | Enable multi-shard accelerated loading (`async_init=True`; pass `--no-async-init` to disable) |

Example output:

```text
The capital of France is Paris.
finish_reason: stop
```

### 02_image_chat.py

Describe the bundled sample frame (`samples/images/sample_frame.png`):

```bash
python examples/python/02_image_chat.py
```

Example output:

```text
A man in a light blue polo shirt stands with his back to the camera, facing a wooden door. He appears to be preparing to enter or exit the building. The door has a modern design with horizontal wood panels, a metal handle, and a keyhole. To the right, the wall is made of stacked stone tiles.
```

### 04_video_chat.py

Inspect container metadata, summarize the bundled sample video (`samples/videos/home_security_nvr.mp4`), preview preprocessing, count tokens, and query a time-sliced segment with `video_options`:

```bash
python examples/python/04_video_chat.py
```

Example output:

```text
Container metadata: {'codec': 'h264', 'duration_s': 39.96, 'format': 'mp4', 'fps': 25.0, 'frame_count': 999, 'has_audio': False, 'height': 720, 'keyframes': 40, 'path': 'samples/videos/home_security_nvr.mp4', 'size_bytes': 16875929, 'width': 1280}
Full video answer: The video shows a man in a blue shirt and cap approaching a door, then a woman in a white dress opening it. Inside, a masked man stands in a living room, and later, he walks through a server room with glowing green lights.
[stats] video_preprocess_ms=347.0 vision_ms=948.6 ttft_ms=1436.0 decode_tps=17.0
Preprocessed: mode=frames frames=8 units=4 est_tokens=720 timestamps=[2.0, 3.44, 4.84, 6.28, 7.72, 9.16, 10.56, 12.0] frame_shape=(320, 576, 3) total_ms=174.5
Token plan: {'cached_tokens': 0, 'context_capacity': 8192, 'context_usable_tokens': 8158, 'fits': True, 'image_count': 0, 'image_tokens': 0, 'input_tokens': 774, 'media_tokens': 720, 'new_prefill_tokens': 774, 'reserved_output_tokens': 64, 'video_count': 1, 'video_frames': 8, 'video_tokens': 720}
Sliced segment answer: A man in a blue shirt and cap approaches a wooden door, then opens it to reveal a woman in a green shirt holding a phone. The scene shifts to a different door, where a man in a red shirt is taking a photo of a woman with a phone.
```

### 05_multi_turn.py

Run multi-turn video Q&A with `DynamicCache.save()` / `DynamicCache.load()`, inspect `system_tokens` / `turn_tokens` via `cache.query()`, and clear KV state with `cache.reset()`:

```bash
python examples/python/05_multi_turn.py
```

Example output:

```text
Video Turn 1: A man in a blue shirt and cap is seen from behind, reaching for a door handle, while a woman in a green skirt stands outside a house, and a masked man is seen inside a room, followed by a scene of a man walking through a server room with a laptop.
Saved KV snapshot: {'logical_history_tokens': 828, 'milliseconds': 276.8, 'path': '/tmp/qwen3_vl_kv_...', 'total_bytes': 61047408, 'turns': 1}
Video Turn 2 (restored, cached_tokens=828): The scene is a mix of both, with some outdoor shots of a house and indoor shots of a room and server room.
Context Turn 1: OK. | cache: {'context_capacity': 8192, 'context_usable_tokens': 8158, 'logical_history_tokens': 22, 'remaining_tokens': 8136, 'system_tokens': 0, 'turn_tokens': [22], 'turns': 1, 'valid': True}
Context Turn 2: Your favorite city is Chengdu. | cache: {'context_capacity': 8192, 'context_usable_tokens': 8158, 'logical_history_tokens': 45, 'remaining_tokens': 8113, 'system_tokens': 0, 'turn_tokens': [22, 23], 'turns': 2, 'valid': True}
After reset: {'context_capacity': 8192, 'context_usable_tokens': 8158, 'logical_history_tokens': 0, 'remaining_tokens': 8158, 'system_tokens': 0, 'turn_tokens': [], 'turns': 0, 'valid': True}
```

### 06_concurrency.py

Run concurrent text and video sessions with isolated `DynamicCache` instances (`max_concurrency=4`):

```bash
python examples/python/06_concurrency.py
```

Example output:

```text
[Text session] turn1='OK.'
  turn2(cached=22)='Orion.'
[Video session] turn1='A man in a blue shirt and cap is seen approaching a door, while a masked intruder sneaks into a house, and a technician walks through a server room with a laptop.'
  turn2(cached=811)='The video shows both indoor and outdoor scenes, including a house entrance and a server room.'
```

### 07_tool_calling.py

Run a two-turn tool-calling loop with `DynamicCache` KV reuse (`tool_calls` → `role="tool"`) followed by grammar-constrained `response_format=json_schema` structured output:

```bash
python examples/python/07_tool_calling.py
```

Example output:

```text
=== 1. Two-turn Tool Calling (DynamicCache) ===
Round 1 finish_reason: tool_calls
Tool call: get_weather({"city":"Beijing"}) [id=call_90a1b2c30001]
Round 2 answer: The weather in Beijing right now is sunny with a temperature of 18°C.
Round 2 cached_tokens: 166

=== 2. Structured Output (response_format=json_schema) ===
JSON output: {
  "city": "Beijing",
  "sunny": true,
  "temp_c": 18
}
```
