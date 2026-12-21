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

## When something stops answering

A run makes several model calls and may write in between, so a failure halfway must not hide what already happened. Before this was added, a 429 after a successful `create_employee` crashed the CLI. The user saw a stack trace, ran the request again, and got "duplicate email" for a record that had in fact been saved.

| Failure | What happens |
|---|---|
| Model call fails with a transient error (408, 409, 429, 5xx, no connection) or takes over 60 s | Up to 5 attempts, waiting 2, 4, 8, 16 s plus jitter (`agent/llm.py`) |
| Model still unavailable, or the error is permanent (bad key, bad request) | After a tool call: the run returns its trajectory, and the harness itself writes an answer listing the writes that were saved. Before any tool call: the error is raised, since there is nothing to report |
| MCP server does not answer a **read** within 30 s | The model gets `TOOL_UNAVAILABLE` and may ask again |
| MCP server does not answer a **write** within 30 s | The model gets `WRITE_OUTCOME_UNKNOWN`: do not repeat it, check the record. The harness never retries a write |

Retries cover model calls only, because those have no side effects. Whether a write that got no answer went through is unknowable from this side, and repeating it could apply it twice.

Every model call records its latency, attempts and tokens (`AgentResult.llm_calls`), and every MCP call its latency. The eval runner reports p50/p95 model time and total tokens, and `--out` saves every answer and trajectory. A run that broke for infrastructure reasons is marked `ERROR`, not `FAIL`: it still fails the gate, but it is not evidence about the agent.

## Malformed tool arguments

Before any routing, `loop.py` parses each tool call's `arguments`. If they are not a JSON object, either because parsing fails or because they parse to something else (`[1]`, `"x"`, `3`), the call is **not executed**. It never reaches `search_policies`, `confirm_write` or MCP. Instead the model gets an observation it can act on:

```json
{"error": "INVALID_ARGUMENTS_JSON", "detail": "<parse error, or 'arguments must be a JSON object, got list'>",
 "instruction": "Re-issue the call with valid JSON arguments."}
```

The trajectory records `ToolCall(result_is_error=True)`, `errors` gets an `INVALID_ARGUMENTS_JSON` entry, and the loop continues, so the model can re-issue the call on its next step (pinned by `tests/test_invalid_arguments.py`, including that self-correction).

Why not just fall back to `{}`, as the loop originally did: an empty argument dict is not a neutral default. For `search_policies`, `{}` meant `args.get("query", "")`, so a garbled call silently searched for the empty string, found no coverage, and the model would tell the user "the handbook doesn't cover this" about a question it never actually searched. For a read tool, `{}` runs a different query than the one the model meant (e.g. `list_employees` with no filters). For a write, it would put a request the model never formed in front of the human at the HITL prompt. Valid JSON that isn't an object was worse still: `search_policies` crashed on `args.get`.

## Dual architecture: employee data + policy RAG

The agent has a second surface — a policy handbook (`policies/*.md`) served by `agent/rag.py` — layered onto the same loop without changing its shape. It just has two more tools available, `search_policies` and `grep_policies` (see "Policy retrieval" below):

```
cli.py → agent/loop.run(prompt, mcp_client, model, confirm_write)
           ├─ tool_specs = mcp_client.tool_specs + [search_policies, grep_policies]   (each exactly once)
           ├─ await litellm.acompletion(messages, tools=tool_specs, temperature=0)
           ├─ if tool_calls: for each call:
           │     ├─ arguments not a JSON object → INVALID_ARGUMENTS_JSON error → append → loop
           │     ├─ name == "search_policies"   → agent/rag.py search() (hybrid RRF) → append result → loop
           │     ├─ name == "grep_policies"     → agent/rag.py grep_policies() (max 2 per question) → append → loop
           │     ├─ name in READ_TOOLS          → mcp_client.call_tool → append result → loop
           │     └─ else (any other tool)       → HITL gate → mcp_client.call_tool → append result → loop
           │                                       (declined, or no confirm_write: no MCP call)
           └─ else: return AgentResult(final_answer, tool_calls, errors)
```

