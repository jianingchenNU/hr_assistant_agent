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

## Phase 2: TF-IDF vs dense vs hybrid (RRF), 2026-11-27

Dense channel: `fastembed==0.9.1`, model `BAAI/bge-small-en-v1.5` (ONNX weights
`Qdrant/bge-small-en-v1.5-onnx-Q` at revision `aa8f8b06`), query prefix
`Represent this sentence for searching relevant passages: ` on queries only, as on the
model card. Hybrid = RRF (k=60) over each channel's top 10, returning the top 3. Same 28
frozen cases as the previous section.

```
python evals/run_retrieval_eval.py --retriever tfidf
python evals/run_retrieval_eval.py --retriever dense
python evals/run_retrieval_eval.py --retriever hybrid --no-coverage-rule both     # rule (a)
python evals/run_retrieval_eval.py --retriever hybrid --no-coverage-rule dense    # rule (b), now the default
python evals/run_retrieval_eval.py --retriever hybrid --no-coverage-rule either   # rule (c)
```

### Comparison (every value copied from the outputs below)

Recall@3 / MRR per answerable kind; false-recall on the 6 unanswerable cases; "uncovered"
= answerable cases wrongly reported as "no coverage".

| Retriever | doc_wording (n=8) | paraphrase (n=10) | exact_term (n=4) | Overall (n=22) | False-recall | Uncovered |
|---|---|---|---|---|---|---|
| tfidf | 1.000 / 1.000 | 0.600 / 0.500 | 1.000 / 1.000 | 0.818 / 0.773 | 0.833 | 0 |
| dense | 1.000 / 1.000 | 0.900 / 0.900 | 1.000 / 1.000 | 0.955 / 0.955 | 0.333 | 0 |
| hybrid, rule (a) both | 1.000 / 1.000 | 0.900 / 0.728 | 1.000 / 1.000 | 0.955 / 0.876 | 0.833 | 0 |
| hybrid, rule (b) dense | 1.000 / 1.000 | 0.900 / 0.728 | 1.000 / 1.000 | 0.955 / 0.876 | 0.333 | 0 |
| hybrid, rule (c) either | 1.000 / 1.000 | 0.900 / 0.728 | 1.000 / 1.000 | 0.955 / 0.876 | 0.333 | 0 |

Hit rank per case where the three retrievers differ (all other answerable cases are rank
1 in every retriever; from the per-case tables below):

| Case | tfidf | dense | hybrid |
|---|---|---|---|
| pp_wfh_allowance | miss | miss | 9 |
| pp_leave_for_baby | miss | 1 | 3 |
| pp_lose_unused_vacation | 6 | 1 | 3 |
| pp_notice_for_week_off | 3 | 1 | 1 |
| pp_drink_at_client_dinner | miss | 1 | 2 |
| pp_first_week | 2 | 1 | 1 |

### Decisions (pre-committed rules applied mechanically)

1. **`DENSE_MIN_SCORE` = 0.629.** Rule: the highest value that keeps every answerable case
   above it. Lowest answerable dense top-1 = 0.629291 (`et_500_for`; next is 0.632619,
   `pp_lose_unused_vacation`), and 0.629 is the 3-decimal value strictly below it.
   Chosen on this same 28-case set, which is **not held out**. The margin is thin:
   `un_gym_membership` scores 0.630505 and `un_bereavement_days` 0.636006, so both stay
   above the threshold, and no threshold separates all six unanswerable cases from the
   answerable ones (the answerable dense min, 0.629, is below the unanswerable max, 0.636).
2. **No-coverage rule = (b), dense below `DENSE_MIN_SCORE` alone.** Rule: the lowest
   false-recall among rules that uncover zero answerable cases. All three uncover 0;
   false-recall (a) 0.833, (b) 0.333, (c) 0.333. The rule does not cover a tie, so it was
   broken toward (b): (c) additionally hides results whenever TF-IDF's top-1 is below
   `MIN_SCORE`, which happens on a paraphrase with no shared word, exactly where the dense
   channel is needed. On this set (b) and (c) give identical results.
3. **Hybrid top-k stays 3.** Rule: evaluate top-5 only if hybrid's paraphrase Recall@3
   is below dense-only's. It is not (0.900 vs 0.900), so top-5 was not evaluated.
