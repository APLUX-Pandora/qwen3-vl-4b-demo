#!/usr/bin/env python3
"""Streaming text chat with Qwen3-VL-4B."""
import argparse
import os

from pandora_qwen3_vl import LanguageModel

MODEL_DIR = os.environ.get("QWEN3_VL_MODEL_DIR", "models")


def main() -> None:
    parser = argparse.ArgumentParser(description="Streaming text chat with Qwen3-VL-4B")
    parser.add_argument(
        "--async-init",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable async model initialization (default: enabled; use --no-async-init to disable)",
    )
    args = parser.parse_args()

    with LanguageModel.from_pretrained(MODEL_DIR, backend="qnn", async_init=args.async_init) as model:
        messages = [
            {"role": "user", "content": "What is the capital of France? Answer in one short sentence."}
        ]
        with model.generate_stream(messages, max_new_tokens=64, do_sample=True, temperature=1.0, top_p=1.0, top_k=40, repetition_penalty=1.0, presence_penalty=2.0) as stream:
            for update in stream:
                if update.delta:
                    print(update.delta, end="", flush=True)
            print()
            print("finish_reason:", stream.result.finish_reason)


if __name__ == "__main__":
    main()
