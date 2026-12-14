#!/usr/bin/env python3
"""OpenAI API streaming text chat with Qwen3-VL-4B."""
import os

from openai import OpenAI

BASE_URL = os.environ.get("OPENAI_BASE_URL", "http://localhost:7860/v1")
API_KEY = os.environ.get("OPENAI_API_KEY", "local")
MODEL_ID = os.environ.get("OPENAI_MODEL", "qwen3-vl-4b")


def main() -> None:
    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    stream = client.chat.completions.create(
        model=MODEL_ID,
        messages=[
            {"role": "user", "content": "What is the capital of France? Answer in one short sentence."}
        ],
        max_tokens=64,
        temperature=1.0,
        top_p=1.0,
        presence_penalty=2.0,
        extra_body={"top_k": 40, "repetition_penalty": 1.0},
        stream=True,
    )
    for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            print(chunk.choices[0].delta.content, end="", flush=True)
    print()


if __name__ == "__main__":
    main()
