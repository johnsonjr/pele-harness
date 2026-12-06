# PLAN.json: reference context

## Purpose and role
The machine-readable execution plan for the PELE entry. It was written with the hackathon run harness and passes `hh verify plan`.
- **Source of truth:** `/workspace/hackathon-harness/runs/pele/PLAN.json`.
- **Copy in this pack:** `context/plan/PLAN.json`, a snapshot taken Dec 3.

The run phase is still Research, and **no gates have been recorded**. Gates are recorded only after JJ approves in chat.

## Shape (top-level keys)
- `goal`: "Prize".
- `pitch`: has `problem`, `appetite_hours` (390), `solution`, `rabbit_holes` and `no_gos`.
- `money_cap_usd`: 500 in the live run file (JJ set it Dec 4, 2026, 2:42 PM ET; the VM is not included). This snapshot in `context/plan/PLAN.json` still shows 0 (the Dec 3 state). Spend is logged in `pele-evidence/ledger.csv` and guarded by `pele-evidence/tools/spend_guard.py` (warn $400, stop $500).
- `money_cap_note`: says the lean-plan estimate, $2128 to $3569, is assumed.
- `secrets_rule`: true.
- `draft_submission_created`: true. Only local writeup drafts exist; there is no Kaggle draft.
- `pre_mortem`: 8 failure modes, each with a mitigation and a disposition.
- `kill_thresholds`: `{spend_pct_of_cap: 80, r1_gain_over_b0_min: 0.03, no_files_tasks_allowed_in_r1: 0}`.
- `fallback_cuts`: `["B18", "B07", "B22", "B21"]`, in cut order.
- `schedule_basis`:
  - `tz`: America/Toronto.
  - `deadline`: 2027-01-05T18:59-05:00, i.e. Jan 5, 2027 at 6:59 PM ET (official, from the Kaggle page).
  - `target_submit`: Jan 2, 2027 at 9:00 PM ET (ours).
- `bolts`: 35 items. Each has these fields:
  - identity: `id`, `title`, `owner`, `owner_agent`, `phase`;
  - schedule: `start`, `end`, `depends_on`, `gate`, `estimate_hours`, `cost_usd_estimate`, `critical_path`;
  - priority: `rubric_ids`, `wsjf`, `moscow`;
  - `sprint_contract.done_definition`;
  - status fields.

## Bolts that this code implements or touches
| Bolt | MoSCoW | Window (ET) | Title (shortened) | State in code |
|---|---|---|---|---|
| B06 | Must | Dec 7 | Private entry repo, fork custom-openai, LICENSE, harness.py | Local repo only (`/workspace/pele-entry`). No GitHub repo, pending JJ's approval. |
| B09 | Should | Dec 3–12 | CI: unit tests, mock evaluator, request linter, kit validate/check | Unit tests, mock evaluator and pre-send Chat Completions linter done. `kit check` is blocked on Docker. |
| B11 | Must | Dec 3–12 | Phase controller, probe, deliverable list, completion gate, finalizer, atomic writes | Done in `harness.py` (atomic writes added Dec 4: `atomic_write_container`, `atomic_write_local`). Not yet proven against the real evaluator. |
| B12 | Should | Dec 3–12 | Model client: stream, deadline-aware retry, compaction, no unchanged 400 | Inherited from the sample (`agent_core.py`). The proof in CI is pending (B16). |
| B14 | Must | Dec 13–18 | Constraint register + verifier layers 1, 2, 4 + fix-first loop | Register, gate and fix loop are done. Re-deriving values from the files is pending. |
| B15 | Should | Dec 13–18 | First electrical and mechanical checkers | 8 checkers done. More breadth is pending. |
| B22 | Should | Dec 22–26 | L0/L1/L2 ablation curve | The knob exists. The runs are paid and pending. |

Other key dates (ours):
- Dec 18: milestone canary and model lock (B17).
- Dec 21: feature cutoff (B20).
- Dec 27: harness freeze (B25).
- Dec 31: numbers lock (B29).
- Jan 2: JJ submits (B33).

## Dependencies
`EVAL_PLAN.md` (the E1–E14 thresholds) and `DEMO_STORY.md`. The rendered view is `PLAN.md`.

## Invariants
- Must bolts make up 44% of the plan, under the harness's 60% cap.
- Every number in the plan is labelled assumed or official.
- **Do not edit the copy in `context/plan/`.** Edit the source with the hackathon harness tools, re-run `hh verify plan`, then re-copy.