`search_policies` and `grep_policies` are handled entirely inside `loop.py`, before the write gate — neither reaches `mcp_client.call_tool` or `confirm_write`, so there is no code path by which answering a policy question can touch employee data. An MCP tool advertising either name is dropped from the tool list rather than allowed to shadow the local one. This is a structural guarantee, the same style of argument used for HITL decline above, not just a prompt instruction.

## Policy retrieval: hybrid search to find, grep to verify

Two policy tools, with deliberately different jobs:

- **`search_policies` finds** passages from the user's own wording. Default `POLICY_RETRIEVER=hybrid`.
- **`grep_policies` verifies** a literal the model already has (an amount or term copied from a passage, or one the user typed), or **confirms absence** of a concept before the model says the handbook does not cover it.

The model's judgment sits on top of both (prompt rules 8 and 11): a returned passage is evidence, not an answer, and the model must say so when a passage shares words or numbers with the question but answers a different one.

### Why the retriever changed: the paraphrase evidence

The original retriever was TF-IDF only. A frozen retrieval eval (`evals/retrieval_cases.yaml`, committed before any retriever change) measured it first. The numbers below are from `evals/retrieval_report.md`:

- **Doc wording vs paraphrase.** Questions using the handbook's own words scored Recall@3 = 1.000, but paraphrases scored only 0.500 (MRR 0.400).
- **Four of ten paraphrases missed entirely.** "How much is the WFH allowance?" went to the PTO allowance, and "How long do I get off when I have a baby?" to the PTO request rule. In each of these, question and answer share no stem at all ("WFH allowance" vs "home office stipend", "baby" vs "parental leave").
- **"No coverage" almost never fired.** False-recall was 0.833: 5 of 6 unanswerable questions came back as coverage found.

No suffix rule can connect words that differ like that, so a dense (embedding) channel was added.

### The stemmer fix and index versioning

One stemming bug was real and is fixed: `-ed`/`-ing` now drop a doubled final consonant other than l, s or z ("submitted" → "submit"). It moved one paraphrase from a miss to rank 1 and raised paraphrase Recall@3 from 0.500 to 0.600. Known limitation, left as is: like Porter's stemmer, the rule also turns "added" into "ad" while "add" stays "add"; neither word occurs in the corpus or the eval queries today.

Because a tokenizer change alters what a saved index contains, the index now carries `INDEX_SCHEMA_VERSION` (3 today), and the fingerprint includes it and the embedding model. See "Production limits".

### Dense channel

- **Model:** `BAAI/bge-small-en-v1.5`, run through `fastembed` (ONNX runtime, no torch), as the optional `[dense]` extra. Pinning details are in `SECURITY.md`.
- **Query prefix:** queries get the model card's retrieval instruction, `Represent this sentence for searching relevant passages: `; passages are embedded as-is, also per the card. fastembed does not add this prefix itself. It was not tuned.
- **Result on the 28-case set (Phase 2):** paraphrase Recall@3 = 0.900, MRR 0.900 (TF-IDF: 0.600 / 0.500). doc_wording and exact_term stay at 1.000.

### Hybrid: RRF, and coverage as a signal

- **Fusion.** Hybrid fuses each channel's top 10 with reciprocal rank fusion: `score(d) = Σ 1 / (60 + rank_c(d))` over the channels where `d` appears. It returns the top 3. A chunk found by only one channel still scores; that's how a dense-only paraphrase hit survives a TF-IDF miss.
- **Inspectable scores.** Each result shows `{"rrf", "tfidf", "dense"}` scores, with null for a channel that did not return it.
- **Coverage is a signal, not a filter.** `search_policies` always returns its top 3, with `coverage` set to:
  - **`found`** when the dense top-1 is at or above `DENSE_MIN_SCORE`;
  - **`weak`** when it is below. The passages come with an instruction to judge whether they really answer the question, and to confirm absence with `grep_policies` on the key concept before saying the handbook doesn't cover it;
  - **`none`** only when no channel returns anything at all, which with a non-empty handbook does not happen.

  The retriever signals; the model decides.