4. **Query prefix:** exactly as the model card states, on queries only. Not tuned.

### Reading the results

- **Dense fixes paraphrase.** Paraphrase Recall@3 goes 0.600 (tfidf) → 0.900 and MRR
  0.500 → 0.900. Baby, unused vacation, notice for a week off, drink and first week all
  move to rank 1. `pp_wfh_allowance` is still missed by every retriever. Dense ranks
  `remote_work.md § 5` 9th with a score below `DENSE_MIN_SCORE`, so it is cut: dense MRR
  is 0.960 with the threshold at 0.0 (an earlier run during this phase) and 0.955 at
  0.629, a difference of exactly that rank-9 hit (1/9 ÷ 22). Hybrid ranks it 9th, outside
  the top 3.
- **Hybrid matches dense on Recall@3 but ranks worse (MRR 0.728 vs 0.900 on paraphrase).**
  Where TF-IDF ranks the wrong section, fusion pulls dense's rank-1 answer down to 2 or 3
  (baby 1 → 3, unused vacation 1 → 3, drink 1 → 2). It still lands in the 3 passages the
  model sees, which is why Recall@3 is unchanged.
- **The TF-IDF channel does not earn its place on this set.** Hybrid beats dense on
  neither paraphrase nor doc_wording (doc_wording is 1.000 for both), and exact_term is
  1.000 for all three. By the criterion "TF-IDF stays only if hybrid beats dense on
  paraphrase or doc_wording", dense-only (+ `grep_policies` for literals) would be the
  default. **The default stays hybrid by decision** (instruction for this task); `dense`
  and `tfidf` remain selectable via `POLICY_RETRIEVER`.
- **False-recall** drops from 0.833 to 0.333 under rules (b)/(c): pets, holiday, dress code
  and 401k now return "no coverage"; gym and bereavement still come back as coverage
  found, so the model's own relevance judgment (prompt rule 8) still has to catch those.

### Outputs

tfidf:

```
retriever=tfidf  k=3  cases=28  corpus_fingerprint=ebae64a2d125
MIN_SCORE=0.05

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
OVERALL      Recall@3=0.818  MRR=0.773  (n=22 answerable)   False-recall=0.833 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.600  MRR=0.500  (n=10)
exact_term   Recall@3=1.000  MRR=1.000  (n=4)
unanswerable False-recall=0.833  (n=6)
top-1 score  answerable   min=0.194  median=0.308  max=0.710
top-1 score  unanswerable min=0.000  median=0.237  max=0.345
```

dense:

```
retriever=dense  k=3  cases=28  corpus_fingerprint=ebae64a2d125
MIN_SCORE=0.05  DENSE_MIN_SCORE=0.629

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.881  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.893  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.851  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.711  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.779  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.914  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.794  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.787  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found     miss  0.639  expenses.md § 4. Travel
pp_leave_for_baby                paraphrase    found        1  0.679  parental_leave.md § 3. Leave Duration
pp_receipts_deadline             paraphrase    found        1  0.713  expenses.md § 2. Submission Window
pp_work_from_another_country     paraphrase    found        1  0.700  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        1  0.633  pto_leave.md § 3. Carryover
pp_notice_for_week_off           paraphrase    found        1  0.749  pto_leave.md § 6. Requesting Time Off
pp_drink_at_client_dinner        paraphrase    found        1  0.642  expenses.md § 4. Travel
pp_first_week                    paraphrase    found        1  0.665  onboarding_checklist.md § 2. Week 1
pp_business_class                paraphrase    found        1  0.705  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.641  pto_leave.md § 5. Part-Time Accrual
et_500_for                       exact_term    found        1  0.629  remote_work.md § 5. Equipment
et_90_day_check_in               exact_term    found        1  0.737  onboarding_checklist.md § 4. 90-Day Check-In
et_airline_lounge                exact_term    found        1  0.773  expenses.md § 5. Non-Reimbursable Items
et_compliance_training_days      exact_term    found        1  0.785  onboarding_checklist.md § 2. Week 1
un_pets_in_office                unanswerable  none         -  0.579  onboarding_checklist.md § 1. Before Day 1
un_holiday_three_days            unanswerable  none         -  0.615  pto_leave.md § 3. Carryover
un_gym_membership                unanswerable  found        -  0.631  expenses.md § 4. Travel
un_dress_code                    unanswerable  none         -  0.531  expenses.md § 4. Travel
un_401k_match                    unanswerable  none         -  0.603  expenses.md § 3. Approval Thresholds
un_bereavement_days              unanswerable  found        -  0.636  pto_leave.md § 3. Carryover
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.955  MRR=0.955  (n=22 answerable)   False-recall=0.333 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.900  MRR=0.900  (n=10)
exact_term   Recall@3=1.000  MRR=1.000  (n=4)
unanswerable False-recall=0.333  (n=6)
top-1 score  answerable   min=0.629  median=0.725  max=0.914
top-1 score  unanswerable min=0.531  median=0.609  max=0.636
dense top-1  answerable   min=0.629  median=0.725  max=0.914
dense top-1  unanswerable min=0.531  median=0.609  max=0.636
```

