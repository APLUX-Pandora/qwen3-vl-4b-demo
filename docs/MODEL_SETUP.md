# Model setup

## Device requirements

- A compatible Linux device with Aidlux LMS (`sudo lms check` returns true), drivers, DSP firmware and BSP/FastRPC support.
- Python 3.10–3.12 in the Demo environment (see [Install](../README.md#1-install)).
- The SDK includes its QNN runtime libraries. Do not install QNN separately or set QNN paths.
- The SDK also includes its PNPU runtime libraries (`sdk/lib/pnpu/`) with bundled Hexagon `v73+` DSP kernels.
- Linux AArch64 host with at least 6 GB free RAM for 4-stream GStreamer or multi-concurrency inference.

## Targets

### PNPU backend

The SDK ships the PNPU backend (`sdk/lib/pnpu/`) that runs Pandora encrypted `.pnpu` pre-tiled model packages directly on the Qualcomm HTP (including text, images, and `T=2` video analysis).

- **Single `.pnpu` package across SoCs**: One universal `.pnpu` LM file + multimodal projector (`mmproj`) under `targets/pnpu/` runs across all supported Hexagon `v73+` SoCs (QCS8550, QCS9075, QCS8625, QCS8275) via the bundled Hexagon HTP DSP kernels.
- **Full encryption & Aidlux LMS required**: `.pnpu` packages are 100% AES-256-GCM encrypted and bound to live Aidlux LMS device authorization (`sudo lms check` returns `true`). Unencrypted or tampered model files are rejected.
- **Strict package & architecture validation**: Before loading, the SDK verifies the `.pnpu` header and embedded metadata, requiring `general.architecture == "qwen3vl"` for `model_file` and `"clip"` for `mmproj_file`. Mismatched, unencrypted, or corrupt files fail fast.

#### Tested `.pnpu` variants

All bundled examples and `models.json` default to **LM `Q4_0` + ViT `Q8_0`**. All five tested variants live in [APLUX-Pandora/Qwen3-VL-4B](https://huggingface.co/APLUX-Pandora/Qwen3-VL-4B) under `targets/pnpu/`:

| Component | Tested variants | File in `APLUX-Pandora/Qwen3-VL-4B` |
| --- | --- | --- |
| Language model (`model_file`) | **`Q4_0` (recommended)** | `targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu` |
| Language model (`model_file`) | `Q4_K_M` | `targets/pnpu/Qwen3-VL-4B-Instruct-Q4_K_M.pnpu` |
| Vision projector (`mmproj_file`) | **`Q8_0` (recommended)** | `targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu` |
| Vision projector (`mmproj_file`) | `F16` | `targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-F16.pnpu` |
| Vision projector (`mmproj_file`) | `F32` | `targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-F32.pnpu` |

#### Loading modes

- **Manifest (`models.json`)**: When `models/` contains `models.json` and `targets/pnpu/` (`Q4_0 + Q8_0`), call `LanguageModel.from_pretrained("models")` (defaults to `backend="pnpu"`) or `LanguageModel.from_pretrained("models", backend="pnpu")`.
- **Explicit paths**: Pass `backend="pnpu"`, `model_file="models/targets/pnpu/..."`, and `mmproj_file="models/targets/pnpu/..."` directly to `LanguageModel.from_pretrained(...)` or `openai/start.sh` to select any variant (omit `mmproj_file` for text-only inference).

### QNN backend

Pick the folder for your device's SoC (`/sys/devices/soc0/soc_id`):

| SoC | Target folder | SoC ID |
| --- | --- | --- |
| QCS8550 | `qcs8550_qnn248` | 603 |
| QCS9075 | `qcs9075_qnn248` | 676 |
| QCS8625 | `qcs8625_qnn248` | 702 |
| QCS8275 | `qcs8275_qnn248` | 675 |

## Download

### PNPU backend

From the Demo root, in the activated environment, run `hf auth login` first if the repository is private:

```bash
# Recommended pair (LM Q4_0 + ViT Q8_0) + manifest
hf download APLUX-Pandora/Qwen3-VL-4B --local-dir models --include "models.json" \
  --include "targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu" \
  --include "targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu"

# Download all 5 PNPU variants
hf download APLUX-Pandora/Qwen3-VL-4B --local-dir models --include "models.json" --include "targets/pnpu/*"
```

### QNN backend

From the Demo root, in the activated environment, download the shared resources once and then one target:

```bash
hf download APLUX-Pandora/Qwen3-VL-4B --local-dir models --exclude "targets/*" --exclude "media/*" --exclude README.md --exclude .gitattributes
hf download APLUX-Pandora/Qwen3-VL-4B --local-dir models --include "targets/<target-folder>/*"
```

Run `hf auth login` first if the repository is private. Keep one target per model folder: to switch devices, move the old `targets/` folder out or download into a new folder.

## Folder layout

After the download, `models/` looks like this:

```text
models/
├── models.json
├── NOTICE
├── LICENSES/
├── embedding.bin                  # QNN shared resource
├── tokenizer.json                 # QNN shared resource
├── prefix/                        # QNN shared resource
│   ├── kv-cache.user.qnn-htp
│   └── kv-cache.system.qnn-htp
├── bucket_aux_inputs/             # QNN shared resource
│   ├── square/
│   ├── landscape_4_3/
│   ├── portrait_3_4/
│   ├── landscape_16_9/
│   └── portrait_9_16/
└── targets/
    ├── pnpu/                      # PNPU universal target (all supported SoCs)
    │   ├── Qwen3-VL-4B-Instruct-Q4_0.pnpu
    │   └── mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu
    └── <target-folder>/           # QNN per-SoC target
        ├── vision.bin.aidem
        ├── decoder_1_of_3.bin.aidem
        ├── decoder_2_of_3.bin.aidem
        └── decoder_3_of_3.bin.aidem
```

The SDK reads `models.json`, checks that the shared resources and one complete target are present, and reports what is missing. `hf download` verifies each large file's checksum.

## Troubleshooting

| Message or symptom | What to do |
| --- | --- |
| Missing or incompatible target folder | Verify `/sys/devices/soc0/soc_id` and download the matching target folder from [Targets](#targets). |
| Aidlux LMS activation check fails | Run `sudo lms check` and ask your device administrator to activate LMS before loading the model. |
| Port already in use (`7860`, `8081`, or `8554`) | Stop any previous server instance or pass `--port` / `--rtsp-port` with an unused port. |
| PNPU architecture mismatch or invalid/unencrypted file | Ensure `model_file` is an encrypted Qwen3-VL LM `.pnpu` (`general.architecture=qwen3vl`) and `mmproj_file` is its matching `clip` `.pnpu` from `targets/pnpu/`. |
| `UnsupportedFeatureError` on backend option | `context_length` / `kv_cache_type` / `max_image_tokens` / `max_video_tokens` / `PnpuOptions` apply to PNPU only, while `QnnOptions` applies to QNN only. |
