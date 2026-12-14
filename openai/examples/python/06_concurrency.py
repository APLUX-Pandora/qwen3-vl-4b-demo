#!/usr/bin/env python3
"""OpenAI API concurrent text and video conversations (start server with --max-concurrency 4)."""
import concurrent.futures
import os

from openai import OpenAI

BASE_URL = os.environ.get("OPENAI_BASE_URL", "http://localhost:7860/v1")
API_KEY = os.environ.get("OPENAI_API_KEY", "local")
MODEL_ID = os.environ.get("OPENAI_MODEL", "qwen3-vl-4b")
VIDEO_PATH = os.environ.get("QWEN3_VL_VIDEO", "samples/videos/home_security_nvr.mp4")


def run_text_conversation():
    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    conv = client.conversations.create()
    try:
        r1 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input="Remember that the project codename is Orion. Reply OK.",
            max_output_tokens=16,
            temperature=1.0,
            top_p=1.0,
            extra_body={"top_k": 40, "repetition_penalty": 1.0, "presence_penalty": 2.0},
        )
        r2 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input="What is the project codename? One short sentence.",
            max_output_tokens=32,
            temperature=1.0,
            top_p=1.0,
            extra_body={"top_k": 40, "repetition_penalty": 1.0, "presence_penalty": 2.0},
        )
        cached = getattr(r2.usage.input_tokens_details, "cached_tokens", 0) if r2.usage else 0
        return r1.output_text, r2.output_text, cached
    finally:
        client.conversations.delete(conv.id)


def run_video_conversation():
    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    with open(VIDEO_PATH, "rb") as fp:
        uploaded = client.files.create(file=fp, purpose="vision")
    conv = client.conversations.create()
    try:
        r1 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input=[
                {
                    "role": "user",
                    "content": [
                        {"type": "input_video", "file_id": uploaded.id},
                        {"type": "input_text", "text": "Summarize this security video in one short sentence."},
                    ],
                }
            ],
            max_output_tokens=64,
            temperature=0.7,
            top_p=0.8,
            extra_body={
                "top_k": 20,
                "repetition_penalty": 1.0,
                "presence_penalty": 1.5,
                "video_options": {"sampling": "uniform", "max_frames": 8},
            },
        )
        r2 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input="Is this indoors or outdoors? One sentence.",
            max_output_tokens=32,
            temperature=0.7,
            top_p=0.8,
            extra_body={"top_k": 20, "repetition_penalty": 1.0, "presence_penalty": 1.5},
        )
        cached = getattr(r2.usage.input_tokens_details, "cached_tokens", 0) if r2.usage else 0
        return r1.output_text, r2.output_text, cached
    finally:
        client.conversations.delete(conv.id)
        client.files.delete(uploaded.id)


def main() -> None:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        ft = pool.submit(run_text_conversation)
        fv = pool.submit(run_video_conversation)
        t1, t2, tc = ft.result()
        v1, v2, vc = fv.result()

    print(f"[Text conv] turn1={t1!r}\n  turn2(cached={tc})={t2!r}")
    print(f"[Video conv] turn1={v1!r}\n  turn2(cached={vc})={v2!r}")


if __name__ == "__main__":
    main()
