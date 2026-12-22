#!/usr/bin/env python3
"""Concurrent text and video sessions with isolated DynamicCaches (max_concurrency=4)."""
import concurrent.futures
import os

from pandora_qwen3_vl import DynamicCache, LanguageModel

MODEL_DIR = os.environ.get("QWEN3_VL_MODEL_DIR", "models")
VIDEO_PATH = os.environ.get("QWEN3_VL_VIDEO", "samples/videos/home_security_nvr.mp4")


def main() -> None:
    with LanguageModel.from_pretrained(MODEL_DIR, backend="qnn", max_concurrency=4, async_init=True) as model:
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
                                {"type": "video", "video": VIDEO_PATH},
                                {"type": "text", "text": "Summarize this security video in one short sentence."},
                            ],
                        }
                    ],
                    past_key_values=cache,
                    video_options={"sampling": "uniform", "max_frames": 8},
                    max_new_tokens=128,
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