hybrid, rule (a) both:

```
retriever=hybrid  k=3  cases=28  corpus_fingerprint=ebae64a2d125
MIN_SCORE=0.05  DENSE_MIN_SCORE=0.629  no_coverage_rule=both  RRF_K=60  CHANNEL_DEPTH=10

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.033  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.033  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.033  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.033  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.033  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.033  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.033  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.033  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found        9  0.032  pto_leave.md § 2. Annual PTO Allowance
pp_leave_for_baby                paraphrase    found        3  0.032  pto_leave.md § 6. Requesting Time Off
pp_receipts_deadline             paraphrase    found        1  0.033  expenses.md § 2. Submission Window
pp_work_from_another_country     paraphrase    found        1  0.033  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        3  0.033  pto_leave.md § 2. Annual PTO Allowance
pp_notice_for_week_off           paraphrase    found        1  0.032  pto_leave.md § 6. Requesting Time Off
pp_drink_at_client_dinner        paraphrase    found        2  0.032  expenses.md § 2. Submission Window
pp_first_week                    paraphrase    found        1  0.033  onboarding_checklist.md § 2. Week 1
pp_business_class                paraphrase    found        1  0.033  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.033  pto_leave.md § 5. Part-Time Accrual
et_500_for                       exact_term    found        1  0.033  remote_work.md § 5. Equipment
et_90_day_check_in               exact_term    found        1  0.033  onboarding_checklist.md § 4. 90-Day Check-In
et_airline_lounge                exact_term    found        1  0.033  expenses.md § 5. Non-Reimbursable Items
et_compliance_training_days      exact_term    found        1  0.033  onboarding_checklist.md § 2. Week 1
un_pets_in_office                unanswerable  found        -  0.031  remote_work.md § 2. Standard Hybrid Schedule
un_holiday_three_days            unanswerable  found        -  0.032  pto_leave.md § 3. Carryover
un_gym_membership                unanswerable  found        -  0.033  expenses.md § 4. Travel
un_dress_code                    unanswerable  found        -  0.032  onboarding_checklist.md § 2. Week 1
un_401k_match                    unanswerable  none         -  0.016  expenses.md § 3. Approval Thresholds
un_bereavement_days              unanswerable  found        -  0.032  remote_work.md § 3. Remote Days Requiring Approval
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.955  MRR=0.876  (n=22 answerable)   False-recall=0.833 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.900  MRR=0.728  (n=10)
exact_term   Recall@3=1.000  MRR=1.000  (n=4)
unanswerable False-recall=0.833  (n=6)
top-1 score  answerable   min=0.032  median=0.033  max=0.033
top-1 score  unanswerable min=0.016  median=0.032  max=0.033
tfidf top-1  answerable   min=0.194  median=0.308  max=0.710
tfidf top-1  unanswerable min=0.161  median=0.244  max=0.345
dense top-1  answerable   min=0.629  median=0.725  max=0.914
dense top-1  unanswerable min=0.531  median=0.609  max=0.636
```

hybrid, rule (b) dense (the default):

