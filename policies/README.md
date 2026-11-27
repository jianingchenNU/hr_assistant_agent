# Policy Corpus — Acme Inc. Employee Handbook (synthetic)

This is a small, **synthetic** policy handbook — not a real company's policies, not scraped from any legal document. The fake company name used throughout is **Acme** (matches the `@acme.test` email domain already used by the employee seed data).

## Documents

| File | doc_id | Covers |
|---|---|---|
| `pto_leave.md` | `pto_leave` | PTO accrual (20 days/year), carryover (5 days), sick leave (10 days/year), part-time accrual, request lead time |
| `remote_work.md` | `remote_work` | Hybrid schedule (2 office days/week), remote-day approval threshold (5 days/month), fully-remote eligibility by department, equipment stipend, international remote cap |
| `onboarding_checklist.md` | `onboarding_checklist` | Pre-Day-1 / Week 1 / Week 2-4 / 90-day check-in tasks and deadlines |
| `expenses.md` | `expenses` | Reimbursement submission window (30 days), approval thresholds ($100 / $1,000), travel meal cap ($75/day) |
| `parental_leave.md` | `parental_leave` | Eligibility (90 days employment), leave duration (12 weeks paid), job protection |

## Deliberately out of corpus

Questions like "what's the office pets policy?" have **no matching document** on purpose — this exercises the "no coverage" / no-invention path rather than something the corpus should answer.

## Citation format

Answers cite `filename § section heading`, e.g. `pto_leave.md § 2. Annual PTO Allowance`. Each `doc_id` is the filename stem and is stable — do not rename these files without updating `evals/cases.yaml`.

## Rebuilding the index

Not required after editing a policy file: the saved index stores a fingerprint of every indexed `.md` file here (this README excluded) and rebuilds itself automatically on the next load when any of them is added, removed or changed. To force a rebuild anyway:

```
python -m agent.rag --rebuild
```
