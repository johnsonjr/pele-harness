# EVAL_PLAN (pre-registered Dec 2, 2026, before any of our own runs)
Thresholds are written as `pass_threshold: 0.03`-style numbers (the harness verifier reads them). Every threshold below is OUR pre-registered bar unless marked (official). Estimates and bands are assumed; nothing here is a measured result. Evidence goes to pele-evidence/ledger.csv (+ results.json per run). An evaluator that is not the builder runs each eval.

| id | metric | method | threshold (stated as pass_threshold: N) | run_by | evidence_format |
|---|---|---|---|---|---|
| E1 | Tasks ending with no exported file in the R1 full dev pass | Count tasks whose artifacts folder has 0 files after `eval/run.py` (template: 2 of 29) | pass_threshold: 0 (max allowed) | evaluator | results.json + failure table |
| E2 | Milestone canary mean vs B0 canary mean (same 10 tasks, model, judge, budget) | Run unmodified B0, then the Dec 18 build | pass_threshold: 0.03 (minimum gain; assumed margin) | evaluator | two ledger rows with the same tasks_revision |
| E3 | R1 dev mean over 29 tasks vs the organizers' template composite | Mean of 29 task rewards, our judge named | pass_threshold: 0.4912 (minimum; template composite of 2 run labels) | evaluator | results.json, ledger row |
| E4 | Unchanged HTTP 400 resends per full pass | Count in proxy log | pass_threshold: 0 (max allowed) | platform tester | proxy log excerpt |
| E5 | Seconds from cancel to done in the mock-evaluator cancel test | ci/run_protocol_tests.sh | pass_threshold: 10 (max seconds; official grace) | breaker | CI log |
| E6 | Fresh-clone repro: mean delta over 3 to 5 random dev tasks | tools/repro_compare.py, band assumed (organizers publish none) | pass_threshold: 0.10 (max abs mean delta); task band 0.15 | breaker | repro_compare.py RESULT PASS |
| E7 | Model families run on all 29 dev tasks with one frozen harness tree | Compare harness tree hash in both results.json | pass_threshold: 2 (minimum; rubric criterion 3) | evaluator | two results.json |
| E8 | Budget levels on the full 29 tasks for the score-vs-cost curve | L0, L1, L2 on the cheap model | pass_threshold: 3 (minimum; rubric criterion 4) | evaluator | 3 ledger rows with usd |
| E9 | Writeup words, including headings, captions, figure titles and alt text | tools/make_kaggle_copy.py (wc -w of the paste body). Precaution, until organizers confirm: captions, figure titles and alt text count toward the official 2,000-word cap | pass_threshold: 1950 (max internal bar; official limit 2000 including captions) | judge_sim | script output |
| E10 | Required Writeup figures present and script-regenerated | Three figures + cover rebuilt from ledger with no manual edit | pass_threshold: 3 (figures, plus 1 cover) | judge_sim | figure scripts exit 0 |
| E11 | kit check and kit artifacts on the frozen tag | `uv run python -m kit check` and `kit artifacts` | pass_threshold: 0 (max exit code) | breaker | terminal logs |
| E12 | Artifacts size and count (official: at most 512 MiB and 10,000 files) | du and find on artifacts/ | pass_threshold: 512 (max MiB) | auditor | du output |
| E13 | Placeholders left in WRITEUP_KAGGLE.md at the numbers lock | grep [TBD] | pass_threshold: 0 (max allowed) | judge_sim | grep output |
| E14 | Spend vs cap at each gate | ledger usd sum / cap | pass_threshold: 80 (max percent before cut list applies) | orchestrator | ledger |

## Pre-registered cut rule
If R1 shows both MEP routing tasks still at 0 and the rest of the mean is not up by at least 0.03 over B0, cut B18 (MEP pack) at the Dec 21 feature cutoff.

## Not evaluated here
Hidden-set score (no feedback before the deadline), PE review of the walkthrough (B03 default is solo), and Stage 2 cost on the organizers' proxy.

## Open official questions (Dec 4)

Still unresolved by the organizers (`pele-comp/RULES_CHECK_2026-12-04.md`):

1. **Do figure captions count toward the 2,000-word Writeup limit?** Precaution until they say otherwise: the total word count including captions, figure titles and alt text must stay at or under 2,000. E9's internal bar stays 1,950.
2. **Does an edit or re-submit reset the Stage 2 tie-break timestamp?** Until they say otherwise, submit the final Writeup once.

The Stage 2 model list is closed: 11 official `google-cloud` models, including `google-cloud/claude-opus-5-5`. The leftover Overview sentence that says "8 official" is stale. Sources: the same rules check, upstream `docs/models.md` at 5cf736f, and Kaggle Staff discussion 761330.
