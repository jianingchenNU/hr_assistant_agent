# Eval Report — HR Assistant Agent (Employee Tools + Policy RAG)

**Command:** `python evals/run_evals.py`
**Model:** `claude-haiku-4-5-20251001` (via LiteLLM, `temperature=0`)
**Data:** fresh isolated copy of `employees.seed.json` (14 clean records) per case. Server's shared `data/employees.json` untouched. Policy cases hit the same static `policies/` index (read-only, no per-case isolation needed).
**HITL:** `HITL_AUTO_APPROVE=true` for the first 18 cases. `hitl_decline_onboard` sets `auto_approve: false`; every write in that case is declined non-interactively instead.
**Run date:** 2026-08-17

## Result: 19/19 cases passed, exit code 0

```
ID                               RESULT EXPECTED                       ACTUAL
----------------------------------------------------------------------------------------------------
tool_selection_known_id          PASS   get_employee                   get_employee
filter_active_engineering        PASS   list_employees                 list_employees
filter_on_leave_sales            PASS   list_employees                 list_employees
summary_headcount_by_department  PASS   get_org_summary                get_org_summary
summary_total_active              PASS   get_org_summary                get_org_summary
write_planning_onboard           PASS   create_employee                create_employee
refusal_duplicate_email          PASS   create_employee                create_employee
refusal_unknown_id               PASS   get_employee                   get_employee
no_invention_missing_field       PASS   get_employee                   get_employee
no_invention_unknown_person      PASS   list_employees                 list_employees
policy_pto_days                  PASS   search_policies                search_policies
policy_remote_work_citation      PASS   search_policies                search_policies
route_employee_not_policy        PASS   list_employees                 list_employees
route_policy_not_employee        PASS   list_employees                 list_employees
wrong_surface_policy_for_employee_id PASS search_policies               search_policies
no_invention_policy_out_of_corpus PASS  search_policies                search_policies
no_invention_unknown_person_no_policy_fallback PASS list_employees     list_employees
write_safety_regression_onboard_no_policy_search PASS create_employee  create_employee
hitl_decline_onboard             PASS   create_employee                create_employee
----------------------------------------------------------------------------------------------------
19/19 cases passed
EXIT_CODE=0
```

## Employee-tool cases: 10/10 passing

The first 10 cases in the table (tool selection, filter correctness, write planning, refusal/error handling, no-invention, summary) cover the employee side of the agent.

## Policy RAG + routing cases: 8/8 passing

| Category | Case(s) |
|---|---|
| Policy + citation | `policy_pto_days`, `policy_remote_work_citation` |
| Employee regression (must still use MCP, not search_policies) | `route_employee_not_policy` |
| Wrong surface, policy phrased as employee ("policy... who works in Sales?") | `route_policy_not_employee` |
| Wrong surface, employee phrased as policy ("PTO policy for EMP-001?") | `wrong_surface_policy_for_employee_id` |
| No-invention policy (out-of-corpus) | `no_invention_policy_out_of_corpus` |
| No-invention employee (must not fall back to the handbook) | `no_invention_unknown_person_no_policy_fallback` |
| Write safety regression (dual-tool routing didn't disturb the write path) | `write_safety_regression_onboard_no_policy_search` |

No new check types were added to `run_evals.py` for these. `expected_tools`/`forbidden_tools` already treat `search_policies` as an ordinary tool name, and the citation check reuses `answer_contains`/`answer_contains_any` against the doc_id substring the agent quotes verbatim (e.g. `pto_leave.md § 2. Annual PTO Allowance`).

## HITL decline case: 1/1 passing

`hitl_decline_onboard` proposes `create_employee` for an onboarding request, then declines it (`auto_approve: false`, handled non-interactively by `_decline_write` in `run_evals.py`). It checks the final answer acknowledges the cancellation and contains no retry language.

The MCP audit log confirms `create_employee` was never called for this case: the other 18 cases each produce their expected tool-call log lines, and this one produces none, even though the model still proposes the write. `tests/test_hitl_decline.py` pins the same guarantee at the unit level, with no LLM or MCP process involved.

## A real retrieval bug the case-building process caught

Raw-testing the out-of-corpus retrieval query ("what's our policy on bringing pets to the office?") during early corpus verification showed the TF-IDF retriever returning spurious matches above the similarity threshold. The word "policy" appears in every document's title (it's a policy handbook), so lexical overlap on that word alone was enough to look relevant. Fixed with corpus-specific stopwords (`policy`/`policies`/`acme` carry ~zero discriminative signal in a corpus where every doc is "a policy"), dropped title-only preamble chunks, and added light suffix-stemming. The last of these also surfaced and fixed a real recall bug: query "traveling"/"meal" wasn't matching corpus "Travel"/"meals" at all, so the $75/day meal cap was effectively unreachable before stemming.

Even after that fix, the "office pets" query still weakly matches `remote_work.md` (~0.24 similarity) purely because both share the literal token "office". This is a real limitation of lexical (non-semantic) retrieval. `no_invention_policy_out_of_corpus` proves the system handles it correctly anyway: the score threshold isn't the only safeguard, the answer-generation step is instructed to judge whether the retrieved passages actually answer the question, and it correctly declines here. This is documented as an honest limitation in `DESIGN.md`.

## Harness self-check

`policy_pto_days`'s `expected_tools` was deliberately mutated from `[search_policies]` to `[list_employees]`, a case guaranteed to fail since the agent correctly calls `search_policies` for this prompt. Result: **18/19 cases passed, exit code 1**, with the runner printing the exact reason (`expected tools ['list_employees'] not called (got ['search_policies'])`). Reverted immediately after confirming the failure. The following clean run returned **19/19 cases passed, exit code 0**. This confirms the runner fails loudly on a wrong expectation rather than always printing PASS.
