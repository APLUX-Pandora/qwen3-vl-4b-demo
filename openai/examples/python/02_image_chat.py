#!/usr/bin/env python3
"""OpenAI API image understanding via chat/completions."""
import base64
import os
from pathlib import Path

from openai import OpenAI

BASE_URL = os.environ.get("OPENAI_BASE_URL", "http://localhost:7860/v1")
API_KEY = os.environ.get("OPENAI_API_KEY", "local")
MODEL_ID = os.environ.get("OPENAI_MODEL", "qwen3-vl-4b")
IMAGE_PATH = os.environ.get("QWEN3_VL_IMAGE", "samples/images/sample_frame.png")


def main() -> None:
    data_b64 = base64.b64encode(Path(IMAGE_PATH).read_bytes()).decode("ascii")
    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    resp = client.chat.completions.create(
        model=MODEL_ID,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data_b64}"}},
                    {"type": "text", "text": "Describe what is happening in this image concisely."},
                ],
            }
        ],
        max_tokens=96,
        temperature=0.7,
        top_p=0.8,
        presence_penalty=1.5,
        extra_body={"top_k": 20, "repetition_penalty": 1.0},
    )
    print(resp.choices[0].message.content)


if __name__ == "__main__":
    main()
