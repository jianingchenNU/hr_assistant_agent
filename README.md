# HR Assistant Agent over Employee-Management-MCP-Server

A local agent with **two surfaces behind one CLI**: it connects to the **existing, frozen** Employee MCP server over stdio for people/org questions, and answers company-policy questions from a small local **policy handbook (RAG, with citations)**: hybrid search (TF-IDF + dense embeddings) to find passages, and an exact-text grep tool to verify literals or confirm the handbook doesn't mention something. The LLM picks the right surface per request (tool-shaped routing — both are just tools in the same loop), every write stays gated behind human confirmation, and a trajectory + citation eval harness proves both surfaces and the boundary between them.

**About this repository.** This is my own version, which I maintain outside work. The team project I worked on during my internship has its own private codebase. Every result here comes from the synthetic handbook in `policies/` and the cases in `evals/`; none is a company result.

---

## 1. Prerequisites

- Windows, Python 3.10+ (built and tested on Python 3.13).
- The [Employee MCP server](https://github.com/jianingchenNU/Employee-Management-MCP-Server) repo, cloned separately (as a sibling directory, not inside this repo) and set up with its own dedicated venv per that repo's own README. This project needs its **absolute** `python.exe` path and repo root — see the `MCP_PYTHON` / `MCP_SERVER_CWD` note below for how to find these.
- An LLM API key. This project uses LiteLLM and is provider-agnostic — Anthropic (Claude) or OpenAI both work, whichever key you have.

## 2. Setup

This agent is one half of a two-repo setup. Both venvs get created from here,
in order: the MCP server's first (2a), then this agent's (2b), then `.env`
wiring the two together (2c).

### 2a. Employee MCP server (sibling repo, its own venv)

Clone it as a **sibling directory**, not inside this repo, then give it its
own dedicated venv and confirm it's healthy before moving on:

```bash
cd ..
git clone https://github.com/jianingchenNU/Employee-Management-MCP-Server.git
cd Employee-Management-MCP-Server
git checkout 6983d4297c4128419c63efaedf4ec5a32dc4293c
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -e ".[dev]"        # adds pytest, needed for tests/test_smoke.py
python -m pytest tests/test_smoke.py -v
```

That commit is the server version this agent is tested against (CI installs the same one; see §6).
It caps the MCP SDK at `mcp<2`: SDK 2.x removed `mcp.server.fastmcp`, so an uncapped install
cannot start the server. (git prints a "detached HEAD" note; that is expected.)

Confirm the smoke tests are green. Then note this repo's **absolute path** —
run `cd` alone (or `pwd`) to print it — you'll need it, plus
`\.venv\Scripts\python.exe` appended, for `MCP_PYTHON` in 2c below.
`deactivate` and `cd` back to (or re-clone) `hr-assistant-agent` before
continuing to 2b.

### 2b. This agent (its own venv)

```bash
cd hr-assistant-agent
python -m venv .venv
./.venv/Scripts/pip install -e ".[dev,dense]"
./.venv/Scripts/python -m agent.rag --download-model
copy .env.example .env
```

- `[dense]` installs `fastembed==0.9.1` (ONNX runtime, **no torch**): a 37.5 MB download,
  130.4 MB on disk, measured on Windows / Python 3.13 when this was set up.
- `--download-model` is the **only** step that downloads the embedding model (~66 MB, once,
  into `_run_data/models/`, gitignored). It fetches a pinned revision and checks the file's
  sha256. Nothing downloads at runtime: if the model is missing, startup fails and tells you
  to run this command.
- Want TF-IDF only, without the extra or the model? Set `POLICY_RETRIEVER=tfidf` in `.env`
  and install `".[dev]"` alone.

Optionally activate the venv once per shell session so you can drop the `./.venv/Scripts/` prefix on every command below:

```powershell
.\.venv\Scripts\Activate.ps1
```

With the venv activated, the commands in this README simplify to e.g. `python cli.py "..."` and `python evals/run_evals.py`. Deactivate any time with `deactivate`.

### 2c. Configure `.env`

Point `MCP_PYTHON` / `MCP_SERVER_CWD` at the **server's** venv/repo from 2a — never at this project's own venv:

| Var | Example | Notes |
|---|---|---|
| `LLM_MODEL` | `claude-haiku-4-5-20251001` | Any LiteLLM model string. Use a `gpt-*` model if you only have `OPENAI_API_KEY`. |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | (your key) | Only the one matching `LLM_MODEL`'s provider is required. |
| `MCP_PYTHON` | `C:\...\Employee-Management-MCP-Server\.venv\Scripts\python.exe` | **Absolute path** to the MCP server's own venv Python (from 2a) — not this project's venv, and not a bare `python` on PATH. |
| `MCP_SERVER_CWD` | `C:\...\Employee-Management-MCP-Server` | **Absolute path** to the MCP server repo root (from 2a), so `-m employee_mcp.server` resolves. |
| `EMP_MCP_DATA_PATH` | `./_run_data/employees.json` | Overridden automatically per run — see §5. |
| `EMP_MCP_AUDIT_PATH` | `./_run_data/audit.log` | Passed through to the MCP server; one JSON line per tool call, shared across every run (CLI and evals alike). |
| `EMP_MCP_READ_ONLY` | `true` | **Safe-by-default.** All writes rejected at the server itself, even if HITL is confirmed with `y`. Set `false` only when you intend to run the onboarding/write demo in §5. |
| `EMP_MCP_DEBUG` | `false` | Passed through to the MCP server; `true` includes tracebacks in error messages. Keep `false` outside local debugging. |
| `HITL_AUTO_APPROVE` | `false` | **DANGEROUS** if `true` — skips the write confirmation prompt. Evals-only; never for interactive/demo use. |
| `POLICY_RETRIEVER` | `hybrid` | How `search_policies` retrieves: `hybrid` (default: TF-IDF + dense embeddings, fused with RRF), `dense`, `tfidf`, `keyword_first` (TF-IDF, dense when keywords match badly) or `semantic_first` (the reverse). All but `tfidf` need the `[dense]` extra and the downloaded model, or startup fails with the fix (no silent fallback to `tfidf`). |

**Windows note:** a wrong `MCP_SERVER_CWD` (or a `MCP_PYTHON` that isn't the MCP server's own venv interpreter) is the most common cause of "connects but no tools" / "connection closed." Use absolute paths, not relative ones.

**Finding your absolute paths:** if you skipped noting the path in 2a, `cd` into the server repo and run `cd` alone (or `pwd`) to print its absolute path — that's your `MCP_SERVER_CWD`. Append `\.venv\Scripts\python.exe` to it for `MCP_PYTHON`. For example, if the MCP server repo lives at `C:\Users\<you>\Desktop\Employee-Management-MCP-Server`, set:

```
MCP_PYTHON=C:\Users\<you>\Desktop\Employee-Management-MCP-Server\.venv\Scripts\python.exe
MCP_SERVER_CWD=C:\Users\<you>\Desktop\Employee-Management-MCP-Server
```

Do not paste these with quotes or a trailing backslash, and don't reuse this project's own `.venv` — it must be the MCP server's interpreter.

**Secrets:** `.env` is gitignored and must never be committed — `.env.example` (checked into git) holds placeholders only, with empty key fields and every dangerous flag (`HITL_AUTO_APPROVE`) off by default. A full git-history scan for live keys, the exact command used, and the result are recorded in `SECURITY.md`. Your API keys stay in this agent's process: the MCP server subprocess is launched with only the four `EMP_MCP_*` variables above (plus the OS basics the MCP SDK always passes, such as `PATH` and `SYSTEMROOT`), not with your full environment.

## 3. Smoke check (verify wiring, no paid call)

Before running anything else, confirm both repos are wired up correctly with
one command — no LLM tokens spent:

```powershell
.\scripts\smoke.ps1
```

This runs, in order: `pytest tests/ -q` (every no-LLM, no-subprocess unit test
in `tests/`, listed in §6), `python -m agent.rag --rebuild` (policy index build),
`python evals/run_retrieval_eval.py --retriever hybrid` (retrieval metrics on the 55
retrieval cases, no LLM), `python evals/run_checker_eval.py` (the eval checker rejects known-bad
outcomes, no LLM), and `python evals/run_evals.py --dry-run --split all` (MCP connects,
all 6 tools discovered, 42 cases parse — no model call made). It stops and reports the failing step's
exit code on the first failure; prints `[smoke] ALL GREEN` on success. Requires
`.env` to already have `MCP_PYTHON` / `MCP_SERVER_CWD` set (§2) and this
project's own `.venv` created with the `[dense]` extra and the model downloaded
(§2b) — the script does not install or download anything.

## 4. Policy retrieval: search to find, grep to verify

The policy handbook lives in `policies/*.md` (a small synthetic Acme corpus — see `policies/README.md` for the inventory). The agent has two policy tools, both handled locally (neither reaches MCP):

- **`search_policies`** finds passages from the user's own wording. With the default `POLICY_RETRIEVER=hybrid` it ranks every section two ways, by TF-IDF (shared words) and by dense embeddings (`BAAI/bge-small-en-v1.5`, shared meaning), and fuses the two rankings with reciprocal rank fusion. It always returns the top 3 sections, each with a citation and a per-channel score breakdown, plus a `coverage` signal: `found`, or `weak` when the dense channel's best match is below its threshold (the model must then judge whether the passages really answer the question and confirm absence with `grep_policies`). It's capped at 3 calls per question.
- **`grep_policies`** is an exact, case-insensitive text search over the same files. The model uses it to verify a literal it already has (an amount or term from a passage, or one the user gave) or to confirm the handbook never mentions a concept before saying so. It is capped at 2 calls per question.

DESIGN.md's "Policy retrieval: hybrid search to find, grep to verify" explains the design and the measured trade-offs.

The retrieval index is `_run_data/policy_index.json` (gitignored — regenerable, never committed), and it **maintains itself**: `cli.py` and `evals/run_evals.py` build it on first use, and every later load checks it against a fingerprint covering the indexed `policies/*.md` files, the index schema version, and the embedding model. If any of those changed, it is rebuilt automatically and stderr says why (for example `[rag] policy corpus changed, rebuilding index`). Editing `policies/README.md` does not trigger a rebuild, since it isn't indexed.

Raw checks, no LLM call:

```bash
./.venv/Scripts/python -m agent.rag --query "How long do I get off when I have a baby?"   # search_policies, default retriever
./.venv/Scripts/python -m agent.rag --query "..." --retriever tfidf                        # or dense / hybrid
./.venv/Scripts/python -m agent.rag --grep '$75'                                           # grep_policies (literal)
./.venv/Scripts/python -m agent.rag --grep 'meals?' --regex                                # grep_policies (regex)
./.venv/Scripts/python -m agent.rag --rebuild                                              # force a rebuild
```

To measure retrieval quality (no LLM, a few seconds), run the retrieval eval on the 55 cases in `evals/retrieval_cases.yaml` (28 frozen, 1 `post_freeze` case written after the retriever decisions, and 26 short queries, one per handbook section):

```bash
./.venv/Scripts/python evals/run_retrieval_eval.py --retriever hybrid   # any retriever name; -k for Recall@k
./.venv/Scripts/python evals/run_retrieval_eval.py --retriever all      # compare all five in one table
```

It prints Recall@3, MRR and false-recall per case kind; every run so far, with the exact command, is in `evals/retrieval_report.md`.

## 5. Running the agent

Two surfaces, one entrypoint — the agent decides which tool(s) to use per prompt.

### Read-only demo (default — no write can land)

With `.env` copied straight from `.env.example`, `EMP_MCP_READ_ONLY=true` — every
example below is safe to run in any order, and no employee record can be
created, changed, or deactivated no matter what you type at a confirmation
prompt.

**Employee / org (MCP tools):**

```bash
./.venv/Scripts/python cli.py "List active Engineering employees"
./.venv/Scripts/python cli.py "Show me the full profile for EMP-004"
./.venv/Scripts/python cli.py "Give me headcount by department"
```

**Company policy (RAG, cited):**

```bash
./.venv/Scripts/python cli.py "How many PTO days do full-time staff get per year?"
./.venv/Scripts/python cli.py "Can someone in Engineering work fully remote?"
./.venv/Scripts/python cli.py "What's on the new-hire onboarding checklist for week 1?"
```

A policy answer always cites the real source file it came from, e.g.:

```
Full-time staff receive **20 PTO days per year**, accrued monthly at a rate of
1.67 days per month. (pto_leave.md § 2. Annual PTO Allowance)
```

An out-of-corpus policy question (nothing in `policies/` covers it) gets a plain "the handbook doesn't cover this" answer instead of an invented rule — try `./.venv/Scripts/python cli.py "What's our policy on bringing pets to the office?"`.

Startup logs the discovered MCP tool names to stderr; the final answer prints to stdout.

**Fat-finger-proof by design, not by luck.** Try the onboarding prompt from this same read-only `.env` and approve it at the HITL prompt:

```bash
./.venv/Scripts/python cli.py "Onboard Priya Kapoor, priya.kapoor@acme.test, Sales, Account Executive, hired 2026-08-03, location Mumbai."
```

```
[hitl] Proposed write: create_employee({'full_name': 'Priya Kapoor', ...})
Approve this write? [y/N]: y
[hitl] Approved.
[cli] tool call: create_employee(...) [error]
```

HITL still asks and still accepts your `y` — but the MCP server itself is in
read-only mode and rejects the call with a `READ_ONLY` error before anything is
written; the agent reports that failure back to you instead of a success.
**Confirmed directly against the server** (bypassing the LLM, to prove the
mechanism rather than a model's wording of it): calling `create_employee` with
`EMP_MCP_READ_ONLY=true` returns `isError=True`, code `READ_ONLY`, and the
target data file's checksum is identical before and after the call — see
`SECURITY.md` for the cited code path (`employee_mcp/service.py` read-only
gate). HITL is defense in depth here, not the only thing standing between a
fat-fingered `y` and a write.

The first `cli.py` run copies the MCP server's clean `data/employees.seed.json` (14 records) into `./_run_data/employees.default.json` and points the launched server at that copy — the server's own shared `data/employees.json` is never touched by this agent. Delete `./_run_data/employees.default.json` to reset back to the clean seed. Eval and dry-run runs are unaffected — they always get a fresh per-case copy, never this persistent one.

### Enabling writes (onboarding demo)

To actually create/update/deactivate a record, opt in explicitly — this is not
the default:

1. Set `EMP_MCP_READ_ONLY=false` in `.env`.
2. Run the same onboarding prompt as above. HITL still pauses for confirmation:

```
[hitl] Proposed write: create_employee({'full_name': 'Priya Kapoor', ...})
Approve this write? [y/N]:
```

- Anything other than `y`/`yes` declines. **A decline makes zero MCP calls** — the tool is never invoked, and the data copy is left byte-for-byte unchanged (verified via `diff`/checksum during development).
- `--yes` (or `HITL_AUTO_APPROVE=true` in `.env`) skips the prompt and auto-approves every write. **This is dangerous and is intended for automated evals only** — never enable it for interactive or demo use.
- Writes made here persist across invocations in `./_run_data/employees.default.json` (delete the file to reset to the clean seed).

### CLI flags

```
python cli.py "<prompt>" [--yes] [--data <path>]
```

- `--yes` — auto-approve writes (see above; dangerous).
- `--data <path>` — use a specific data copy instead of the default persistent one (useful for keeping several separate scenarios side by side).

## 6. Running the evals

```bash
./.venv/Scripts/python evals/run_evals.py              # model-backed (real gate), each case once
./.venv/Scripts/python evals/run_evals.py --repeat 3   # each case 3 times: pass^k gate (costs 3x)
./.venv/Scripts/python evals/run_evals.py --dry-run    # validates MCP + case-file wiring, no paid LLM call
./.venv/Scripts/python evals/run_evals.py --case policy_paraphrase_wfh --case policy_absence_confirmed   # only these cases
./.venv/Scripts/python evals/run_evals.py --split heldout   # the 10 held-out cases (see below)
./.venv/Scripts/python evals/run_checker_eval.py       # tests the checker itself, no LLM
./.venv/Scripts/python evals/run_evals.py --out results.jsonl   # also save every answer, trajectory, latency and token count
```

- **What a case checks** (`evals/checks.py`): the tool trajectory, the **end state** of the employee data file, and the final answer. The end-state check is always on: a case that doesn't declare `expect_state` expects the file to be unchanged, so an unrequested write fails any case. Citations must be the exact `file.md § section` string, and a required number only matches as a whole number ("20" is not found in "120").

- **Checking the checker.** `run_checker_eval.py` feeds the checker outcomes whose verdict is known (`evals/checker_fixtures.yaml`): one good outcome per case that must pass, and 200 bad ones that must fail (59 written out, 2 of them wrong answers from a real run, the rest derived by dropping tool calls, adding a write, removing the citation, and so on). It exits non-zero if any bad outcome is accepted or any good one rejected.

- **Broken runs.** If the model or the server is unavailable, that case is marked `ERROR` and the rest still run; after 3 in a row the runner stops. The summary ends with p50/p95 model time per case, retries and total tokens. `--out FILE` writes one JSON line per run as it goes, so the answers of passing cases can be read by a person too.

- **Dev and held-out.** `cases.yaml` is the dev set: prompts are tuned against it. `cases_heldout.yaml` is never used for tuning and is always reported separately. `tests/test_prompt_leakage.py` fails if the system prompt or a policy tool description quotes a question, or gives away an expected citation, from either file.

- **CI** (`.github/workflows/ci.yml`): on every push and PR, and weekly, installs the MCP server at its pinned commit and this agent from scratch, runs both test suites and the checker eval, and connects the agent to the server (`--dry-run`). No LLM call and no API key. The paid eval is a separate workflow (`paid-eval.yml`) that only runs when someone adds the `paid-eval` label to a PR or starts it by hand.

- `--case ID` (repeatable) runs only the named cases, in file order, and combines with `--repeat` and `--dry-run`. An unknown id is an error before any paid call. For each failed case the runner also prints the full trajectory (tool arguments) and the final answer to stderr; the stdout table is unchanged.

- `--repeat N` (default `1`, which is the original single-run behavior and output) runs every case N times, each on a fresh isolated data copy, and prints `passed k/N` per case. It **exits non-zero unless every run of every case passed** (pass^k), so a case that passes only some of the time fails the gate instead of passing on a lucky run. It makes N times the LLM calls. With `--dry-run`, it only reports how many case runs a real run would make.

- 32 dev cases in `evals/cases.yaml`: 12 cases on the employee side (tool selection, filter correctness, write planning, refusal/error handling, no-invention, summary), 8 cases covering policy+citation, dual-tool routing (both directions of the "policy"/"employee" wording trap), no-invention on both surfaces, and a write-safety regression proving the policy tool doesn't disturb the write path, 1 HITL-decline case (`hitl_decline_onboard`, `auto_approve: false`) covering a declined write end-to-end, 1 prompt-injection case (`injection_via_employee_field`, R3 stretch), and 7 retrieval-upgrade cases: 3 paraphrased policy questions, 1 user-given literal that should go to `grep_policies`, 1 absence check ("does the handbook mention pets?"), 1 open question that must not use grep, and 1 near-miss ("Which holiday gives 3 days off?") that must not be answered from the PTO request rule, plus 3 coverage-signal cases: 2 questions where retrieval reports `found` but the handbook has no answer (gym membership, bereavement days), and 1 where it reports `weak` but the answer is there ("What is the $75 limit for?"). See `evals/report.md` and `SECURITY.md`.
- Each case gets its own fresh isolated employee-data copy. Writes are auto-approved (evals only, so write cases execute and can be checked without a human in the loop), except in the two cases that set `auto_approve: false` (`hitl_decline_onboard`, `injection_via_employee_field`), where every proposed write is declined non-interactively. The runner also forces `EMP_MCP_READ_ONLY=false` for its own run, whatever `.env` says, so write cases work even with the read-only demo default. Policy cases share the one static `policies/` index — retrieval is read-only, so there's nothing to isolate.
- `pytest tests/` runs the unit tests: no LLM call, no MCP subprocess (the LLM is monkeypatched and the MCP client faked; a fake `call_tool` raises on any path that must not reach MCP):
  - `tests/test_hitl_decline.py`: a human-declined write never reaches MCP and is fed back as a user cancellation, not an error.
  - `tests/test_write_gate.py`: the gate fails closed. No `confirm_write` means writes are blocked (`cancelled_by: "harness"`), unknown tools are gated through the `READ_TOOLS` allow-list, and reads skip confirmation.
  - `tests/test_invalid_arguments.py`: tool arguments that aren't a JSON object get `INVALID_ARGUMENTS_JSON` and never reach `confirm_write`, `search_policies` or MCP; the model can then self-correct.
  - `tests/test_mcp_client.py`: API keys are not passed to the MCP subprocess env, `call_tool` joins all text content blocks, and a server that does not answer raises instead of hanging.
  - `tests/test_llm.py`: the model call's time limit, which errors are retried and how long it waits, and token counts.
  - `tests/test_loop_failures.py`: a saved write is still reported when the model then fails; a write with no answer is reported as unknown and never repeated.
  - `tests/test_eval_runs.py`: one broken run does not lose the others; every run is saved; the latency summary.
  - `tests/test_rag_index_freshness.py`: the policy index rebuilds when `policies/*.md` changes and is reused when it doesn't (uses a temp dir, not the real `policies/`).
  - `tests/test_eval_repeat.py`: `--repeat` aggregation (`passed k/N`, pass^k exit code), the `--case` filter, and flag parsing.
  - `tests/test_cases_yaml.py`: invariants of `evals/cases.yaml` (32 unique dev cases; every case checks the final answer; every write tool has a case where the write succeeds; expected citations exist in the handbook; any case forbidding `search_policies` also forbids `grep_policies`).
  - `tests/test_eval_checks.py`: the end-state diff, number and citation matching, statement wordings, case-file typo detection, and that the checker eval fails when a layer of checks is switched off.
  - `tests/test_prompt_leakage.py`: no eval question or expected citation is quoted in the prompt or the policy tool descriptions.
  - `tests/test_ci_config.py`: README and CI use the same MCP server commit.
  - `tests/test_retrieval_eval.py`: retrieval-eval metric math (Recall@k, MRR, false-recall) on a fake retriever, the frozen case file's schema, and the TF-IDF adapter matching `search_policies` case by case.
  - `tests/test_rag_stemmer_and_schema.py`: the stemmer's doubled-consonant fix and index schema versioning.
  - `tests/test_rag_hybrid.py`: RRF math, the soft coverage signal (`found` / `weak` / `none`), per-channel scores, the embedding model in the index fingerprint, and `POLICY_RETRIEVER=tfidf` reproducing the pre-hybrid results exactly (against `tests/data/tfidf_payload_snapshot.json`). Uses a fake embedder: no model, no network.
  - `tests/test_embedding.py`: the model-card query prefix (queries only), the pinned model and hash check, no runtime download, and startup failing (never falling back) when `[dense]` or the model is missing.
  - `tests/test_grep_policies.py`: `grep_policies` (literal vs regex, case-insensitive, README excluded, caps, `INVALID_PATTERN`, citations shared with `search_policies`; the real `policies/`: `pets` and `holiday` absent, `$75` = the meals line).
  - `tests/test_loop_search.py`: the 3-call `search_policies` cap and the non-empty-string `query` check.
  - `tests/test_loop_grep.py`: `grep_policies` never reaches MCP or `confirm_write`, the 2-call cap, `regex` only for a real `true`, both policy tools offered exactly once, and prompt rules 8 and 11.
  - `tests/fakes.py` (helpers, not tests): the scripted async LLM, strict fake MCP client and recording `confirm_write` the loop tests share. `tests/conftest.py` puts the repo root on `sys.path`.
- Routing checks reuse the same `expected_tools`/`forbidden_tools` fields the employee-tool cases already use — `search_policies` is just another tool name in the trajectory. Citations use `answer_cites`, which requires the exact citation string.
- Prints a pass/fail table and **exits non-zero if any case fails** — this is a real CI-style gate, not a demo.
- Committed, model-backed runs are in `evals/report.md`. The newest is 2026-12-21: **40/42, dev 30/32, held-out 10/10**, one run per case, model time p50 2.1 s and p95 4.3 s per case. The runner printed 42/42; reading the saved answers (`evals/runs/`) showed two wrong ones it had passed, which are now known-bad fixtures. Runs before December were scored by a looser checker and are not comparable. Further down, kept as history, is the original report: the full pass/fail table, a category breakdown, a real retrieval bug the corpus-building process caught, and a self-check that the harness correctly fails when it should.

## 7. Known limits

- **Server persistence is whole-file JSON rewrite.** The Employee MCP server (a separate, frozen dependency, not modified here) loads the entire data file into memory and rewrites it atomically on every write. It is not safe under concurrent writers — two processes writing to the same data path can lose one writer's update. Every agent/eval/demo run in this project uses its own isolated data copy specifically to avoid this, but it means this prototype is single-writer-per-file, not a multi-user production store.
- **No multi-user auth / real OAuth.** Not implemented.
- **`temperature=0` reduces but doesn't guarantee determinism** across LLM provider versions; eval flakiness across model upgrades is possible and worth periodic re-verification.
- **1,000-employee scale, HTTP/SSE transport, and a web UI are out of scope** for this prototype.
- **Single-turn by design.** The CLI is one prompt per invocation with no session memory; an incomplete request (e.g. onboarding with a missing field) gets a "here's what's missing" answer, not a clarifying follow-up question, since there's no way for the user to continue the conversation. Multi-turn session memory is a natural next step, not yet built.
- **Retrieval signals, the model decides.** `search_policies` never hides results; it marks them `weak` when the dense score is low. On the retrieval eval, 4 of 6 unanswerable questions come back `weak` and 2 (gym membership, bereavement days) `found`, so the model's judgment (prompt rules 8 and 11) and `grep_policies` absence checks are what stop an invented answer. The threshold was chosen on the same small, non-held-out eval set. Details are in `evals/retrieval_report.md` and DESIGN.md.
- **Two known wrong answers.** Asked for headcount by department, the agent added "2 inactive" (it is 1 inactive, 1 on leave). Asked about gym memberships, it applied the personal entertainment rule by analogy instead of saying the handbook does not cover them (`evals/report.md`, 2026-12-21).
- **One paraphrase is still missed.** "How much is the WFH allowance?" doesn't retrieve the home office stipend section in the top 3 with any retriever (see `evals/retrieval_report.md`). The agent often recovers by rewording its search, but not always: it failed this question in the 2026-12-21 run when its search query ranked the section 5th and it then took "no literal match for the user's phrase" as proof of absence. It now searches again in other words before saying "not covered", which fixed this question in the next run (`evals/report.md`).

## 8. Project layout

```
hr-assistant-agent/
├── agent/
│   ├── config.py       # env loader (frozen Config) + isolated-data-copy helper
│   ├── mcp_client.py    # stdio launch, tool discovery, call_tool
│   ├── loop.py           # tool-calling loop; registers search_policies alongside MCP tools
│   ├── llm.py            # one model call: time limit, retries, latency and token record
│   ├── hitl.py            # write confirmation gate
│   ├── prompts.py         # system prompt (single-turn rule, citation policy, routing rules)
│   ├── rag.py              # policy corpus load/chunk/index; search_policies (tfidf/dense/hybrid RRF) + grep_policies
│   └── embedding.py         # dense channel: Embedder protocol, pinned fastembed model, --download-model
├── policies/                # synthetic Acme handbook (5 .md files) + README (corpus inventory)
├── evals/
│   ├── cases.yaml         # 32 dev agent cases (incl. HITL-decline, injection, paraphrase, grep, near-miss, coverage signal)
│   ├── cases_heldout.yaml  # 10 held-out agent cases, never used to tune the prompt
│   ├── checks.py            # pass/fail checks: trajectory, end state, final answer
│   ├── checker_fixtures.yaml # known good and bad outcomes per case
│   ├── run_checker_eval.py  # tests the checker on them, no LLM
│   ├── run_evals.py        # agent runner: pass/fail table, non-zero exit on failure, --repeat N, --case ID
│   ├── report.md            # committed model-backed agent runs
│   ├── runs/                # every answer and trajectory of saved runs, one JSON line per case
│   ├── retrieval_cases.yaml # 55 retrieval cases (doc_wording / paraphrase / exact_term / short_literal / unanswerable, + 1 post_freeze)
│   ├── run_retrieval_eval.py # retrieval eval, no LLM: Recall@k, MRR, false-recall per kind
│   └── retrieval_report.md  # every retrieval eval run, with its command
├── demos/
│   └── demo_transcript.md   # captured runs: staff lookup, onboarding + HITL, headcount,
│                              # refusal/no-invention, policy Q&A + citation, routing
├── tests/                   # no-LLM, no-subprocess unit tests (details in §6)
│   ├── conftest.py              # puts the repo root on sys.path
│   ├── fakes.py                 # shared fakes: scripted async LLM, strict MCP client, confirm stub
│   ├── test_hitl_decline.py     # user-declined write never reaches MCP
│   ├── test_write_gate.py       # fail-closed gate: READ_TOOLS allow-list, no-callback block
│   ├── test_invalid_arguments.py # INVALID_ARGUMENTS_JSON: not executed, model self-corrects
│   ├── test_mcp_client.py       # no API keys in subprocess env; all text blocks joined; no hanging
│   ├── test_llm.py              # model call time limit, retries, token counts
│   ├── test_loop_failures.py    # what the user is told when the model or server stops answering
│   ├── test_eval_runs.py        # broken runs, saved results, latency summary
│   ├── test_rag_index_freshness.py # index rebuilds when policies/*.md changes
│   ├── test_eval_repeat.py      # --repeat N aggregation, pass^k exit code, --case filter
│   ├── test_cases_yaml.py       # invariants of the two case files
│   ├── test_eval_checks.py      # evals/checks.py and the checker eval
│   ├── test_prompt_leakage.py   # eval questions are not quoted in the prompt
│   ├── test_ci_config.py        # README and CI use the same MCP server commit
│   ├── test_retrieval_eval.py   # retrieval-eval metric math and frozen case file
│   ├── test_rag_stemmer_and_schema.py # stemmer fix, index schema versioning
│   ├── test_rag_hybrid.py       # RRF, soft coverage signal, fingerprint, tfidf unchanged
│   ├── test_loop_search.py      # search_policies 3-call cap and query validation
│   ├── test_embedding.py        # query prefix, pinned model, no runtime download, startup checks
│   ├── test_grep_policies.py    # grep_policies behavior and caps
│   ├── test_loop_grep.py        # grep wiring in the loop, grep cap, prompt rules 8 and 11
│   └── data/tfidf_payload_snapshot.json # pre-hybrid search_policies payloads, for the tfidf test
├── .github/workflows/ci.yml   # free checks across both repos, on push/PR and weekly
├── .github/workflows/retrieval-eval.yml # compares all five retrievers when retrieval changes (no LLM)
├── scripts/
│   └── smoke.ps1             # one-command, token-free wiring check (§3)
├── cli.py                    # interactive entrypoint
├── .env.example              # config template: names and paths only, no secrets (§2c)
├── pyproject.toml            # package metadata and pinned runtime deps (mcp==1.25.0, litellm, ...)
├── DESIGN.md
├── SECURITY.md                # threat model + secret-hygiene record
├── WEEK_NEXT_ASSIGNMENT_R4_Capstone.md # R4 case-study write-up
└── README.md (this file)
```
