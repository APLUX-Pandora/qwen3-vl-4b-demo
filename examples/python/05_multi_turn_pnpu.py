#!/usr/bin/env python3
"""Multi-turn video KV cache reuse, save/load persistence, context inspection, and cache.reset() (PNPU backend)."""
import argparse
import os
import shutil
import tempfile

from pandora_qwen3_vl import DynamicCache, LanguageModel

DEFAULT_MODEL_FILE = os.environ.get(
    "QWEN3_VL_PNPU_MODEL",
    "models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu",
)
DEFAULT_MMPROJ_FILE = os.environ.get(
    "QWEN3_VL_PNPU_MMPROJ",
    "models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu",
)
DEFAULT_VIDEO = os.environ.get("QWEN3_VL_VIDEO", "samples/videos/home_security_nvr.mp4")


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-turn video DynamicCache demo (PNPU backend)")
    parser.add_argument("--model-file", default=DEFAULT_MODEL_FILE, help="Path to encrypted LM .pnpu file")
    parser.add_argument("--mmproj-file", default=DEFAULT_MMPROJ_FILE, help="Path to encrypted mmproj .pnpu file")
    parser.add_argument("--video", default=DEFAULT_VIDEO, help="Video path")
    args = parser.parse_args()

    snap_dir = tempfile.mkdtemp(prefix="qwen3_vl_pnpu_kv_")
    shutil.rmtree(snap_dir)

    try:
        with LanguageModel.from_pretrained(
            backend="pnpu",
            model_file=args.model_file,
            mmproj_file=args.mmproj_file,
        ) as model:
            # 1. Multi-turn video conversation with DynamicCache.save() / DynamicCache.load()
            with DynamicCache() as cache:
                r1 = model.generate(
                    [
                        {
                            "role": "user",
                            "content": [
                                {"type": "video", "video": args.video},
                                {"type": "text", "text": "Describe this video in one short sentence."},
                            ],
                        }
                    ],
                    past_key_values=cache,
                    video_options={"sampling": "uniform", "max_frames": 8},
                    max_new_tokens=96,
                    do_sample=True,
                    temperature=0.7,
                    top_p=0.8,
                    top_k=20,
                    repetition_penalty=1.0,
                    presence_penalty=1.5,
                )
                print("Video Turn 1:", r1.text)
                snap_info = cache.save(snap_dir)
                print("Saved KV snapshot:", snap_info)

            with DynamicCache.load(snap_dir, model) as restored:
                r2 = model.generate(
                    [{"role": "user", "content": "Is this scene indoors or outdoors? Answer in one sentence."}],
                    past_key_values=restored,
                    max_new_tokens=48,
                    do_sample=True,
                    temperature=0.7,
                    top_p=0.8,
                    top_k=20,
                    repetition_penalty=1.0,
                    presence_penalty=1.5,
                )
                print(
                    f"Video Turn 2 (restored, cached_tokens={r2.statistics['cached_tokens']}):",
                    r2.text,
                )

            # 2. Context inspection (system_tokens / turn_tokens) and cache.reset()
            with DynamicCache() as cache:
                t1 = model.generate(
                    [{"role": "user", "content": "Remember that my favorite city is Chengdu. Reply OK."}],
                    past_key_values=cache,
                    max_new_tokens=128,
                    do_sample=True,
                    temperature=1.0,
                    top_p=1.0,
                    top_k=40,
                    repetition_penalty=1.0,
                    presence_penalty=2.0,
                )
                print("Context Turn 1:", t1.text, "| cache:", cache.query())

                t2 = model.generate(
                    [{"role": "user", "content": "What is my favorite city?"}],
                    past_key_values=cache,
                    max_new_tokens=24,
                    do_sample=True,
                    temperature=1.0,
                    top_p=1.0,
                    top_k=40,
                    repetition_penalty=1.0,
                    presence_penalty=2.0,
                )
                print("Context Turn 2:", t2.text, "| cache:", cache.query())

                cache.reset()
                print("After reset:", cache.query())

                t3 = model.generate(
                    [{"role": "user", "content": "What is my favorite city?"}],
                    past_key_values=cache,
                    max_new_tokens=24,
                    do_sample=True,
                    temperature=1.0,
                    top_p=1.0,
                    top_k=40,
                    repetition_penalty=1.0,
                    presence_penalty=2.0,
                )
                print("After reset Turn 1:", t3.text)
    finally:
        shutil.rmtree(snap_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
