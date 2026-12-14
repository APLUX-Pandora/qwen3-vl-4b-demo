#!/usr/bin/env python3
"""OpenAI API video understanding via /v1/files upload, streaming, and explicit video_options."""
import os

from openai import BadRequestError, OpenAI

BASE_URL = os.environ.get("OPENAI_BASE_URL", "http://localhost:7860/v1")
API_KEY = os.environ.get("OPENAI_API_KEY", "local")
MODEL_ID = os.environ.get("OPENAI_MODEL", "qwen3-vl-4b")
VIDEO_PATH = os.environ.get("QWEN3_VL_VIDEO", "samples/videos/home_security_nvr.mp4")


def main() -> None:
    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)

    with open(VIDEO_PATH, "rb") as fp:
        uploaded = client.files.create(file=fp, purpose="vision")
    print("Uploaded file_id:", uploaded.id)

    try:
        # 1. Streaming video understanding with default video_options
        print("Full video answer: ", end="", flush=True)
        stream = client.chat.completions.create(
            model=MODEL_ID,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "file", "file": {"file_id": uploaded.id}},
                        {"type": "text", "text": "Describe the main activity in this video concisely."},
                    ],
                }
            ],
            max_tokens=96,
            temperature=0.7,
            top_p=0.8,
            presence_penalty=1.5,
            stream=True,
            extra_body={"timings": True, "top_k": 20, "repetition_penalty": 1.0},
        )
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                print(chunk.choices[0].delta.content, end="", flush=True)
        print()

        # 2. Explicit time-sliced video_options
        resp = client.chat.completions.create(
            model=MODEL_ID,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "file", "file": {"file_id": uploaded.id}},
                        {"type": "text", "text": "Summarize what happens during this 10-second segment."},
                    ],
                }
            ],
            max_tokens=64,
            temperature=0.7,
            top_p=0.8,
            presence_penalty=1.5,
            extra_body={
                "top_k": 20,
                "repetition_penalty": 1.0,
                "video_options": {
                    "sampling": "fps",
                    "fps": 1.0,
                    "max_frames": 8,
                    "start_s": 2.0,
                    "end_s": 12.0,
                },
                "timings": True,
            },
        )
        print("Sliced segment answer:", resp.choices[0].message.content)
        print("Timings:", getattr(resp, "timings", None))

        # 3. Unsupported video_options must fail with HTTP 400 unsupported_parameter
        try:
            client.chat.completions.create(
                model=MODEL_ID,
                messages=[{"role": "user", "content": "Hello"}],
                extra_body={"video_options": {"target_canvases": 12}},
            )
        except BadRequestError as exc:
            print("Expected 400 on unsupported video_options:", exc.status_code)
    finally:
        client.files.delete(uploaded.id)


if __name__ == "__main__":
    main()
