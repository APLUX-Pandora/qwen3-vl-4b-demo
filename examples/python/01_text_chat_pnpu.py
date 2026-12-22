#!/usr/bin/env python3
"""Streaming text chat with Qwen3-VL-4B on the PNPU Hexagon backend."""
import argparse
import os

from pandora_qwen3_vl import PnpuOptions, LanguageModel, Runtime

DEFAULT_MODEL_FILE = os.environ.get(
    "QWEN3_VL_PNPU_MODEL",
    "models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu",
)


def _parse_int_or_auto(value: str) -> int | str:
    return "auto" if value.strip().lower() == "auto" else int(value)


def main() -> None:
    parser = argparse.ArgumentParser(description="Streaming text chat with Qwen3-VL-4B (PNPU backend)")
    parser.add_argument("--model-file", default=DEFAULT_MODEL_FILE, help="Path to encrypted LM .pnpu file")
    parser.add_argument("--context-length", type=_parse_int_or_auto, default="auto", help="Context length ('auto' -> 8192, or int >= 512)")
    parser.add_argument("--kv-cache-type", choices=["auto", "f16", "q8_0"], default="auto", help="KV cache precision ('auto' -> 'q8_0')")
    parser.add_argument("--performance-mode", default="burst", help="PnpuOptions performance mode")
    parser.add_argument("--device-id", type=int, default=0, help="Hexagon HTP device ID")
    args = parser.parse_args()

    with Runtime(pnpu=PnpuOptions(performance_mode=args.performance_mode, device_id=args.device_id)) as runtime:
        with LanguageModel.from_pretrained(
            backend="pnpu",
            model_file=args.model_file,
            context_length=args.context_length,
            kv_cache_type=args.kv_cache_type,
            runtime=runtime,
        ) as model:
            messages = [
                {"role": "user", "content": "What is the capital of France? Answer in one short sentence."}
            ]
            with model.generate_stream(
                messages,
                max_new_tokens=64,
                do_sample=True,
                temperature=1.0,
                top_p=1.0,
                top_k=40,
                repetition_penalty=1.0,
                presence_penalty=2.0,
            ) as stream:
                for update in stream:
                    if update.delta:
                        print(update.delta, end="", flush=True)
                print()
                print("finish_reason:", stream.result.finish_reason)


if __name__ == "__main__":
    main()
