"""ctypes binding to libqwen3_vl.so."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

TOKEN_CB_TYPE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_void_p)
EVENT_CB_TYPE = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p)


def _find_library(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("QWEN3_VL_LIB_PATH")
    if env:
        return env
    try:
        import _qwen3_vl_native
        native_lib = Path(_qwen3_vl_native.__file__).resolve().parent / "libqwen3_vl.so"
        if native_lib.is_file():
            return str(native_lib)
    except ImportError:
        pass
    pkg_dir = Path(__file__).resolve().parent
    candidates = [
        pkg_dir / "libqwen3_vl.so",
        pkg_dir.parent.parent / "lib" / "libqwen3_vl.so",
        pkg_dir.parent.parent.parent / "sdk" / "lib" / "libqwen3_vl.so",
        Path.cwd() / "sdk" / "lib" / "libqwen3_vl.so",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return "libqwen3_vl.so"


_LOADED: dict[str, ctypes.CDLL] = {}


def load_library(path: str | None = None) -> ctypes.CDLL:
    resolved = _find_library(path)
    if resolved in _LOADED:
        return _LOADED[resolved]
    from ._runtime import load_library as _load_runtime_library
    _load_runtime_library()
    lib = ctypes.CDLL(resolved)

    c_vp = ctypes.c_void_p
    c_cp = ctypes.c_char_p
    c_int = ctypes.c_int

    lib.qwen3_vl_last_error.argtypes = []
    lib.qwen3_vl_last_error.restype = c_cp

    lib.qwen3_vl_free_string.argtypes = [c_vp]
    lib.qwen3_vl_free_string.restype = None

    lib.qwen3_vl_free_buffer.argtypes = [c_vp]
    lib.qwen3_vl_free_buffer.restype = None

    lib.qwen3_vl_model_open.argtypes = [c_cp, c_cp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_model_open.restype = c_int

    lib.qwen3_vl_model_open_with_runtime.argtypes = [c_cp, c_cp, c_vp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_model_open_with_runtime.restype = c_int

    lib.qwen3_vl_model_close.argtypes = [c_vp]
    lib.qwen3_vl_model_close.restype = None

    lib.qwen3_vl_model_query.argtypes = [c_vp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_model_query.restype = c_int

    lib.qwen3_vl_inspect_video.argtypes = [c_vp, c_cp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_inspect_video.restype = c_int

    lib.qwen3_vl_preprocess_video.argtypes = [
        c_vp, c_cp, c_cp, c_int,
        ctypes.POINTER(c_vp), ctypes.POINTER(c_vp), ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.qwen3_vl_preprocess_video.restype = c_int

    lib.qwen3_vl_count_tokens.argtypes = [c_vp, c_vp, c_cp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_count_tokens.restype = c_int

    lib.qwen3_vl_cache_create.argtypes = [c_vp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_cache_create.restype = c_int

    lib.qwen3_vl_cache_destroy.argtypes = [c_vp]
    lib.qwen3_vl_cache_destroy.restype = None

    lib.qwen3_vl_cache_query.argtypes = [c_vp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_cache_query.restype = c_int

    lib.qwen3_vl_cache_reset.argtypes = [c_vp]
    lib.qwen3_vl_cache_reset.restype = c_int

    lib.qwen3_vl_cache_save.argtypes = [c_vp, c_cp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_cache_save.restype = c_int

    lib.qwen3_vl_cache_load.argtypes = [c_vp, c_cp, ctypes.POINTER(c_vp), ctypes.POINTER(c_vp)]
    lib.qwen3_vl_cache_load.restype = c_int

    lib.qwen3_vl_request_submit.argtypes = [c_vp, c_vp, c_cp, TOKEN_CB_TYPE, c_vp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_request_submit.restype = c_int

    lib.qwen3_vl_request_submit_v2.argtypes = [c_vp, c_vp, c_cp, EVENT_CB_TYPE, c_vp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_request_submit_v2.restype = c_int

    lib.qwen3_vl_request_cancel.argtypes = [c_vp]
    lib.qwen3_vl_request_cancel.restype = None

    lib.qwen3_vl_request_wait.argtypes = [c_vp, ctypes.POINTER(c_vp)]
    lib.qwen3_vl_request_wait.restype = c_int

    lib.qwen3_vl_request_destroy.argtypes = [c_vp]
    lib.qwen3_vl_request_destroy.restype = None

    _LOADED[resolved] = lib
    return lib


def last_error(lib: ctypes.CDLL) -> str:
    raw = lib.qwen3_vl_last_error()
    return raw.decode("utf-8", errors="replace") if raw else ""


def consume_json_string(lib: ctypes.CDLL, ptr: ctypes.c_void_p) -> str:
    if not ptr.value:
        return ""
    try:
        return ctypes.string_at(ptr.value).decode("utf-8", errors="replace")
    finally:
        lib.qwen3_vl_free_string(ptr)
