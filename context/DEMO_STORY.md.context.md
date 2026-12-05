# DEMO_STORY.md: reference context

## Purpose and role
The storyboard for the Kaggle Writeup, which serves as the "demo" because PELE needs no video.
- **Source:** `/workspace/hackathon-harness/runs/pele/DEMO_STORY.md`.
- **Copy:** `context/plan/DEMO_STORY.md`.
- **Audience:** an ML researcher with no engineering background (official rubric criterion 5).
- **Length:** about 4 minutes of reading.

## Beats
1. **Hook (10 s).** "Seventy-three steps, no handoff": the template trajectory that did real work and exported no file. Source: the organizers' public foundation-strategy trajectory (second-hand).
2. **Problem (30 s).**
   - The score formula `s = 0.4p + 0.6 G O'` (official).
   - The template baseline is 0.4912 over 29 tasks, with 13 of 29 tasks at or below 0.4 and four zeros (second-hand, from the organizers' artifacts).
   - This beat uses Fig 3.
3. **Demo (60 s).**
   - The circuit B-01 walkthrough, from `/workspace/pele-evidence/tools/lv_b01_check.py`:
     - 3.9218 V at 1.885%;
     - 4.633% cumulative against the 5% limit;
     - 5.562% at 20 A.
   - These are computed by our script from the public submission (Fig 4). The `pele_check voltage_drop_1ph` checker implements the same two-wire formula.
   - Our own trajectory is TBD: it needs a paid run.
4. **Harness (45 s).** Fig 1 shows the phase controller, the gate, the constraint register and the verifier. This is the code in `harness.py`.
5. **Result (60 s).** Ablation, cross-model and Fig 2 score-vs-cost. All TBD: they need paid runs, and every number must trace to a ledger row.
6. **Close (15 s).** Limitations, the SHA and repo link (JJ's step), and how to reproduce.

## Invariants
- No invented numbers. Placeholders stay as `[TBD]` until the numbers lock (E13).
- Fallback if results are thin by Jan 1: keep beats 1–3 and report beats 4–5 as measured so far.

## Open TODOs
- Beat 3: our trajectory.
- Beat 5: all numbers.

## Source docs
- `/workspace/pele-evidence/WRITEUP_KAGGLE.md`
- `/workspace/pele-evidence/figures/`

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
