#!/usr/bin/env python3
"""Concurrent text and video sessions with isolated DynamicCaches (PNPU backend)."""
import argparse
import concurrent.futures
import os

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
    parser = argparse.ArgumentParser(description="Concurrent text and video sessions (PNPU backend)")
    parser.add_argument("--model-file", default=DEFAULT_MODEL_FILE, help="Path to encrypted LM .pnpu file")
    parser.add_argument("--mmproj-file", default=DEFAULT_MMPROJ_FILE, help="Path to encrypted mmproj .pnpu file")
    parser.add_argument("--video", default=DEFAULT_VIDEO, help="Video path")
    parser.add_argument("--max-concurrency", type=int, default=2, help="Number of concurrent KV slots (default: 2)")
    args = parser.parse_args()

    with LanguageModel.from_pretrained(
        backend="pnpu",
        model_file=args.model_file,
        mmproj_file=args.mmproj_file,
        max_concurrency=args.max_concurrency,
    ) as model:
        def run_text_session():
            with DynamicCache() as cache:
                r1 = model.generate(
                    [{"role": "user", "content": "Remember that the project codename is Orion. Reply OK."}],
                    past_key_values=cache,
                    max_new_tokens=16,
                    do_sample=True,
                    temperature=1.0,
                    top_p=1.0,
                    top_k=40,
                    repetition_penalty=1.0,
                    presence_penalty=2.0,
                )
                r2 = model.generate(
                    [{"role": "user", "content": "What is the project codename? One short sentence."}],
                    past_key_values=cache,
                    max_new_tokens=32,
                    do_sample=True,
                    temperature=1.0,
                    top_p=1.0,
                    top_k=40,
                    repetition_penalty=1.0,
                    presence_penalty=2.0,
                )
                return r1.text, r2.text, r2.statistics["cached_tokens"]

        def run_video_session():
            with DynamicCache() as cache:
                r1 = model.generate(
                    [
                        {
                            "role": "user",
                            "content": [
                                {"type": "video", "video": args.video},
                                {"type": "text", "text": "Describe what you see in one short sentence."},
                            ],
                        }
                    ],
                    past_key_values=cache,
                    video_options={"sampling": "uniform", "max_frames": 8},
                    max_new_tokens=64,
                    do_sample=True,
                    temperature=0.7,
                    top_p=0.8,
                    top_k=20,
                    repetition_penalty=1.0,
                    presence_penalty=1.5,
                )
                r2 = model.generate(
                    [{"role": "user", "content": "Is this indoors or outdoors? One sentence."}],
                    past_key_values=cache,
                    max_new_tokens=32,
                    do_sample=True,
                    temperature=0.7,
                    top_p=0.8,
                    top_k=20,
                    repetition_penalty=1.0,
                    presence_penalty=1.5,
                )
                return r1.text, r2.text, r2.statistics["cached_tokens"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            ft = pool.submit(run_text_session)
            fv = pool.submit(run_video_session)
            t1, t2, tc = ft.result()
            v1, v2, vc = fv.result()

        print(f"[Text session] turn1={t1!r}\n  turn2(cached={tc})={t2!r}")
        print(f"[Video session] turn1={v1!r}\n  turn2(cached={vc})={v2!r}")


if __name__ == "__main__":
    main()
