# tests/: reference context

## Purpose and role
Offline tests for the harness logic. Integration tests use local sockets for the evaluator and model endpoints. They need no external network, Docker or model. Run them with:

```bash
cd /workspace/pele-entry && .venv/bin/python -m pytest -q tests
```

Result on Dec 3 (observed): 25 passed.

| File | Covers |
|---|---|
| `conftest.py` | `FakeSession`: an in-memory file map with `read_result`, `read_file`, `write_file`, `exec` (answers `find ... -size +0` for folder checks), `log`, `usage` and `time_left`. `make_xlsx()` builds a minimal xlsx with inline-string cells. |
| `test_phases.py` | Phase boundaries for 21600 s; the 300 s P0 cap; a short task (600 s) skipping P1; the untimed case; `advance` reporting once; budget-level parsing. |
| `test_gate.py` | Output-vs-input path extraction, exact format and sheet diagnostics, required text, gate reports for files, folders and actions, stale-file slack and bounded reopen errors, constraint verdicts, and `ArtifactLog` timings. |
| `test_inspect_bytes.py` | Exact verdicts, reasons, paths and sizes for format checks, truncated headers, text scan and trailer windows, row counts, placeholders, and parse error limits. |
| `test_gate_deliverables.py` | R3-1 pump sizing package built in-test with the stdlib. Covers output path and folder extraction, workbook relationship and cell representations, DOCX and PDF memos, CSV schedules, JSON results and stale files. Asserts exact reopened observations and gate reports using an in-memory session with fixed timestamps. |
| `test_checkers.py` | Voltage drop 1ph and 3ph against hand formulas; pump affinity; simply supported beam with a UDL; present worth; sum; unit conversion; error paths. |
| `test_hooks.py` | Gate fails, sends the model back, then accepts; L0 round limit; no round when time is short; critic called once with fresh context (2 messages); critic exception tolerated; `parse_critic`; phase directive plus a gate note in P4; declare and record-action tools. |
| `test_agent_loop.py` | A real `agent_core.Agent.run()` loop with a scripted `complete()`. A premature "done" triggers the gate; the model writes the file; the loop ends with the second answer. The `pele_*` tools are present and routed. All four gate/critic settings run through `solve` with a fake model and session. |
| `test_tool_arguments.py` | R2-3 argument validation. Exercises dict and JSON calls, malformed arguments and repair in the scripted agent loop, field and type errors, bounded diagnostics, Unicode and duplicate paths, atomic declarations, and PELE and MCP routing. Uses no sockets. |
| `tools/chaos_proxy.py`, `test_chaos_proxy.py` | B16 loopback Chat Completions server and `area5` tests of `harness.solve` with the real OpenAI SDK and session clock. Scripts consume one `Completion` or `HTTPError` per request, with distinct tool-call IDs across turns. The suite checks retries and SSE cuts, deadline handling and fallback summaries, malformed and unknown tool calls, empty replies, context-length 400 repair, and non-streaming responses. |
| `test_serve_e2e.py` | Real `serve.py` subprocess, stdlib WebSocket evaluator and `ChaosProxy` on ephemeral ports. Covers file write, declaration and gate reopen, recovery after an exec error, empty final with the gate report and cancel during exec. Each case has an eight-second timeout. |
| `test_request_lint.py` | B09 Chat Completions pre-send validation and repairs via a mocked SDK. Covers tool pairing, role order, content, schema shape and uniqueness, strict JSON, the repaired and cache-marked byte cap, the declared model, forbidden parameters and violation logs. Includes strict rejection, default repair including the warning path, and `off`. |
| `test_canary_compare.py` | Local evaluator JSON and portable JSON/JSONL fixture runs. Covers pairing, normalized reward, bootstrap intervals, statuses, delivery notes, token and cost accounting, transcript counters, and malformed or mismatched runs. |

## Hardness suite (`tests/hardness/`, added Dec 3)
- **Files.**
  - `TEST_PLAN.md`: the frameworks, the area map and the role passes.
  - `FINDINGS.md`: F-01 to F-25, each with its file, function, input, expected and actual result, and a fix.
  - `_hard.py`: helpers. `FsSession` is a real temp-dir container stand-in. `make_xlsx` escapes sheet names and cell text so the fixtures are well-formed XML. The module also provides scripted-model helpers and a free port finder.
  - `test_h1_gate.py` to `test_h6_submission.py`: areas 1 to 6.
