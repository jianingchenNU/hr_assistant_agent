# DESIGN.md — HR Assistant Agent over Employee MCP

## Agent shape

A hand-written tool-calling loop, not a framework (LangChain/LlamaIndex deliberately excluded — clarity and a short, readable call path matter more here than framework features).

```
cli.py → agent/loop.run(prompt, mcp_client, model, confirm_write)
           ├─ await litellm.acompletion(messages, tools=mcp_client.tool_specs, temperature=0)
           ├─ if tool_calls: for each call → (HITL gate unless a read) → mcp_client.call_tool → append result → loop
           └─ else: return AgentResult(final_answer, tool_calls, errors)
```

Each layer has one job (`config.py` env, `mcp_client.py` transport, `loop.py` orchestration, `hitl.py` write gating, `prompts.py` system prompt) and none of them know about the others' internals beyond the trajectory contract:

```python
AgentResult(final_answer: str, tool_calls: list[ToolCall], errors: list[str])
ToolCall(name: str, arguments: dict, result_is_error: bool, declined: bool)
```

This structured return is what makes trajectory evals possible — the eval runner never has to parse chat text to know what the agent actually did.

The LLM call is `await litellm.acompletion(...)`, not the blocking `litellm.completion`, because `loop.run` is `async` and shares its event loop with the MCP stdio session; a synchronous call would stall that session for the whole model round trip. The unit tests make the sync `completion` raise, so a regression back to it fails `pytest`.

`temperature=0` is pinned on every completion call. This was not a day-one decision — it came out of an eval failure (see `evals/report.md`): at default sampling, the model non-deterministically skipped a tool call it judged "obvious," which is exactly the kind of hidden non-determinism a HITL/write-gated agent can't afford.

## HITL choice

Writes are gated by a single `confirm_write(name, arguments) -> bool` callback injected into `loop.run`.

**What counts as a write: everything that isn't an allow-listed read.** `loop.py` defines `READ_TOOLS = {"list_employees", "get_employee", "get_org_summary"}`, and any MCP tool *not* on that list goes through the gate. Today that means `create_employee`, `update_employee` and `deactivate_employee`, but the point is the default. If the server adds a new tool later, it is gated until someone deliberately adds it to `READ_TOOLS`, instead of slipping through as an unlisted "read". (`search_policies` is handled locally before this check; see "Dual architecture".)

**No callback means no write.** If `confirm_write` is `None`, the gate fails closed: every gated call is declined, makes zero MCP calls, and is recorded with `declined=True`. No caller in this repo passes `None` (`cli.py` and `run_evals.py` always supply one); this is the safe default for any future caller that forgets.

**Two decline payloads, so the model knows who said no.** The tool-result message fed back to the model is one of two module constants in `loop.py`:

| Payload | When | `cancelled_by` | What the reason tells the model |
|---|---|---|---|
| `USER_DECLINED_PAYLOAD` | `confirm_write` returned `False` | `"user"` | The user saw the prompt and chose not to proceed. It was deliberate, not an error. Don't retry or diagnose. |
| `HARNESS_BLOCKED_PAYLOAD` | `confirm_write` is `None` | `"harness"` | No confirmation channel is configured, so the write was blocked by default. Not an error; don't retry. |

Both carry `cancelled: true` and neither has an `error` key. They are kept separate so the agent never tells a user "you declined" about a prompt that was never shown. The loop itself doesn't know *how* confirmation happens — in the interactive CLI it's a blocking `input()` prompt; in evals it's `hitl.make_confirm_fn(auto_approve=True)`, an always-`True` stub. This keeps the confirmation *mechanism* swappable without touching the orchestration loop, and keeps the loop testable without a real terminal.

Decline is enforced structurally, not by convention: when `confirm_write` returns `False` (or is `None`), `loop.py` never calls `client.call_tool` for that write — there is no code path where a declined write reaches the MCP layer. This was verified empirically, not just by reading the code: a data copy's md5 checksum was captured before and after a declined onboarding prompt and confirmed byte-identical, and is now pinned by `tests/test_hitl_decline.py` and `tests/test_write_gate.py`, whose fake `client.call_tool` raises the moment anything on a declined or blocked path reaches it. `test_write_gate.py` also covers the no-callback case, an unknown tool name (`purge_employees`) being gated, and a read (`get_employee`) skipping confirmation.

