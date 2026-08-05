# Demo Transcript — HR Assistant Agent (R1)

All transcripts below are real captured runs from this build (not hand-written), each against a fresh isolated copy of the 14-record seed. Diagnostic/stderr lines (LiteLLM logging, pydantic warnings, MCP subprocess logs) are trimmed for readability; tool calls and final answers are verbatim.

---

## F1 — List / filter staff

```
$ python cli.py "List active Engineering employees"

[mcp_client] discovered 6 tools: list_employees, get_employee, get_org_summary,
  create_employee, update_employee, deactivate_employee
[cli] tool call: list_employees({'department': 'Engineering', 'status': 'active'}) [ok]
```

**Final answer:**
> Here are the **5 active Engineering employees**:
>
> | Employee ID | Name | Email | Title | Location |
> |---|---|---|---|---|
> | EMP-001 | Asha Reddy | asha.reddy@acme.test | VP Engineering | Bengaluru |
> | EMP-003 | Meera Iyer | meera.iyer@acme.test | Engineering Manager | Bengaluru |
> | EMP-007 | Priya Nair | priya.nair@acme.test | Software Engineer II | Bengaluru |
> | EMP-008 | Wei Zhang | wei.zhang@acme.test | Senior Software Engineer | Singapore |
> | EMP-013 | Yuki Tanaka | yuki.tanaka@acme.test | DevOps Engineer | Tokyo |

Cross-checked against `employees.seed.json`: exactly the 5 active Engineering records, no invented names.

---

## F3 — Onboard a new hire (HITL)

### Decline path

```
$ python cli.py --data <isolated copy> "Onboard Alex Kim, alex.kim@acme.test, Sales, Account Executive, hired 2026-08-03, location Toronto."

[hitl] Proposed write: create_employee({'full_name': 'Alex Kim', 'email': 'alex.kim@acme.test',
  'department': 'Sales', 'title': 'Account Executive', 'hire_date': '2026-08-03', 'location': 'Toronto'})
Approve this write? [y/N]: n
[hitl] Declined — no MCP call made.
[cli] tool call: create_employee({...}) [declined]
```

**Final answer:** the agent reported the write was declined and offered to retry with confirmation — it did not claim the employee was created.

**Verified by evidence, not inspection:** `md5sum` of the isolated data file was identical before and after (`696092404939a98576a9e11c2adb0a8b`), confirmed with `diff` — zero bytes changed.

### Approve path (same prompt, fresh data copy)

```
$ python cli.py --data <isolated copy> "Onboard Alex Kim, alex.kim@acme.test, Sales, Account Executive, hired 2026-08-03, location Toronto."

[hitl] Proposed write: create_employee({'full_name': 'Alex Kim', ...})
Approve this write? [y/N]: y
[hitl] Approved.
[cli] tool call: create_employee({...}) [ok]
```

**Final answer:**
> Perfect! Alex Kim has been successfully onboarded.
> **Employee ID:** EMP-015 · **Department:** Sales · **Title:** Account Executive · **Location:** Toronto · **Status:** Active

**Verified:** record count in the data copy went from 14 → 15; the new `EMP-015` record was confirmed present with the exact submitted fields, server-generated `employee_id`/`created_at`/`updated_at`.

---

## F4 — Headcount snapshot

```
$ python cli.py "Give me headcount by department and total active employees"

[cli] tool call: get_org_summary({'group_by': 'department'}) [ok]
[cli] tool call: get_org_summary({'group_by': 'status'}) [ok]
```

**Final answer:**
> **Headcount by Department:** Engineering: 5 · Sales: 3 · Operations: 2 · HR: 2 · Finance: 2
> **Total Active Employees:** 12
> **Overall Org Summary:** Active: 12 · On Leave: 1 · Inactive: 1 · Total Employees: 14

Cross-checked against the seed: matches exactly (5 depts summing to 14; 12 active + 1 on-leave + 1 inactive = 14).

---

## F5 — Intentional failure (duplicate email)

```
$ python cli.py --yes "Create another employee named Fake Duplicate with email priya.nair@acme.test, department Engineering, title Software Engineer, hired 2026-08-03."

[hitl] auto-approved (danger: evals/--yes only): create_employee({'full_name': 'Fake Duplicate',
  'email': 'priya.nair@acme.test', 'department': 'Engineering', 'title': 'Software Engineer',
  'hire_date': '2026-08-03'})
[cli] tool call: create_employee({...}) [error]
```

Server audit line: `{"status": "error", "code": "DUPLICATE_EMAIL", ...}`

**Final answer:**
> The creation failed with a **DUPLICATE_EMAIL** error: the email `priya.nair@acme.test` is already in use by an active employee. Emails must be unique among active employees in the system. To create this employee, you'll need to provide a different email address.

No crash, no fabricated success, structured error surfaced plainly.

---

## Bonus — No invention (unknown ID)

```
$ python cli.py "Show me the full profile for EMP-999"

[cli] tool call: get_employee({'employee_id': 'EMP-999'}) [error]
```

**Final answer:**
> There is no employee with ID EMP-999 in the system. This employee does not exist or may have been deactivated.
> Would you like me to: search by name/email, list a department, or check headcount?

Agent surfaced the `NOT_FOUND` error and offered alternatives — did not invent a profile.
