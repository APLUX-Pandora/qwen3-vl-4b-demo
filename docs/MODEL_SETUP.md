# Model setup

## Device requirements

- A compatible Linux device with Aidlux LMS (`sudo lms check` returns true), drivers, DSP firmware and BSP/FastRPC support.
- Python 3.10–3.12 in the Demo environment (see [Install](../README.md#1-install)).
- The SDK includes its QNN runtime libraries. Do not install QNN separately or set QNN paths.
- Linux AArch64 host with at least 6 GB free RAM for 4-stream GStreamer or multi-concurrency inference.

## Targets

Pick the folder for your device's SoC (`/sys/devices/soc0/soc_id`):

| SoC | Target folder | SoC ID |
| --- | --- | --- |
| QCS8550 | `qcs8550_qnn248` | 603 |
| QCS9075 | `qcs9075_qnn248` | 676 |
| QCS8625 | `qcs8625_qnn248` | 702 |
| QCS8275 | `qcs8275_qnn248` | 675 |

## Download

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
├── embedding.bin
├── tokenizer.json
├── prefix/
│   ├── kv-cache.user.qnn-htp
│   └── kv-cache.system.qnn-htp
├── bucket_aux_inputs/
│   ├── square/
│   ├── landscape_4_3/
│   ├── portrait_3_4/
│   ├── landscape_16_9/
│   └── portrait_9_16/
└── targets/
    └── <target-folder>/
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
