# taskbridge.py: reference context

## Purpose and role
This is the organizers' protocol library, Apache-2.0, copied unmodified from google-research/ple @ 5cf736f. **Do not edit it.** Upstream fixes should be re-copied whole. It owns the WebSocket, the request/result matching, chunked writes, cancel handling and the MCP client.

## Interfaces and contracts
- **Entry points.** `run(handler, port=None)` and `async serve_forever(handler, port=None)`. Both listen on `$PORT` or 8765.
- **`Session` attributes.**
  - `instruction`, `workdir`, `limits`, `mcp_servers`;
  - `deadline`, from `agent_timeout_sec`;
  - `final_message`;
  - `cancelled` (an `asyncio.Event`).
- **`Session` methods.**
  - `time_left()` returns seconds, or `None`.
  - `send(msg)`.
  - `request(kind, **fields)` drops `None` fields. It raises `Cancelled` and raises `TaskError` over `MAX_FRAME`.
  - `exec(command, timeout_sec=120)`. Timeouts are clamped to 1..600, and it raises `TaskError` on `ok: false`.
  - `read_file(path) -> bytes` raises when the file is truncated (over 10 MB). `read_result(path)` returns the raw result dict.
  - `write_file(path, data, append=False) -> size` writes in `WRITE_CHUNK` = 4 MiB parts.
  - `http(...)` reaches only the task's MCP servers.
  - `log(text)` sends at most 20,000 chars.
  - `usage(model, input_tokens, output_tokens, cache_read_tokens)`.
- **Other exports.**
  - Exceptions: `Cancelled`, `TaskError`, `MCPError`.
  - Classes: `MCPClient` (streamable-http JSON-RPC, `rpc`, `list_tools`) and `Relay`.
  - Helpers: `positive_int`, `time_share`, `run_process`, `mcp_allows`.
  - Constants: `MAX_FRAME` = 16 MiB, `MAX_WRITE_BYTES` = `MAX_HTTP_BYTES` = 10,000,000, `MAX_TIMEOUT_SEC` = 600, `MAX_FINAL_CHARS` = 1,000,000.
- **`_session` lifecycle.**
  1. The first frame must be a `task` with a string `instruction`; otherwise taskbridge sends `error`.
  2. It runs the handler and a reader concurrently.
  3. When the handler finishes, it sends `done` or `error` as described in `serve.py.context.md`.
  4. On cancel or socket close, it waits 2 s, cancels the handler, waits up to 6 s more, then sends `done`.

## Dependencies
`websockets==15.0.1` (pinned to match the sample).

## Invariants
- Up to 8 requests in flight. `exec` and `read` calls are issued sequentially by our gate, so it stays far under that limit.
- Frames that are not JSON objects are skipped and logged to stderr.

## How to test
- `/workspace/pele-evidence/ci/run_protocol_tests.sh` runs four modes: `raise_no_summary` → `error`, `raise_with_summary` → `done`, `async_wait` cancel → `done` about 2 s after cancel, and `blocking_loop`, which is expected to miss the grace.

## Open TODOs
None. It tracks upstream.

## Source docs
- `docs/protocol.md`
- `/workspace/pele-comp/repos/ple/kit/protocol.py` (the evaluator side)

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
