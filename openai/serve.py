#!/usr/bin/env python3
"""OpenAI-compatible HTTP server and Web UI for Qwen3-VL-4B."""
from __future__ import annotations

import argparse
import signal
from collections.abc import Callable
from pathlib import Path

from pandora_openai import WebConfig, serve
from pandora_qwen3_vl import LanguageModel, PnpuOptions, QnnOptions, Runtime


def _parse_context_length(val: str) -> int | str:
    if val == "auto":
        return "auto"
    try:
        n = int(val)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("context-length must be 'auto' or an integer >= 512") from exc
    if n < 512:
        raise argparse.ArgumentTypeError("context-length must be >= 512")
    return n


def _parse_int_range_or_auto(name: str, lo: int, hi: int) -> Callable[[str], int | str]:
    def _parse(val: str) -> int | str:
        if val == "auto":
            return "auto"
        try:
            n = int(val)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                f"{name} must be 'auto' or an integer in [{lo}, {hi}]"
            ) from exc
        if n < lo or n > hi:
            raise argparse.ArgumentTypeError(f"{name} must be in [{lo}, {hi}]")
        return n

    return _parse


def _on_sigterm(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


def main() -> None:
    signal.signal(signal.SIGTERM, _on_sigterm)
    parser = argparse.ArgumentParser(description="Pandora Qwen3-VL-4B OpenAI server")
    parser.add_argument("--model-dir", default=None, help="Path to Qwen3-VL-4B model directory (QNN backend only; default: models)")
    parser.add_argument("--backend", choices=["pnpu", "qnn"], default="pnpu", help="Inference backend (pnpu or qnn; default: pnpu)")
    parser.add_argument("--model-file", default=None, help="Path to encrypted LM .pnpu file (required when --backend pnpu)")
    parser.add_argument("--mmproj-file", default=None, help="Explicit encrypted .pnpu mmproj file path (pnpu backend)")
    parser.add_argument("--context-length", type=_parse_context_length, default="auto", help="Context length ('auto' or int >= 512)")
    parser.add_argument("--kv-cache-type", choices=["auto", "f16", "q8_0"], default="auto", help="KV cache precision ('auto' -> 'q8_0', pnpu backend)")
    parser.add_argument(
        "--max-image-tokens",
        type=_parse_int_range_or_auto("max-image-tokens", 64, 4096),
        default="auto",
        help="Max image visual tokens ('auto' -> 1024, or int in [64, 4096], pnpu backend)",
    )
    parser.add_argument(
        "--max-video-tokens",
        type=_parse_int_range_or_auto("max-video-tokens", 128, 4096),
        default="auto",
        help="Max video visual tokens ('auto' -> 1500, or int in [128, 4096], pnpu backend)",
    )
    parser.add_argument("--performance-mode", default=None, help="Hardware performance mode (e.g. burst, balanced, power_saver)")
    parser.add_argument("--device-id", type=int, default=0, help="NPU device index (default: 0)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--max-concurrency", type=int, default=1)
    parser.add_argument(
        "--async-init",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable parallel/async model initialization (default: enabled; use --no-async-init to disable)",
    )
    parser.add_argument(
        "--load-threads",
        type=int,
        default=3,
        help="Parallel initialization thread count when --async-init is enabled (default: 3, positive integer, pnpu backend)",
    )
    parser.add_argument("--video-decode-workers", type=int, default=None)
    parser.add_argument("--max-tokens", type=int, default=0, help="Web UI max output tokens (0 = unlimited)")
    parser.add_argument("--no-web", action="store_true", help="Disable Web UI (API only)")
    parser.add_argument("--api-key-file", default=None)
    parser.add_argument("--storage-dir", default="run")
    args = parser.parse_args()

    if args.max_tokens < 0:
        parser.error("--max-tokens must be >= 0")
    if args.load_threads < 1:
        parser.error("--load-threads must be a positive integer")

    if args.backend == "pnpu":
        if not args.model_file:
            parser.error(
                "--model-file is required when --backend pnpu "
                "(e.g. --model-file models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu "
                "--mmproj-file models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu); "
                "for the QNN backend, pass --backend qnn --model-dir models"
            )
        model_dir = None
    else:
        model_dir = args.model_dir or "models"

    runtime = None
    if args.performance_mode is not None or args.device_id != 0:
        pm = args.performance_mode or "burst"
        if args.backend == "pnpu":
            runtime = Runtime(pnpu=PnpuOptions(performance_mode=pm, device_id=args.device_id))
        else:
            runtime = Runtime(qnn=QnnOptions(performance_mode=pm, device_id=args.device_id))

    root = Path(__file__).resolve().parent.parent

    try:
        with LanguageModel.from_pretrained(
            model_dir,
            backend=args.backend,
            model_file=args.model_file,
            mmproj_file=args.mmproj_file,
            context_length=args.context_length,
            kv_cache_type=args.kv_cache_type,
            max_image_tokens=args.max_image_tokens,
            max_video_tokens=args.max_video_tokens,
            runtime=runtime,
            max_concurrency=args.max_concurrency,
            async_init=args.async_init,
            load_threads=args.load_threads,
            video_decode_workers=args.video_decode_workers,
        ) as model:
            inputs = set(model.capabilities.get("inputs", ()))
            examples = [
                {
                    "title": "Text Q&A",
                    "text": "What is the capital of France? Answer in one short sentence.",
                },
            ]
            if "image" in inputs:
                examples.append({
                    "title": "Image understanding",
                    "text": "Describe what is happening in this image concisely.",
                    "media": [str(root / "samples/images/sample_frame.png")],
                })
            if "video" in inputs:
                examples.append({
                    "title": "Video understanding",
                    "text": "Describe the main activity in this video concisely.",
                    "media": [str(root / "samples/videos/home_security_nvr.mp4")],
                })
            web = None if args.no_web else WebConfig(
                title="Qwen3-VL-4B",
                description="Multimodal text, image, and video understanding on device.",
                examples=examples,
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
            serve(
                model,
                model_id="qwen3-vl-4b",
                host=args.host,
                port=args.port,
                web=web,
                store_dir=Path(args.storage_dir),
                api_key_file=args.api_key_file,
            )
    finally:
        if runtime is not None:
            runtime.close()


if __name__ == "__main__":
    main()