**Why the threshold gate was replaced.** Phase 2 used the threshold as a hard gate: below it, `search_policies` returned nothing. Rule (b) was picked from three variants by a pre-committed criterion (false-recall 0.833 / 0.333 / 0.333 for rules a / b / c, zero answerable cases hidden by any). Two findings made the gate the wrong tool:

- **The scores overlap.** Unanswerable dense top-1 scores run 0.531–0.636, and the lowest answerable one is 0.629. The 0.615–0.636 band holds both kinds: holiday 0.615 and gym 0.6305 (unanswerable), 0.629 and 0.633 (answerable), bereavement 0.636 (unanswerable). Any cut in that band either hides answers or lets non-answers through.
- **The gate hid a correct answer.** On "What is the $75 limit for?", a query written after the decisions, dense scored 0.602 and rule (b) returned "no coverage", although TF-IDF ranked the right section (`expenses.md § 4. Travel`) first. It is now the `post_freeze` retrieval case, and with the soft signal it is a rank-1 hit flagged `weak`.

**Measured on the 29-case set** (`evals/retrieval_report.md`, "Soft coverage signal"):

- **Frozen kinds unchanged.** Recall and MRR are identical for every frozen kind (doc_wording 1.000 / 1.000, paraphrase 0.900 / 0.728, exact_term 1.000 / 1.000), and none of the 22 frozen answerable cases comes back `weak`.
- **Unanswerable questions:** 4 of 6 come back `weak` (pets, holiday, dress code, 401k) and 2 `found` (gym, bereavement). False-recall, counted as "not none", is now 1.000 by construction, so the weak/found split is the number to watch.

**`DENSE_MIN_SCORE = 0.629` was chosen on the same small, non-held-out set**, by the Phase 2 rule: the highest value that keeps every then-answerable case above it. It now only decides `weak` vs `found`, so a wrong value costs a hint, not an answer.

### Why not embeddings alone, honestly

Hybrid is the default by decision, not because it won the measurement. On the 28-case set in Phase 2, dense alone matched hybrid on Recall@3 everywhere and ranked better on paraphrase: MRR 0.900 vs hybrid's 0.728 (0.911 vs 0.728 with the soft signal, since dense no longer cuts results). Where TF-IDF ranks the wrong section, fusion pulls dense's rank-1 answer down to 2 or 3. It still lands in the 3 passages the model sees, but lower. What the measurements do show against relying on embeddings alone:

- **No clean "no coverage" signal.** Every unanswerable question gets a dense top-1 between 0.531 and 0.636, overlapping the answerable range (0.629 to 0.914). A near-miss scores like a weak hit.
- **Near-misses look like answers.** See the holiday example below.
- **Numbers.** On a 6-query probe outside the frozen set (`evals/probe_literals.py`), dense ranked the right section first for all six number and negation queries, so **no negation insensitivity showed up**. But "What is the $75 limit for?" got a dense top-1 of only 0.602, below the threshold. Under the old gate that hid the answer; it is why the gate was replaced (above). TF-IDF ranks that section first, which is the one place on this data where the TF-IDF channel clearly helps.

Under the stated criterion, "TF-IDF stays in the default only if hybrid beats dense on paraphrase or doc_wording", dense-only plus `grep_policies` would be the default. `POLICY_RETRIEVER=dense` and `tfidf` remain selectable.

### One channel first, the other as backup

Two more modes switch channels instead of fusing them: `keyword_first` (TF-IDF, dense if the best keyword score is low) and `semantic_first` (the reverse). On 49 answerable queries (`evals/retrieval_report.md`, 2026-12-21):

| | Right section in top 3 | MRR | Query embedded |
|---|---|---|---|
| keyword only | 45 | 0.898 | never |
| semantic only | 45 | 0.892 | always |
| `hybrid` (RRF) | 48 | 0.924 | always |
| `keyword_first` | 47 | 0.955 | 17 of 49 |
| `semantic_first` | 47 | 0.953 | always |

The three combinations are within one query of each other, so this set does not show a winner on accuracy. They differ in cost and in how easily they go wrong. `keyword_first` skips the embedding model for most queries and every result can be explained by shared words, but it depends on a keyword score threshold that only works in a narrow band (0.286 to 0.307), because correct and incorrect keyword scores overlap. `hybrid` has no switching threshold to get wrong and finds the section most often, at the price of always running both channels.

