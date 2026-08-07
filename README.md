# HR Assistant Agent over Employee-Management-MCP-Server

A local agent that connects to the **existing, frozen** Employee MCP server over stdio, answers natural-language HR requests by selecting and sequencing MCP tools, gates every write behind human confirmation, and ships a runnable trajectory-eval harness.

This project does **not** modify the Employee MCP server. It is a separate sibling project that talks to it as a subprocess dependency.

---

## 1. Prerequisites

- Windows, Python 3.10+ (built and tested on Python 3.13).
- The [Employee MCP server](https://github.com/jianingchenNU/Employee-Management-MCP-Server) repo, cloned separately (as a sibling directory, not inside this repo) and set up with its own dedicated venv per that repo's own README. This project needs its **absolute** `python.exe` path and repo root — see the `MCP_PYTHON` / `MCP_SERVER_CWD` note below for how to find these.
- An LLM API key. This project uses LiteLLM and is provider-agnostic — Anthropic (Claude) or OpenAI both work, whichever key you have.

## 2. Setup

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

Edit `.env`:

| Var | Example | Notes |
|---|---|---|
| `LLM_MODEL` | `claude-haiku-4-5-20251001` | Any LiteLLM model string. Use a `gpt-*` model if you only have `OPENAI_API_KEY`. |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | (your key) | Only the one matching `LLM_MODEL`'s provider is required. |
| `MCP_PYTHON` | `C:\...\Employee_management_MCP_server\.venv\Scripts\python.exe` | **Absolute path** to the MCP server's own venv Python — not this project's venv, and not a bare `python` on PATH. |
| `MCP_SERVER_CWD` | `C:\...\Employee_management_MCP_server` | **Absolute path** to the MCP server repo root, so `-m employee_mcp.server` resolves. |
| `EMP_MCP_DATA_PATH` | `./_run_data/employees.json` | Overridden automatically per run — see §4. |
| `EMP_MCP_AUDIT_PATH` | `./_run_data/audit.log` | Passed through to the MCP server; one JSON line per tool call, shared across every run (CLI and evals alike). |
| `EMP_MCP_READ_ONLY` | `false` | Set `true` for a fully safe demo — all writes rejected at the server itself. |
| `EMP_MCP_DEBUG` | `false` | Passed through to the MCP server; `true` includes tracebacks in error messages. Keep `false` outside local debugging. |
| `HITL_AUTO_APPROVE` | `false` | **DANGEROUS** if `true` — skips the write confirmation prompt. Evals-only; never for interactive/demo use. |

**Windows note:** a wrong `MCP_SERVER_CWD` (or a `MCP_PYTHON` that isn't the MCP server's own venv interpreter) is the most common cause of "connects but no tools" / "connection closed." Use absolute paths, not relative ones.

**Finding your absolute paths:** after cloning and setting up the [Employee MCP server](https://github.com/jianingchenNU/Employee-Management-MCP-Server) with its own venv, `cd` into that repo and run `cd` alone (or `pwd`) to print its absolute path — that's your `MCP_SERVER_CWD`. Append `\.venv\Scripts\python.exe` to it for `MCP_PYTHON` (assuming the default `.venv` name from that repo's setup instructions). For example, if the MCP server repo lives at `C:\Users\<you>\Desktop\Employee-Management-MCP-Server`, set:

```
MCP_PYTHON=C:\Users\<you>\Desktop\Employee-Management-MCP-Server\.venv\Scripts\python.exe
MCP_SERVER_CWD=C:\Users\<you>\Desktop\Employee-Management-MCP-Server
```

Do not paste these with quotes or a trailing backslash, and don't reuse this project's own `.venv` — it must be the MCP server's interpreter.

## 3. Running the agent

```bash
./.venv/Scripts/python cli.py "List active Engineering employees"
./.venv/Scripts/python cli.py "Show me the full profile for EMP-004"
./.venv/Scripts/python cli.py "Give me headcount by department"
./.venv/Scripts/python cli.py "Onboard Priya Kapoor, priya.kapoor@acme.test, Sales, Account Executive, hired 2026-08-03, location Mumbai."
```

Startup logs the discovered MCP tool names to stderr; the final answer prints to stdout.

The first `cli.py` run copies the MCP server's clean `data/employees.seed.json` (14 records) into `./_run_data/employees.default.json` and points the launched server at that copy — the server's own shared `data/employees.json` is never touched by this agent. Subsequent runs **reuse that same file**, so writes (onboarding, edits, deactivation) persist across invocations. Delete `./_run_data/employees.default.json` to reset back to the clean seed. Eval and dry-run runs are unaffected — they always get a fresh per-case copy, never this persistent one.

### HITL (writes)

`create_employee`, `update_employee`, and `deactivate_employee` always pause for a `y/N` confirmation in the default interactive path:

```
[hitl] Proposed write: create_employee({'full_name': 'Priya Kapoor', ...})
Approve this write? [y/N]:
```

- Anything other than `y`/`yes` declines. **A decline makes zero MCP calls** — the tool is never invoked, and the data copy is left byte-for-byte unchanged (verified via `diff`/checksum during development).
- `--yes` (or `HITL_AUTO_APPROVE=true` in `.env`) skips the prompt and auto-approves every write. **This is dangerous and is intended for automated evals only** — never enable it for interactive or demo use.
- For a demo with zero write risk at all, run the MCP server with `EMP_MCP_READ_ONLY=true`; all three write tools are then rejected server-side regardless of HITL.

### CLI flags

```
python cli.py "<prompt>" [--yes] [--data <path>]
```

- `--yes` — auto-approve writes (see above; dangerous).
- `--data <path>` — use a specific data copy instead of the default persistent one (useful for keeping several separate scenarios side by side).

## 4. Running the evals

```bash
./.venv/Scripts/python evals/run_evals.py            # model-backed (real gate)
./.venv/Scripts/python evals/run_evals.py --dry-run   # validates MCP + case-file wiring, no paid LLM call
```

- 10 golden cases in `evals/cases.yaml`, covering tool selection, filter correctness, write planning, refusal/error handling, no-invention, and summary queries.
- Each case gets its own fresh isolated data copy and runs with `HITL_AUTO_APPROVE=true` (evals only, so write cases execute and can be checked without a human in the loop).
- Prints a pass/fail table and **exits non-zero if any case fails** — this is a real CI-style gate, not a demo.
- A committed, model-backed run is in `evals/report.md` (includes a real bug the harness caught and how it was fixed, plus a self-check that the harness correctly fails when it should).

## 5. Known limits

- **Server persistence is whole-file JSON rewrite.** The Employee MCP server (frozen, not modified here) loads the entire data file into memory and rewrites it atomically on every write. It is not safe under concurrent writers — two processes writing to the same data path can lose one writer's update. Every agent/eval/demo run in this project uses its own isolated data copy specifically to avoid this, but it means this prototype is single-writer-per-file, not a multi-user production store.
- **No multi-user auth / real OAuth.** Out of scope for R1 (see SPEC_R1.md §13).
- **`temperature=0` reduces but doesn't guarantee determinism** across LLM provider versions; eval flakiness across model upgrades is possible and worth periodic re-verification.
- **1,000-employee scale, HTTP/SSE transport, and a web UI are explicitly out of scope this week** (SPEC_R1.md §13).

## 6. Project layout

```
hr-assistant-agent/
├── agent/
│   ├── config.py       # env loader + isolated-data-copy helper
│   ├── mcp_client.py    # stdio launch, tool discovery, call_tool
│   ├── loop.py           # tool-calling loop; returns {final_answer, tool_calls, errors}
│   ├── hitl.py            # write confirmation gate
│   └── prompts.py         # system prompt
├── evals/
│   ├── cases.yaml         # 10 golden cases
│   ├── run_evals.py        # runner: pass/fail table, non-zero exit on failure
│   └── report.md            # committed model-backed run
├── demos/
│   └── demo_transcript.md   # F1, F3, F4, F5 with real tool names + args 
├── tests/                    # empty by design — correctness is proven by evals/, not unit
│                              # tests; see DESIGN.md "Eval strategy" for why
├── cli.py                    # interactive entrypoint
├── DESIGN.md
└── README.md (this file)
```