```
retriever=hybrid  k=3  cases=28  corpus_fingerprint=ebae64a2d125
MIN_SCORE=0.05  DENSE_MIN_SCORE=0.629  no_coverage_rule=dense  RRF_K=60  CHANNEL_DEPTH=10

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.033  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.033  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.033  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.033  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.033  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.033  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.033  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.033  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found        9  0.032  pto_leave.md § 2. Annual PTO Allowance
pp_leave_for_baby                paraphrase    found        3  0.032  pto_leave.md § 6. Requesting Time Off
pp_receipts_deadline             paraphrase    found        1  0.033  expenses.md § 2. Submission Window
pp_work_from_another_country     paraphrase    found        1  0.033  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        3  0.033  pto_leave.md § 2. Annual PTO Allowance
pp_notice_for_week_off           paraphrase    found        1  0.032  pto_leave.md § 6. Requesting Time Off
pp_drink_at_client_dinner        paraphrase    found        2  0.032  expenses.md § 2. Submission Window
pp_first_week                    paraphrase    found        1  0.033  onboarding_checklist.md § 2. Week 1
pp_business_class                paraphrase    found        1  0.033  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.033  pto_leave.md § 5. Part-Time Accrual
et_500_for                       exact_term    found        1  0.033  remote_work.md § 5. Equipment
et_90_day_check_in               exact_term    found        1  0.033  onboarding_checklist.md § 4. 90-Day Check-In
et_airline_lounge                exact_term    found        1  0.033  expenses.md § 5. Non-Reimbursable Items
et_compliance_training_days      exact_term    found        1  0.033  onboarding_checklist.md § 2. Week 1
un_pets_in_office                unanswerable  none         -  0.031  remote_work.md § 2. Standard Hybrid Schedule
un_holiday_three_days            unanswerable  none         -  0.032  pto_leave.md § 3. Carryover
un_gym_membership                unanswerable  found        -  0.033  expenses.md § 4. Travel
un_dress_code                    unanswerable  none         -  0.032  onboarding_checklist.md § 2. Week 1
un_401k_match                    unanswerable  none         -  0.016  expenses.md § 3. Approval Thresholds
un_bereavement_days              unanswerable  found        -  0.032  remote_work.md § 3. Remote Days Requiring Approval
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.955  MRR=0.876  (n=22 answerable)   False-recall=0.333 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.900  MRR=0.728  (n=10)
exact_term   Recall@3=1.000  MRR=1.000  (n=4)
unanswerable False-recall=0.333  (n=6)
top-1 score  answerable   min=0.032  median=0.033  max=0.033
top-1 score  unanswerable min=0.016  median=0.032  max=0.033
tfidf top-1  answerable   min=0.194  median=0.308  max=0.710
tfidf top-1  unanswerable min=0.161  median=0.244  max=0.345
dense top-1  answerable   min=0.629  median=0.725  max=0.914
dense top-1  unanswerable min=0.531  median=0.609  max=0.636
```

hybrid, rule (c) either:

