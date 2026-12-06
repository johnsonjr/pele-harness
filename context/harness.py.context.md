# harness.py: reference context

## Purpose and role
`harness.py` holds the logic that sets our entry apart from the organizers' sample. It contains no WebSocket code. `serve.py` passes its `solve(session)` to `taskbridge.run`. `solve` builds a `PeleAgent`, a subclass of `agent_core.Agent` defined inside `build_agent()`, and wires the agent's hooks to a `Harness` object. These are the design pieces from Fig 1 and EXECUTION_PLAN bolts B11, B12, B14 and B15, all of them in this file:

| Piece | Symbol | What it does |
|---|---|---|
| Budget knob | `BudgetLevel`, `BUDGET_LEVELS`, `budget_level()` | L0, L1 or L2 from env `PELE_BUDGET_LEVEL` (default L1). An unknown typo warns on stderr and selects L1; unset or empty selects L1 silently. It sets `gate_rounds` (1/3/3), `critic_calls` (0/1/2) and `gate_poll_sec` (600/300/120). These are our starting values (assumed), not tuned. |
| Phase controller | `PHASES`, `PhaseController` | P0 probe ends at `min(12%, 300 s)`, P1 plan at 12%, P2 draft at 45%, P3 optimize at 65%, P4 verify at 88%, and P5 finalize runs to the end. `advance()` returns a phase only once, when it starts. With no time limit (`total is None`), the phase is P2. A zero or negative budget selects P5 immediately. |
| Deliverable list | `extract_deliverables()`, `Deliverable`, tool `pele_declare_deliverables` | A wording heuristic finds output paths: the sentence must contain an output verb, with no input wording just before the path. A negation in the current clause (not later clauses) suppresses that path. Quoted filenames may contain spaces, and `./` / `../` resolve against the workdir; the resolved path still has to pass `path_problem`. The model's declaration replaces the guess. Kinds are `file`, `folder` (path ends in `/`) and `action`. |
| Content inspection | `inspect_bytes()` → `Observation` | Format checks by extension. **xlsx:** the named `sheet` exists and is populated; cells are read (inline and shared strings); a sheet that is one row with no number is a header and fails; all-stub data cells fail. **docx:** text, and the prose stub checks. **pptx:** slides. **pdf:** `%PDF-`, an `obj` and `%%EOF` in the last 1 KB. **png/jpg:** magic bytes. **json:** non-empty, and not all leaves null/empty/stub. **csv:** at least 1 data row, and not all data cells stubs. **py:** compiles. **ifc:** `ISO-10303-21` header. **dxf:** a `SECTION`. **text:** not blank, no NUL bytes, not a stub (only TODO/TBD/N/A/lorem/`[INSERT ..]`/`{{x}}`, only headings, or only stub lines), plus `must_contain`. A file over 10 MB (`truncated`) still gets a magic-byte and NUL check on its head, then passes on size. |
| Completion gate | `CompletionGate`, `GateReport` | Reopens each deliverable through `session.read_result` (files) or `session.exec find ... -size +0` (folders). `check()` then runs one batched `date; stat` exec over the passing files: a symlink fails, and so does a file older than the task start (an untouched template; needs the `elapsed` clock the `Harness` passes in; exec problems never fail a file). An action passes only when its recorded `evidence` (at least 3 characters) appears as a whole token in a recent MCP result that did not fail (`error`, `isError`, `Error:` or `HTTP 4xx/5xx` results are ignored). The `history` field keeps every report, failed ones included. |
| Constraint register | `Constraint`, `ConstraintRegister`, tool `pele_constraint` | Each limit is stored with `id`, `quantity`, `comparator` (`<= < >= > ==`), `limit`, `unit`, `hard`, `source_quote`, `value` and `tolerance`. Numbers must be finite and not booleans; `hard` accepts true/false only (a bad value is an error and registers nothing). Calling it again with the same id updates that entry. `blocking()` lists the hard constraints that are violated or still have no value. |
| Deterministic checkers | `CHECKERS`, `run_checker()`, tool `pele_check` | `compare`, `sum`, `voltage_drop_1ph` (2·I·L·(R cosφ + X sinφ); optional `power_factor` and `x_ohm_per_km` default to 1 and 0, so without them it is 2·I·L·R; B-01 gives 3.9218 V), `voltage_drop_3ph` (√3·I·L·(R cosφ + X sinφ)), `pump_affinity`, `beam_ss_udl` (wL²/8, wL/2, 5wL⁴/384EI), `present_worth` and `unit_convert` (SI factors, plus C/F/K). Every number goes through `_num`/`_opt`/`_nums`: finite, no booleans, domain bounds (current, length, R, X >= 0; voltage, speeds, span, E, I > 0; rate > -1; temperature not below absolute zero), lists must be real non-empty lists. The result is serialised with `allow_nan=False`, so output is always strict JSON or an `error:` string. Standard textbook formulas, unit-tested with hand values. |
| Critic | `Critic`, `parse_critic()`, `CRITIC_SYSTEM` | One fresh-context review starts with a system prompt and one user message. The user message contains the task, active deliverable list, gate report or inspection status, all registered constraints with verdicts, and the answer. The reply is `{"unmet":[...]}`. The parser takes the first JSON object with an `unmet` list and returns None when there is none. An unreadable reply is re-asked twice with the latest bad reply and a nudge. If unreadable replies exhaust the attempts, `CRITIC_UNREADABLE` sends the model back to re-check its own work. `critic_calls` counts reviews, including skipped or unreadable reviews. Transport errors skip the review and log `critic skipped`. |
| Early-artifact log | `ArtifactLog` | Records `first_ok_sec` per path and `first_all_ok_sec`. At the end of `solve`, `session.log("pele: artifact log {...}")` emits those timings and the number of gate repair rounds sent to the agent (`gate_rounds`). |
| Hooks | `Harness.after_tools()`, `Harness.before_finish()` | `after_tools` adds the phase directive when a phase starts. It runs the gate when a write happened and `gate_poll_sec` has passed, and shows failures in P4/P5. `before_finish` runs the gate. If the gate fails, the model is sent back, up to `gate_rounds` times. If it passes, the critic runs, up to `critic_calls` times. When `time_left < finish_margin + 120 s`, it returns `None`. |

