"""agent/loop.py: search_policies call cap and query validation. Scripted LLM +
strict fake MCP client: no LLM call, no subprocess, call_tool raises."""

from __future__ import annotations

import asyncio
import json

import pytest

from agent import loop as loop_module
from agent import rag
from fakes import ScriptedLLM, StrictMcpClient, final_turn, tool_turn


def _run(client):
    return asyncio.run(
        loop_module.run("q", client=client, model="fake-model", confirm_write=None, policy_index=object())
    )


def _payload(llm: ScriptedLLM, turn: int) -> dict:
    msg = llm.calls[turn][-1]
    assert msg["role"] == "tool"
    return json.loads(msg["content"])


def _fake_search(monkeypatch, seen: list[str]) -> None:
    monkeypatch.setattr(
        rag,
        "search_policies_tool_result",
        lambda query, index, k=3, min_score=0.05: seen.append(query) or {"coverage": "weak", "results": []},
    )


def test_fourth_search_call_hits_the_limit(monkeypatch) -> None:
    llm = ScriptedLLM(
        [tool_turn("search_policies", {"query": f"q{i}"}, call_id=f"s{i}") for i in range(1, 5)]
        + [final_turn("The handbook does not cover this.")]
    ).install(monkeypatch)
    seen: list[str] = []
    _fake_search(monkeypatch, seen)

    result = _run(StrictMcpClient())  # must not raise

    assert loop_module.MAX_SEARCH_CALLS == 3
    assert seen == ["q1", "q2", "q3"]  # the fourth never ran
    assert [c.result_is_error for c in result.tool_calls] == [False, False, False, True]
    assert _payload(llm, 4) == {
        "error": "SEARCH_LIMIT_REACHED",
        "detail": "At most 3 search_policies calls per question. Answer from what you have.",
    }
    assert result.errors == ["search_policies: SEARCH_LIMIT_REACHED"]
    assert result.final_answer == "The handbook does not cover this."


def test_search_and_grep_caps_are_independent(monkeypatch) -> None:
    turns = [tool_turn("search_policies", {"query": "a"}, call_id="s1")]
    turns += [tool_turn("grep_policies", {"pattern": "x"}, call_id=f"g{i}") for i in range(2)]
    turns += [tool_turn("search_policies", {"query": "b"}, call_id="s2"), final_turn()]
    ScriptedLLM(turns).install(monkeypatch)
    seen: list[str] = []
    _fake_search(monkeypatch, seen)

    result = _run(StrictMcpClient())

    assert seen == ["a", "b"]
    assert not any(c.result_is_error for c in result.tool_calls)


@pytest.mark.parametrize("args", [{}, {"query": ""}, {"query": "   "}, {"query": 42}, {"query": None}, {"query": ["pto"]}])
def test_query_must_be_a_non_empty_string(monkeypatch, args) -> None:
    llm = ScriptedLLM([tool_turn("search_policies", args), final_turn()]).install(monkeypatch)
    monkeypatch.setattr(rag, "search_policies_tool_result", lambda *a, **k: pytest.fail("must not search"))

    result = _run(StrictMcpClient())

    assert result.tool_calls[0].result_is_error is True
    payload = _payload(llm, 1)
    assert payload["error"] == "INVALID_ARGUMENTS_JSON"
    assert payload["detail"] == "search_policies needs 'query' to be a non-empty string"
    assert payload["instruction"] == "Re-issue the call with valid JSON arguments."
    assert result.errors == ["search_policies: INVALID_ARGUMENTS_JSON: search_policies needs 'query' to be a non-empty string"]


def test_invalid_query_does_not_use_up_the_search_budget(monkeypatch) -> None:
    turns = [tool_turn("search_policies", {"query": ""}, call_id="bad")]
    turns += [tool_turn("search_policies", {"query": f"q{i}"}, call_id=f"s{i}") for i in range(1, 4)]
    ScriptedLLM(turns + [final_turn()]).install(monkeypatch)
    seen: list[str] = []
    _fake_search(monkeypatch, seen)

    _run(StrictMcpClient())

    assert seen == ["q1", "q2", "q3"]
