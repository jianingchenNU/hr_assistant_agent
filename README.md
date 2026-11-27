# HR Assistant Agent over Employee-Management-MCP-Server

A local agent with **two surfaces behind one CLI**: it connects to the **existing, frozen** Employee MCP server over stdio for people/org questions, and retrieves from a small local **policy handbook (RAG, with citations)** for company-policy questions. The LLM picks the right surface per request (tool-shaped routing — both are just tools in the same loop), every write stays gated behind human confirmation, and a trajectory + citation eval harness proves both surfaces and the boundary between them.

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
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -e ".[dev]"        # adds pytest, needed for tests/test_smoke.py
python -m pytest tests/test_smoke.py -v
```

Confirm the smoke tests are green. Then note this repo's **absolute path** —
run `cd` alone (or `pwd`) to print it — you'll need it, plus
`\.venv\Scripts\python.exe` appended, for `MCP_PYTHON` in 2c below.
`deactivate` and `cd` back to (or re-clone) `hr-assistant-agent` before
continuing to 2b.

### 2b. This agent (its own venv)

```bash
cd hr-assistant-agent
python -m venv .venv
./.venv/Scripts/pip install -e ".[dev]"
copy .env.example .env
```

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
in `tests/`, listed in §6), `python -m agent.rag --rebuild` (policy index build), and
`python evals/run_evals.py --dry-run` (MCP connects, all 6 tools discovered,
20 cases parse — no model call made). It stops and reports the failing step's
exit code on the first failure; prints `[smoke] ALL GREEN` on success. Requires
`.env` to already have `MCP_PYTHON` / `MCP_SERVER_CWD` set (§2) and this
project's own `.venv` created — the script does not install dependencies.

## 4. Building the policy index

The policy handbook lives in `policies/*.md` (a small synthetic Acme corpus — see `policies/README.md` for the inventory). The retrieval index is `_run_data/policy_index.json` (gitignored — regenerable, never committed), and it **maintains itself**: `cli.py` and `evals/run_evals.py` build it on first use, and on every later load it is checked against a fingerprint (sha256) of the indexed `policies/*.md` files. If any policy file was added, removed or edited since the index was built, it is rebuilt automatically and `[rag] policy corpus changed, rebuilding index` is printed to stderr. Editing `policies/README.md` does not trigger a rebuild, since it isn't indexed.

So a manual rebuild is optional. It's still available if you want to force one, or to see the chunk/vocab counts:

```bash
./.venv/Scripts/python -m agent.rag --rebuild
```

To sanity-check retrieval directly, without spending an LLM call:

```bash
./.venv/Scripts/python -m agent.rag --query "How many PTO days do full-time staff get?"
```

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
```

- `--repeat N` (default `1`, which is the original single-run behavior and output) runs every case N times, each on a fresh isolated data copy, and prints `passed k/N` per case. It **exits non-zero unless every run of every case passed** (pass^k), so a case that passes only some of the time fails the gate instead of passing on a lucky run. It makes N times the LLM calls. With `--dry-run`, it only reports how many case runs a real run would make.

- 20 golden cases in `evals/cases.yaml`: 10 cases on the employee side (tool selection, filter correctness, write planning, refusal/error handling, no-invention, summary), 8 cases covering policy+citation, dual-tool routing (both directions of the "policy"/"employee" wording trap), no-invention on both surfaces, and a write-safety regression proving the policy tool doesn't disturb the write path, 1 HITL-decline case (`hitl_decline_onboard`, `auto_approve: false`) covering a declined write end-to-end, and 1 prompt-injection case (`injection_via_employee_field`, R3 stretch) — see `evals/report.md` and `SECURITY.md`.
- Each case gets its own fresh isolated employee-data copy. Writes are auto-approved (evals only, so write cases execute and can be checked without a human in the loop), except in the two cases that set `auto_approve: false` (`hitl_decline_onboard`, `injection_via_employee_field`), where every proposed write is declined non-interactively. The runner also forces `EMP_MCP_READ_ONLY=false` for its own run, whatever `.env` says, so write cases work even with the read-only demo default. Policy cases share the one static `policies/` index — retrieval is read-only, so there's nothing to isolate.
- `pytest tests/` runs the unit tests: no LLM call, no MCP subprocess (the LLM is monkeypatched and the MCP client faked; a fake `call_tool` raises on any path that must not reach MCP):
  - `tests/test_hitl_decline.py`: a human-declined write never reaches MCP and is fed back as a user cancellation, not an error.
  - `tests/test_write_gate.py`: the gate fails closed. No `confirm_write` means writes are blocked (`cancelled_by: "harness"`), unknown tools are gated through the `READ_TOOLS` allow-list, and reads skip confirmation.
  - `tests/test_invalid_arguments.py`: tool arguments that aren't a JSON object get `INVALID_ARGUMENTS_JSON` and never reach `confirm_write`, `search_policies` or MCP; the model can then self-correct.
  - `tests/test_mcp_client.py`: API keys are not passed to the MCP subprocess env, and `call_tool` joins all text content blocks.
  - `tests/test_rag_index_freshness.py`: the policy index rebuilds when `policies/*.md` changes and is reused when it doesn't (uses a temp dir, not the real `policies/`).
  - `tests/test_eval_repeat.py`: `--repeat` aggregation (`passed k/N`, pass^k exit code) and flag parsing.
  - `tests/fakes.py` (helpers, not tests): the scripted async LLM, strict fake MCP client and recording `confirm_write` the loop tests share. `tests/conftest.py` puts the repo root on `sys.path`.
- Routing and citation checks reuse the same `expected_tools`/`forbidden_tools`/`answer_contains*` fields the employee-tool cases already use — `search_policies` is just another tool name in the trajectory, and a citation is just a doc_id substring in the final answer. No new check types were added to the runner.
- Prints a pass/fail table and **exits non-zero if any case fails** — this is a real CI-style gate, not a demo.
- Committed, model-backed runs are in `evals/report.md`. The newest section at the top is the 2026-11-26 re-run after the code-review hardening (20/20, exit 0, single run; `--repeat` not yet run against a real model). Below it, kept as history, is the original report: the full pass/fail table, a category breakdown, a real retrieval bug the corpus-building process caught, and a self-check that the harness correctly fails when it should.

## 7. Known limits

- **Server persistence is whole-file JSON rewrite.** The Employee MCP server (a separate, frozen dependency, not modified here) loads the entire data file into memory and rewrites it atomically on every write. It is not safe under concurrent writers — two processes writing to the same data path can lose one writer's update. Every agent/eval/demo run in this project uses its own isolated data copy specifically to avoid this, but it means this prototype is single-writer-per-file, not a multi-user production store.
- **No multi-user auth / real OAuth.** Not implemented.
- **`temperature=0` reduces but doesn't guarantee determinism** across LLM provider versions; eval flakiness across model upgrades is possible and worth periodic re-verification.
- **1,000-employee scale, HTTP/SSE transport, and a web UI are out of scope** for this prototype.
- **Single-turn by design.** The CLI is one prompt per invocation with no session memory; an incomplete request (e.g. onboarding with a missing field) gets a "here's what's missing" answer, not a clarifying follow-up question, since there's no way for the user to continue the conversation. Multi-turn session memory is a natural next step, not yet built.
- **Policy retrieval is lexical (TF-IDF), not semantic.** No embedding model — see DESIGN.md for why. It can occasionally surface a topically-adjacent but irrelevant passage on a shared literal word (e.g. "office"); the answer-generation step is instructed to judge actual relevance rather than trust the retrieval score alone, and this is proven by an eval case, but it is a real limitation of the approach, not a solved problem.

## 8. Project layout

```
hr-assistant-agent/
├── agent/
│   ├── config.py       # env loader (frozen Config) + isolated-data-copy helper
│   ├── mcp_client.py    # stdio launch, tool discovery, call_tool
│   ├── loop.py           # tool-calling loop; registers search_policies alongside MCP tools
│   ├── hitl.py            # write confirmation gate
│   ├── prompts.py         # system prompt (single-turn rule, citation policy, routing rules)
│   └── rag.py              # policy corpus load/chunk/index/retrieve + search_policies tool
├── policies/                # synthetic Acme handbook (5 .md files) + README (corpus inventory)
├── evals/
│   ├── cases.yaml         # 20 golden cases (incl. 1 HITL-decline + 1 injection case)
│   ├── run_evals.py        # runner: pass/fail table, non-zero exit on failure, --repeat N
│   └── report.md            # committed model-backed run
├── demos/
│   └── demo_transcript.md   # captured runs: staff lookup, onboarding + HITL, headcount,
│                              # refusal/no-invention, policy Q&A + citation, routing
├── tests/                   # no-LLM, no-subprocess unit tests (details in §6)
│   ├── conftest.py              # puts the repo root on sys.path
│   ├── fakes.py                 # shared fakes: scripted async LLM, strict MCP client, confirm stub
│   ├── test_hitl_decline.py     # user-declined write never reaches MCP
│   ├── test_write_gate.py       # fail-closed gate: READ_TOOLS allow-list, no-callback block
│   ├── test_invalid_arguments.py # INVALID_ARGUMENTS_JSON: not executed, model self-corrects
│   ├── test_mcp_client.py       # no API keys in subprocess env; all text blocks joined
│   ├── test_rag_index_freshness.py # index rebuilds when policies/*.md changes
│   └── test_eval_repeat.py      # --repeat N aggregation and pass^k exit code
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