## Interfaces and contracts
- **Chat request lint (B09).** `lint_chat_messages()` allows a leading system/developer prefix and requires a user message before any assistant turn. Adjacent user messages are valid. Each assistant tool-call ID must be unique, and its tool result must be in the following contiguous tool block. Missing results get `error: no result recorded`. Empty matched results get a placeholder. Orphans and identical duplicate results are dropped. Ambiguous IDs or results and empty user messages raise `RequestLintError`.
- **Request parameters and size.** `lint_chat_parameters()` compares `model` with the model loaded from `MODEL_NAME` and treats `temperature`, `top_p`, `top_k` and `budget_tokens` as unsupported top-level fields. `check_chat_request()` checks function tool objects, unique function names and object-shaped parameter schemas. It measures the full repaired and cache-marked body as strict UTF-8 JSON. `PELE_MAX_REQUEST_BYTES` takes a positive byte count and defaults to 8 MiB (harness policy).
- **Lint modes.** `repair` (default) applies and logs the unambiguous history repairs, restores the declared model and removes unsupported parameters. For ambiguous history, bad tool schemas or an oversized request, it logs a warning and sends the original history with any needed parameter repairs. `strict` logs `pele: lint rejected` and raises `RequestLintError` before the SDK call for a model mismatch, unsupported parameter or other validation error. `off` skips the linter.
- **`async solve(session) -> str`** is the taskbridge handler, and its return value becomes `done.final_message`.
- **`build_agent(session, level=None) -> PeleAgent`** imports `agent_core` lazily, so the pure logic tests need no `openai`.
- **Duck-typed session.** The harness uses these members of `taskbridge.Session`:
  - `instruction`, `workdir`, `limits`, `mcp_servers`;
  - `time_left()`;
  - `read_result(path)`, which returns `{ok, content_b64, size, truncated, error?}`;
  - `exec(cmd, timeout_sec)`, which returns `{exit_code, output, ...}`;
  - `log(text)`;
  - `usage(...)`;
  - `final_message`.

  `tests/conftest.py::FakeSession` implements the same surface.
- **`Harness(session, level, critic=None, clock=time.monotonic)`** has these methods:
  - `handle_tool(name, args) -> str | None`, which dispatches registered PELE tools, reports misspelled `pele_*` names, and returns `None` for other tool names. Registered MCP tools still route to the base agent.
  - `after_tools() -> str | None`;
  - `before_finish(answer, margin_sec) -> str | None`. A non-`None` value is a user message that sends the model back to work.
