# requirements.txt: reference context

## Purpose and role
These are the runtime dependencies installed into `/opt/harness/venv` by the `install` command in `submission.yaml`:

```
openai==3.26.1
websockets==15.0.1
```

Both pins match the organizers' custom-openai sample at 5cf736f. Test-only dependencies live in `requirements-dev.txt` (`pytest==9.2.0`), which the entry never installs.

## Contracts
- Install runs with egress limited to what the builder allows, inside the 30-minute build limit.
- `harness.py` uses only the stdlib. Adding a dependency means adding it here, then rebuilding and rechecking with `kit check` (the build stage).

## Invariants
- Keep every version pinned with `==`.
- Do not add a web-search or external-API client (fair play).
- Big packages slow the build, and the 120 s listen window starts only after the build.

## How to test
```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
```

## Open TODOs
None. If B18 is built, an IFC library would be added (it is a Could bolt).

## Source docs
- `sample_submissions/custom-openai/requirements.txt`
- `kit/README.md`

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
