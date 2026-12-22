#!/usr/bin/env python3
"""Function calling (two-turn tool loop with DynamicCache) and JSON Schema structured output (PNPU backend)."""
import argparse
import json
import os

from pandora_qwen3_vl import DynamicCache, LanguageModel

DEFAULT_MODEL_FILE = os.environ.get(
    "QWEN3_VL_PNPU_MODEL",
    "models/targets/pnpu/Qwen3-VL-4B-Instruct-Q4_0.pnpu",
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the current weather for a city.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "City name"},
                },
                "required": ["city"],
            },
        },
    }
]


def run_local_tool(name: str, arguments: str) -> str:
    args = json.loads(arguments)
    if name == "get_weather":
        return json.dumps({"city": args.get("city", ""), "weather": "Sunny", "temperature_c": 18})
    return json.dumps({"error": f"Unknown tool: {name}"})


def main() -> None:
    parser = argparse.ArgumentParser(description="Tool calling and JSON Schema structured output (PNPU backend)")
    parser.add_argument("--model-file", default=DEFAULT_MODEL_FILE, help="Path to encrypted LM .pnpu file")
    args = parser.parse_args()

    question = "What is the weather in Beijing right now?"
    with LanguageModel.from_pretrained(backend="pnpu", model_file=args.model_file) as model:
        print("=== 1. Two-turn Tool Calling (DynamicCache) ===")
        cache = DynamicCache()
        try:
            r1 = model.generate(
                [{"role": "user", "content": question}],
                tools=TOOLS,
                tool_choice="auto",
                max_new_tokens=128,
                do_sample=True,
                temperature=1.0,
                top_p=1.0,
                top_k=40,
                repetition_penalty=1.0,
                presence_penalty=2.0,
                past_key_values=cache,
            )
            print("Round 1 finish_reason:", r1.finish_reason)
            for tc in r1.tool_calls:
                print(f"Tool call: {tc['name']}({tc['arguments']}) [id={tc['id']}]")

            if r1.tool_calls:
                tool_msgs = [
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": run_local_tool(tc["name"], tc["arguments"]),
                    }
                    for tc in r1.tool_calls
                ]
                r2 = model.generate(
                    tool_msgs,
                    max_new_tokens=128,
                    do_sample=True,
                    temperature=1.0,
                    top_p=1.0,
                    top_k=40,
                    repetition_penalty=1.0,
                    presence_penalty=2.0,
                    past_key_values=cache,
                )
                print("Round 2 answer:", r2.text)
                print("Round 2 cached_tokens:", r2.statistics.get("cached_tokens"))
        finally:
            cache.close()

        print("\n=== 2. Structured Output (response_format=json_schema) ===")
        schema = {
            "type": "object",
            "properties": {
                "city": {"type": "string"},
                "sunny": {"type": "boolean"},
                "temp_c": {"type": "integer"},
            },
            "required": ["city", "sunny", "temp_c"],
        }
        r_json = model.generate(
            [{"role": "user", "content": "Beijing is sunny and 18 degrees Celsius today. Extract city, sunny, and temp_c as JSON."}],
            response_format={"type": "json_schema", "json_schema": {"name": "weather_summary", "schema": schema}},
            max_new_tokens=128,
            do_sample=True,
            temperature=1.0,
            top_p=1.0,
            top_k=40,
            repetition_penalty=1.0,
            presence_penalty=2.0,
        )
        print("JSON output:", r_json.text)


if __name__ == "__main__":
    main()