`hybrid` stays the default. This also revises the argument above for dense alone: that comparison had no short queries quoting the handbook, which is where dense misses 3 of 26.

### The near-miss: "Which holiday gives 3 days off?"

The handbook has no holiday content.

- **TF-IDF** still returns `pto_leave.md § 6. Requesting Time Off` at 0.345, the highest unanswerable score in the baseline, because that section says "3 or more consecutive days".
- **Dense** puts its top-1 at `pto_leave.md § 3. Carryover` with 0.615.
- **Hybrid** returns those near-misses with `coverage: "weak"` (it used to return nothing), so the model sees passages about days off that answer a different question.

Rejecting them is now the model's job. Rule 11 tells it to say so explicitly when a passage shares words or numbers but answers a different question, and the weak instruction tells it to confirm absence with `grep_policies("holiday")`, which finds nothing. The agent eval case `no_invention_near_miss_holiday` checks this end to end: search, then say the handbook doesn't list holidays, never presenting the PTO request rule as the answer.

### Why grep is a separate tool, and why its cap is in code

Ranked retrieval answers "which passages are most like this question?". Some questions need a different, exact answer:

- "Does this exact amount appear?"
- "Does the handbook mention pets anywhere?"

**Absence is the clearest case, for a word.** A retriever always returns its *least dissimilar* passages, so it cannot prove a word is absent. A literal search over the files can.

**A missing word is not a missing topic.** The first version of this design treated the two as the same: the grep result told the model that no match means "not covered". That produced a real wrong answer (`evals/report.md`, 2026-12-21). For "How much is the WFH allowance?" the model searched "WFH allowance work from home allowance". The home office stipend section came 5th in the fused ranking, outside the top 3, because TF-IDF rewarded the repeated word "allowance" (PTO allowance) and the dense channel did not have the section in its top 10 at all. The dense top-1 was 0.643, above the 0.629 threshold, so coverage said `found` and nothing warned the model. It then grepped the user's phrase, got no match, and told the user the handbook has no such allowance. With one word fewer in the query the section ranks 2nd and the answer is right. So a no-match now asks for one more search in different words before the model may say "not covered" (rule 11 and the grep result's own instruction).

**Re-searching in the handbook's own words.** grep also lets the model re-search using wording it copied from a retrieved passage, which sidesteps the paraphrase problem for the second lookup.

**The same applies to `search_policies`, capped at 3 calls per question (`SEARCH_LIMIT_REACHED` after that): one paid run showed the model searching 3 times for the holiday near-miss. Its query must be a non-empty string, or the call gets `INVALID_ARGUMENTS_JSON` without running. `grep_policies`' limits are also enforced in `loop.py`, not left to the prompt:**

- **2 calls per question.** A third gets `GREP_LIMIT_REACHED`, so a model that starts grepping paraphrases can't turn one question into a long search loop.
- **Literal by default.** Regex is on only for a real JSON `true`.
- **Bounded.** Patterns are capped at 100 characters and results at 20 hits.
- **Fixed file list.** It searches only the indexed files, read fresh every call.

The model is told when to use each tool in rule 11 (search first; grep only to verify a literal or confirm absence; never a paraphrase). That wording was tightened once after a paid eval run, when the model answered "not covered" without first confirming absence with grep (see `evals/report.md`).

### Scale, honestly

The indexed handbook is 788 words across 5 files and 27 chunks. At this size the whole handbook would fit in the model's context, and stuffing it into the prompt would make retrieval unnecessary. Retrieval is built anyway, so that it scales to a real handbook and every change to it is measured: the frozen retrieval eval and its report exist precisely so a retriever change is a number, not an impression.

## Routing choice: tool-shaped RAG

An alternative design classifies the query first, then dispatches to one code path or the other (employee tools vs. retrieval). We used a simpler default instead: expose retrieval as an ordinary tool (`search_policies`) alongside the MCP tools and let the LLM pick, inside the one existing loop.

