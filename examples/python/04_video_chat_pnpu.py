#!/usr/bin/env python3
"""Video understanding, metadata inspection, preprocessing preview, token counting, and video_options (PNPU backend)."""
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
DEFAULT_VIDEO = os.environ.get("QWEN3_VL_VIDEO", "samples/videos/home_security_nvr.mp4")


def _parse_int_or_auto(value: str) -> int | str:
    return "auto" if value.strip().lower() == "auto" else int(value)


def main() -> None:
    parser = argparse.ArgumentParser(description="Video understanding with Qwen3-VL-4B (PNPU backend)")
    parser.add_argument("--model-file", default=DEFAULT_MODEL_FILE, help="Path to encrypted LM .pnpu file")
    parser.add_argument("--mmproj-file", default=DEFAULT_MMPROJ_FILE, help="Path to encrypted mmproj .pnpu file")
    parser.add_argument("--video", default=DEFAULT_VIDEO, help="Video path")
    parser.add_argument("--max-video-tokens", type=_parse_int_or_auto, default="auto", help="Max video visual tokens ('auto' -> 1500)")
    args = parser.parse_args()

    with LanguageModel.from_pretrained(
        backend="pnpu",
        model_file=args.model_file,
        mmproj_file=args.mmproj_file,
        max_video_tokens=args.max_video_tokens,
    ) as model:
        # 1. Inspect container metadata without decoding pixels
        meta = model.inspect_video(args.video)
        print("Container metadata:", meta)

        # 2. Default video_options full-video understanding
        full_messages = [
            {
                "role": "user",
                "content": [
                    {"type": "video", "video": args.video},
                    {"type": "text", "text": "Describe the main activity in this video concisely."},
                ],
            }
        ]
        full_result = model.generate(
            full_messages,
            max_new_tokens=96,
            do_sample=True,
            temperature=0.7,
            top_p=0.8,
            top_k=20,
            repetition_penalty=1.0,
            presence_penalty=1.5,
        )
        print("Full video answer:", full_result.text)
        print(
            f"[stats] video_preprocess_ms={full_result.statistics['video_preprocess_ms']:.1f} "
            f"vision_ms={full_result.statistics['vision_ms']:.1f} "
            f"ttft_ms={full_result.statistics['lm_ttft_ms']:.1f} "
            f"decode_tps={full_result.statistics['decode_tokens_per_second']:.1f}"
        )

        # 3. Preview preprocessing, count tokens, and run with explicit time-sliced video_options
        opts = {"sampling": "fps", "fps": 1.0, "max_frames": 8, "start_s": 2.0, "end_s": 12.0}
        prep = model.preprocess_video(args.video, video_options=opts, include_frames=True)
        print(
            f"Preprocessed: mode={prep.mode} frames={prep.frame_count} units={prep.visual_units} "
            f"est_tokens={prep.estimated_video_tokens} "
            f"timestamps={[round(t, 2) for t in prep.frame_timestamps_s]} "
            f"frame_shape={prep.frames[0].shape} total_ms={prep.statistics['total_ms']:.1f}"
        )

        slice_messages = [
            {
                "role": "user",
                "content": [
                    {"type": "video", "video": args.video},
                    {"type": "text", "text": "Summarize what happens during this 10-second segment."},
                ],
            }
        ]
        plan = model.count_tokens(slice_messages, video_options=opts, max_new_tokens=64)
        print("Token plan:", plan)
        if not plan["fits"]:
            raise RuntimeError("Sliced video prompt does not fit in context window")

        slice_result = model.generate(
            slice_messages,
            video_options=opts,
            max_new_tokens=64,
            do_sample=True,
            temperature=0.7,
            top_p=0.8,
            top_k=20,
            repetition_penalty=1.0,
            presence_penalty=1.5,
        )
        print("Sliced segment answer:", slice_result.text)


if __name__ == "__main__":
    main()