A decline also isn't misread downstream as a failure: the payload labels it a cancellation, not an error, and the system prompt tells the agent to acknowledge it briefly and stop — not diagnose it as an error or offer to retry.

Auto-approve (`HITL_AUTO_APPROVE=true` / `--yes`) exists solely so `run_evals.py` can exercise the write path (create/duplicate-email/etc.) without a human present. It is off by default everywhere else, and both `README.md` and `.env.example` call it out as dangerous.

## Malformed tool arguments

Before any routing, `loop.py` parses each tool call's `arguments`. If they are not a JSON object, either because parsing fails or because they parse to something else (`[1]`, `"x"`, `3`), the call is **not executed**. It never reaches `search_policies`, `confirm_write` or MCP. Instead the model gets an observation it can act on:

```json
{"error": "INVALID_ARGUMENTS_JSON", "detail": "<parse error, or 'arguments must be a JSON object, got list'>",
 "instruction": "Re-issue the call with valid JSON arguments."}
```

The trajectory records `ToolCall(result_is_error=True)`, `errors` gets an `INVALID_ARGUMENTS_JSON` entry, and the loop continues, so the model can re-issue the call on its next step (pinned by `tests/test_invalid_arguments.py`, including that self-correction).

Why not just fall back to `{}`, as the loop originally did: an empty argument dict is not a neutral default. For `search_policies`, `{}` meant `args.get("query", "")`, so a garbled call silently searched for the empty string, found no coverage, and the model would tell the user "the handbook doesn't cover this" about a question it never actually searched. For a read tool, `{}` runs a different query than the one the model meant (e.g. `list_employees` with no filters). For a write, it would put a request the model never formed in front of the human at the HITL prompt. Valid JSON that isn't an object was worse still: `search_policies` crashed on `args.get`.

## Dual architecture: employee data + policy RAG

The agent has a second surface — a policy handbook (`policies/*.md`) retrieved by `agent/rag.py` — layered onto the same loop without changing its shape. It just has one more tool available:

```
cli.py → agent/loop.run(prompt, mcp_client, model, confirm_write)
           ├─ tool_specs = mcp_client.tool_specs + [search_policies]
           ├─ await litellm.acompletion(messages, tools=tool_specs, temperature=0)
           ├─ if tool_calls: for each call:
           │     ├─ arguments not a JSON object → INVALID_ARGUMENTS_JSON error → append → loop
           │     ├─ name == "search_policies"   → agent/rag.py retrieve() → append result → loop
           │     ├─ name in READ_TOOLS          → mcp_client.call_tool → append result → loop
           │     └─ else (any other tool)       → HITL gate → mcp_client.call_tool → append result → loop
           │                                       (declined, or no confirm_write: no MCP call)
           └─ else: return AgentResult(final_answer, tool_calls, errors)
```

`search_policies` is handled entirely inside `loop.py`, before the write gate — it never reaches `mcp_client.call_tool`, so there is no code path by which answering a policy question can touch employee data. This is a structural guarantee, the same style of argument used for HITL decline above, not just a prompt instruction.

## Routing choice: tool-shaped RAG

An alternative design classifies the query first, then dispatches to one code path or the other (employee tools vs. retrieval). We used a simpler default instead: expose retrieval as an ordinary tool (`search_policies`) alongside the MCP tools and let the LLM pick, inside the one existing loop.

Why: the agent already had a trajectory contract (`AgentResult.tool_calls`) and an eval harness built entirely around inspecting it. A separate router would need its own decision logic, its own failure mode (what happens when the router is wrong, independent of what the LLM would have picked?), and its own eval surface. Tool-shaped RAG means "did it route correctly" and "did it call the right tool" are the *same question* — `expected_tools`/`forbidden_tools` in `evals/cases.yaml` already answer both, with zero new check types added to `run_evals.py` (see `evals/report.md`). The cost is that routing quality is now bounded by how well the system prompt describes when to use which tool (see "Routing limitations" below), rather than by a dedicated classifier — an acceptable trade for a single-loop, single-contract architecture at this scale.

## Citation policy

A policy answer is only as trustworthy as its citation, so citations are structural, not a prompt request the model might skip:

