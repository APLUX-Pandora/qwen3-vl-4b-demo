"""LanguageModel public API for Qwen3-VL-4B."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import json
import os
import queue
import threading
from types import MappingProxyType
from typing import Any, Iterator, Mapping

import numpy as np

from ._cache import DynamicCache
from ._errors import BusyError, ClosedError, InputError, UnsupportedFeatureError, raise_for_status
from ._native import EVENT_CB_TYPE, consume_json_string, last_error, load_library


@dataclass(frozen=True)
class GenerationUpdate:
    delta: str
    text: str
    thinking_delta: str = ""
    thinking: str = ""
    audio_delta: Any = None
    tool_call_deltas: tuple[Mapping[str, Any], ...] = ()
    finish_reason: str | None = None


@dataclass(frozen=True)
class GenerationResult:
    text: str
    thinking: str = ""
    audio: Any = None
    tool_calls: tuple[Mapping[str, Any], ...] = ()
    finish_reason: str = "stop"
    statistics: Mapping[str, Any] = MappingProxyType({})


@dataclass(frozen=True)
class VideoPreprocessResult:
    mode: str
    metadata: Mapping[str, Any]
    applied_options: Mapping[str, Any]
    frame_indices: tuple[int, ...]
    frame_timestamps_s: tuple[float, ...]
    frame_count: int
    width: int
    height: int
    visual_units: int
    estimated_video_tokens: int
    statistics: Mapping[str, Any]
    frames: tuple[np.ndarray, ...] | None = None


def _freeze(obj: Any) -> Any:
    if isinstance(obj, dict):
        return MappingProxyType({k: _freeze(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return tuple(_freeze(v) for v in obj)
    return obj


def _normalize_messages(messages: Any) -> list[dict[str, Any]]:
    if not isinstance(messages, (list, tuple)) or not messages:
        raise InputError("messages must be a non-empty list")
    out: list[dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, Mapping):
            raise InputError("Each message must be a mapping with 'role' and 'content'")
        role = msg.get("role")
        content = msg.get("content")
        tool_calls = msg.get("tool_calls")
        if not isinstance(role, str):
            raise InputError("Each message requires string 'role'")
        entry: dict[str, Any] = {"role": role}
        if role == "tool" and msg.get("tool_call_id") is not None:
            entry["tool_call_id"] = str(msg["tool_call_id"])
        if tool_calls is not None:
            if not isinstance(tool_calls, (list, tuple)):
                raise InputError("message 'tool_calls' must be a list or None")
            norm_tcs = []
            for tc in tool_calls:
                if isinstance(tc, Mapping):
                    if "function" in tc and isinstance(tc["function"], Mapping):
                        cp = dict(tc)
                        cp["function"] = dict(tc["function"])
                        norm_tcs.append(cp)
                    elif "name" in tc:
                        norm_tcs.append({
                            "id": str(tc.get("id") or ""),
                            "type": "function",
                            "function": {
                                "name": str(tc["name"]),
                                "arguments": tc.get("arguments", "{}"),
                            },
                        })
                    else:
                        norm_tcs.append(dict(tc))
                else:
                    norm_tcs.append(tc)
            entry["tool_calls"] = norm_tcs
        if content is None:
            if role == "assistant" and tool_calls:
                entry["content"] = ""
            else:
                raise InputError("Each message requires string 'role' and 'content'")
        elif isinstance(content, str):
            entry["content"] = content
        elif isinstance(content, (list, tuple)):
            parts = []
            for item in content:
                if not isinstance(item, Mapping):
                    raise InputError("Message content items must be mappings")
                cp = dict(item)
                for media_key in ("image", "video", "audio"):
                    if media_key in cp and isinstance(cp[media_key], os.PathLike):
                        cp[media_key] = os.fspath(cp[media_key])
                parts.append(cp)
            entry["content"] = parts
        else:
            raise InputError("Message 'content' must be a string or list of parts")
        out.append(entry)
    return out


def _build_request_dict(
    messages: Any,
    *,
    max_new_tokens: int | None = None,
    do_sample: bool | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    top_k: int | None = None,
    repetition_penalty: float | None = None,
    presence_penalty: float | None = None,
    frequency_penalty: float | None = None,
    seed: int | None = None,
    prefill_error_threshold: int | None = None,
    thinking: bool = False,
    return_audio: bool = False,
    video_options: Mapping[str, Any] | None = None,
    tools: Any = None,
    tool_choice: Any = None,
    parallel_tool_calls: bool | None = None,
    response_format: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(thinking, bool):
        raise InputError("thinking must be a bool")
    if thinking:
        raise UnsupportedFeatureError("thinking=True is not supported by Qwen3-VL-4B")
    if not isinstance(return_audio, bool):
        raise InputError("return_audio must be a bool")
    if return_audio:
        raise UnsupportedFeatureError("return_audio=True is not supported by Qwen3-VL-4B")
    if video_options is not None and not isinstance(video_options, Mapping):
        raise InputError("video_options must be a mapping or None")

    payload: dict[str, Any] = {
        "messages": _normalize_messages(messages),
        "thinking": False,
        "return_audio": False,
    }
    if max_new_tokens is not None:
        payload["max_new_tokens"] = max_new_tokens
    if do_sample is not None:
        payload["do_sample"] = do_sample
    if temperature is not None:
        payload["temperature"] = temperature
    if top_p is not None:
        payload["top_p"] = top_p
    if top_k is not None:
        payload["top_k"] = top_k
    if repetition_penalty is not None:
        payload["repetition_penalty"] = repetition_penalty
    if presence_penalty is not None:
        payload["presence_penalty"] = presence_penalty
    if frequency_penalty is not None:
        payload["frequency_penalty"] = frequency_penalty
    if seed is not None:
        payload["seed"] = seed
    if prefill_error_threshold is not None:
        if type(prefill_error_threshold) is not int or prefill_error_threshold < 0 or prefill_error_threshold > 99:
            raise InputError("prefill_error_threshold must be an integer between 0 and 99")
        payload["prefill_error_threshold"] = prefill_error_threshold
    if video_options is not None:
        payload["video_options"] = dict(video_options)
    if tools is not None:
        if not isinstance(tools, (list, tuple)):
            raise InputError("tools must be a list or None")
        payload["tools"] = list(tools)
    if tool_choice is not None:
        payload["tool_choice"] = dict(tool_choice) if isinstance(tool_choice, Mapping) else tool_choice
    if parallel_tool_calls is not None:
        payload["parallel_tool_calls"] = parallel_tool_calls
    if response_format is not None:
        if not isinstance(response_format, Mapping):
            raise InputError("response_format must be a mapping or None")
        payload["response_format"] = dict(response_format)
    return payload


class GenerationStream:
    """Managed streaming iterator returned by LanguageModel.generate_stream()."""

    def __init__(self, model: "LanguageModel", req_handle: ctypes.c_void_p,
                 delta_queue: "queue.Queue[dict[str, Any] | None]", cb_ref: Any) -> None:
        self._model = model
        self._req: ctypes.c_void_p | None = req_handle
        self._queue = delta_queue
        self._cb_ref = cb_ref  # keep ctypes callback alive until request finishes
        self._text = ""
        self._result: GenerationResult | None = None
        self._error: Exception | None = None
        self._closed = False
        self._iterated = False
        model._register_stream(self)

    @property
    def result(self) -> GenerationResult:
        if self._error is not None:
            raise self._error
        if self._closed and not self._iterated:
            raise ClosedError("GenerationStream is closed")
        if self._result is not None:
            return self._result
        if self._error is not None:
            raise self._error
        if self._closed:
            raise ClosedError("GenerationStream is closed")
        self._finish()
        if self._result is None:
            if self._error is not None:
                raise self._error
            raise ClosedError("GenerationStream did not produce a result")
        return self._result

    def _finish(self) -> None:
        if self._req is None:
            self._model._unregister_stream(self)
            return
        req = self._req
        self._req = None
        out = ctypes.c_void_p()
        try:
            st = self._model._lib.qwen3_vl_request_wait(req, ctypes.byref(out))
            err_msg = last_error(self._model._lib)
            if st != 0:
                raise_for_status(st, err_msg)
            data = json.loads(consume_json_string(self._model._lib, out))
            raw_tcs = data.get("tool_calls", [])
            flat_tcs = []
            for tc in raw_tcs:
                if isinstance(tc, dict) and "function" in tc and isinstance(tc["function"], dict):
                    flat_tcs.append({
                        "id": tc.get("id", ""),
                        "name": tc["function"].get("name", ""),
                        "arguments": tc["function"].get("arguments", "{}"),
                    })
                else:
                    flat_tcs.append(tc)
            self._result = GenerationResult(
                text=data.get("text", ""),
                thinking=data.get("thinking", ""),
                audio=None,
                tool_calls=_freeze(flat_tcs),
                finish_reason=data.get("finish_reason", "stop"),
                statistics=_freeze(data.get("statistics", {})),
            )
        except Exception as exc:
            self._error = exc
            raise
        finally:
            self._model._lib.qwen3_vl_request_destroy(req)
            self._cb_ref = None
            self._model._unregister_stream(self)

    def __iter__(self) -> Iterator[GenerationUpdate]:
        if self._closed:
            raise ClosedError("GenerationStream is closed")
        if self._iterated:
            raise InputError("GenerationStream can only be iterated once")
        self._iterated = True
        while True:
            item = self._queue.get()
            if item is None:
                break
            ev_type = item.get("type")
            if ev_type == "text_delta":
                delta = item.get("delta", "")
                if delta:
                    self._text += delta
                    yield GenerationUpdate(delta=delta, text=self._text, finish_reason=None)
            elif ev_type == "tool_call_delta":
                tc_delta = {
                    "index": item.get("index", 0),
                    "id": item.get("id", ""),
                    "name": item.get("name", ""),
                    "arguments": item.get("arguments", ""),
                }
                yield GenerationUpdate(
                    delta="",
                    text=self._text,
                    tool_call_deltas=(_freeze(tc_delta),),
                    finish_reason=None,
                )
        self._finish()
        if self._result is None:
            if self._error is not None:
                raise self._error
            raise ClosedError("GenerationStream is closed")
        yield GenerationUpdate(
            delta="",
            text=self._result.text,
            finish_reason=self._result.finish_reason,
        )

    def cancel(self) -> None:
        if self._req is not None:
            self._model._lib.qwen3_vl_request_cancel(self._req)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._req is not None:
                self._model._lib.qwen3_vl_request_cancel(self._req)
                try:
                    self._finish()
                except Exception:
                    pass
        finally:
            self._model._unregister_stream(self)

    def __enter__(self) -> "GenerationStream":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


class LanguageModel:
    """Pandora Qwen3-VL-4B LanguageModel supporting text, images, video, and multi-request concurrency."""

    def __init__(
        self,
        model_dir: str | os.PathLike[str] | None = None,
        *,
        backend: str = "pnpu",
        model_file: str | os.PathLike[str] | None = None,
        mmproj_file: str | os.PathLike[str] | None = None,
        context_length: int | str = "auto",
        kv_cache_type: str = "auto",
        max_image_tokens: int | str = "auto",
        max_video_tokens: int | str = "auto",
        runtime: Any = None,
        max_concurrency: int = 1,
        async_init: bool = True,
        load_threads: int = 3,
        video_decode_workers: int | None = None,
    ) -> None:
        from ._runtime import Runtime
        if runtime is not None and not isinstance(runtime, Runtime):
            raise TypeError("runtime must be a pandora_runtime.Runtime or None")
        if not isinstance(backend, str) or backend not in ("pnpu", "qnn"):
            raise InputError("backend must be 'pnpu' or 'qnn'")
        if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int) or max_concurrency < 1:
            raise InputError("max_concurrency must be a positive integer")
        if not isinstance(async_init, bool):
            raise InputError("async_init must be a bool")
        if isinstance(load_threads, bool) or not isinstance(load_threads, int) or load_threads < 1:
            raise InputError("load_threads must be a positive integer")
        if isinstance(context_length, str):
            if context_length != "auto":
                raise InputError("context_length must be 'auto' or an integer >= 512")
        elif isinstance(context_length, bool) or not isinstance(context_length, int) or context_length < 512:
            raise InputError("context_length must be 'auto' or an integer >= 512")
        if not isinstance(kv_cache_type, str) or kv_cache_type not in ("auto", "f16", "q8_0"):
            raise InputError("kv_cache_type must be 'auto', 'f16', or 'q8_0'")
        if max_image_tokens != "auto":
            if isinstance(max_image_tokens, bool) or not isinstance(max_image_tokens, int) or not (64 <= max_image_tokens <= 4096):
                raise InputError("max_image_tokens must be 'auto' or an integer in [64, 4096]")
        if max_video_tokens != "auto":
            if isinstance(max_video_tokens, bool) or not isinstance(max_video_tokens, int) or not (128 <= max_video_tokens <= 4096):
                raise InputError("max_video_tokens must be 'auto' or an integer in [128, 4096]")
        if model_dir is None and model_file is None:
            raise InputError("Either model_dir or model_file must be provided")

        # Strict 1-to-1 Runtime <-> backend guardrail
        rt_kind = getattr(runtime, "_backend_kind", None) if runtime is not None else None
        if runtime is not None:
            if rt_kind == "pnpu" and backend == "qnn":
                raise UnsupportedFeatureError("Runtime(pnpu=PnpuOptions(...)) cannot be used with backend='qnn'")
            if rt_kind == "qnn" and backend == "pnpu":
                raise UnsupportedFeatureError("Runtime(qnn=QnnOptions(...)) cannot be used with backend='pnpu'; use PnpuOptions")

        self._lib = load_library()
        opts: dict[str, Any] = {
            "backend": backend,
            "max_concurrency": max_concurrency,
            "async_init": async_init,
            "load_threads": load_threads,
            "context_length": context_length,
            "kv_cache_type": kv_cache_type,
        }
        if model_file is not None:
            opts["model_file"] = os.fspath(model_file)
        if mmproj_file is not None:
            opts["mmproj_file"] = os.fspath(mmproj_file)
        if max_image_tokens != "auto":
            opts["max_image_tokens"] = max_image_tokens
        if max_video_tokens != "auto":
            opts["max_video_tokens"] = max_video_tokens
        if video_decode_workers is not None:
            if isinstance(video_decode_workers, bool) or not isinstance(video_decode_workers, int) or video_decode_workers < 1:
                raise InputError("video_decode_workers must be a positive integer")
            opts["video_decode_workers"] = video_decode_workers

        dir_bytes = os.fspath(model_dir).encode("utf-8") if model_dir is not None else b""
        h = ctypes.c_void_p()
        if runtime is None:
            st = self._lib.qwen3_vl_model_open_with_runtime(
                dir_bytes,
                json.dumps(opts).encode("utf-8"),
                None,
                ctypes.byref(h),
            )
        else:
            with runtime.borrow_handle() as rt_handle:
                st = self._lib.qwen3_vl_model_open_with_runtime(
                    dir_bytes,
                    json.dumps(opts).encode("utf-8"),
                    rt_handle,
                    ctypes.byref(h),
                )
        raise_for_status(st, last_error(self._lib))
        self._backend = backend
        self._handle: ctypes.c_void_p | None = h
        self._closed = False
        self._caches_lock = threading.Lock()
        self._live_caches: set[DynamicCache] = set()
        self._streams_lock = threading.Lock()
        self._live_streams: set[GenerationStream] = set()

        qout = ctypes.c_void_p()
        st = self._lib.qwen3_vl_model_query(self._handle, ctypes.byref(qout))
        raise_for_status(st, last_error(self._lib))
        self._capabilities = _freeze(json.loads(consume_json_string(self._lib, qout)))

    @classmethod
    def from_pretrained(
        cls,
        model_dir: str | os.PathLike[str] | None = None,
        *,
        backend: str = "pnpu",
        model_file: str | os.PathLike[str] | None = None,
        mmproj_file: str | os.PathLike[str] | None = None,
        context_length: int | str = "auto",
        kv_cache_type: str = "auto",
        max_image_tokens: int | str = "auto",
        max_video_tokens: int | str = "auto",
        runtime: Any = None,
        max_concurrency: int = 1,
        async_init: bool = True,
        load_threads: int = 3,
        video_decode_workers: int | None = None,
    ) -> "LanguageModel":
        return cls(
            model_dir,
            backend=backend,
            model_file=model_file,
            mmproj_file=mmproj_file,
            context_length=context_length,
            kv_cache_type=kv_cache_type,
            max_image_tokens=max_image_tokens,
            max_video_tokens=max_video_tokens,
            runtime=runtime,
            max_concurrency=max_concurrency,
            async_init=async_init,
            load_threads=load_threads,
            video_decode_workers=video_decode_workers,
        )

    def _ensure_open(self) -> None:
        if self._closed or self._handle is None:
            raise ClosedError("LanguageModel is closed")

    def _register_cache(self, cache: DynamicCache) -> None:
        with self._caches_lock:
            self._live_caches.add(cache)

    def _unregister_cache(self, cache: DynamicCache) -> None:
        with self._caches_lock:
            self._live_caches.discard(cache)

    def _register_stream(self, stream: GenerationStream) -> None:
        with self._streams_lock:
            self._live_streams.add(stream)

    def _unregister_stream(self, stream: GenerationStream) -> None:
        with self._streams_lock:
            self._live_streams.discard(stream)

    @property
    def capabilities(self) -> Mapping[str, Any]:
        return self._capabilities

    @property
    def max_concurrency(self) -> int:
        return int(self._capabilities["max_concurrency"])

    def inspect_video(self, path: str | os.PathLike[str]) -> dict[str, Any]:
        """Inspect MP4/MOV container metadata without decoding pixels (<20 ms)."""
        self._ensure_open()
        out = ctypes.c_void_p()
        st = self._lib.qwen3_vl_inspect_video(
            self._handle, os.fspath(path).encode("utf-8"), ctypes.byref(out)
        )
        raise_for_status(st, last_error(self._lib))
        return json.loads(consume_json_string(self._lib, out))

    def preprocess_video(
        self,
        path: str | os.PathLike[str],
        *,
        video_options: Mapping[str, Any] | None = None,
        include_frames: bool = False,
    ) -> VideoPreprocessResult:
        """Run native video preprocessing (planning + decoding) without running ViT/LM."""
        self._ensure_open()
        if not isinstance(include_frames, bool):
            raise InputError("include_frames must be a bool")
        if video_options is not None and not isinstance(video_options, Mapping):
            raise InputError("video_options must be a mapping or None")
        opts_str = json.dumps(dict(video_options) if video_options is not None else {})
        meta_ptr = ctypes.c_void_p()
        rgb_ptr = ctypes.c_void_p()
        rgb_bytes = ctypes.c_size_t(0)
        st = self._lib.qwen3_vl_preprocess_video(
            self._handle,
            os.fspath(path).encode("utf-8"),
            opts_str.encode("utf-8"),
            1 if include_frames else 0,
            ctypes.byref(meta_ptr),
            ctypes.byref(rgb_ptr) if include_frames else None,
            ctypes.byref(rgb_bytes) if include_frames else None,
        )
        raise_for_status(st, last_error(self._lib))
        info = json.loads(consume_json_string(self._lib, meta_ptr))
        frames_tuple: tuple[np.ndarray, ...] | None = None
        if include_frames:
            try:
                fc = int(info["frame_count"])
                h = int(info["height"])
                w = int(info["width"])
                raw = ctypes.string_at(rgb_ptr.value, rgb_bytes.value) if rgb_ptr.value and rgb_bytes.value else b""
                arr = np.frombuffer(raw, dtype=np.uint8).reshape((fc, h, w, 3)).copy()
                frames_tuple = tuple(arr[i] for i in range(fc))
            finally:
                if rgb_ptr.value:
                    self._lib.qwen3_vl_free_buffer(rgb_ptr)

        return VideoPreprocessResult(
            mode=str(info["mode"]),
            metadata=_freeze(info["metadata"]),
            applied_options=_freeze(info["applied_options"]),
            frame_indices=tuple(int(x) for x in info["frame_indices"]),
            frame_timestamps_s=tuple(float(x) for x in info["frame_timestamps_s"]),
            frame_count=int(info["frame_count"]),
            width=int(info["width"]),
            height=int(info["height"]),
            visual_units=int(info["visual_units"]),
            estimated_video_tokens=int(info["estimated_video_tokens"]),
            statistics=_freeze(info["statistics"]),
            frames=frames_tuple,
        )

    def count_tokens(
        self,
        messages: Any,
        *,
        thinking: bool = False,
        return_audio: bool = False,
        past_key_values: DynamicCache | None = None,
        max_new_tokens: int | None = None,
        video_options: Mapping[str, Any] | None = None,
        tools: Any = None,
        tool_choice: Any = None,
        parallel_tool_calls: bool | None = None,
        response_format: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compute exact token budget without decoding video pixels or mutating cache."""
        self._ensure_open()
        cache_h = None
        if past_key_values is not None:
            if not isinstance(past_key_values, DynamicCache):
                raise InputError("past_key_values must be a DynamicCache or None")
            if past_key_values._closed:
                raise ClosedError("DynamicCache is closed")
            if past_key_values._model is self:
                cache_h = past_key_values._handle
            elif past_key_values._model is None:
                cache_h = None
            else:
                raise InputError("DynamicCache belongs to another LanguageModel instance")
        payload = _build_request_dict(
            messages,
            max_new_tokens=max_new_tokens,
            thinking=thinking,
            return_audio=return_audio,
            video_options=video_options,
            tools=tools,
            tool_choice=tool_choice,
            parallel_tool_calls=parallel_tool_calls,
            response_format=response_format,
        )
        out = ctypes.c_void_p()
        st = self._lib.qwen3_vl_count_tokens(
            self._handle, cache_h, json.dumps(payload).encode("utf-8"), ctypes.byref(out)
        )
        raise_for_status(st, last_error(self._lib))
        return json.loads(consume_json_string(self._lib, out))

    def generate_stream(
        self,
        messages: Any,
        *,
        max_new_tokens: int | None = None,
        do_sample: bool | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        repetition_penalty: float | None = None,
        presence_penalty: float | None = None,
        frequency_penalty: float | None = None,
        seed: int | None = None,
        prefill_error_threshold: int | None = None,
        thinking: bool = False,
        return_audio: bool = False,
        past_key_values: DynamicCache | None = None,
        video_options: Mapping[str, Any] | None = None,
        tools: Any = None,
        tool_choice: Any = None,
        parallel_tool_calls: bool | None = None,
        response_format: Mapping[str, Any] | None = None,
    ) -> GenerationStream:
        self._ensure_open()
        cache_h = None
        if past_key_values is not None:
            if not isinstance(past_key_values, DynamicCache):
                raise InputError("past_key_values must be a DynamicCache or None")
            cache_h = past_key_values._bind(self)

        if prefill_error_threshold is not None:
            if self._backend != "pnpu":
                raise UnsupportedFeatureError("prefill_error_threshold is only supported by the PNPU backend")
            if type(prefill_error_threshold) is not int or prefill_error_threshold < 0 or prefill_error_threshold > 99:
                raise InputError("prefill_error_threshold must be an integer between 0 and 99")

        payload = _build_request_dict(
            messages,
            max_new_tokens=max_new_tokens,
            do_sample=do_sample,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            repetition_penalty=repetition_penalty,
            presence_penalty=presence_penalty,
            frequency_penalty=frequency_penalty,
            seed=seed,
            prefill_error_threshold=prefill_error_threshold,
            thinking=thinking,
            return_audio=return_audio,
            video_options=video_options,
            tools=tools,
            tool_choice=tool_choice,
            parallel_tool_calls=parallel_tool_calls,
            response_format=response_format,
        )

        delta_q: queue.Queue[dict[str, Any] | None] = queue.Queue()

        def _on_event(raw_ptr: bytes, size: int, _ud: int) -> int:
            if size > 0 and raw_ptr:
                ev = json.loads(raw_ptr[:size].decode("utf-8", errors="replace"))
                if ev.get("type") == "done":
                    delta_q.put(None)
                else:
                    delta_q.put(ev)
            return 0

        cb = EVENT_CB_TYPE(_on_event)
        req_h = ctypes.c_void_p()
        st = self._lib.qwen3_vl_request_submit_v2(
            self._handle,
            cache_h,
            json.dumps(payload).encode("utf-8"),
            cb,
            None,
            ctypes.byref(req_h),
        )
        raise_for_status(st, last_error(self._lib))
        return GenerationStream(self, req_h, delta_q, cb)

    def generate(
        self,
        messages: Any,
        *,
        max_new_tokens: int | None = None,
        do_sample: bool | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        repetition_penalty: float | None = None,
        presence_penalty: float | None = None,
        frequency_penalty: float | None = None,
        seed: int | None = None,
        prefill_error_threshold: int | None = None,
        thinking: bool = False,
        return_audio: bool = False,
        past_key_values: DynamicCache | None = None,
        video_options: Mapping[str, Any] | None = None,
        tools: Any = None,
        tool_choice: Any = None,
        parallel_tool_calls: bool | None = None,
        response_format: Mapping[str, Any] | None = None,
    ) -> GenerationResult:
        with self.generate_stream(
            messages,
            max_new_tokens=max_new_tokens,
            do_sample=do_sample,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            repetition_penalty=repetition_penalty,
            presence_penalty=presence_penalty,
            frequency_penalty=frequency_penalty,
            seed=seed,
            prefill_error_threshold=prefill_error_threshold,
            thinking=thinking,
            return_audio=return_audio,
            past_key_values=past_key_values,
            video_options=video_options,
            tools=tools,
            tool_choice=tool_choice,
            parallel_tool_calls=parallel_tool_calls,
            response_format=response_format,
        ) as stream:
            for _ in stream:
                pass
            return stream.result

    def close(self) -> None:
        if self._closed:
            return
        with self._streams_lock:
            if self._live_streams:
                raise BusyError("Close all active GenerationStream instances before model.close()")
        with self._caches_lock:
            if self._live_caches:
                raise BusyError("Close all DynamicCache instances before model.close()")
        self._closed = True
        if self._handle is not None:
            self._lib.qwen3_vl_model_close(self._handle)
            self._handle = None

    def __enter__(self) -> "LanguageModel":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            if not self._closed and self._handle is not None:
                with self._streams_lock:
                    live_s = list(self._live_streams)
                for st in live_s:
                    st.close()
                with self._caches_lock:
                    live_c = list(self._live_caches)
                for c in live_c:
                    c.close()
                self.close()
        except Exception:
            pass
