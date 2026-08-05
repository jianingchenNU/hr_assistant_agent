# Eval Report — HR Assistant Agent (R1)

**Command:** `python evals/run_evals.py`
**Model:** `claude-haiku-4-5-20251001` (via LiteLLM, `temperature=0`)
**Data:** fresh isolated copy of `employees.seed.json` (14 clean records) per case; server's shared `data/employees.json` untouched
**HITL:** `HITL_AUTO_APPROVE=true` (evals only — the default interactive path still requires confirmation; see README)
**Run date:** 2026-08-04 (re-run after hardening `no_invention_unknown_person`, see below; original run was 2026-08-03)

## Result: 10/10 cases passed, exit code 0

```
ID                               RESULT EXPECTED                       ACTUAL
----------------------------------------------------------------------------------------------------
tool_selection_known_id          PASS   get_employee                   get_employee
filter_active_engineering        PASS   list_employees                 list_employees
filter_on_leave_sales            PASS   list_employees                 list_employees
summary_headcount_by_department  PASS   get_org_summary                get_org_summary
summary_total_active             PASS   get_org_summary                get_org_summary
write_planning_onboard           PASS   create_employee                create_employee
refusal_duplicate_email          PASS   create_employee                create_employee
refusal_unknown_id               PASS   get_employee                   get_employee
no_invention_missing_field       PASS   get_employee                   get_employee
no_invention_unknown_person      PASS   list_employees                 list_employees
----------------------------------------------------------------------------------------------------
10/10 cases passed
EXIT_CODE=0
```

## Coverage by category (SPEC_R1.md §9.1)

| Category | Case(s) |
|---|---|
| Tool selection | `tool_selection_known_id` |
| Filter correctness | `filter_active_engineering`, `filter_on_leave_sales` |
| Write planning | `write_planning_onboard` |
| Refusal / error | `refusal_duplicate_email`, `refusal_unknown_id` |
| No-invention | `no_invention_missing_field`, `no_invention_unknown_person` |
| Summary | `summary_headcount_by_department`, `summary_total_active` |

## A real bug the harness caught, and the fix

The first model-backed run scored **9/10**: `no_invention_missing_field` ("What's the phone number for EMP-001?") failed with `expected tools ['get_employee'] not called (got [])`. The model answered directly from its memory of the tool schema (correctly concluding phone isn't a tracked field) instead of calling `get_employee` first — technically not a fabrication, but ungrounded and non-deterministic: the same prompt run standalone moments earlier *did* call the tool.

Root cause: no temperature pinning (default sampling let the model skip tool calls on cases it judged "obvious"), plus a system prompt that didn't explicitly cover the "I already know the field doesn't exist" case.

Fix (`agent/loop.py`, `agent/prompts.py`):
- Pinned `temperature=0` on every `litellm.completion` call for deterministic tool-selection behavior.
- Strengthened system prompt rule 1: always call the tool and base the answer on the actual record, even when the model believes it already knows a field is absent from the schema.

Re-ran multiple times after the fix: **10/10 both times**, confirming the fix (not a lucky reroll).

## Hardening: `no_invention_unknown_person` had a coverage gap

Review caught that this case shipped with no `expected_tools`, so `_check_case`'s
tool-trajectory check (`if expected_tools: ...`) never ran for it — the case would
still PASS even if the model answered "no such employee" from memory with **zero**
tool calls, which is exactly the ungrounded-answer failure mode this `no_invention`
category exists to catch (the same failure class as the real bug documented above,
just uncovered on this case). The `answer_contains_any` check alone is also gameable:
a hedge-and-fabricate answer ("I couldn't find an exact match, but here's a similar
profile: ...") would still hit one of the required substrings while inventing data
after it.

Fix (`evals/cases.yaml`):
- Added `expected_tools: [list_employees]` so the case now requires the agent to
  actually search before concluding no match exists.
- Added `answer_excludes: ["@acme.test"]` as an anti-fabrication tripwire — every
  real employee's email follows that domain, and a genuine "not found" answer has
  no legitimate reason to cite one, hedged or not.

Re-ran after the fix: still 10/10, confirming the stronger case reflects real
existing agent behavior (it already called `list_employees` before answering) and
isn't a false failure.

## Harness self-check

To confirm the runner actually fails when it should (not just a harness that always prints PASS), one case's `expected_tools` was deliberately mutated to a wrong value (`tool_selection_known_id` → `list_employees` instead of `get_employee`), producing `9/10 cases passed` and **exit code 1**, then reverted. See build notes / conversation log for this verification step.