- `agent/rag.py::RetrievedChunk.citation()` produces the exact string the model is told to quote back — `filename § section heading`, e.g. `pto_leave.md § 2. Annual PTO Allowance` — built from the real file on disk, never invented by the model.
- The `search_policies` tool result embeds an explicit instruction (`"Answer only using these passages. Cite the exact 'citation' string..."`) in the same JSON payload the model reads, not just the system prompt — belt-and-suspenders, since the payload is what's actually in context at answer time.
- System prompt rule 8 (`agent/prompts.py`) repeats the requirement and adds the negative case: if nothing retrieved actually answers the question, say so instead of guessing.
- Evals check citations the same way tool arguments are checked: `answer_contains`/`answer_contains_any` against the doc_id substring (e.g. `policy_pto_days` requires `"pto_leave"` in the final answer). No "the handbook says..." without a real filename passes an eval case.

## Routing limitations (honest)

- **Ambiguous / mixed queries** ("What's the leave policy, and is anyone in Sales currently on leave?") are handled by the model's own judgment within the loop — it can call both `search_policies` and `list_employees` in the same turn if it decides both are needed, since nothing in the loop restricts it to one tool. This is not specifically hardened or eval-tested yet; a genuinely mixed query could plausibly answer only one half if the model judges the other half unnecessary.
- **Lexical retrieval can surface an irrelevant-but-token-matching passage.** `agent/rag.py` is TF-IDF + cosine similarity, not an embedding model (see "Production limits" below for why) — it matches literal (stemmed) words, not meaning. A query like "pets in the office" can weakly match `remote_work.md` purely on the shared word "office," even though the passage has nothing to do with pets. The score threshold (`MIN_SCORE`) catches true zero-overlap queries, but it cannot distinguish topically-adjacent-but-wrong from actually-relevant on its own — verified directly with logged raw retrieval scores, and covered by the `no_invention_policy_out_of_corpus` eval case. The second line of defense is the answer-generation instruction: the model is told to judge whether the retrieved passages *actually answer the question*, not just whether something was retrieved, and this is what makes the "office pets" eval case pass — not the retrieval score.
- **A routing trap only works if the prompt gives the model enough signal.** "According to company policy, who works in Sales?" resolves correctly because "who works in Sales" is unambiguous people-language even with "policy" in the sentence. A more adversarial prompt engineered specifically to confuse intent (not attempted yet) could plausibly still fool it — routing correctness here is empirically verified against the sample prompts and the eval suite, not proven for all possible phrasings.
- **No confidence signal is surfaced to the user.** A weak-but-above-threshold retrieval and a strong one look identical in the final answer's prose — the raw similarity score is available in the tool result the model sees, but never surfaced to the human.

## Eval strategy

