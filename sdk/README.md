# Qwen3-VL-4B SDK

The Qwen3-VL-4B SDK loads the encrypted Qwen3-VL-4B vision-language model on a Qualcomm NPU and generates text from text, images, and videos.

## What's included

| Path | Content |
| --- | --- |
| `python/pandora_qwen3_vl/` | Python package (`from pandora_qwen3_vl import LanguageModel`) |
| `include/` | C header |
| `lib/` | Prebuilt native library with its QNN runtime |
| `SHA256SUMS` | Checksums of the shipped files |

`lib/` ships `libqwen3_vl.so` together with on-demand backend runtimes under `lib/pnpu/` (PNPU backend: self-contained `libqwen3_vl_pnpu.so` and bundled Hexagon DSP kernels) and `lib/qnn248/` (QNN backend).

## Install

In your application's activated Python 3.10–3.12 environment, from the Demo root:

```bash
python -m pip install sdk/wheels/pandora_runtime-*.whl
python -m pip install ./sdk
```

The device must pass `sudo lms check`. The SDK does not install LMS or drivers and does not download models; see [Get the model](../README.md#2-get-the-model).

## Usage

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

## Documentation

- [Python API](PYTHON_API.md)
- [Runtime API](RUNTIME_API.md)
- [C ABI](../docs/C_ABI.md)
- [Examples](../examples/README.md)
- [Licensing](../LICENSING.md)
