# Retrieval Report: search_policies

Scored by `evals/run_retrieval_eval.py` on the frozen set `evals/retrieval_cases.yaml`
(28 cases: 8 `doc_wording`, 10 `paraphrase`, 4 `exact_term`, 6 `unanswerable`; the 4
`exact_term` cases were added after Phase 1, so the first two runs below cover only the
original 24). No LLM and no MCP:
the retriever is called directly on an index built in memory from `policies/`.
Every number in this file is copied from the run output shown in its section.

How to read the metrics (definitions in the runner's docstring):

- Results are scored as `search_policies` would hand them to the model. A chunk the
  tool would drop does not count, and when the tool reports "no coverage" an
  answerable case is a miss.
- **Recall@3**: answerable cases with an expected citation in the top 3.
- **MRR**: mean of 1/rank of the first expected citation within the top 10 (0 if absent).
- **False-recall**: unanswerable cases where the retriever did NOT report "no coverage"
  (lower is better).
- **HIT** column: rank of the first expected citation; `miss` = not in the top 10.
  **TOP-1** is the raw top-1 score before any threshold.

## Baseline: TF-IDF (before any change), 2026-11-27

Code at commit `b9de4ad` plus the Phase 0 eval files (no retriever change).

```
python evals/run_retrieval_eval.py --retriever tfidf
```

```
retriever=tfidf  k=3  cases=24  corpus_fingerprint=ebae64a2d125

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.475  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.545  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.585  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.313  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.500  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.710  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.484  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.303  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found     miss  0.210  pto_leave.md § 2. Annual PTO Allowance
pp_leave_for_baby                paraphrase    found     miss  0.199  pto_leave.md § 6. Requesting Time Off
pp_receipts_deadline             paraphrase    found     miss  0.261  onboarding_checklist.md § 3. Week 2-4
pp_work_from_another_country     paraphrase    found        1  0.550  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        6  0.264  pto_leave.md § 2. Annual PTO Allowance
pp_notice_for_week_off           paraphrase    found        3  0.194  remote_work.md § 1. Overview
pp_drink_at_client_dinner        paraphrase    found     miss  0.286  expenses.md § 2. Submission Window
pp_first_week                    paraphrase    found        2  0.266  onboarding_checklist.md § 3. Week 2-4
pp_business_class                paraphrase    found        1  0.281  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.213  pto_leave.md § 5. Part-Time Accrual
un_pets_in_office                unanswerable  found        -  0.244  remote_work.md § 5. Equipment
un_holiday_three_days            unanswerable  found        -  0.345  pto_leave.md § 6. Requesting Time Off
un_gym_membership                unanswerable  found        -  0.229  expenses.md § 4. Travel
un_dress_code                    unanswerable  found        -  0.161  onboarding_checklist.md § 2. Week 1
un_401k_match                    unanswerable  none         -  0.000  (nothing scored)
un_bereavement_days              unanswerable  found        -  0.318  remote_work.md § 3. Remote Days Requiring Approval
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.722  MRR=0.667  (n=18 answerable)   False-recall=0.833 (n=6 unanswerable)
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.500  MRR=0.400  (n=10)
unanswerable False-recall=0.833  (n=6)
top-1 score  answerable   min=0.194  median=0.294  max=0.710
top-1 score  unanswerable min=0.000  median=0.237  max=0.345
```

What the baseline shows (all values from the output above):

- **Doc wording is solved; paraphrase is not.** `doc_wording` scores Recall@3 = 1.000
  and MRR = 1.000. `paraphrase` scores Recall@3 = 0.500 and MRR = 0.400: 4 of 10 are
  not in the top 10 at all, `pp_lose_unused_vacation` is found only at rank 6 (outside
  the 3 passages the model sees), and `pp_notice_for_week_off` only just counts, at rank 3.
- **The four probe results reproduce exactly.** `pp_wfh_allowance` → `pto_leave.md § 2`,
  `pp_leave_for_baby` → `pto_leave.md § 6`, `pp_receipts_deadline` →
  `onboarding_checklist.md § 3`, and `un_holiday_three_days` → `pto_leave.md § 6` at
  0.345. `pp_drink_at_client_dinner` is a fourth paraphrase miss not in the original probe.
- **"No coverage" almost never fires.** False-recall = 0.833: 5 of the 6 unanswerable
  questions come back as coverage found. Only `un_401k_match` returns none, and only
  because no query term occurs anywhere in the corpus (top-1 score 0.000).
- **No TF-IDF threshold separates the two groups.** The unanswerable top-1 maximum
  (0.345) is above the answerable median (0.294), and the answerable minimum (0.194) is
  below four of the unanswerable top-1 scores. `MIN_SCORE = 0.05` sits under every
  non-zero score in the set.

## After stemmer fix, 2026-11-27

Phase 1: `-ed`/`-ing` stems now drop a doubled final consonant other than l, s or z
("submitted" → "submit"). Index schema version 1 → 2. No other retriever change.

```
python evals/run_retrieval_eval.py --retriever tfidf
```

```
retriever=tfidf  k=3  cases=24  corpus_fingerprint=ebae64a2d125

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.475  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.545  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.585  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.313  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.500  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.710  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.484  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.303  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found     miss  0.210  pto_leave.md § 2. Annual PTO Allowance
pp_leave_for_baby                paraphrase    found     miss  0.199  pto_leave.md § 6. Requesting Time Off
pp_receipts_deadline             paraphrase    found        1  0.238  expenses.md § 2. Submission Window
pp_work_from_another_country     paraphrase    found        1  0.550  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        6  0.264  pto_leave.md § 2. Annual PTO Allowance
pp_notice_for_week_off           paraphrase    found        3  0.194  remote_work.md § 1. Overview
pp_drink_at_client_dinner        paraphrase    found     miss  0.286  expenses.md § 2. Submission Window
pp_first_week                    paraphrase    found        2  0.266  onboarding_checklist.md § 3. Week 2-4
pp_business_class                paraphrase    found        1  0.281  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.213  pto_leave.md § 5. Part-Time Accrual
un_pets_in_office                unanswerable  found        -  0.244  remote_work.md § 5. Equipment
un_holiday_three_days            unanswerable  found        -  0.345  pto_leave.md § 6. Requesting Time Off
un_gym_membership                unanswerable  found        -  0.229  expenses.md § 4. Travel
un_dress_code                    unanswerable  found        -  0.161  onboarding_checklist.md § 2. Week 1
un_401k_match                    unanswerable  none         -  0.000  (nothing scored)
un_bereavement_days              unanswerable  found        -  0.318  remote_work.md § 3. Remote Days Requiring Approval
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.778  MRR=0.722  (n=18 answerable)   False-recall=0.833 (n=6 unanswerable)
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.600  MRR=0.500  (n=10)
unanswerable False-recall=0.833  (n=6)
top-1 score  answerable   min=0.194  median=0.294  max=0.710
top-1 score  unanswerable min=0.000  median=0.237  max=0.345
```

Delta vs the baseline (printed values; exact counts in brackets):

- Recall@3 overall: 0.722 → 0.778 (+0.056) [13/18 → 14/18 answerable hit in the top 3]
- MRR overall: 0.667 → 0.722 (+0.055 on the rounded values; exactly +1/18, one more rank-1 hit)
- Recall@3 doc_wording: 1.000 → 1.000 (no change)
- MRR doc_wording: 1.000 → 1.000 (no change)
- Recall@3 paraphrase: 0.500 → 0.600 (+0.100)
- MRR paraphrase: 0.400 → 0.500 (+0.100)
- False-recall: 0.833 → 0.833 (no change)
- Top-1 score, answerable: min/median/max 0.194 / 0.294 / 0.710 → unchanged
- Top-1 score, unanswerable: min/median/max 0.000 / 0.237 / 0.345 → unchanged

Exactly one case changed: `pp_receipts_deadline` went from a miss (top-1
`onboarding_checklist.md § 3. Week 2-4`, 0.261) to rank 1 (`expenses.md § 2. Submission
Window`, 0.238), because "submit" in the query now matches "submitted" in the handbook.
The fix moves three corpus tokens ("capped", "incurred", "submitted"), and its only new
stem match across the corpus and every eval query is submit/submitted. The other three
paraphrase misses (`pp_wfh_allowance`, `pp_leave_for_baby`, `pp_drink_at_client_dinner`)
share zero stems with every one of their expected sections (checked with `rag._tokenize`
on query and section text). The question and the answer use different words
("WFH allowance" vs "home office stipend", "baby" vs "parental leave", "drink" vs
"alcohol"), so a suffix rule cannot connect them.

## TF-IDF after stemmer fix, with exact_term cases, 2026-11-27

Same retriever as "After stemmer fix" (no code change). The eval set gained 4
`exact_term` cases (queries that carry a literal from the handbook). **These cases did
not exist for the Phase 0 baseline or the "After stemmer fix" run**, so the overall
numbers below are over 22 answerable cases, not 18, and are not comparable to the
overall numbers in the two sections above. Compare per kind instead.

```
python evals/run_retrieval_eval.py --retriever tfidf
```

```
retriever=tfidf  k=3  cases=28  corpus_fingerprint=ebae64a2d125

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.475  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.545  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.585  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.313  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.500  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.710  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.484  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.303  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found     miss  0.210  pto_leave.md § 2. Annual PTO Allowance
pp_leave_for_baby                paraphrase    found     miss  0.199  pto_leave.md § 6. Requesting Time Off
pp_receipts_deadline             paraphrase    found        1  0.238  expenses.md § 2. Submission Window
pp_work_from_another_country     paraphrase    found        1  0.550  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        6  0.264  pto_leave.md § 2. Annual PTO Allowance
pp_notice_for_week_off           paraphrase    found        3  0.194  remote_work.md § 1. Overview
pp_drink_at_client_dinner        paraphrase    found     miss  0.286  expenses.md § 2. Submission Window
pp_first_week                    paraphrase    found        2  0.266  onboarding_checklist.md § 3. Week 2-4
pp_business_class                paraphrase    found        1  0.281  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.213  pto_leave.md § 5. Part-Time Accrual
et_500_for                       exact_term    found        1  0.327  remote_work.md § 5. Equipment
et_90_day_check_in               exact_term    found        1  0.634  onboarding_checklist.md § 4. 90-Day Check-In
et_airline_lounge                exact_term    found        1  0.673  expenses.md § 5. Non-Reimbursable Items
et_compliance_training_days      exact_term    found        1  0.289  onboarding_checklist.md § 2. Week 1
un_pets_in_office                unanswerable  found        -  0.244  remote_work.md § 5. Equipment
un_holiday_three_days            unanswerable  found        -  0.345  pto_leave.md § 6. Requesting Time Off
un_gym_membership                unanswerable  found        -  0.229  expenses.md § 4. Travel
un_dress_code                    unanswerable  found        -  0.161  onboarding_checklist.md § 2. Week 1
un_401k_match                    unanswerable  none         -  0.000  (nothing scored)
un_bereavement_days              unanswerable  found        -  0.318  remote_work.md § 3. Remote Days Requiring Approval
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.818  MRR=0.773  (n=22 answerable)   False-recall=0.833 (n=6 unanswerable)
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.600  MRR=0.500  (n=10)
exact_term   Recall@3=1.000  MRR=1.000  (n=4)
unanswerable False-recall=0.833  (n=6)
top-1 score  answerable   min=0.194  median=0.308  max=0.710
top-1 score  unanswerable min=0.000  median=0.237  max=0.345
```

- **exact_term:** Recall@3 = 1.000 and MRR = 1.000 (n=4). Every case is found at rank 1.
- **doc_wording, paraphrase, unanswerable:** identical to "After stemmer fix" (1.000/1.000,
  0.600/0.500, false-recall 0.833). Adding cases changed no existing row.
- **Overall** (now n=22 answerable): Recall@3 = 0.818, MRR = 0.773. The answerable top-1
  median moves from 0.294 to 0.308 only because the four new cases are in the pool.

From here on this set of 28 cases is frozen.
