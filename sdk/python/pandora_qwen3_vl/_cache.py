"""DynamicCache for multi-turn KV reuse, query, reset, and disk snapshot persistence."""
from __future__ import annotations

import ctypes
import json
import os
from typing import TYPE_CHECKING, Any

from ._errors import ClosedError, InputError, raise_for_status
from ._native import consume_json_string, last_error

if TYPE_CHECKING:
    from ._model import LanguageModel


class DynamicCache:
    """Explicit multi-turn KV cache bound to a LanguageModel instance."""

    def __init__(self) -> None:
        self._model: LanguageModel | None = None
        self._handle: ctypes.c_void_p | None = None
        self._closed: bool = False

    def _bind(self, model: LanguageModel) -> ctypes.c_void_p:
        if self._closed:
            raise ClosedError("DynamicCache is closed")
        if self._model is None:
            model._ensure_open()
            h = ctypes.c_void_p()
            st = model._lib.qwen3_vl_cache_create(model._handle, ctypes.byref(h))
            raise_for_status(st, last_error(model._lib))
            self._model = model
            self._handle = h
            model._register_cache(self)
        elif self._model is not model:
            raise InputError("DynamicCache is already bound to a different LanguageModel instance")
        assert self._handle is not None
        return self._handle

    def query(self) -> dict[str, Any]:
        """Return KV state: turns, system_tokens, turn_tokens, logical_history_tokens, remaining_tokens, valid."""
        if self._closed:
            raise ClosedError("DynamicCache is closed")
        if self._model is None or self._handle is None:
            return {
                "turns": 0,
                "logical_history_tokens": 0,
                "system_tokens": 0,
                "turn_tokens": [],
                "context_capacity": 8192,
                "context_usable_tokens": 8190,
                "remaining_tokens": 8190,
                "valid": True,
            }
        self._model._ensure_open()
        out = ctypes.c_void_p()
        st = self._model._lib.qwen3_vl_cache_query(self._handle, ctypes.byref(out))
        raise_for_status(st, last_error(self._model._lib))
        return json.loads(consume_json_string(self._model._lib, out))

    def reset(self) -> None:
        """Clear all KV turns and system prompt immediately (recovers invalid caches too)."""
        if self._closed:
            raise ClosedError("DynamicCache is closed")
        if self._model is None or self._handle is None:
            return
        self._model._ensure_open()
        st = self._model._lib.qwen3_vl_cache_reset(self._handle)
        raise_for_status(st, last_error(self._model._lib))

    def save(self, path: str | os.PathLike[str]) -> dict[str, Any]:
        """Persist KV cache and conversation metadata to a new snapshot directory."""
        if self._closed:
            raise ClosedError("DynamicCache is closed")
        if self._model is None or self._handle is None:
            raise InputError("Cannot save an empty unbound DynamicCache")
        self._model._ensure_open()
        out = ctypes.c_void_p()
        st = self._model._lib.qwen3_vl_cache_save(
            self._handle, os.fspath(path).encode("utf-8"), ctypes.byref(out)
        )
        raise_for_status(st, last_error(self._model._lib))
        return json.loads(consume_json_string(self._model._lib, out))

    @classmethod
    def load(cls, path: str | os.PathLike[str], model: LanguageModel) -> "DynamicCache":
        """Restore a persisted DynamicCache snapshot onto `model`."""
        model._ensure_open()
        h = ctypes.c_void_p()
        out = ctypes.c_void_p()
        st = model._lib.qwen3_vl_cache_load(
            model._handle, os.fspath(path).encode("utf-8"), ctypes.byref(h), ctypes.byref(out)
        )
        raise_for_status(st, last_error(model._lib))
        _ = consume_json_string(model._lib, out)
        cache = cls()
        cache._model = model
        cache._handle = h
        model._register_cache(cache)
        return cache

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._model is not None and self._handle is not None:
            self._model._unregister_cache(self)
            try:
                self._model._lib.qwen3_vl_cache_destroy(self._handle)
            finally:
                self._handle = None
                self._model = None

    def __enter__(self) -> "DynamicCache":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
