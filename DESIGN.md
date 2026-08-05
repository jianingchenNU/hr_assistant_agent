# DESIGN.md — HR Assistant Agent over Employee MCP (R1)

## Agent shape

A hand-written tool-calling loop, not a framework (LangChain/LlamaIndex explicitly excluded by the brief — "prefer clarity over framework fashion," and the mentor needs to be able to read the whole call path in one sitting).

```
cli.py → agent/loop.run(prompt, mcp_client, model, confirm_write)
           ├─ litellm.completion(messages, tools=mcp_client.tool_specs, temperature=0)
           ├─ if tool_calls: for each call → (HITL gate if write) → mcp_client.call_tool → append result → loop
           └─ else: return AgentResult(final_answer, tool_calls, errors)
```

Each layer has one job (`config.py` env, `mcp_client.py` transport, `loop.py` orchestration, `hitl.py` write gating, `prompts.py` system prompt) and none of them know about the others' internals beyond the trajectory contract:

```python
AgentResult(final_answer: str, tool_calls: list[ToolCall], errors: list[str])
ToolCall(name: str, arguments: dict, result_is_error: bool, declined: bool)
```

This structured return is what makes trajectory evals possible — the eval runner never has to parse chat text to know what the agent actually did.

`temperature=0` is pinned on every completion call. This was not a day-one decision — it came out of an eval failure (see `evals/report.md`): at default sampling, the model non-deterministically skipped a tool call it judged "obvious," which is exactly the kind of hidden non-determinism a HITL/write-gated agent can't afford.

## HITL choice

Writes (`create_employee`, `update_employee`, `deactivate_employee`) are gated by a single `confirm_write(name, arguments) -> bool` callback injected into `loop.run`. The loop itself doesn't know *how* confirmation happens — in the interactive CLI it's a blocking `input()` prompt; in evals it's `hitl.make_confirm_fn(auto_approve=True)`, an always-`True` stub. This keeps the confirmation *mechanism* swappable without touching the orchestration loop, and keeps the loop testable without a real terminal.

Decline is enforced structurally, not by convention: when `confirm_write` returns `False`, `loop.py` never calls `client.call_tool` for that write — there is no code path where a declined write reaches the MCP layer. This was verified empirically, not just by reading the code: a data copy's md5 checksum was captured before and after a declined onboarding prompt and confirmed byte-identical.

Auto-approve (`HITL_AUTO_APPROVE=true` / `--yes`) exists solely so `run_evals.py` can exercise the write path (create/duplicate-email/etc.) without a human present. It is off by default everywhere else, and both `README.md` and `.env.example` call it out as dangerous.

## Eval strategy

10 golden cases (`evals/cases.yaml`), each independently run against its own fresh copy of the 14-record seed, checked on: tool trajectory (exact-sequence or subset, per case), forbidden tools, tool-level errors, argument values (e.g. filter correctness), and substring checks on the final answer. The runner exits non-zero on any failure — deliberately verified by injecting a wrong expectation into one case, confirming it reports `FAIL` and a non-zero exit, then reverting (see `evals/report.md`).

The harness is intentionally not a mocked-LLM test suite — every case makes a real, temperature-0 model call against the real MCP server subprocess. That is slower and costs tokens, but it is the only way to actually prove "the agent selects the right tool for this prompt," which is the R1 primary question. A `--dry-run` mode exists for fast wiring checks (MCP connects, cases parse) without spending on a model call, but the committed `report.md` is from a real run, not the dry-run.

## Production limits (honest)

- **Whole-file JSON rewrite, inherited from the server.** The Employee MCP server (frozen this week, not modified) loads its entire data file into memory at startup and atomically rewrites the whole file on every write (`store.py`: temp file + `os.replace`). This is safe against partial writes but not against concurrent writers — two processes pointed at the same data path can silently lose one writer's update (last write wins, no merge). Eval and dry-run runs use a fresh per-case data copy specifically to sidestep this (case-to-case isolation is a correctness requirement for the eval harness). The interactive CLI instead reuses one persistent default copy across invocations (`agent/config.py::prepare_isolated_data_copy(..., persist=True)`) so a user's changes stick around — but it is still a single-writer file behind the scenes, not a fix for concurrent access, and this prototype is not safe as a shared multi-user store.
- **No retry/backoff on LLM calls.** A transient LiteLLM/provider error surfaces as an exception, not a retried call. Acceptable for a single-user CLI prototype; not acceptable as-is for a production service.
- **No persistent conversation state.** Each `cli.py` invocation is a single turn; there's no multi-turn session memory across separate CLI invocations (by design — matches the "one agent turn" trajectory contract this week's evals depend on).
- **HITL is confirm-or-decline only.** No mechanism to edit a proposed write's arguments before approving.
- **Auth/isolation is filesystem-path-based, not identity-based.** There is no per-user access control; anyone who can run the CLI can propose/approve any write, gated only by the local human at the keyboard.
- **`temperature=0` reduces but does not eliminate cross-model-version drift.** A provider-side model update could still change tool-selection behavior; the eval suite should be re-run after any `LLM_MODEL` change, not assumed to still pass.