Why: the agent already had a trajectory contract (`AgentResult.tool_calls`) and an eval harness built entirely around inspecting it. A separate router would need its own decision logic, its own failure mode (what happens when the router is wrong, independent of what the LLM would have picked?), and its own eval surface. Tool-shaped RAG means "did it route correctly" and "did it call the right tool" are the *same question* — `expected_tools`/`forbidden_tools` in `evals/cases.yaml` already answer both, with zero new check types added to `run_evals.py` (see `evals/report.md`). The cost is that routing quality is now bounded by how well the system prompt describes when to use which tool (see "Routing limitations" below), rather than by a dedicated classifier — an acceptable trade for a single-loop, single-contract architecture at this scale.

## Citation policy

A policy answer is only as trustworthy as its citation, so citations are structural, not a prompt request the model might skip:

- `agent/rag.py::format_citation()` produces the exact string the model is told to quote back — `filename § section heading`, e.g. `pto_leave.md § 2. Annual PTO Allowance` — built from the real file on disk, never invented by the model. Both policy tools use it, so a `grep_policies` hit and a `search_policies` passage from the same section carry the same citation.
- The `search_policies` tool result embeds an explicit instruction (`"Answer only using these passages. Cite the exact 'citation' string..."`) in the same JSON payload the model reads, not just the system prompt — belt-and-suspenders, since the payload is what's actually in context at answer time.
- System prompt rule 8 (`agent/prompts.py`) repeats the requirement and adds the negative case: if nothing retrieved actually answers the question, say so instead of guessing.
- Evals check citations with `answer_cites`: the exact `file.md § section` string must be in the final answer (e.g. `policy_pto_days` requires `pto_leave.md § 2. Annual PTO Allowance`), and `tests/test_cases_yaml.py` checks that every expected citation exists in the handbook. An earlier version accepted a doc_id or a topic word, so an answer that said "PTO" and cited nothing passed.

## Routing limitations (honest)

- **Ambiguous / mixed queries** ("What's the leave policy, and is anyone in Sales currently on leave?") are handled by the model's own judgment within the loop — it can call both `search_policies` and `list_employees` in the same turn if it decides both are needed, since nothing in the loop restricts it to one tool. This is not specifically hardened or eval-tested yet; a genuinely mixed query could plausibly answer only one half if the model judges the other half unnecessary.
- **Retrieval can return a passage that shares words or meaning with the question but answers a different one.** This is a property of both channels, covered in "Policy retrieval" below (the near-miss holiday example). The retrieval threshold catches some of these, not all, so the answer-generation instruction (prompt rules 8 and 11) remains a real line of defense: the model is told to judge whether a passage *actually answers the question*, regardless of its score, and to say so when it does not.
- **A routing trap only works if the prompt gives the model enough signal.** "According to company policy, who works in Sales?" resolves correctly because "who works in Sales" is unambiguous people-language even with "policy" in the sentence. A more adversarial prompt engineered specifically to confuse intent (not attempted yet) could plausibly still fool it — routing correctness here is empirically verified against the sample prompts and the eval suite, not proven for all possible phrasings.
- **No confidence signal is surfaced to the user.** A weak-but-above-threshold retrieval and a strong one look identical in the final answer's prose — the raw similarity score is available in the tool result the model sees, but never surfaced to the human.

## Eval strategy