- **Tools added to the model** (`pele_tools()`, OpenAI function schema):
  - `pele_declare_deliverables{deliverables:[...]}`. Each file or folder has `path` with optional `kind`, `sheet` and a `must_contain` list of strings. Each action has `kind: "action"`, `action`, and optional `evidence`.
  - `pele_constraint{id, quantity?, comparator?, limit?, unit?, hard?, source_quote?, value?, tolerance?}`
  - `pele_check{name, args}`, which returns the checker's result as JSON or an `error: ...` string
  - `pele_gate_status{}`, which returns `PASS|FAIL` plus the report lines
  - `pele_record_action{action, evidence}`
- **Tool arguments (R2-3).** PELE dispatch and declarations accept a dict or its JSON encoding. Invalid envelopes, unknown fields and malformed values return short, field-specific corrections. Checker inputs keep finite numeric strings and existing defaults for null optional numbers. Action recording needs non-empty strings. An evidence excerpt must fit within the 20,000 characters retained from each tool result.
- **Declaration paths.** An invalid item leaves the previous list intact. Duplicate normalized paths (including slash aliases) and paths exceeding the Linux container limits of 255 UTF-8 bytes per component or 4095 UTF-8 bytes total are rejected. Unicode names are stored without case folding or Unicode normalization.
- **System prompt.** `PELE_PROMPT` is appended to `agent_core.SYSTEM` through `Agent.system_extra`. `GATE_PROMPT` is appended when the gate is enabled.
- **Critic request.** The active deliverable list comes from the declarations or the extractor. It includes file and folder paths, sheet names and required text where supplied, and action names. It uses one JSON record per line, up to 8,000 characters including an omission marker when the remaining records do not fit. The gate report supplies the inspection independently. The final answer is capped at 8,000 characters and the prior bad reply at 2,000 characters. Parsed verdicts contain at most 20 entries of up to 500 characters each.
- **Critic client.** Each attempt uses a fresh `agent_core.Agent` with the same session and `tool_choice="none"`. It inherits the main agent's finish margin and caps each attempt at 900 seconds when the task has a deadline. A cut-off or cancelled critic stream preserves the main agent's saved answer.

## Canary switches

- `PELE_GATE=0` disables gate polling, the finish-time reopen and repair loop, and the `pele_gate_status` tool. The prompt omits the finish-time gate instruction. Declarations, the constraint register, checkers and phase guidance still run. A separately enabled critic receives the deliverable list, answer and constraint register with an explicit indication that the harness did not inspect deliverables.
- `PELE_CRITIC=0` disables fresh-context review. Either switch is enabled by default and treats only the exact string `0` as off. The budget level still limits how many repair rounds and reviews can run. L0 allocates zero critic reviews.
- To measure the gate alone, set `PELE_CRITIC=0` in both arms. See [paired canary setup and input format](canary_compare.py.context.md).

## Dependencies
- `agent_core.py` supplies `Agent`, `visible` and the model client. It is imported lazily inside `build_agent`.
- `taskbridge.py` is never imported here. The harness only receives its `Session`.
- Only the stdlib otherwise: `zipfile`, `json`, `re` and `math`.

## Invariants and edge cases
- **No task detection.** The extraction rule uses wording only, never task ids or file names from the dev set.
- **Task text stays in memory.** It is never written to disk, and logs carry only paths, phase names and timings (fair play: do not store test prompts).
- **Model-visible messages.** The gate never fails silently. Every failure line reaches the model in `before_finish` as a user message, or in an `after_tools` note during P4/P5.
- **Time margin.** `before_finish` never starts a new round when `time_left < finish_margin + 120`. The base loop keeps `FINISH_MARGIN_SEC` = 180 s (or a quarter of a short task) for the final summary.
- **Gate rounds are bounded** by `gate_rounds`. A failing gate after the last round is logged and the answer accepted. It does not loop.
- **Event loop.** The xlsx/zip inspection is synchronous CPU work on at most 10 MB. That is small, but keep it that way. A blocked event loop breaks the 10 s cancel grace (see `/workspace/pele-evidence/ci`, mode `blocking_loop`).
- **Paths.** Trailing sentence punctuation is stripped from extracted paths, and relative paths are joined to `workdir`. A false positive (a path named in an output sentence that is not a deliverable) costs at most `gate_rounds` round trips, and the message tells the model to correct the list.
- **Model bash integrity (G1).** `PeleAgent.bash` screens commands before the base tool calls `session.exec`. It shares the write-deny rules used by declarations and file writes. The evaluation roots are the absolute `/eval`-style prefixes; a folder named `eval` inside the workdir is deliberately NOT blocked (it may be task data). Shell reads of evaluation and grader locations, hidden tests and the evaluation manifest are also refused. Config basenames such as `conftest.py` and `pytest.ini` are write-protected. A refusal names the operation and path, tells the model to write elsewhere, and leaves the gate clean.
- **Screen coverage.** The screen checks literal redirection targets and file operands for common utilities, including `tee` (including append), `dd` input and output operands, hard and symbolic link destinations, `truncate` targets and reference files, and `install` targets and directories. It checks the starting paths of simple `find` expressions with a `-delete` action. It skips predicate arguments when looking for that action. It distinguishes quoted text and search patterns from file operands, treats here-document bodies as opaque, and follows a simple literal `cd`.
- **Inline Python.** The screen recognizes `open` and selected `Path` calls in `python -c`. It folds string concatenations up to 4096 characters and resolves names in direct calls after consecutive top-level string assignments. Other statements clear those bindings. New computed paths require a known write mode for `open` to classify the operation as a write.
- **Screen limits.** Parsing exceptions at the model bash entry point allow the command to proceed. The heuristic can miss expansions, control flow, scripts, other interpreter calls, or filesystem aliases such as symlinks. Recursive commands can reach protected descendants of an allowed starting path. Find expressions with unrecognized syntax before `-delete` and Python values depending on runtime execution can go undetected. Other tools and harness-internal exec calls use their existing handling.
- **Hard constraints with no `value` block the gate.** This is deliberate: the model must record the computed value.

