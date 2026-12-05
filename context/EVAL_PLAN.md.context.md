# EVAL_PLAN.md: reference context

## Purpose and role
The pre-registered evaluation plan, written Dec 2, 2026, before any of our own runs.
- **Source:** `/workspace/hackathon-harness/runs/pele/EVAL_PLAN.md`.
- **Copy:** `context/plan/EVAL_PLAN.md`.

Each row is `id | metric | method | pass_threshold | run_by | evidence_format`. Thresholds are ours unless marked official. Nothing in it is a measured result.

| id | Metric | Threshold |
|---|---|---|
| E1 | R1 tasks that end with no exported file | max 0. The template had 2 of 29 (second-hand, the organizers' artifacts). |
| E2 | Milestone canary vs the B0 canary (same 10 tasks) | min gain 0.03 (assumed margin) |
| E3 | R1 dev mean over 29 tasks vs the template composite | min 0.4912 (template composite of 2 run labels) |
| E4 | Unchanged HTTP 400 resends per full pass | max 0 |
| E5 | Seconds from cancel to `done` in the mock cancel test | max 10 (the official grace) |
| E6 | Fresh-clone repro: mean delta over 3 to 5 dev tasks | max 0.10. The task band is 0.15 (assumed). |
| E7 | Model families run on all 29 tasks with one frozen tree | min 2 |
| E8 | Budget levels on 29 tasks, for the score-vs-cost curve | min 3 (L0, L1, L2) |
| E9 | Writeup words, including captions, figure titles and alt text | max 1950 internal (official limit 2000, captions counted as a precaution) |
| E10 | Script-regenerated figures | 3 figures + 1 cover |
| E11 | `kit check` + `kit artifacts` exit code on the frozen tag | max 0 |
| E12 | `artifacts/` size | max 512 MiB. The official limits are 512 MiB and 10,000 files. |
| E13 | `[TBD]` placeholders in WRITEUP_KAGGLE.md at the numbers lock | max 0 |
| E14 | Spend vs cap | max 80% before the cut list applies |

**Cut rule.** If R1 shows both MEP routing tasks still at 0 and the rest of the mean up by less than 0.03 over B0, cut B18 on Dec 21.

**Not evaluated.** The hidden-set score, a PE review, and Stage 2 cost.

## How the code relates
- **E1:** `CompletionGate` and `ArtifactLog` target it.
- **E4:** `agent_core.complete()`/`remedy()` target it.
- **E5:** taskbridge cancel handling, measured with `/workspace/pele-evidence/ci/run_protocol_tests.sh`. The `async_wait` mode returned `done` 2.0 s after cancel (observed Dec 3, mock only).
- **E8:** `PELE_BUDGET_LEVEL`.
- **E11:** blocked here; there is no Docker on the box.

## Invariants
- The `hh verify plan` header check reads the first `pass_threshold` occurrence, which is why the intro line contains an example number.
- Do not change a threshold after seeing results. If one changes, record it as a deviation.

## How to test
`hh verify plan` (passed Dec 2).

## Open TODOs
All of E1–E14 are unmeasured. Most need paid runs after B02.

## Source docs
- `docs/rules.md` (scoring)
- `docs/artifacts.md`
- `/workspace/pele-evidence/WRITEUP_KAGGLE.md`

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