```
retriever=hybrid  k=3  cases=28  corpus_fingerprint=ebae64a2d125
MIN_SCORE=0.05  DENSE_MIN_SCORE=0.629  no_coverage_rule=either  RRF_K=60  CHANNEL_DEPTH=10

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.033  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.033  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.033  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.033  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.033  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.033  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.033  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.033  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found        9  0.032  pto_leave.md § 2. Annual PTO Allowance
pp_leave_for_baby                paraphrase    found        3  0.032  pto_leave.md § 6. Requesting Time Off
pp_receipts_deadline             paraphrase    found        1  0.033  expenses.md § 2. Submission Window
pp_work_from_another_country     paraphrase    found        1  0.033  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        3  0.033  pto_leave.md § 2. Annual PTO Allowance
pp_notice_for_week_off           paraphrase    found        1  0.032  pto_leave.md § 6. Requesting Time Off
pp_drink_at_client_dinner        paraphrase    found        2  0.032  expenses.md § 2. Submission Window
pp_first_week                    paraphrase    found        1  0.033  onboarding_checklist.md § 2. Week 1
pp_business_class                paraphrase    found        1  0.033  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.033  pto_leave.md § 5. Part-Time Accrual
et_500_for                       exact_term    found        1  0.033  remote_work.md § 5. Equipment
et_90_day_check_in               exact_term    found        1  0.033  onboarding_checklist.md § 4. 90-Day Check-In
et_airline_lounge                exact_term    found        1  0.033  expenses.md § 5. Non-Reimbursable Items
et_compliance_training_days      exact_term    found        1  0.033  onboarding_checklist.md § 2. Week 1
un_pets_in_office                unanswerable  none         -  0.031  remote_work.md § 2. Standard Hybrid Schedule
un_holiday_three_days            unanswerable  none         -  0.032  pto_leave.md § 3. Carryover
un_gym_membership                unanswerable  found        -  0.033  expenses.md § 4. Travel
un_dress_code                    unanswerable  none         -  0.032  onboarding_checklist.md § 2. Week 1
un_401k_match                    unanswerable  none         -  0.016  expenses.md § 3. Approval Thresholds
un_bereavement_days              unanswerable  found        -  0.032  remote_work.md § 3. Remote Days Requiring Approval
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.955  MRR=0.876  (n=22 answerable)   False-recall=0.333 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)
paraphrase   Recall@3=0.900  MRR=0.728  (n=10)
exact_term   Recall@3=1.000  MRR=1.000  (n=4)
unanswerable False-recall=0.333  (n=6)
top-1 score  answerable   min=0.032  median=0.033  max=0.033
top-1 score  unanswerable min=0.016  median=0.032  max=0.033
tfidf top-1  answerable   min=0.194  median=0.308  max=0.710
tfidf top-1  unanswerable min=0.161  median=0.244  max=0.345
dense top-1  answerable   min=0.629  median=0.725  max=0.914
dense top-1  unanswerable min=0.531  median=0.609  max=0.636
```

## Probe: number and negation queries (not part of the frozen set), 2026-11-27

Six extra queries whose answer hinges on a number or a negation, written after the
Phase 2 decisions to test the reasons usually given for not relying on embeddings
alone. They are **not** in `evals/retrieval_cases.yaml`, were not used for any decision
above, and are too few to be a metric.

```
python evals/probe_literals.py
```

```
QUERY                                           tfidf  dense  d-raw  d-top1 hybrid
  rank of the expected section in what each retriever returns (top 10; - = not returned).
  d-raw = dense rank with no threshold cut; d-top1 = dense top-1 score (DENSE_MIN_SCORE = 0.629).
What is the $75 limit for?                          1      -      1   0.602      1   expected: expenses.md § 4. Travel
What needs approval above $1,000?                   1      1      1   0.712      1   expected: expenses.md § 3. Approval Thresholds
What is the $100 threshold?                         1      1      1   0.673      1   expected: expenses.md § 3. Approval Thresholds
What is capped at 30 days per year?                 1      1      1   0.686      1   expected: remote_work.md § 6. International Remote Work
What is not reimbursable?                           1      1      1   0.757      1   expected: expenses.md § 5. Non-Reimbursable Items
Which expenses do not need manager approval?        1      1      1   0.777      1   expected: expenses.md § 3. Approval Thresholds
```

Hybrid coverage for the first probe under each no-coverage rule (same code, called
directly; `rule` is the only argument that changes):

```
python -c "from agent import rag; idx = rag.load_policy_index('hybrid'); print(rag.search_policies_tool_result('What is the $75 limit for?', idx, rule=RULE)['coverage'])"
rule=both   -> found  (expenses.md § 4. Travel, § 3. Approval Thresholds, § 2. Submission Window)
rule=dense  -> none
rule=either -> none
```

- **Negation:** no sign of insensitivity here. Dense ranks the right section first for
  both negated queries ("not reimbursable", "do not need manager approval").
- **Numbers:** dense *ranks* the right section first for all four amount/number queries,
  but for "What is the $75 limit for?" its top-1 score (0.602) is below
  `DENSE_MIN_SCORE` (0.629). So `dense` returns nothing, and **the default hybrid
  rule (b) reports "no coverage" for a question the handbook answers**, even though
  TF-IDF ranks the right section first. Rule (a) would have returned it. On the frozen
  set, rule (b) uncovered 0 answerable cases, which is why it was chosen. This probe is
  the first counter-example and is recorded as an open question. The current mitigation
  is outside retrieval: prompt rule 11 sends a literal from the user's question ("$75")
  to `grep_policies`, which finds the line regardless of any threshold.

