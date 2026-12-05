# README.md: reference context

## Purpose and role
The human-facing overview of the entry: what each file does, how to run the tests, and what `kit check` needs. Its basename matches `DOCS_RE`, so editing it after the final export does not change the harness hash. That makes it the safe place for late documentation fixes; `context/` is hashed.

## Contracts
- It states the status honestly: no `artifacts/` yet, and no numbers that have not been measured.
- It links to `context/00_INDEX.md`.

## Invariants
- Never paste scores or costs without a ledger row (`/workspace/pele-evidence/ledger.csv`).
- No secrets.

## Open TODOs
After B26/B29, add the reproduction commands (`eval/run.py`), the measured results with ledger references, and the Writeup link (JJ publishes it).

## Source docs
- `kit/README.md` ("What you submit")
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