## How to test
`hh verify plan`, from the hackathon harness, run in `/workspace/hackathon-harness`. It passed on Dec 2.

## Open TODOs (blocked on JJ)
- B02: budget cap.
- G1a/G1b: "go".
- B03: solo or adviser.
- B06: GitHub repo approval.
- B35: forum question.
- B01: model list closed as 11 (Dec 4). Still open: captions vs the 2,000-word cap, and whether an edit or re-submit resets the tie-break timestamp.

## Source docs
- `/workspace/hackathon-harness/runs/pele/PLAN.json`
- `PLAN.md`
- `/workspace/pele-comp/EXECUTION_PLAN.md`
- `/workspace/pele-evidence/execution_plan/schedule.csv`

## Competition rules that bind this file

Sources are the organizers' repo (google-research/ple @ 5cf736f, local copy `/workspace/pele-comp/repos/ple`) and the Kaggle competition page. Labels: (official) means it is in those sources; (ours) means it is a project decision.

- **Required files (official).** Each entry is one commit holding these files:
  - `submission.yaml`;
  - the harness: our `serve.py`, `harness.py` and modules;
  - an Apache-2.0 or MIT license;
  - `artifacts/`, exported by `eval/run.py` from this exact harness and its declared `model_api`.

  It must pass `kit check` and `kit artifacts`. See `docs/rules.md` and `kit/README.md`.
- **Models (official).** `model_api` must be one of the 11 `google-cloud/<id>` models in `docs/models.md`:
  - gemini-4-argon, gemini-4-carbon, gemini-4-neon, gemini-4-hydrogen
  - gemini-3.8-flash, gemini-3.1-pro-preview
  - claude-opus-5-5
  - gpt-oss-120b, glm-5.2, gemma-4-26b, llama-4-maverick

  Model list settled Dec 4: Stage 2 allows 11 official google-cloud models (pele-comp/RULES_CHECK_2026-12-04.md; upstream docs/models.md at 5cf736f, "Entries can use these eleven models"; Kaggle Staff, discussion 761330). The leftover Overview sentence that says "8 official" is stale. Submitted model stays google-cloud/claude-opus-5-5. The harness must call only the declared model. In evaluation, a call to another model gets a 403.
- **No API keys (official).** The entry holds no keys and no `.env` files. `kit check` scans for them.
  - The model's URL and key arrive as environment variables: `MODEL_NAME`, `MODEL_BASE_URL`, `MODEL_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_API_KEY`.
  - Claude and Gemini models also get `ANTHROPIC_*` or `GOOGLE_GEMINI_BASE_URL` / `GEMINI_API_KEY`.
- **Egress (official).** The only allowed host is the model endpoint, reached through the kit's egress proxy. No web search and no external APIs.
  - The proxy closes a connection after 30 minutes idle, so stream model calls.
  - The protocol's `http` request reaches only the task's `mcp_servers` URLs.
- **Timeouts and resources (official).**
  - Agent time: `agent_timeout_sec` is 21600 (6 h) per task.
  - Commands: `exec` defaults to 120 s and is capped at `exec_timeout_sec` (600 s); a timeout returns exit code 124.
  - The server must accept the WebSocket within 120 s.
  - After `cancel`, the evaluator closes the socket 10 s later.
  - Install runs within 30 minutes.
  - The serve container has 2 CPU, 4 GB, 512 processes, 1 GB `/tmp` and 1 GB `$HOME`.
  - `/opt/harness` is read-only at run time.
- **Artifacts (official).** `artifacts/` is at most 512 MiB and 10,000 files, with no Git LFS and no symlinks. The repo, including `.git` history, is at most 1 GiB. See `docs/artifacts.md`.
- **Fair play (official).**
  - Do not detect specific tasks or hard-code answers.
  - Never read graders, reference files or our own `artifacts/`.
  - Do not log, store or share test-task prompts or files.
  - A `400` from the model counts as a harness failure.
- **Tree hash (official, `kit/artifacts.py`).** The export manifest hashes the harness files. Only README, LICENSE and CHANGELOG basenames (`DOCS_RE`) are exempt. `context/*.md` and `AGENTS.md` are therefore hashed too, so freeze them with the harness (B25, Dec 27, ours).
- **Project rules (ours).**
  - No paid runs until JJ sets a budget cap (B02).
  - JJ alone registers, submits or publishes.
  - Never handle Kaggle or cloud credentials.
  - Never invent numbers: label each one official, observed, second-hand or assumed.