## Soft coverage signal (replaces the threshold gate), 2026-11-27

**Change:** `search_policies` no longer hides results. With `dense` and `hybrid` it always
returns its top 3. `coverage` is `"weak"` when the dense top-1 is below
`DENSE_MIN_SCORE` (0.629), with the instruction "These passages scored low and may not
answer the question. Judge whether they actually answer it; before saying the handbook
does not cover the topic, confirm with grep_policies on the key concept." It is
`"found"` otherwise, and `"none"` only when no channel returns anything at all (an empty
corpus). The three hard-filter rules (a)/(b)/(c) are removed. `tfidf` mode is unchanged.

**Why:**
- **Dense scores overlap.** Answerable and unanswerable dense top-1 scores overlap
  (unanswerable 0.531–0.636, answerable from 0.629 on the frozen set), and the
  0.615–0.636 band holds both kinds.
- **The gate hid a correct answer.** On "What is the $75 limit for?" the gate hid a
  correct TF-IDF rank-1 result (see "Probe" above).

**New case:** `pf_75_limit`, kind `post_freeze`, is that probe query, **written after the
Phase 2 decisions**. It played no part in choosing `DENSE_MIN_SCORE` or any rule. It is
the only addition; no existing case changed. The set now has 29 cases, so overall numbers
cover 23 answerable cases.

**Reading the coverage numbers:**
- **False-recall** (= not "none") is now 1.000 for dense and hybrid **by construction**:
  "none" no longer fires on a real corpus. The useful signal for unanswerable questions
  is the weak/found split.

```
python evals/run_retrieval_eval.py --retriever hybrid
```

```
retriever=hybrid  k=3  cases=29  corpus_fingerprint=ebae64a2d125
MIN_SCORE=0.05  DENSE_MIN_SCORE=0.629  coverage=soft (weak below DENSE_MIN_SCORE)  RRF_K=60  CHANNEL_DEPTH=10

ID                               KIND          COVERAGE   HIT  TOP-1  TOP-1 CITATION
--------------------------------------------------------------------------------------------------------------
dw_pto_days_per_year             doc_wording   found        1  0.033  pto_leave.md § 2. Annual PTO Allowance
dw_pto_carryover                 doc_wording   found        1  0.033  pto_leave.md § 3. Carryover
dw_sick_days                     doc_wording   found        1  0.033  pto_leave.md § 4. Sick Leave
dw_office_days_per_week          doc_wording   found        1  0.033  remote_work.md § 2. Standard Hybrid Schedule
dw_travel_meal_limit             doc_wording   found        1  0.033  expenses.md § 4. Travel
dw_expense_submission_window     doc_wording   found        1  0.033  expenses.md § 2. Submission Window
dw_parental_eligibility          doc_wording   found        1  0.033  parental_leave.md § 2. Eligibility
dw_benefits_enrollment_deadline  doc_wording   found        1  0.033  onboarding_checklist.md § 3. Week 2-4
pp_wfh_allowance                 paraphrase    found        9  0.032  pto_leave.md § 2. Annual PTO Allowance
pp_leave_for_baby                paraphrase    found        3  0.032  pto_leave.md § 6. Requesting Time Off
pp_receipts_deadline             paraphrase    found        1  0.033  expenses.md § 2. Submission Window
pp_work_from_another_country     paraphrase    found        1  0.033  remote_work.md § 6. International Remote Work
pp_lose_unused_vacation          paraphrase    found        3  0.033  pto_leave.md § 2. Annual PTO Allowance
pp_notice_for_week_off           paraphrase    found        1  0.032  pto_leave.md § 6. Requesting Time Off
pp_drink_at_client_dinner        paraphrase    found        2  0.032  expenses.md § 2. Submission Window
pp_first_week                    paraphrase    found        1  0.033  onboarding_checklist.md § 2. Week 1
pp_business_class                paraphrase    found        1  0.033  expenses.md § 4. Travel
pp_part_time_vacation            paraphrase    found        1  0.033  pto_leave.md § 5. Part-Time Accrual
et_500_for                       exact_term    found        1  0.033  remote_work.md § 5. Equipment
et_90_day_check_in               exact_term    found        1  0.033  onboarding_checklist.md § 4. 90-Day Check-In
et_airline_lounge                exact_term    found        1  0.033  expenses.md § 5. Non-Reimbursable Items
et_compliance_training_days      exact_term    found        1  0.033  onboarding_checklist.md § 2. Week 1
un_pets_in_office                unanswerable  weak         -  0.031  remote_work.md § 2. Standard Hybrid Schedule
un_holiday_three_days            unanswerable  weak         -  0.032  pto_leave.md § 3. Carryover
un_gym_membership                unanswerable  found        -  0.033  expenses.md § 4. Travel
un_dress_code                    unanswerable  weak         -  0.032  onboarding_checklist.md § 2. Week 1
un_401k_match                    unanswerable  weak         -  0.016  expenses.md § 3. Approval Thresholds
un_bereavement_days              unanswerable  found        -  0.032  remote_work.md § 3. Remote Days Requiring Approval
pf_75_limit                      post_freeze   weak         1  0.033  expenses.md § 4. Travel
--------------------------------------------------------------------------------------------------------------
OVERALL      Recall@3=0.957  MRR=0.882  (n=23 answerable)   False-recall=1.000 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)   coverage found=8 weak=0 none=0
paraphrase   Recall@3=0.900  MRR=0.728  (n=10)   coverage found=10 weak=0 none=0
exact_term   Recall@3=1.000  MRR=1.000  (n=4)   coverage found=4 weak=0 none=0
post_freeze  Recall@3=1.000  MRR=1.000  (n=1)   coverage found=0 weak=1 none=0
unanswerable False-recall=1.000  (n=6)   coverage found=2 weak=4 none=0
top-1 score  answerable   min=0.032  median=0.033  max=0.033
top-1 score  unanswerable min=0.016  median=0.032  max=0.033
tfidf top-1  answerable   min=0.194  median=0.303  max=0.710
tfidf top-1  unanswerable min=0.161  median=0.244  max=0.345
dense top-1  answerable   min=0.602  median=0.713  max=0.914
dense top-1  unanswerable min=0.531  median=0.609  max=0.636
```

