#!/usr/bin/env python3
"""Image understanding with Qwen3-VL-4B on the PNPU Hexagon backend."""
import argparse
import os

from pandora_qwen3_vl import LanguageModel

DEFAULT_MODEL_FILE = os.environ.get(
    "QWEN3_VL_PNPU_MODEL",
    "models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu",
)
DEFAULT_MMPROJ_FILE = os.environ.get(
    "QWEN3_VL_PNPU_MMPROJ",
    "models/targets/pnpu/mmproj-Qwen3-VL-4B-Instruct-Q8_0.pnpu",
)
DEFAULT_IMAGE = os.environ.get("QWEN3_VL_IMAGE", "samples/images/sample_frame.png")


def _parse_int_or_auto(value: str) -> int | str:
    return "auto" if value.strip().lower() == "auto" else int(value)


def main() -> None:
    parser = argparse.ArgumentParser(description="Image understanding with Qwen3-VL-4B (PNPU backend)")
    parser.add_argument("--model-file", default=DEFAULT_MODEL_FILE, help="Path to encrypted LM .pnpu file")
    parser.add_argument("--mmproj-file", default=DEFAULT_MMPROJ_FILE, help="Path to encrypted mmproj .pnpu file")
    parser.add_argument("--image", default=DEFAULT_IMAGE, help="Image path")
    parser.add_argument("--max-image-tokens", type=_parse_int_or_auto, default="auto", help="Max image visual tokens ('auto' -> 1024)")
    args = parser.parse_args()

    with LanguageModel.from_pretrained(
        backend="pnpu",
        model_file=args.model_file,
        mmproj_file=args.mmproj_file,
        max_image_tokens=args.max_image_tokens,
    ) as model:
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": args.image},
                    {"type": "text", "text": "Describe what is happening in this image concisely."},
                ],
            }
        ]
        result = model.generate(
            messages,
            max_new_tokens=96,
            do_sample=True,
            temperature=0.7,
            top_p=0.8,
            top_k=20,
            repetition_penalty=1.0,
            presence_penalty=1.5,
        )
        print(result.text)


if __name__ == "__main__":
    main()
