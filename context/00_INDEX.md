# pele-harness: project index for coding agents

**What this is.** JJ's entry for "Agent Harness on Physical-Engineering's Last Exam" (PELE, Kaggle).
- **Organizers' repo:** google-research/ple @ 5cf736f, local copy at `/workspace/pele-comp/repos/ple`.
- **Deadline:** Jan 5, 2027 at 6:59 PM ET (official, from the Kaggle page).
- **Our target:** JJ submits on Jan 2, 2027. JJ does every registration, submission and publication himself.

**How it works.** A Python WebSocket server (`serve.py`) receives one engineering task per connection. It drives a model-agnostic tool loop (`agent_core.py`), which is wrapped by our harness logic (`harness.py`):
- phase control by time share;
- a completion gate that reopens each deliverable and inspects its content;
- a constraint register with source quotes;
- deterministic engineering checkers;
- a fresh-context critic;
- an early-artifact log;
- an L0/L1/L2 budget knob.

Graders read the files on disk, so a missing file or a broken hard limit is the main failure mode. The score per item is `s = 0.4p + 0.6 G O'` (official, `docs/rules.md`).

## Files (read the matching context file before editing)
| File | Context | One line |
|---|---|---|
| `serve.py` | `serve.py.context.md` | Thin entry point: `taskbridge.run(harness.solve)` |
| `harness.py` | `harness.py.context.md` | All PELE logic: phases, gate, constraints, checkers, critic, log, budget |
| `agent_core.py` | `agent_core.py.context.md` | The organizers' custom-openai loop and model client, plus 4 hooks: after_tools, before_finish, system_extra, put_file (default = B0 baseline) |
| `taskbridge.py` | `taskbridge.py.context.md` | The organizers' protocol library. Do not edit. |
| `submission.yaml` | `submission.yaml.context.md` | Entry spec: model, install, serve, `PELE_BUDGET_LEVEL` |
| `requirements.txt` | `requirements.txt.context.md` | `openai==3.26.1`, `websockets==15.0.1`. `requirements-dev.txt` holds pytest. |
| `LICENSE` | `LICENSE.context.md` | Apache-2.0 |
| `README.md` | `README.md.context.md` | Human overview (exempt from the tree hash) |
| `tests/` | `tests.context.md` | 25 original + hardness, atomic-write, client and integrity tests (offline); `scripts/test.sh`, `pyproject.toml` |
| `tools/canary_compare.py` | `canary_compare.py.context.md` | Offline paired canary report for reward, delivery, gate rounds and cost |
| Gemma 4 lessons | `lessons.context.md` | Rules imported from the Gemma 4 post-mortem: no exploits, no stock baseline, paired eval, hold-out |
| GitOps | `gitops.context.md` | Local commit, `scripts/gitops-push.sh`, GitHub Actions as the remote gate |
| `context/plan/PLAN.json` | `PLAN.json.context.md` | 35 bolts, dates, kill thresholds (snapshot) |
| `context/plan/EVAL_PLAN.md` | `EVAL_PLAN.md.context.md` | E1–E14 pre-registered thresholds (snapshot) |
| `context/plan/DEMO_STORY.md` | `DEMO_STORY.md.context.md` | Writeup storyboard (snapshot) |

## Call graph
```
evaluator --ws--> taskbridge._session --> harness.solve(session)
                                   └─> build_agent(): PeleAgent(agent_core.Agent)
                                         run() loop: complete() -> tools -> after_tools() hook
                                                     answer w/o tool -> before_finish() hook
                                                         -> CompletionGate.check() -> Critic.review()
                                         run_tool(): pele_* -> Harness.handle_tool, else base tools
```

## Status (Dec 3, 2026, observed)
- **Unit tests:** `scripts/test.sh` gives 957 tests (Dec 5 night, after Codex grind round 1): 957 passed, 0 xfail, 0 failed. All 25 findings in `tests/hardness/FINDINGS.md` are fixed. The original 25 all pass. CI runs them on every push (`context/gitops.context.md`).
- **Protocol tests:** the taskbridge protocol tests in `/workspace/pele-evidence/ci` give 4/4 PASS.
- **Offline smoke:** `serve.py` against `mock_eval.py` with the model unreachable returns `done` in about 40 s on a 60 s budget.
- **`kit validate`:** ok.
- **`kit check`:** with no proxy settings, it stops at the `model` settings stage. With dummy local settings (no model is reachable, no cost), `submission.yaml` passes, the `files` stage passes (33 files: key scan, LF endings, all committed), and `build` fails because Docker is not installed on this box.
- **Not measured:** no dev-set score and no cost. Both need paid runs after JJ sets the B02 budget cap.

## Working rules for agents
- **No paid model calls.** Do not run `eval/run.py` or `kit check` with a real proxy until the VM and model proxy exist (the $3,600 cap is set; spend_guard must allow the run).
- **Code rules:**
  - No task detection.
  - No reading of graders, references or `artifacts/`.
  - No writing to grader, hidden-test or `/eval` paths (`forbidden_write_reason`; see `lessons.context.md`).
  - No web or external APIs.
  - Call only `MODEL_NAME`.
  - No grader exploits or test-tampering: the harness solves tasks legitimately.
- **Hygiene:** keep `taskbridge.py` byte-identical to upstream. Keep `harness.py` importable without `openai`.
- **Context files must stay accurate.** Update the matching `*.context.md` in the same commit as the code. `context/` is part of the harness tree hash (only README/LICENSE/CHANGELOG are exempt), so freeze it with the harness on Dec 27 (B25).
- **Numbers.** Never invent numbers. Label each one official, observed, second-hand or assumed.
- **GitOps.** Commit locally, then `scripts/gitops-push.sh`. Only this repo is pushed. After the Dec 27 freeze, a pushed code change forces a full re-run and a new Writeup SHA. See `context/gitops.context.md`.