## How to test
```bash
cd /workspace/pele-entry && .venv/bin/python -m pytest -q tests   # offline: fake session, scripted model
```
Covered by `tests/test_phases.py`, `test_gate.py`, `test_checkers.py`, `test_hooks.py` and `test_agent_loop.py`.

## Open TODOs
- **B14 verifier layers.** Layers 1, 2 and 4 are partial: the register and gate exist, but nothing yet re-derives values from the deliverable files themselves.
- **B15 / B21 checkers.** Add breadth: cable ampacity tables, pipe friction, HVAC loads. Each needs a worked-example test and a cited source.
- **B18 (Could).** IFC/BIM validator and clash check.
- **Budget levels.** L0/L1/L2 are unmeasured. Tune them after the B22 ablation (paid, needs the B02 cap).
- **Critic.** Its effect on score is unmeasured. A review can request up to three replies when the output is unreadable.
- **Extraction recall.** Unmeasured on real tasks. Measure on the dev set (B10/B19, paid).
- **Atomic writes (B11).** Done Dec 4. `PeleAgent.put_file` (new hook in `agent_core.py`) calls `atomic_write_container`: writes `<path>.pele-tmp`, then `sync -f` and `mv -f` through `exec`; keeps the old mode; plain write for appends, symlinks or a failed swap; `PELE_ATOMIC_WRITES=0` disables it. `atomic_write_local` and `ArtifactLog.save` are for local files (unused in production). Not yet proven with the real evaluator.
- **Fixes Dec 4 (F-13, F-15, F-24).** `run_checker` rejects non-dict args; `PeleAgent.run_tool` turns any exception into an `error:` result but re-raises `taskbridge.Cancelled`; units are case-sensitive (`mW` is not `MW`; `mw`, `mpa`, `mv`, `ma` are refused as ambiguous); `CompletionGate.observe` catches errors per deliverable; `declare` validates paths with `path_problem`. Line numbers quoted elsewhere in this file are from Dec 3 and have shifted.
- **Fixes Dec 5 (F-01..F-09, F-14, F-16..F-19, F-21..F-23).** See the table rows above and the fix log in `tests/hardness/FINDINGS.md`. Also: `PeleAgent.run` returns a harness-written summary (last gate report, constraint verdicts) when the model ends with no closing message, and sets `session.final_message`. **Dec 5 batch 3:** F-10, F-11, F-12, F-20 and F-25 are fixed (drafted by Codex, reviewed). All 25 findings are closed. Behaviour to remember: the gate now has false-fail risks that the bounded gate rounds absorb: a deliverable that predates the task and is never edited (F-06), and a one-row all-text sheet (F-08).

## Source docs
- `/workspace/pele-comp/repos/ple/docs/protocol.md`
- `docs/rules.md` (scoring `s = 0.4p + 0.6 G O'`, fair play)
- `docs/models.md`
- `kit/README.md`
- `/workspace/pele-evidence/execution_plan/EXECUTION_PLAN.md`
- `/workspace/pele-evidence/figures/` (Fig 1)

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

- **Integrity (B39).** `forbidden_write_reason` protects declarations and writes through `path_problem` and `atomic_write_container`. The model's bash tool applies the shared path policy to the visible operations described above.
