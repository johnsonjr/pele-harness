# submission.yaml: reference context

## Purpose and role
This is the entry spec that the kit reads. It is read by `kit/spec.py` and is at most 16 KiB. Current content:

```yaml
name: pele-harness
model_api: google-cloud/claude-opus-5-5
install: >-
  uv venv --python 3.12 /opt/harness/venv
  && uv pip install --python /opt/harness/venv/bin/python -r {src}/requirements.txt
serve: /opt/harness/venv/bin/python {src}/serve.py
env:
  PELE_BUDGET_LEVEL: "L1"
```

The file also carries the Google LLC Apache header kept from the sample, and comments.

## Interfaces and contracts (official, `kit/spec.py`)
- **Allowed keys:** `name`, `model_api`, `model_base_url`, `install`, `serve`, `env`. Any other key fails. `secrets` and `egress` are removed keys and fail with an explanation.
- **`name`:** matches `[a-z0-9][a-z0-9-]{1,38}`. The kit's message says it must start with a letter.
- **Placeholders.** `install` may use `{src}`. `serve` and `env` may use `{src}` and `{port}`. `${...}` is left for the shell to expand.
- **`env` rules.**
  - Keys match `[A-Z_][A-Z0-9_]{0,63}`.
  - Values are quoted strings on one line, with no `${...}` and never an API key.
  - Reserved names are rejected: `PORT`, `HOME`, `USER`, the proxy variables, and every model variable (`models.ENV_NAMES`).
- **`model_api` cannot come from an env var.** The YAML is static and the kit expands no variables in it. To switch models, edit the line. The code needs no change, because it reads `MODEL_NAME`, `MODEL_BASE_URL` and `MODEL_API_KEY`, which the kit injects.
- **`model_api` must match the model the harness calls** (`docs/rules.md`).

## Dependencies
- `requirements.txt` (install).
- `serve.py` (serve).
- `harness.py` reads `PELE_BUDGET_LEVEL`.

## Invariants and edge cases
- Install must finish in under 30 minutes. `/opt/harness` is at most 2 GiB packed and 8 GiB unpacked.
- Keep the files that `install` and `serve` run on LF line endings.
- The choice of model is provisional: the 8-vs-11 list question is open (B01), and the model lock is due Dec 18 (B17).

## How to test
- `cd /workspace/pele-comp/repos/ple && UV_PROJECT_ENVIRONMENT=/workspace/pele-venv-kit uv run python -m kit validate /workspace/pele-entry`.
  - Observed Dec 3: `ok: pele-harness, google-cloud/claude-opus-5-5 (Claude Opus 5.5); egress none`.

## Open TODOs
- B17: lock the model.
- Reconsider `COMPACT_AT_TOKENS` once the context window is known. It is not set here, so the code default of 150000 applies.

## Source docs
- `kit/spec.py`
- `kit/README.md` (the `submission.yaml` table)
- `docs/models.md`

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
