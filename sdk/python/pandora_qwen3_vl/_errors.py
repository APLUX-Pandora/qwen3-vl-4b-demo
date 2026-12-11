"""SDK exception hierarchy aligned with Pandora LM contract (rules/reference/api/lm.md)."""
from __future__ import annotations


class GenerationError(RuntimeError):
    category: str = "internal"
    code: str | None = None

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.code = code


class InputError(GenerationError):
    category = "input"


class UnsupportedFeatureError(GenerationError):
    category = "unsupported"


class BusyError(GenerationError):
    category = "busy"


class ClosedError(GenerationError):
    category = "closed"


class ResourceError(GenerationError):
    category = "resource"


class AuthorizationError(GenerationError):
    category = "authorization"


class BackendError(GenerationError):
    category = "backend"


class InferenceError(GenerationError):
    category = "internal"


_STATUS_TO_EXC = {
    1: InputError,
    2: UnsupportedFeatureError,
    3: BusyError,
    4: ClosedError,
    5: ResourceError,
    6: AuthorizationError,
    7: BackendError,
    8: InferenceError,
}


def raise_for_status(status: int, message: str) -> None:
    if status == 0:
        return
    cls = _STATUS_TO_EXC.get(status, InferenceError)
    code = "context_length_exceeded" if "context_length_exceeded" in message else None
    raise cls(message or f"Native SDK error (status={status})", code=code)
