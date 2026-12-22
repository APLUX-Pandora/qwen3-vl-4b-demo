#!/usr/bin/env python3
"""Image understanding with DeepStack visual embeddings on Qwen3-VL-4B."""
import os

from pandora_qwen3_vl import LanguageModel

MODEL_DIR = os.environ.get("QWEN3_VL_MODEL_DIR", "models")
IMAGE_PATH = os.environ.get("QWEN3_VL_IMAGE", "samples/images/sample_frame.png")


def main() -> None:
    with LanguageModel.from_pretrained(MODEL_DIR, backend="qnn") as model:
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": IMAGE_PATH},
                    {"type": "text", "text": "Describe what is happening in this image concisely."},
                ],
            }
        ]
        result = model.generate(messages, max_new_tokens=96, do_sample=True, temperature=0.7, top_p=0.8, top_k=20, repetition_penalty=1.0, presence_penalty=1.5)
        print(result.text)


if __name__ == "__main__":
    main()
