"""agent/llm.py: time limit, retries, usage. No LLM call, and no real waiting."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agent import llm


class ApiError(Exception):
    """Like LiteLLM's exceptions: the HTTP status is on the instance."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}")


@pytest.fixture
def waits(monkeypatch) -> list[float]:
    seen: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        seen.append(seconds)

    monkeypatch.setattr(llm.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(llm.random, "random", lambda: 0.0)
    return seen


def _script(monkeypatch, *outcomes) -> list[dict]:
    requests: list[dict] = []

    async def acompletion(**request):
        requests.append(request)
        outcome = outcomes[len(requests) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(llm.litellm, "acompletion", acompletion)
    return requests


OK = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=100, completion_tokens=7))


def test_first_try_success_records_usage(monkeypatch, waits) -> None:
    requests = _script(monkeypatch, OK)
    response, call = asyncio.run(llm.complete(model="m", messages=[]))
    assert response is OK
    assert (call.attempts, call.input_tokens, call.output_tokens) == (1, 100, 7)
    assert requests == [{"model": "m", "messages": []}] and waits == []


@pytest.mark.parametrize("status", [408, 429, 500, 503, 529])
def test_transient_errors_are_retried_with_growing_waits(monkeypatch, waits, status) -> None:
    _script(monkeypatch, ApiError(status), ApiError(status), OK)
    _, call = asyncio.run(llm.complete(model="m"))
    assert call.attempts == 3
    assert waits == [2.0, 4.0]


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_errors_that_will_not_go_away_are_not_retried(monkeypatch, waits, status) -> None:
    requests = _script(monkeypatch, ApiError(status))
    with pytest.raises(llm.LlmError, match=f"HTTP {status}"):
        asyncio.run(llm.complete(model="m"))
    assert len(requests) == 1 and waits == []


def test_retries_run_out(monkeypatch, waits) -> None:
    requests = _script(monkeypatch, *[ApiError(429)] * 10)
    with pytest.raises(llm.LlmError, match="after 5 attempt"):
        asyncio.run(llm.complete(model="m"))
    assert len(requests) == 5 and waits == [2.0, 4.0, 8.0, 16.0]


def test_a_hanging_call_times_out_and_is_retried(monkeypatch) -> None:
    calls = 0

    async def acompletion(**_):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.Event().wait()  # never answers
        return OK

    monkeypatch.setattr(llm.litellm, "acompletion", acompletion)
    monkeypatch.setattr(llm, "CALL_TIMEOUT_S", 0.01)
    monkeypatch.setattr(llm, "BACKOFF_BASE_S", 0.0)
    assert asyncio.run(llm.complete(model="m"))[1].attempts == 2


def test_a_response_without_usage_counts_zero_tokens(monkeypatch, waits) -> None:
    _script(monkeypatch, SimpleNamespace())
    assert asyncio.run(llm.complete(model="m"))[1].input_tokens == 0
