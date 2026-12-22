"""One model call: a time limit, retries for transient errors, and a record of
what it cost. loop.py decides what a failed call means for the user."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Any

import litellm

CALL_TIMEOUT_S = 60.0
MAX_ATTEMPTS = 5
BACKOFF_BASE_S = 2.0  # waits 2, 4, 8, 16 s between attempts, plus up to 25% jitter

# Worth another try. Anything else (bad key, bad request) fails the same way every time.
RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})


@dataclass
class LlmCall:
    latency_ms: float  # includes failed attempts and the waits between them
    attempts: int
    input_tokens: int = 0
    output_tokens: int = 0


class LlmError(RuntimeError):
    """The call failed for good: retries ran out, or the error was not retryable."""

    def __init__(self, cause: BaseException, attempts: int) -> None:
        self.attempts = attempts
        super().__init__(f"{type(cause).__name__} after {attempts} attempt(s): {str(cause)[:300]}")


def is_retryable(exc: BaseException) -> bool:
    """By HTTP status, which LiteLLM sets on its exceptions for every provider."""
    return isinstance(exc, (asyncio.TimeoutError, ConnectionError)) or getattr(exc, "status_code", None) in RETRYABLE_STATUS


async def complete(**request: Any) -> tuple[Any, LlmCall]:
    start = time.perf_counter()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = await asyncio.wait_for(litellm.acompletion(**request), CALL_TIMEOUT_S)
        except Exception as exc:
            if not is_retryable(exc) or attempt == MAX_ATTEMPTS:
                raise LlmError(exc, attempt) from exc
            await asyncio.sleep(BACKOFF_BASE_S * 2 ** (attempt - 1) * (1 + random.random() / 4))
        else:
            usage = getattr(response, "usage", None)
            return response, LlmCall(
                latency_ms=(time.perf_counter() - start) * 1000,
                attempts=attempt,
                input_tokens=getattr(usage, "prompt_tokens", None) or 0,
                output_tokens=getattr(usage, "completion_tokens", None) or 0,
            )
    raise AssertionError("unreachable")