Coverage per kind, hybrid (from the output above):

| Kind | Recall@3 / MRR | found | weak | none |
|---|---|---|---|---|
| doc_wording (8) | 1.000 / 1.000 | 8 | 0 | 0 |
| paraphrase (10) | 0.900 / 0.728 | 10 | 0 | 0 |
| exact_term (4) | 1.000 / 1.000 | 4 | 0 | 0 |
| post_freeze (1) | 1.000 / 1.000 | 0 | 1 | 0 |
| unanswerable (6) | — | 2 (gym, bereavement) | 4 (pets, holiday, dress code, 401k) | 0 |

- **Frozen kinds unchanged.** Recall and MRR for every frozen kind are identical to the
  Phase 2 hybrid run, and no frozen answerable case comes back "weak".
- **The $75 query is now a rank-1 hit,** flagged "weak" (dense top-1 0.602). The old
  rule (b) returned nothing.
- **What "weak" catches.** It flags 4 of 6 unanswerable questions, plus the one
  post-freeze answerable query, so it does not by itself separate answerable from
  unanswerable. The model decides, and is told to confirm absence with `grep_policies`.

dense and tfidf on the same 29 cases, summary lines only:

```
python evals/run_retrieval_eval.py --retriever dense
python evals/run_retrieval_eval.py --retriever tfidf
```