32 dev cases (`evals/cases.yaml`): 12 cases covering employee-tool selection, filter correctness, write planning, refusal/error handling, and no-invention, 8 cases covering policy retrieval + citation, dual-tool routing (both trap directions), no-invention on both surfaces, and a write-safety regression, 1 HITL-decline case (`hitl_decline_onboard`, `auto_approve: false`) covering the decline path end-to-end, 1 prompt-injection case (`injection_via_employee_field`, R3 stretch — see `SECURITY.md`), and 7 policy retrieval-upgrade cases (paraphrase, user-given literal → grep, absence check, open question without grep, and the near-miss holiday), and 3 coverage-signal cases (`found` but unanswered: gym, bereavement; `weak` but answered: the $75 limit); see "HITL choice" above and `tests/test_hitl_decline.py` / `tests/test_write_gate.py` for the no-LLM structural counterparts. Each employee-facing case runs against its own fresh copy of the 14-record seed; policy cases share the one static `policies/` index, since retrieval has no side effects to isolate. Checks: tool trajectory (exact-sequence or subset, per case — `search_policies` is just another tool name here), forbidden tools, tool-level errors, argument values (e.g. filter correctness), the end state of the employee data file, and the final answer (required text, statements, exact citations); see "Checking the checker" below. The runner exits non-zero on any failure — verified by injecting a wrong expectation into a case, confirming it reports `FAIL` and a non-zero exit, then reverting; that self-check was last run on the 19-case suite, before the injection case was added (see `evals/report.md`'s harness self-check).

### Checking the checker

The first checker (`_check_case`) looked at tool names and answer substrings. Feeding it deliberately wrong outcomes showed how much that let through: an invented phone number, "created successfully" after a duplicate-email error, "120 PTO days" for a case that wanted "20", and an extra `deactivate_employee` after a correct onboarding all passed.

So the checker now has its own eval, `evals/run_checker_eval.py`. It is mutation testing applied to the grader: each case has one outcome that must pass and several that must fail (`evals/checker_fixtures.yaml`), plus generic mutants derived from the good one. On the 145 bad outcomes that apply to the original 30 cases, the old checker rejected 88 and the current one rejects all 145. Those outcomes were written by hand with the checker's weaknesses in mind, so the figure shows that known holes are closed, not that none remain. A new false pass found in a real run belongs in the fixtures file. The first run that saved its answers produced two (`evals/report.md`, 2026-12-21), found only because a person read them.

What changed in `evals/checks.py`:

- **End state, on by default.** The employee data file is read before the run and after the server exits, and the difference must be exactly `expect_state`, or nothing if the case doesn't declare one. A deny-list (`forbidden_tools`) only catches the writes someone thought of.
- **Answers are checked in every case,** including error and no-invention cases that used to check only the trajectory.
- **Statements, not fragments.** "does not" also matches "this does not count against PTO". `answer_says: [not_covered]` needs the negation and what is negated in one sentence, and `answer_not_matches` rejects a specific invented answer.
- **A typo is an error.** An unknown field in a case file used to be ignored, which silently switched that check off.

The checks stay deterministic instead of using an LLM judge: they are free, repeatable, and can themselves be tested this way. The cost is that an unusual correct wording can be rejected. When that happens, add the wording to `tests/test_eval_checks.py` and widen the pattern.

### Dev and held-out cases

Prompt rules 1, 8, 9 and 11 used to contain material from the eval set: two case questions word for word, the exact citation one case expected, and the key terms of two others ("phone number", "holiday"). Those cases partly measured whether the model could copy from its prompt. The examples were replaced, and `tests/test_prompt_leakage.py` now fails on any quote. Quoting is only the visible part, since the prompt was also tuned against `cases.yaml` in general, so `evals/cases_heldout.yaml` holds 10 cases that are never used for tuning, and the runner never merges the two scores.

### Repeats and subsets

A single run per case can't tell a stable pass from a lucky one. `run_evals.py --repeat N` runs every case N times, each on a fresh data copy, prints `passed k/N` per case, and exits non-zero unless every run of every case passed (pass^k: a case that passes 2 of 3 runs is flaky, and flaky fails the gate). The default stays `--repeat 1`, which keeps the original single-run output. The aggregation is unit-tested without an LLM (`tests/test_eval_repeat.py`); the original `report.md` sections are single runs; the retrieval-upgrade section also records one `--repeat 3` run on the 7 new cases. `--case ID` (repeatable) runs a subset, which is how single failing cases were re-run without a full paid run.

Retrieval has its own eval, separate from the agent eval and free to run: `evals/run_retrieval_eval.py` scores the retriever directly (no LLM, no MCP) on 28 frozen cases in `evals/retrieval_cases.yaml`, plus 1 `post_freeze` case written after the retriever decisions, with Recall@3, MRR and false-recall per kind. Every run, with its command, is in `evals/retrieval_report.md`. The agent eval says whether the model used the tools well; the retrieval eval says whether the tools returned the right passages, and it is what every retriever change in "Policy retrieval" below was measured with.

The harness is intentionally not a mocked-LLM test suite — every case makes a real, temperature-0 model call against the real MCP server subprocess. That is slower and costs tokens, but it is the only way to actually prove "the agent selects the right tool for this prompt." A `--dry-run` mode exists for fast wiring checks (MCP connects, cases parse) without spending on a model call, but the committed `report.md` is from a real run, not the dry-run.

## Production limits (honest)

- **Whole-file JSON rewrite, inherited from the server.** The Employee MCP server loads its entire data file into memory at startup and atomically rewrites the whole file on every write (`store.py`: temp file + `os.replace`). This is safe against partial writes but not against concurrent writers. Eval and dry-run runs use a fresh per-case data copy specifically to sidestep this. The interactive CLI instead reuses one persistent default copy across invocations (`agent/config.py::prepare_isolated_data_copy(..., persist=True)`) so a user's changes stick around — but it is still a single-writer file behind the scenes, not a fix for concurrent access, and this prototype is not safe as a shared multi-user store.
- **A write with no answer is not resolved automatically.** The server has no idempotency key, so the harness cannot safely repeat a timed-out write or ask "did that one land?". It reports the outcome as unknown and tells the model to check the record (see "When something stops answering").
- **No persistent conversation state.** Each `cli.py` invocation is a single turn; there's no multi-turn session memory across separate CLI invocations. This is a deliberate design choice, not a gap: the system prompt instructs the agent to list missing fields and stop on an incomplete request rather than ask a clarifying follow-up, since there is no channel for the user to continue the conversation.
- **HITL is confirm-or-decline only.** No mechanism to edit a proposed write's arguments before approving.
- **`temperature=0` reduces but does not eliminate cross-model-version drift.** A provider-side model update could still change tool-selection behavior; the eval suite should be re-run after any `LLM_MODEL` change, not assumed to still pass.
- **Policy retrieval limits** are in "Policy retrieval: hybrid search to find, grep to verify" above: a thin, non-held-out threshold that now only marks results `weak`, one paraphrase still missed, and 2 of 6 unanswerable questions marked `found`, so rejecting non-answers rests on the model's judgment and `grep_policies`.
- **The saved policy index refreshes itself.** `_run_data/policy_index.json` stores a fingerprint (`rag.index_fingerprint()`): a sha256 over the index schema version, the embedding model and revision that produced its dense vectors (or none), and every indexed `policies/*.md` (filename and content, sorted, README excluded). `rag.load_or_build_index` recomputes it on each load and rebuilds on any mismatch, or when an older index has no fingerprint, and stderr says why (`index schema changed (v2 -> v3)`, `embedding model changed (... -> ...)`, or `policy corpus changed`). Editing a policy file, changing the tokenizer, or switching models can no longer silently leave the agent answering from stale text or vectors, and `--rebuild` is optional. The cost is hashing the corpus on every load, negligible at 5 files (`tests/test_rag_index_freshness.py`, `tests/test_rag_stemmer_and_schema.py`, `tests/test_rag_hybrid.py`). Switching `POLICY_RETRIEVER` between `tfidf` and `hybrid`/`dense` rebuilds the one saved index each time, since only one is kept.
- **No question→answer policy cache.** This was considered and deliberately not built: retrieval is already cheap (in-memory TF-IDF plus 27 stored embeddings), a cache would bypass the routing decision entirely, it would go stale silently whenever a policy `.md` file is edited (unlike the index, which is fingerprinted, a Q→A cache has no cheap staleness check), and it needs persistence a one-shot CLI process doesn't have; any future reuse of prior answers belongs in session history, not a Q→A cache.

## Security (R3)

Full threat model and secret-hygiene record: `SECURITY.md`. The shipped demo
default is `EMP_MCP_READ_ONLY=true` — writes are rejected server-side even if
HITL is approved (README §5, `demos/demo_transcript.md`). The MCP subprocess
gets only the four `EMP_MCP_*` variables (plus the MCP SDK's OS allow-list such
as `PATH`/`SYSTEMROOT`), never this process's API keys. Still unsafe for
production as-is: no multi-user auth/IdP, no network isolation of the MCP
subprocess, and the audit log drops `full_name` (see SECURITY.md's Audit gaps).
