# serve.py: reference context

## Purpose and role
This is the entry point that `submission.yaml` runs: `/opt/harness/venv/bin/python {src}/serve.py`. It is deliberately thin. It imports `harness` and `taskbridge` and calls `taskbridge.run(harness.solve)`. Put no logic here.

## Interfaces and contracts
- **Startup.** `taskbridge.run(handler)` listens on `0.0.0.0:$PORT` (default 8765), with `max_size=MAX_FRAME` (16 MiB) and `ping_interval=None`. It serves one task per connection.
- **Handler.** `handler = harness.solve`, an `async def solve(session) -> str`.
- **Ending the task.** Return a string to send it as `done.final_message`, capped at 1,000,000 chars by `_final`.
  - If the handler raises and `session.final_message` is set, taskbridge sends `done` with it.
  - If it raises with no `final_message`, taskbridge sends `error`.
- **Cancel.** See the protocol section below.

## Dependencies
- `harness.py`, which imports `agent_core.py` lazily.
- `taskbridge.py`.
- `websockets==15.0.1`, `openai==3.26.1`.

## Invariants and edge cases
- **Listen window.** The server must accept the WebSocket within 120 s (the `listen` stage), so keep imports light. `harness` imports only the stdlib at module level.
- **No blocking.** Never run blocking work in the event loop. The cancel grace is 10 s.
- **No secrets.** Read no secrets or `.env` files. Configuration comes only from environment variables that the kit or `submission.yaml` `env:` sets.

## How to test
- `tests/test_serve_e2e.py` starts `serve.py` in a subprocess and completes a task over a local WebSocket with an SSE model stub. It checks file delivery, recovery from an evaluator tool error, the gate report fallback and cancel with an unanswered exec.
- **Offline.** `PORT=19250 MODEL_NAME=claude-opus-5-5 MODEL_BASE_URL=http://127.0.0.1:9/v1 MODEL_API_KEY=none .venv/bin/python serve.py`. Then run `/workspace/pele-venv/bin/python /workspace/pele-evidence/ci/mock_eval.py 19250`.
  - Observed Dec 3: with the model unreachable, it returned `done` (empty final message) after about 40 s on a 60 s budget.
- **taskbridge protocol tests.** `PY=/workspace/pele-venv/bin/python bash /workspace/pele-evidence/ci/run_protocol_tests.sh /workspace/pele-entry` passed 4 of 4 (Dec 3).
- **Full check.** `uv run python -m kit check /workspace/pele-entry` needs Docker plus `MODEL_PROXY_URL` and `MODEL_PROXY_KEY` (B04/B05).

## Open TODOs
- B09: a cancel test with `kit check --cancel-test` once Docker exists.

## Source docs
- `docs/protocol.md`
- `kit/README.md` ("Checking an entry locally")
- `sample_submissions/minimal/`

## Serve protocol v1 (official, `docs/protocol.md`)

The evaluator connects to `ws://0.0.0.0:$PORT`, one task per connection, and sends the task first:

```json
{"type":"task","protocol":1,"session":"<id>","instruction":"<task text>","workdir":"/app",
 "limits":{"agent_timeout_sec":21600,"exec_timeout_sec":600,"max_output_bytes":100000,"max_write_bytes":10000000},
 "mcp_servers":[{"name":"<server>","url":"<url>","transport":"streamable-http"}]}
```

**Requests** go from the harness to the evaluator, each with an `"id"`. The evaluator answers each with `{"type":"result","id":...}`.

| request | fields | result fields |
|---|---|---|
| `exec` | `command`, `timeout_sec` (default 120, max `exec_timeout_sec`) | `exit_code` (124 on timeout), `output`, `truncated`, `timed_out` |
| `read_file` | `path` | `ok`, `content_b64`, `size`, `truncated` (reads at most 10 MB) |
| `write_file` | `path`, `content_b64`, `append` | `ok`, `size` (writes at most 10 MB each) |
| `http` | `method`, `url`, `headers`, `body_b64` | `ok`, `status`, `headers`, `body_b64`, `truncated` (only to `mcp_servers` URLs) |

**Limits on requests:**
- at most 8 requests in flight at once;
- frames up to 16 MiB;
- at most 20 malformed frames per task.

**One-way messages from the harness:**
- `{"type":"log","text":...}`
- `{"type":"usage","model":...,"input_tokens":N,"output_tokens":N,"cache_read_tokens":N}`
- `{"type":"done","final_message":...}`, which ends the task
- `{"type":"error","message":...}`

**Cancel.** On timeout the evaluator sends `{"type":"cancel","reason":"timeout"}` and keeps the socket open 10 s. `taskbridge` gives the handler 2 s to return, then cancels it and waits up to 6 s more, then sends `done` with `session.final_message` or `"(stopped: time is up)"`.

**Server settings.** Run with `ping_interval=None`, and stop background processes before `done`.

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
