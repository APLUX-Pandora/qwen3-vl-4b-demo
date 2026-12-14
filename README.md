# Qwen3-VL-4B

Qwen3-VL-4B answers questions about text, images, offline videos, and live hardware-decoded video streams on a Qualcomm NPU (with 8192-token Multi-CL context, 5-bucket aspect-ratio vision encoder, 3-layer DeepStack injection, `DynamicCache` KV persistence/reset, and multi-concurrency).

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
   sh openai/start.sh --model-dir models --port 7860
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

In the same environment, from the Demo root:

```python
from pandora_qwen3_vl import LanguageModel

with LanguageModel.from_pretrained("models") as model:
    result = model.generate(
        [{
            "role": "user",
            "content": [
                {"type": "video", "video": "samples/videos/home_security_nvr.mp4"},
                {"type": "text", "text": "Summarize what happens in this video concisely."},
            ],
        }],
        max_new_tokens=64,
        do_sample=True,
        temperature=0.7,
        top_p=0.8,
        top_k=20,
        repetition_penalty=1.0,
        presence_penalty=1.5,
        video_options={"sampling": "fps", "fps": 1.0, "max_frames": 8},
    )
    print(result.text)
```

The Python SDK and OpenAI HTTP API use universal greedy decoding when sampling parameters are omitted (`do_sample=False`, `temperature=1.0`, `top_p=1.0`, `top_k=0`, `repetition_penalty=1.0`, `presence_penalty=0.0`, unlimited `max_new_tokens`). For recommended generation quality and repetition avoidance, pass the official Qwen3-VL-4B sampling profiles below (source: `Qwen/Qwen3-VL-4B-Instruct` `README.md` Generation Hyperparameters + `generation_config.json`, recorded in `models.json` `recommended_generation`). The OpenAI Web UI automatically switches between the VL and Text-only presets based on session modality, bundled examples pass the matching profile explicitly, and the GStreamer plugin/demos default to the VL profile:

| Profile | `do_sample` | `temperature` | `top_p` | `top_k` | `repetition_penalty` | `presence_penalty` |
| --- | --- | --- | --- | --- | --- | --- |
| SDK / HTTP API default (omitted) | `False` (greedy) | `1.0` | `1.0` | `0` | `1.0` | `0.0` |
| Official recommended — Vision-Language (VL, Demo/Web/GStreamer default) | `True` | `0.7` | `0.8` | `20` | `1.0` | `1.5` |
| Official recommended — Text-only | `True` | `1.0` | `1.0` | `40` | `1.0` | `2.0` |

More in the [Python API](sdk/PYTHON_API.md), [Video options](docs/VIDEO_OPTIONS.md), and [examples](examples/README.md).

## 5. OpenAI API

Start the OpenAI-compatible HTTP server on the board (with or without the Web UI):

```bash
sh openai/start.sh --model-dir models --port 7860          # API + Web UI (default)
sh openai/start.sh --model-dir models --port 7860 --no-web # API only
```

In a second terminal on the device, from the Demo root:

```bash
source .venv/bin/activate
pip install -r openai/requirements.txt
```

Then call it from any OpenAI SDK client:

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:7860/v1", api_key="not-needed")
with open("samples/videos/home_security_nvr.mp4", "rb") as f:
    uploaded = client.files.create(file=f, purpose="user_data")
resp = client.chat.completions.create(
    model="qwen3-vl-4b",
    messages=[{
        "role": "user",
        "content": [
            {"type": "file", "file": {"file_id": uploaded.id}},
            {"type": "text", "text": "Summarize what happens in this video concisely."},
        ],
    }],
    max_tokens=64,
    temperature=0.7,
    top_p=0.8,
    presence_penalty=1.5,
    extra_body={
        "top_k": 20,
        "repetition_penalty": 1.0,
        "video_options": {"sampling": "fps", "fps": 1.0, "max_frames": 8},
    },
)
print(resp.choices[0].message.content)
```

See [openai/README.md](openai/README.md) and [openai/HTTP_API.md](openai/HTTP_API.md) for image/video uploads, `video_options`, and concurrency examples.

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
