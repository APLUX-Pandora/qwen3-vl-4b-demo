# Qwen3-VL-4B SDK

The Qwen3-VL-4B SDK loads the encrypted Qwen3-VL-4B vision-language model on a Qualcomm NPU and generates text from text, images, and videos.

## What's included

| Path | Content |
| --- | --- |
| `python/pandora_qwen3_vl/` | Python package (`from pandora_qwen3_vl import LanguageModel`) |
| `include/` | C header |
| `lib/` | Prebuilt native library with its QNN runtime |
| `SHA256SUMS` | Checksums of the shipped files |

## Install

In your application's activated Python 3.10–3.12 environment, from the Demo root:

```bash
python -m pip install sdk/wheels/pandora_runtime-*.whl
python -m pip install ./sdk
```

The device must pass `sudo lms check`. The SDK does not install LMS or drivers and does not download models; see [Get the model](../README.md#2-get-the-model).

## Usage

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

## Documentation

- [Python API](PYTHON_API.md)
- [Runtime API](RUNTIME_API.md)
- [C ABI](../docs/C_ABI.md)
- [Examples](../examples/README.md)
- [Licensing](../LICENSING.md)
