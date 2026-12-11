# Component scope

| Component | Scope | Terms |
| --- | --- | --- |
| Demo, examples, OpenAI adapter, C header, and Python binding | Supplied source | [Apache-2.0](LICENSES/Apache-2.0.txt) |
| GStreamer plugins (`libgstpandoraqwen3vl.so`, `libgstpandoraoverlay.so`) and `gstreamer/basics/` | Supplied binaries & scripts | [Apache-2.0](LICENSES/Apache-2.0.txt) |
| Shared Pandora Runtime (`pandora-runtime`) and `pandora-openai` wheels | Supplied wheels | [Apache-2.0](LICENSES/Apache-2.0.txt) |
| APLUX-owned native SDK engine (`sdk/lib/libqwen3_vl.so`) | Supplied native binary | Pandora Model & SDK License Agreement ([中文](LICENSES/Pandora-Model-SDK.zh-CN.txt) / [EN](LICENSES/Pandora-Model-SDK.en.txt)) |
| nlohmann JSON | Compiled header | [MIT](LICENSES/nlohmann-json-MIT.txt) |
| OpenSSL 3 crypto | Statically linked | [Apache-2.0](LICENSES/OpenSSL.txt) |
| Qualcomm Genie / QNN runtime | Vendor runtime components | Applicable Qualcomm vendor notices and terms |
| Model weights, device BSP/firmware, and LMS | Supplied separately | Upstream Qwen3-VL-4B Apache-2.0 / vendor terms |
