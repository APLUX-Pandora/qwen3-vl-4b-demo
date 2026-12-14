#!/usr/bin/env python3
"""OpenAI Responses API multi-turn conversation, server-side KV reuse, context inspection, and reset."""
import argparse
import os

import httpx
from openai import OpenAI

BASE_URL = os.environ.get("OPENAI_BASE_URL", "http://localhost:7860/v1")
API_KEY = os.environ.get("OPENAI_API_KEY", "local")
MODEL_ID = os.environ.get("OPENAI_MODEL", "qwen3-vl-4b")
VIDEO_PATH = os.environ.get("QWEN3_VL_VIDEO", "samples/videos/home_security_nvr.mp4")


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-turn conversation and KV cache reset")
    parser.add_argument("conversation_id", nargs="?", help="Existing conversation ID to resume")
    parser.add_argument("--delete", action="store_true", help="Delete the given conversation ID")
    args = parser.parse_args()

    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    headers = {"Authorization": f"Bearer {API_KEY}"}

    if args.conversation_id and args.delete:
        client.conversations.delete(args.conversation_id)
        print("Deleted conversation:", args.conversation_id)
        return

    if args.conversation_id:
        r2 = client.responses.create(
            model=MODEL_ID,
            conversation=args.conversation_id,
            input="Is this scene indoors or outdoors? Answer in one short sentence.",
            max_output_tokens=32,
            temperature=0.7,
            top_p=0.8,
            extra_body={"top_k": 20, "repetition_penalty": 1.0, "presence_penalty": 1.5},
        )
        cached = getattr(r2.usage.input_tokens_details, "cached_tokens", 0) if r2.usage else 0
        print(f"Resumed {args.conversation_id} (cached_tokens={cached}):", r2.output_text)
        return

    # 1. Multi-turn video conversation with server-side KV persistence
    with open(VIDEO_PATH, "rb") as fp:
        uploaded = client.files.create(file=fp, purpose="vision")

    conv = client.conversations.create()
    print("Created conversation:", conv.id)
    try:
        r1 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input=[
                {
                    "role": "user",
                    "content": [
                        {"type": "input_video", "file_id": uploaded.id},
                        {"type": "input_text", "text": "Describe this video in one short sentence."},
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
        print("Video Turn 1:", r1.output_text)

        r2 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input="Is this scene indoors or outdoors? Answer in one short sentence.",
            max_output_tokens=32,
            temperature=0.7,
            top_p=0.8,
            extra_body={"top_k": 20, "repetition_penalty": 1.0, "presence_penalty": 1.5},
        )
        cached = getattr(r2.usage.input_tokens_details, "cached_tokens", 0) if r2.usage else 0
        print(f"Video Turn 2 (cached_tokens={cached}):", r2.output_text)

        # 2. Context inspection and KV cache reset
        ctx_before = httpx.get(
            f"{BASE_URL}/edge_extension/conversations/{conv.id}/context", headers=headers
        ).json()
        print("Context before reset:", ctx_before)

        rst = httpx.post(
            f"{BASE_URL}/edge_extension/conversations/{conv.id}/reset", headers=headers
        ).json()
        print("Reset response:", rst)

        t1 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input="Remember that my favorite city is Chengdu. Reply OK.",
            max_output_tokens=16,
            temperature=1.0,
            top_p=1.0,
            extra_body={"top_k": 40, "repetition_penalty": 1.0, "presence_penalty": 2.0},
        )
        print("Post-reset Turn 1:", t1.output_text)

        t2 = client.responses.create(
            model=MODEL_ID,
            conversation=conv.id,
            input="What is my favorite city?",
            max_output_tokens=24,
            temperature=1.0,
            top_p=1.0,
            extra_body={"top_k": 40, "repetition_penalty": 1.0, "presence_penalty": 2.0},
        )
        print("Post-reset Turn 2:", t2.output_text)
    finally:
        client.conversations.delete(conv.id)
        client.files.delete(uploaded.id)


if __name__ == "__main__":
    main()
