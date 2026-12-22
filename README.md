# Qwen3-VL-4B

Qwen3-VL-4B answers questions about text, images, offline videos, and live hardware-decoded video streams on a Qualcomm NPU (with 8192-token Multi-CL context, 5-bucket aspect-ratio vision encoder, 3-layer DeepStack injection, `DynamicCache` KV persistence/reset, multi-concurrency, native tool calling, and JSON Schema structured output).

## 1. Install

### Prepare the device

Use a compatible Linux device with Aidlux LMS and the required drivers, DSP firmware and BSP/FastRPC support. The SDK includes its QNN runtime libraries; no separate QNN installation or path configuration is required.

Check the activation:

```bash
sudo lms check
```

Continue only when it returns true.

### Install the Demo and SDK

Use Python 3.10–3.12. Create and activate the Demo environment, then install:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

This installs the SDK, the Web Demo and the Hugging Face CLI. To use only the SDK in your own application, see the [SDK installation](sdk/README.md#install).

## 2. Get the model

### PNPU backend

Run Pandora encrypted `.pnpu` packages from [APLUX-Pandora/Qwen3-VL-4B](https://huggingface.co/APLUX-Pandora/Qwen3-VL-4B) (`targets/pnpu/`) on the bundled PNPU backend. A single `.pnpu` set runs across all supported SoCs — QCS8550, QCS9075, QCS8625, QCS8275 — with Aidlux LMS authorization (see [Model setup — PNPU backend](docs/MODEL_SETUP.md#pnpu-backend)).

All PNPU examples default to **LM `Q4_0` + ViT `Q8_0`**. Tested `.pnpu` variants under `targets/pnpu/`:

| Component | Tested variants | File in `APLUX-Pandora/Qwen3-VL-4B` |
| --- | --- | --- |
| Language model (`model_file`) | **`Q4_0` (recommended)** | `targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu` |
| Language model (`model_file`) | `Q4_K_M` | `targets/pnpu/Qwen3-VL-4B-Instruct-Q4_K_M.pnpu` |
| Vision projector (`mmproj_file`) | **`Q8_0` (recommended)** | `targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu` |
| Vision projector (`mmproj_file`) | `F16` | `targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-F16.pnpu` |
| Vision projector (`mmproj_file`) | `F32` | `targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-F32.pnpu` |

For a private model, run `hf auth login` first. Download the recommended pair (**LM `Q4_0` + ViT `Q8_0`**) into `models/targets/pnpu/`:

```bash
hf download APLUX-Pandora/Qwen3-VL-4B --local-dir models \
  --include "targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu" \
  --include "targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu"
```

### QNN backend

Download the shared files and one device target. The commands below use QCS8550; for another device, use the folder in the [targets table](docs/MODEL_SETUP.md#targets).

For a private model, run `hf auth login` first.

```bash
hf download APLUX-Pandora/Qwen3-VL-4B --local-dir models --exclude "targets/*" --exclude "media/*" --exclude README.md --exclude .gitattributes
hf download APLUX-Pandora/Qwen3-VL-4B --local-dir models --include "targets/qcs8550_qnn248/*"
```

## 3. Run the Web Demo

Three complementary Web Demos are included (see [demo/README.md](demo/README.md)):

1. **OpenAI API & Chat Web UI** (offline text, image, and uploaded video Q&A with `VIDEO_OPTIONS` controls):
   ```bash
   sh openai/start.sh --backend pnpu \
     --model-file models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu \
     --mmproj-file models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu \
     --port 7860
   ```
2. **GStreamer Streaming VLM Web Demo** (real-time 1–4 stream NV12 video understanding with TDMA staggered Sync Delay, live prompt switching, and subtitled RTSP output for VLC / ffplay):
   ```bash
   bash demo/gstreamer/run.sh --model models --port 8081 --rtsp-port 8554
   ```
3. **GStreamer Live HUD Dashboard Web Demo** (independent 1–8 stream dashboard with real-time per-stream FPS / tok/s / TTFT, dynamic CPU bars, and memory sparklines hardware-composited directly into `1920×1080 @ 25 fps` RTSP):
   ```bash
   bash demo/gstreamer-hud/run.sh --model models --port 8082 --rtsp-port 8554
   ```

## 4. Python Usage

In the same environment, from the Demo root. Omitting sampling parameters defaults to greedy decoding. Recommended sampling profiles (shared by both PNPU and QNN backends):

| Mode | `do_sample` | `temperature` | `top_p` | `top_k` | `presence_penalty` |
| --- | --- | --- | --- | --- | --- |
| Vision-Language (VL) | `True` | `0.7` | `0.8` | `20` | `1.5` |
| Text-only | `True` | `1.0` | `1.0` | `40` | `2.0` |

### PNPU backend

```python
from pandora_qwen3_vl import LanguageModel

with LanguageModel.from_pretrained(
    backend="pnpu",
    model_file="models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu",
    mmproj_file="models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu",
) as model:
    result = model.generate(
        [{
            "role": "user",
            "content": [
                {"type": "image", "image": "samples/images/sample_frame.png"},
                {"type": "text", "text": "Describe what is happening in this image concisely."},
            ],
        }],
        max_new_tokens=64,
        do_sample=True,
        temperature=0.7,
        top_p=0.8,
        top_k=20,
        repetition_penalty=1.0,
        presence_penalty=1.5,
    )
    print(result.text)
```

### QNN backend

```python
from pandora_qwen3_vl import LanguageModel

with LanguageModel.from_pretrained("models", backend="qnn") as model:
    result = model.generate(
        [{
            "role": "user",
            "content": [
                {"type": "image", "image": "samples/images/sample_frame.png"},
                {"type": "text", "text": "Describe what is happening in this image concisely."},
            ],
        }],
        max_new_tokens=64,
        do_sample=True,
        temperature=0.7,
        top_p=0.8,
        top_k=20,
        repetition_penalty=1.0,
        presence_penalty=1.5,
    )
    print(result.text)
```

More in the [Python API](sdk/PYTHON_API.md), [Video options](docs/VIDEO_OPTIONS.md), and [examples](examples/README.md).

## 5. OpenAI API

Start the OpenAI-compatible HTTP server on the board (with or without the Web UI):

### PNPU backend

```bash
sh openai/start.sh --backend pnpu \
  --model-file models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu \
  --mmproj-file models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu \
  --port 7860
```

### QNN backend

```bash
sh openai/start.sh --model-dir models --backend qnn --port 7860          # API + Web UI
sh openai/start.sh --model-dir models --backend qnn --port 7860 --no-web # API only
```

In a second terminal on the device, from the Demo root:

```bash
source .venv/bin/activate
pip install -r openai/requirements.txt
```

Then call it from any OpenAI SDK client:

```python
import base64
from pathlib import Path
from openai import OpenAI

data_b64 = base64.b64encode(Path("samples/images/sample_frame.png").read_bytes()).decode("ascii")
client = OpenAI(base_url="http://127.0.0.1:7860/v1", api_key="not-needed")
resp = client.chat.completions.create(
    model="qwen3-vl-4b",
    messages=[{
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data_b64}"}},
            {"type": "text", "text": "Describe what is happening in this image concisely."},
        ],
    }],
    max_tokens=64,
    temperature=0.7,
    top_p=0.8,
    presence_penalty=1.5,
    extra_body={"top_k": 20, "repetition_penalty": 1.0},
)
print(resp.choices[0].message.content)
```

See [openai/README.md](openai/README.md) and [openai/HTTP_API.md](openai/HTTP_API.md) for image/video uploads, `video_options`, tool calling, structured output, and concurrency examples.

## 6. GStreamer

`pandoraqwen3vl` adds trigger-driven multi-stream real-time video understanding directly on hardware-decoded `NV12 (GBM)` frames with live UTF-8 subtitle rendering (`pandoraoverlay`):

```bash
source gstreamer/setup_env.sh
MODEL=models bash gstreamer/examples/01_quick_start.sh
```

Open the printed `rtsp://` address in VLC or ffplay on your computer. More in the [GStreamer guide](gstreamer/README.md): the pipeline, the GStreamer basics and advanced examples.

## Documentation

- [Model setup](docs/MODEL_SETUP.md): device requirements, targets, download and folder layout
- [SDK setup](sdk/README.md): SDK-only installation and native payload
- [Python API](sdk/PYTHON_API.md): every public class, method and parameter
- [Runtime API](sdk/RUNTIME_API.md): device and execution settings
- [C ABI](docs/C_ABI.md): native integration
- [Video preprocessing options](docs/VIDEO_OPTIONS.md): sampling modes and frame budgets
- [Examples](examples/README.md): runnable Python examples
- [OpenAI API guide](openai/README.md) & [HTTP API](openai/HTTP_API.md): OpenAI-compatible server and Web UI
- [GStreamer guide](gstreamer/README.md) & [Plugin API](gstreamer/PLUGIN_API.md): multi-stream `pandoraqwen3vl` + `pandoraoverlay`
- [Web Demos overview](demo/README.md): OpenAI Chat UI, GStreamer RTSP Web Demo, and GStreamer Live HUD Dashboard Web Demo

## License

See [LICENSING.md](LICENSING.md), [NOTICE](NOTICE) and [LICENSES](LICENSES/).