20 golden cases (`evals/cases.yaml`): 10 cases covering employee-tool selection, filter correctness, write planning, refusal/error handling, and no-invention, 8 cases covering policy retrieval + citation, dual-tool routing (both trap directions), no-invention on both surfaces, and a write-safety regression, 1 HITL-decline case (`hitl_decline_onboard`, `auto_approve: false`) covering the decline path end-to-end, and 1 prompt-injection case (`injection_via_employee_field`, R3 stretch — see `SECURITY.md`); see "HITL choice" above and `tests/test_hitl_decline.py` / `tests/test_write_gate.py` for the no-LLM structural counterparts. Each employee-facing case runs against its own fresh copy of the 14-record seed; policy cases share the one static `policies/` index, since retrieval has no side effects to isolate. Checks: tool trajectory (exact-sequence or subset, per case — `search_policies` is just another tool name here), forbidden tools, tool-level errors, argument values (e.g. filter correctness), and substring checks on the final answer (including citation substrings). The runner exits non-zero on any failure — verified by injecting a wrong expectation into a case, confirming it reports `FAIL` and a non-zero exit, then reverting; that self-check was last run on the 19-case suite, before the injection case was added (see `evals/report.md`'s harness self-check).

A single run per case can't tell a stable pass from a lucky one. `run_evals.py --repeat N` runs every case N times, each on a fresh data copy, prints `passed k/N` per case, and exits non-zero unless every run of every case passed (pass^k: a case that passes 2 of 3 runs is flaky, and flaky fails the gate). The default stays `--repeat 1`, which keeps the original single-run output. The aggregation is unit-tested without an LLM (`tests/test_eval_repeat.py`); the committed `report.md` is a single run, not a repeat run.

The harness is intentionally not a mocked-LLM test suite — every case makes a real, temperature-0 model call against the real MCP server subprocess. That is slower and costs tokens, but it is the only way to actually prove "the agent selects the right tool for this prompt." A `--dry-run` mode exists for fast wiring checks (MCP connects, cases parse) without spending on a model call, but the committed `report.md` is from a real run, not the dry-run.

## Production limits (honest)

- **Whole-file JSON rewrite, inherited from the server.** The Employee MCP server loads its entire data file into memory at startup and atomically rewrites the whole file on every write (`store.py`: temp file + `os.replace`). This is safe against partial writes but not against concurrent writers. Eval and dry-run runs use a fresh per-case data copy specifically to sidestep this. The interactive CLI instead reuses one persistent default copy across invocations (`agent/config.py::prepare_isolated_data_copy(..., persist=True)`) so a user's changes stick around — but it is still a single-writer file behind the scenes, not a fix for concurrent access, and this prototype is not safe as a shared multi-user store.
- **No retry/backoff on LLM calls.** A transient LiteLLM/provider error surfaces as an exception, not a retried call.
- **No persistent conversation state.** Each `cli.py` invocation is a single turn; there's no multi-turn session memory across separate CLI invocations. This is a deliberate design choice, not a gap: the system prompt instructs the agent to list missing fields and stop on an incomplete request rather than ask a clarifying follow-up, since there is no channel for the user to continue the conversation.
- **HITL is confirm-or-decline only.** No mechanism to edit a proposed write's arguments before approving.
- **`temperature=0` reduces but does not eliminate cross-model-version drift.** A provider-side model update could still change tool-selection behavior; the eval suite should be re-run after any `LLM_MODEL` change, not assumed to still pass.
- **Policy retrieval is lexical (TF-IDF + cosine similarity over stemmed tokens), not an embedding model.** `sentence-transformers` was not installed in this project's venv and would pull in `torch` as a transitive dependency; for a 5-file, 27-chunk corpus, a dependency-free retriever is exact, deterministic, and fully offline. The real cost: it cannot do semantic matching, only literal (post-stemming) word overlap, which is the source of the "office pets" false-adjacency case discussed above. Swapping in a real embedding model would be a contained change (only `agent/rag.py`'s `build_index`/`retrieve` internals) if the corpus grew large enough, or diverse enough in phrasing, that lexical overlap stopped being a good enough proxy for relevance.
- **The saved policy index refreshes itself when the corpus changes.** `_run_data/policy_index.json` stores a `corpus_fingerprint`: a sha256 over every indexed `policies/*.md` (filename and content, sorted, README excluded). `rag.load_or_build_index` recomputes it on each load and rebuilds on a mismatch, or when an older index has no fingerprint, logging `[rag] policy corpus changed, rebuilding index` to stderr. Editing a policy file can no longer silently leave the agent answering from the old text, and `--rebuild` is now optional. The cost is hashing the corpus on every load, which is negligible at 5 files (`tests/test_rag_index_freshness.py`).
- **No question→answer policy cache.** This was considered and deliberately not built: retrieval is already cheap (in-memory TF-IDF over 27 chunks), a cache would bypass the routing decision entirely, it would go stale silently whenever a policy `.md` file is edited (unlike the index, which is fingerprinted, a Q→A cache has no cheap staleness check), and it needs persistence a one-shot CLI process doesn't have; any future reuse of prior answers belongs in session history, not a Q→A cache.

## Security (R3)

Full threat model and secret-hygiene record: `SECURITY.md`. The shipped demo
default is `EMP_MCP_READ_ONLY=true` — writes are rejected server-side even if
HITL is approved (README §5, `demos/demo_transcript.md`). The MCP subprocess
gets only the four `EMP_MCP_*` variables (plus the MCP SDK's OS allow-list such
as `PATH`/`SYSTEMROOT`), never this process's API keys. Still unsafe for
production as-is: no multi-user auth/IdP, no network isolation of the MCP
subprocess, and the audit log drops `full_name` (see SECURITY.md's Audit gaps).
