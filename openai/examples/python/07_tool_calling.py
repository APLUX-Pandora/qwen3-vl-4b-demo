#!/usr/bin/env python3
"""OpenAI API function calling (two-turn tool loop) and JSON Schema structured output.

Counterpart of examples/python/07_tool_calling.py using the same question and tools.
"""
import json
import os

from openai import OpenAI

BASE_URL = os.environ.get("OPENAI_BASE_URL", "http://localhost:7860/v1")
API_KEY = os.environ.get("OPENAI_API_KEY", "local")
MODEL_ID = os.environ.get("OPENAI_MODEL", "qwen3-vl-4b")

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
    client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    question = "What is the weather in Beijing right now?"

    print("=== 1. Two-turn Tool Calling ===")
    messages = [{"role": "user", "content": question}]
    r1 = client.chat.completions.create(
        model=MODEL_ID,
        messages=messages,
        tools=TOOLS,
        tool_choice="auto",
        max_tokens=128,
        temperature=1.0,
        top_p=1.0,
        presence_penalty=2.0,
        extra_body={"top_k": 40, "repetition_penalty": 1.0},
    )
    ch1 = r1.choices[0]
    print("Round 1 finish_reason:", ch1.finish_reason)
    if ch1.message.tool_calls:
        messages.append({
            "role": "assistant",
            "content": ch1.message.content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in ch1.message.tool_calls
            ],
        })
        for tc in ch1.message.tool_calls:
            print(f"Tool call: {tc.function.name}({tc.function.arguments}) [id={tc.id}]")
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": run_local_tool(tc.function.name, tc.function.arguments),
            })
        r2 = client.chat.completions.create(
            model=MODEL_ID,
            messages=messages,
            tools=TOOLS,
            max_tokens=128,
            temperature=1.0,
            top_p=1.0,
            presence_penalty=2.0,
            extra_body={"top_k": 40, "repetition_penalty": 1.0},
        )
        print("Round 2 answer:", r2.choices[0].message.content)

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
    r_json = client.chat.completions.create(
        model=MODEL_ID,
        messages=[{"role": "user", "content": "Beijing is sunny and 18 degrees Celsius today. Extract city, sunny, and temp_c as JSON."}],
        response_format={"type": "json_schema", "json_schema": {"name": "weather_summary", "schema": schema}},
        max_tokens=128,
        temperature=1.0,
        top_p=1.0,
        presence_penalty=2.0,
        extra_body={"top_k": 40, "repetition_penalty": 1.0},
    )
    print("JSON output:", r_json.choices[0].message.content)


if __name__ == "__main__":
    main()