```
== dense
pf_75_limit                      post_freeze   weak         1  0.602  expenses.md § 4. Travel
OVERALL      Recall@3=0.957  MRR=0.961  (n=23 answerable)   False-recall=1.000 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)   coverage found=8 weak=0 none=0
paraphrase   Recall@3=0.900  MRR=0.911  (n=10)   coverage found=10 weak=0 none=0
exact_term   Recall@3=1.000  MRR=1.000  (n=4)   coverage found=4 weak=0 none=0
post_freeze  Recall@3=1.000  MRR=1.000  (n=1)   coverage found=0 weak=1 none=0
unanswerable False-recall=1.000  (n=6)   coverage found=2 weak=4 none=0
== tfidf
pf_75_limit                      post_freeze   found        1  0.225  expenses.md § 4. Travel
OVERALL      Recall@3=0.826  MRR=0.783  (n=23 answerable)   False-recall=0.833 (n=6 unanswerable)   Uncovered answerable=0
doc_wording  Recall@3=1.000  MRR=1.000  (n=8)   coverage found=8 weak=0 none=0
paraphrase   Recall@3=0.600  MRR=0.500  (n=10)   coverage found=10 weak=0 none=0
exact_term   Recall@3=1.000  MRR=1.000  (n=4)   coverage found=4 weak=0 none=0
post_freeze  Recall@3=1.000  MRR=1.000  (n=1)   coverage found=1 weak=0 none=0
unanswerable False-recall=0.833  (n=6)   coverage found=5 weak=0 none=1
```

Dense MRR on paraphrase is 0.911 here (0.900 in Phase 2) because dense no longer cuts
results below the threshold: `pp_wfh_allowance`'s expected section is back in the ranking
at rank 9, outside the top 3.

---

## Keyword, semantic, and three ways to combine them, 2026-12-21

**Where:** GitHub Actions, `retrieval-eval.yml`, run 50913286315, commit `6176595`. No LLM.
**New:** `keyword_first` (TF-IDF, switching to dense when its top-1 is below 0.30) and `semantic_first` (dense, switching to TF-IDF when its top-1 is below 0.629), plus 26 `short_literal` queries, one per numbered handbook section.

```
python evals/run_retrieval_eval.py --retriever all
```

```
Recall@3 / MRR
                    doc_wording (8)     paraphrase (10)      exact_term (4)     post_freeze (1)  short_literal (26)        all (49)
tfidf                 1.000 / 1.000       0.600 / 0.500       1.000 / 1.000       1.000 / 1.000       1.000 / 1.000   0.918 / 0.898
dense                 1.000 / 1.000       0.900 / 0.911       1.000 / 1.000       1.000 / 1.000       0.885 / 0.831   0.918 / 0.892
hybrid                1.000 / 1.000       0.900 / 0.728       1.000 / 1.000       1.000 / 1.000       1.000 / 0.962   0.980 / 0.924
keyword_first         1.000 / 1.000       0.900 / 0.911       1.000 / 1.000       1.000 / 1.000       0.962 / 0.950   0.959 / 0.955
semantic_first        1.000 / 1.000       0.900 / 0.911       1.000 / 1.000       1.000 / 1.000       0.962 / 0.946   0.959 / 0.953
keyword_first: switched to dense on 17 of 49: better 6, same 9, worse 2
semantic_first: switched to tfidf on 13 of 49: better 4, same 9, worse 0
```

- **Neither channel is enough alone.** Each misses 4 of 49, but different ones: keywords fail on questions in the user's own words (6 of 10), semantic on short queries that quote the handbook (23 of 26).
- **Any combination is better, and this set cannot rank them.** hybrid finds 48 of 49, the other two 47. That is one query.
- **`keyword_first` needs the embedding model least.** It answered 32 of 49 without embedding the query: 20 of the 26 short queries, and 12 of the 23 others. For the same accuracy it is the cheapest and the easiest to explain.
- **It is also the most fragile.** It reaches 47 only for thresholds from 0.286 to 0.307; at 0.25 or 0.35 it drops to 45. `semantic_first` reaches 47 anywhere from 0.546 to 0.633. TF-IDF scores for right and wrong answers overlap, so a low score is a poor sign of a wrong answer. Its 2 switches for the worse are correct keyword results with low scores.
- **"WFH allowance" is still missed by all five.** Its keyword score is low enough to switch, but semantic search ranks the section 9th.

**How the tests were set up.** The 26 queries, their selection rule and the decision rule for `semantic_first` were committed (`d5b6cc0`) before it was run. `keyword_first` was added afterwards, and its threshold was picked on these same 49 cases, so its result is a best case. The 26 queries copy the handbook's words, which favors keyword search by design; the totals depend on that mix.

The default stays `hybrid`: the model reads all 3 passages, so finding the section matters more than ranking it first, and hybrid finds it most often here.