- **Tools.** pytest, Hypothesis (profiles `dev`/`ci` via `HYPOTHESIS_PROFILE`), pytest-asyncio (`asyncio_mode=auto`), pytest-cov (branch), pytest-timeout (60 s) and mutmut. Config is in `pyproject.toml`; pins are in `requirements-dev.txt`.
- **Entry point.** `scripts/test.sh` runs coverage, including subprocesses through the coverage configuration in `pyproject.toml`. `--flake N` repeats the suite and diffs outcomes; `--mutation` runs mutmut.
- **Result, Dec 3 (observed).**
  - Dec 4 evening: 460 tests: 420 passed, 40 strict xfail (the 22 open findings), 0 failed. New files: `tests/hardness/test_h7_atomic.py` (B11, 16 tests), `test_h8_client.py` (B12, 29 tests), and `tests/test_integrity.py` (B39, 40 tests).
  - Dec 5 afternoon: 587 tests: 581 passed, 6 xfail (F-10, F-11, F-12, F-20, F-25 still open).
  - Dec 5 evening: 614 tests: 614 passed, 0 xfail, 0 failed. Those five were drafted by Codex and reviewed into `main`; all 25 findings are fixed. Guard tests sit at the end of `test_h1_gate.py`, `test_h2_checkers.py`, `test_h3_phases.py`, `test_h4_critic.py` and `test_h6_submission.py`.
  - Dec 5 evening, `scripts/test.sh --flake 3` (Hypothesis `ci` profile): identical outcomes x3 (614 passed, 0 xfail each).
  - `harness.py` coverage Dec 5 evening: 913/959 lines (94.3%), 357/388 branches (92.0%).
  - Mutation Dec 5 evening (mutmut, whole `harness.py`, 3,122 mutants): 2,072 killed + 6 timeouts, 1,034 survived, 10 with no tests: 66.4% killed (66.6% counting timeouts). Scope is the whole file, as in the afternoon run (2,032/3,088 = 65.8%). The Dec 3 figure (67.1%) covered selected functions only.
  - Dec 5 night, Codex grind round 1 (g4 inspect_bytes tests, g3 chaos proxy, g1 exec screen, g2 request linter, g5 canary switches/tool): 957 tests, 957 passed. `--flake 3`: identical x3. Coverage `harness.py` 96% (1267 statements, 37 missed; branch-inclusive). Mutation (mutmut, whole `harness.py`, 3,997 mutants): 3,205 killed + 14 timeouts, 778 survived: 80.2% killed (80.5% with timeouts), up from 66.4%. Biggest survivor clusters: `_shell_command_paths` (116), `Harness.declare` (54), `_python_paths` (44), `build_agent` (39), `Harness.handle_tool` (37). `pyproject` mutmut `also_copy` now includes `tools/`.
  - Dec 5 night, Codex round 2 (PRs #3 tool-args, #1 shell-screen, #4 long-session, #2 e2e-serve; merged in that order): 1,243 tests, 1,243 passed. `--flake 3`: identical x3. Coverage: `harness.py` 98% (1,486 statements, 23 missed), `agent_core.py` 67%, `serve.py` 100%, `taskbridge.py` 37% (organizers' file, mostly untested by design). Mutation (whole `harness.py`, 4,487 mutants): 3,886 killed + 18 timeouts, 583 survived: 86.6% killed (87.0% with timeouts), up from 80.5%. Top survivors: `_find_delete_roots` 41, `build_agent` 38, `extract_deliverables` 27, `_xlsx_sheets` 27, `Critic.review` 26, `forbidden_exec_reason` 24, `check_voltage_drop_3ph` 24.
  - `harness.py` coverage: 94% lines, 88% branches.
  - Mutation score on the checkers and gate: 67.1% (695 of 1,036 mutants killed).
- **Strict xfail rule.** A finding's test is `xfail(strict=True)`. When the code is fixed it turns into XPASS, which fails the run, so remove the marker in the same commit as the fix.

## Contracts
- Tests import `harness` through the path that `conftest.py` sets up. `test_agent_loop.py` needs `openai` installed, because `agent_core` imports it.
- Under the pytest default, async code runs through `asyncio.run`, with no plugin.

## Invariants
- Tests never read dev-set graders, reference files or `artifacts/` (fair play).
- The expected checker values are computed from the formula in the test, not from task data.

## Open TODOs
- B09: verify the official `kit check --cancel-test` in a Docker-capable environment.
- B16: scoped-model proxy for enforcing the declared model.

## Source docs
- `/workspace/pele-evidence/ci/` (protocol tests and `mock_eval.py`)
- `docs/protocol.md`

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

- `tests/test_integrity.py` (B39 / G1, R2-1): declarations and file writes cover protected and ordinary deliverable paths. Model bash tests assert the full refusal text and verify that refused commands skip exec. Exact operand tests cover command prefixes, options, target directories, and Python modes and paths. The Bash corpus uses a fake session to verify verbatim forwarding and the full tool result for ordinary engineering commands, including writes within a workdir folder named `eval`. It covers `find -delete`, `tee`, `dd`, links, `truncate`, `install`, inline Python constants and simple bindings, redirections, search patterns, here-documents, and fail-open parser errors.

The hardness suites cover clause-local negation, quoted filenames, dot-relative paths, exhausted versus untimed phase announcements, and exact budget-level diagnostics (F-10–12, F-20, F-25).

`test_h1_gate.py` also checks the exact diagnostics at the evaluator's 10 MB read cap, the folder listing cap, and the action evidence length and retention boundaries. `test_hooks.py` checks that the completion gate's failure reason reaches the model and that the gate respects the time margin and retry budget.
