# agent_core.py: reference context

## Purpose and role
This is the organizers' Apache-2.0 `custom-openai` sample `serve.py` from google-research/ple @ 5cf736f, renamed. It is our model client and base tool loop, the B0 baseline. Our changes are kept small:

1. The module docstring notes the change.
2. In `Agent.__init__`, a `self.system_extra = ""` field. Its text is appended to `SYSTEM` in `run()`.
3. `async after_tools() -> str | None`, called after each round of tool results. Its text is appended to the last tool message, after `[N minutes left]`.
4. `async before_finish(answer) -> str | None`, called when the model answers with visible text and no tool call. A returned string is appended as a user message and the loop continues.
5. The `__main__` block was removed; `serve.py` is the entry point now.
6. The harness overrides `complete_work(head)` and `work_reserve()` to give P5 a tool-capable turn after a slow reply or compaction. The base agent defaults to its usual summary reserve.

`put_file(path, data, append)` is used by `write_file` and `edit_file`. Its default is `session.write_file`. `Agent.stream()` applies the B09 request linter before the Chat Completions SDK call.

## Interfaces and contracts (unchanged sample behavior)
- **Environment.**
  - Reads `MODEL_NAME` and `MODEL_BASE_URL`, and `MODEL_API_KEY` (or `"none"`).
  - Optional knobs: `MAX_OUTPUT_TOKENS` (default 32000), `COMPACT_AT_TOKENS` (150000) and `REASONING_EFFORT`. `REASONING_EFFORT` defaults to `max` for claude, glm, gpt-6 and deepseek-v4, and to `high` otherwise.
- **Client.** `openai.AsyncOpenAI(max_retries=0, timeout=900)`. It uses Chat Completions, or the Responses API for gpt-6 or when the endpoint asks for it.
- **Request lint.** With lint enabled, Chat Completions attempts go through `harness.lint_chat_messages()` before cache marking and `harness.lint_chat_parameters()` and `harness.check_chat_request()` afterward. This covers retries, compaction, the fresh critic and final summaries. Parameter lint compares the wire model with `MODEL` (loaded from `MODEL_NAME` at startup) and checks for `temperature`, `top_p`, `top_k` and `budget_tokens`. Repair mode restores the declared model and removes those fields on the request copy, including when a separate validation warning preserves the original history. The session logs the repairs together. Strict mode logs and raises `RequestLintError` before the SDK call for a mismatch or forbidden field. The Responses API uses its own request format.
- **Tools.** `bash`, `read_file`, `write_file` and `edit_file`. MCP tools are added directly when they fit in 40,000 chars of JSON and the total stays at most 128 tools. Otherwise the model gets `mcp_find` and `mcp_call`.
- **Tool argument decoding (R2-3).** The reply collector accepts object arguments as well as JSON text. The loop uses `harness.parse_tool_arguments` to decode them and stores strict JSON in the assistant history. Malformed calls get `{}` in history and a retry instruction as their tool result, including when JSON parsing exceeds the recursion limit.
- **`Agent.complete(tool_choice="auto", reserve=None, head=None) -> Reply`.**
  - It streams the reply.
  - It retries 408, 409, 429, 5xx and connection errors with waits of (5, 15, 30, 60, 120) s, while time remains.
  - On a 400 it calls `remedy()`, which changes the request (Responses API, `max_tokens`, dropping the effort setting, shrinking output, or learning the context size) before any retry. **An unchanged 400 is never resent.**
  - It raises `OutOfTime` or `CutOff` near the deadline.
- **Usage reporting.** `record()` and `report()` send `usage` with `MODEL` and the prompt, completion and cached token counts.
- **Compaction.** Above `compact_at()` tokens or after a context-length rejection, the loop can trim old tool results and summarize older turns with `SUMMARY_PROMPT`. The original task, latest user instruction, tool-call blocks with missing results and recent tail survive summarization. If all older turns must be kept, the loop skips the notes call. If forced compaction reaches the final-answer reserve, `CutOff` leads to the normal finish path.
- **`finish(why)`.** One last `tool_choice="none"` call for the summary. Its deadline leaves twice the harness's handoff margin for stream cleanup, handler return and the evaluator's `done` frame.
- **Final message.** `session.final_message` is updated with each visible text, so a cancel still has a summary.

## Dependencies
- `openai==3.26.1` (`requirements.txt`)
- `taskbridge.py`: `Session`, `MCPClient`, `TaskError`, `positive_int`, `time_share`
- Subclassed by `harness.build_agent()`

## Invariants and edge cases
- Call only `MODEL_NAME`, the declared model; another model gets 403 in evaluation.
- Omit `temperature`, `top_p`, `top_k` and `budget_tokens` from Chat Completions requests. The sample sends none of them.
- Keep `tool_choice="none"` only where the sample already uses it.
- Any hook must return fast and must not raise. An exception in a hook propagates like a tool-loop crash, and taskbridge then sends `done` if `final_message` is set, otherwise `error`.

## How to test
- `tests/test_agent_loop.py` replaces `agent.complete` with scripted replies and runs `Agent.run()` against `FakeSession`.
- `tests/test_chaos_proxy.py` scripts long histories, context-length errors, stalled compaction and repeated rate limits over loopback, and inspects the actual Chat Completions requests.
- `tests/test_serve_e2e.py` streams replies through the SDK and runs the real entry point against a scripted WebSocket evaluator and loopback `ChaosProxy`.
- A live check needs a model proxy and Docker (`kit check`), which means a paid or GCP-billed call.

## Open TODOs
- B16: a scoped-model proxy to prove there are 0 unchanged 400s (EVAL_PLAN E4).
- `COMPACT_AT_TOKENS` stays at 150000 until the Opus 5.5 context window is confirmed.

## Source docs
- `/workspace/pele-comp/repos/ple/sample_submissions/custom-openai/`
- `docs/models.md`
- `docs/protocol.md`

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
