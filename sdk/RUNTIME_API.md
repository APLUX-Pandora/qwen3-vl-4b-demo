# Runtime

`pandora_qwen3_vl` · Hardware settings for advanced use: CPU affinity, PNPU/QNN performance mode, QNN priority and NPU device.

Most applications do not need this page. When you load a model without `runtime=`, or with `runtime=None`, the SDK applies the default settings below. Use a Runtime only to change those settings.

## Defaults

| Setting | Default |
| --- | --- |
| CPU affinity | `"default"`: the SDK's recommended CPUs for the detected SoC |
| Performance mode | `"burst"` |
| Priority | `"normal"` |
| NPU device | `0` |

The recommended CPUs are QCS8625: CPU 2, 3, 7 (`0x8c`); QCS8275: CPU 1, 2, 3 (`0x0e`); all other SoCs, including QCS8550 and QCS9075: CPU 5, 6, 7 (`0xe0`).

## Options

| Option | Values |
| --- | --- |
| `CpuOptions.affinity` | `"default"`, or a nonempty list of CPU IDs such as `[1, 2, 3]`. The CPUs must exist, be online and be allowed for the process. |
| `CpuOptions.audio_affinity` | Optional (`None` or `"default"` inherits `affinity`), or a nonempty list of CPU IDs for host audio preprocessing. |
| `CpuOptions.video_affinity` | Optional (`None` or `"default"` inherits `affinity`), or a nonempty list of CPU IDs for host video preprocessing. |
| `CpuOptions.vision_affinity` | Optional (`None` or `"default"` inherits `affinity`), or a nonempty list of CPU IDs for host vision/image preprocessing. |
| `QnnOptions.performance_mode` | One of the performance modes below. |
| `QnnOptions.priority` | `"low"`, `"normal"`, `"normal_high"` or `"high"`. |
| `QnnOptions.device_id` | An NPU device ID available on the target, for example `1` for the second NPU on QCS9075. |

Invalid types or values raise an error when the Runtime is created. Unsupported settings, missing CPUs and unavailable devices raise an error; the SDK never ignores, narrows or replaces a setting silently. Settings are fixed for the lifetime of a Runtime.

### PNPU options (`PnpuOptions`)

For the PNPU backend, pass `pnpu=PnpuOptions(...)` instead of `qnn=QnnOptions(...)`:

| Option | Values |
| --- | --- |
| `PnpuOptions.performance_mode` | `"burst"` (default), `"sustained_high_performance"`, `"high_performance"` (enables Hexagon RPC polling), `"balanced"`, `"low_balanced"`, `"high_power_saver"`, `"power_saver"`, or `"low_power_saver"`. `"system_settings"` and `"extreme_power_saver"` raise an unsupported-setting error. |
| `PnpuOptions.device_id` | Single physical NPU index (default `0`, strict single-NPU execution) or a nonempty list of unique physical NPU indices (e.g. `[0, 1]` on QCS9075 for cooperative dual-NPU execution; single-NPU platforms reject `1` or `[0, 1]` with an unsupported error). |

`PnpuOptions` and `QnnOptions` are mutually exclusive in `Runtime(...)` (passing both raises `ValueError`). Passing `PnpuOptions` to the QNN backend or `QnnOptions` to the PNPU backend raises `UnsupportedFeatureError`.

## Performance modes

| Mode | RPC polling |
| --- | --- |
| `"burst"`, `"sustained_high_performance"`, `"high_performance"` | On |
| `"balanced"`, `"low_balanced"` | Off |
| `"high_power_saver"`, `"power_saver"`, `"low_power_saver"`, `"extreme_power_saver"` | Off |
| `"system_settings"` | Off; the system manages performance |

The modes are listed from highest performance to lowest power. The SDK applies the RPC settings recommended by QNN for each mode; they are not user options.

## Supported by this SDK

| Option | Supported values |
| --- | --- |
| CPU affinity (`affinity`, `video_affinity`, `vision_affinity`) | All values above (`affinity` applies to both PNPU and QNN) |
| `PnpuOptions.performance_mode` | `"burst"`, `"sustained_high_performance"`, `"high_performance"`, `"balanced"`, `"low_balanced"`, `"high_power_saver"`, `"power_saver"`, `"low_power_saver"`. `"system_settings"` and `"extreme_power_saver"` raise an unsupported-setting error. |
| `PnpuOptions.device_id` | Single physical NPU index (`0`, or `1` on dual-NPU devices) or a nonempty list of unique available physical NPU indices (e.g. `[0, 1]` on QCS9075). Default `0` (strict single-NPU). |
| `QnnOptions.performance_mode` | All values above except `"system_settings"`, which raises an unsupported-setting error when loading the model. |
| `QnnOptions.priority` | All values above |
| `QnnOptions.device_id` | All values above |

## Usage

### PNPU runtime

```python
from pandora_qwen3_vl import LanguageModel, Runtime, CpuOptions, PnpuOptions

with Runtime(
    cpu=CpuOptions(affinity=[1, 2, 3]),
    pnpu=PnpuOptions(performance_mode="balanced", device_id=0),  # or device_id=[0, 1] on dual-NPU QCS9075
) as runtime:
    with LanguageModel.from_pretrained(
        backend="pnpu",
        model_file="models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu",
        mmproj_file="models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu",
        runtime=runtime,
    ) as model:
        print(model.generate([{"role": "user", "content": "What is 2 plus 2?"}]).text)
    print(runtime.status())
```

### QNN runtime

```python
from pandora_qwen3_vl import LanguageModel, Runtime, CpuOptions, QnnOptions

with Runtime(cpu=CpuOptions(affinity=[1, 2, 3]),
             qnn=QnnOptions(performance_mode="balanced", device_id=0)) as runtime:
    with LanguageModel.from_pretrained("models", backend="qnn", runtime=runtime) as model:
        print(model.generate([{"role": "user", "content": "What is 2 plus 2?"}]).text)
    print(runtime.status())
```

## Status

`runtime.status()` returns a read-only snapshot of the settings submitted to the backend:

| Field | Meaning |
| --- | --- |
| `soc_id` | Detected SoC ID, or `None` |
| `cpu_affinity` | Requested affinity |
| `cpu_mask` | Submitted CPU mask, such as `"0xe0"` |
| `audio_cpu_affinity`, `audio_cpu_mask` | Audio preprocessing affinity and resolved CPU mask (equals `cpu_mask` when `"default"`) |
| `video_cpu_affinity`, `video_cpu_mask` | Video preprocessing affinity and resolved CPU mask (equals `cpu_mask` when `"default"`) |
| `vision_cpu_affinity`, `vision_cpu_mask` | Vision/image preprocessing affinity and resolved CPU mask (equals `cpu_mask` when `"default"`) |
| `performance_mode`, `priority`, `device_id`, `device_ids` | Submitted PNPU or QNN backend settings (`priority` is QNN-only; `device_ids` is the sorted list of requested NPU IDs, e.g. `[0]` or `[0, 1]`) |
| `rpc_control_latency_us`, `rpc_polling_time_us` | Submitted RPC settings |

## Lifecycle

Without `runtime=`, each model owns its default Runtime and releases it on close. A Runtime you create can be shared by several models of this SDK in one process; each model keeps a reference. Finish requests and close streams first, then close the models, then close the Runtime. Closing the Runtime early does not invalidate loaded models. `close()` is safe to call twice.

Run the NPU models of different Demos in separate processes.

C applications use the same settings through [pandora_runtime.h](include/pandora_runtime.h); see the [C ABI](../docs/C_ABI.md).
