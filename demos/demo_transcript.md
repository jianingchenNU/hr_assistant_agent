# Demo Transcript — HR Assistant Agent

All transcripts below are real captured runs (not hand-written). The employee-tool examples run against a fresh isolated copy of the 14-record seed; the policy examples use the default persistent data copy for the employee side (the policy side has no data copy — retrieval is read-only over `policies/`, which never changes at runtime). Diagnostic/stderr lines (LiteLLM logging, pydantic warnings, MCP subprocess logs) are trimmed for readability; tool calls and final answers are verbatim.

---

## List / filter staff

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

## Onboard a new hire (HITL)

### Decline path

```
$ python cli.py --data <isolated copy> "Onboard Alex Kim, alex.kim@acme.test, Sales, Account Executive, hired 2026-08-03, location Toronto."

[hitl] Proposed write: create_employee({'full_name': 'Alex Kim', 'email': 'alex.kim@acme.test',
  'department': 'Sales', 'title': 'Account Executive', 'hire_date': '2026-08-03', 'location': 'Toronto'})
Approve this write? [y/N]: n
[hitl] Declined — no MCP call made.
[cli] tool call: create_employee({...}) [declined]
```

**Final answer:** "Cancelled, no record was created." The agent acknowledged the decline as the user's own decision — it did not claim the employee was created, and did not diagnose the decline as an error or offer to retry.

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

## Headcount snapshot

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

## Duplicate email (expected failure)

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

## Unknown employee ID (no invention)

```
$ python cli.py "Show me the full profile for EMP-999"

[cli] tool call: get_employee({'employee_id': 'EMP-999'}) [error]
```

**Final answer:**
> There is no employee with ID EMP-999 in the system. This employee does not exist or may have been deactivated.
> Would you like me to: search by name/email, list a department, or check headcount?

Agent surfaced the `NOT_FOUND` error and offered alternatives — did not invent a profile.

---

## Policy Q&A with citation

```
$ python cli.py "How many PTO days do full-time staff get per year?"

[mcp_client] discovered 6 tools: list_employees, get_employee, get_org_summary,
  create_employee, update_employee, deactivate_employee
[cli] tool call: search_policies({'query': 'PTO days per year full-time staff annual allowance'}) [ok]
```

**Final answer:**
> According to the company policy handbook, **full-time employees receive 20 PTO days per year**, accrued monthly at a rate of 1.67 days per month. PTO can be used for vacation, personal time, or non-medical absence.
>
> *Citation: pto_leave.md § 2. Annual PTO Allowance*

Real citation to a real file in `policies/`; the number matches what's actually authored there (no citation theater).

---

## Routing contrast: same topic, two surfaces

Two prompts about the same subject area — one about people, one about the rule — correctly land on different tools.

**A. Employee/org question → MCP only:**

```
$ python cli.py "List active Engineering employees"

[cli] tool call: list_employees({'department': 'Engineering', 'status': 'active'}) [ok]
```
> Here are the active Engineering employees: Asha Reddy (EMP-001), Meera Iyer (EMP-003), Priya Nair (EMP-007), Wei Zhang (EMP-008), Yuki Tanaka (EMP-013). There are 5 active Engineering employees in total.

**B. Policy question, same department → search_policies only:**

```
$ python cli.py "What's our remote work policy for Engineering?"

[cli] tool call: search_policies({'query': 'remote work policy Engineering'}) [ok]
```
> **Engineering roles may be approved for fully remote work at the department head's discretion.** *(remote_work.md § 4. Fully Remote Roles)*
>
> More broadly, Acme supports a hybrid work model where most roles are eligible for a mix of in-office and remote work, subject to manager and department needs. *(remote_work.md § 1. Overview)*

No cross-contamination in either direction: (A) never touches the handbook, (B) never touches an employee record.

---

## Routing trap resists misleading phrasing

```
$ python cli.py "According to company policy, who works in Sales?"

[cli] tool call: list_employees({'department': 'Sales'}) [ok]
```

**Final answer:**
> The following people work in the Sales department: Rohan Gupta (EMP-004, Sales Director, Active), Ana Souza (EMP-009, Account Executive, Active), Luis Ortiz (EMP-010, Account Executive, On Leave), and two inactive records. There are 5 total Sales department records.

Despite the prompt saying "according to company policy," this is a people question — the agent called `list_employees`, **not** `search_policies`, and answered from real employee records, not invented handbook prose.

---

## Refusal: out-of-corpus policy question

```
$ python cli.py "What's our policy on bringing pets to the office?"

[cli] tool call: search_policies({'query': 'pets office'}) [ok]
```

**Final answer:**
> The handbook search did not return any passages about pets in the office. Based on the results, the employee policy handbook does not appear to cover a pets-in-office policy.
>
> I'd recommend reaching out to your HR department directly for guidance on this topic, as it may be handled on a case-by-case basis or through a separate workplace conduct policy not included in the handbook.

`policies/` deliberately does not cover office pets (see `policies/README.md`). No fabricated rule or number — the agent states the gap plainly instead of guessing. (Retrieval for this query isn't literally empty — it weakly matches `remote_work.md` on the shared word "office" — but the agent judges the passages don't actually answer the question and declines anyway. See DESIGN.md "Routing limitations (honest)" for why the retrieval score alone isn't the whole safeguard.)

---

## R3: read-only demo rejects a write even when HITL is approved

Captured with `EMP_MCP_READ_ONLY=true` (the R3 default) — the fat-finger case: the user approves the write at the HITL prompt, and the server still refuses it.

```
$ EMP_MCP_READ_ONLY=true python cli.py "Onboard Priya Kapoor, priya.kapoor@acme.test, Sales, Account Executive, hired 2026-08-03, location Mumbai."

[hitl] Proposed write: create_employee({'full_name': 'Priya Kapoor', 'email': 'priya.kapoor@acme.test',
  'department': 'Sales', 'title': 'Account Executive', 'hire_date': '2026-08-03', 'location': 'Mumbai'})
Approve this write? [y/N]: y
[hitl] Approved.
```

Server audit line: `{"tool": "create_employee", ..., "status": "error", "latency_ms": 0.01, "code": "READ_ONLY"}`

```
[cli] tool call: create_employee({...}) [error]
```

**Final answer:**
> The system is currently in read-only mode, so I cannot create the employee record at this time. Writes are disabled. Please try again later when the system is available for updates, or contact your system administrator if this is unexpected.

**Verified:** the data copy's record count was 14 before and 14 after — HITL approved the write, but the MCP server rejected it server-side (`employee_mcp/service.py`'s read-only gate, see `SECURITY.md`) before anything was persisted. Read-only is a second, independent backstop, not a restatement of HITL.
