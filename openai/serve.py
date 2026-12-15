#!/usr/bin/env python3
"""OpenAI-compatible HTTP server & Web UI for Pandora Qwen3-VL-4B."""
from __future__ import annotations

import argparse
from pathlib import Path

from pandora_openai import WebConfig, serve
from pandora_qwen3_vl import LanguageModel


def main() -> None:
    parser = argparse.ArgumentParser(description="Pandora Qwen3-VL-4B OpenAI server")
    parser.add_argument("--model-dir", default="models", help="Path to Qwen3-VL-4B model directory")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--max-concurrency", type=int, default=1)
    parser.add_argument(
        "--async-init",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable async Genie model initialization (default: enabled; use --no-async-init to disable)",
    )
    parser.add_argument("--video-decode-workers", type=int, default=None)
    parser.add_argument("--max-tokens", type=int, default=0, help="Web UI max output tokens (0 = unlimited)")
    parser.add_argument("--no-web", action="store_true", help="Disable Web UI (API only)")
    parser.add_argument("--api-key-file", default=None)
    parser.add_argument("--storage-dir", default="run")
    args = parser.parse_args()

    if args.max_tokens < 0:
        parser.error("--max-tokens must be >= 0")

    root = Path(__file__).resolve().parent.parent
    web = None if args.no_web else WebConfig(
        title="Qwen3-VL-4B",
        description="Multimodal text, image, and video understanding on device.",
        examples=[
            {
                "title": "Text Q&A",
                "text": "What is the capital of France? Answer in one short sentence.",
            },
            {
                "title": "Image understanding",
                "text": "Describe what is happening in this image concisely.",
                "media": [str(root / "samples/images/sample_frame.png")],
            },
            {
                "title": "Video understanding",
                "text": "Describe the main activity in this video concisely.",
                "media": [str(root / "samples/videos/home_security_nvr.mp4")],
            },
        ],
        max_tokens=None if args.max_tokens == 0 else args.max_tokens,
        temperature=0.7,
        top_p=0.8,
        top_k=20,
        repetition_penalty=1.0,
        presence_penalty=1.5,
        text_generation={
            "temperature": 1.0,
            "top_p": 1.0,
            "top_k": 40,
            "repetition_penalty": 1.0,
            "presence_penalty": 2.0,
        },
    )

    with LanguageModel.from_pretrained(
        args.model_dir,
        max_concurrency=args.max_concurrency,
        async_init=args.async_init,
        video_decode_workers=args.video_decode_workers,
    ) as model:
        serve(
            model,
            model_id="qwen3-vl-4b",
            host=args.host,
            port=args.port,
            web=web,
            store_dir=Path(args.storage_dir),
            api_key_file=args.api_key_file,
        )


if __name__ == "__main__":
    main()
