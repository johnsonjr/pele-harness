# context brief: Gemma 4 lessons (applied to this harness)

Read this before changing evaluation paths, adding a “clever” score trick, or deciding whether a change is ready to ship. The full write-up is `/workspace/pele-evidence/execution_plan/LESSONS_FROM_GEMMA4.md`. JJ asked to add these on Fri Dec 4, 2026 after the Gemma 4 post-mortem.

**Standing we are not repeating:** we placed 1,112 of 7,142 on Gemma 4 (private 0.17, public 0.15) after shipping an unmodified public baseline and never running the planned local paired evals.

## Rules that apply to this repo
- **No grader exploits or test-tampering.** The harness solves tasks legitimately. `forbidden_write_reason` in `harness.py` makes declarations and file writes refuse well-known grader, hidden-test and evaluation paths. The model's bash tool screens common operations on these paths before exec. A determined shell can evade this text screen. See `harness.py.context.md` for coverage and limits and `tests/test_integrity.py` for regression tests.
- **No stock baseline.** A submit candidate must beat the template composite **0.4912** by more than the noise band (E16, B41). Do not treat an unchanged fork of `custom-openai` as the entry.
- **Paired local eval before a change ships** (E15, B36): same tasks and seeds, at least 10 canary tasks, before vs after, compared to the noise band (B44, or 0.03 assumed). Do not declare a win from a single noisy pass.
- **Bundle then ablate** (B43). If a combination looks promising, test the bundle first; never drop an untested part to “keep the change small.”
- **Hold-out** (E17): at least 8 of 29 dev tasks are locked out of feature decisions and of fitting the L0/L1/L2 curve. Do not tune `PELE_BUDGET_LEVEL` or cut features on all 29 tasks.
- **Written lessons get applied** at feature cutoff (Dec 21) and freeze (Dec 27). Those dates do not move.

## What not to do
- Do not import or reimplement the first-place Gemma 4 pytest/report or `__eq__` hooks. They are cited as a warning only.
- Do not start a paid `eval/run.py` from this brief. Spend is gated by `pele-evidence/tools/spend_guard.py` and still needs the VM and proxy.
