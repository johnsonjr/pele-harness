# Hardness findings: pele-harness

Run Dec 3, 2026, about 8:30 PM ET (America/Toronto), on the box, against the harness at commit cafe5ea. **Update Fri Dec 4, 2026 (about 3 PM ET): F-13, F-15 and F-24 are fixed; see "Fix log" below.** The Dec 3 run left the harness code unchanged. Every finding below is a strict `xfail` test: it shows as XFAIL while the defect exists, and turns into a failing XPASS once someone fixes the code, which forces the marker to be removed.

## Summary of the run (observed)
| Suite | Tests | Passed | Failed | XFAIL (findings) | Errors |
|---|---|---|---|---|---|
| Original (`tests/test_*.py`) | 25 | 25 | 0 | 0 | 0 |
| New, area 1: completion gate (`test_h1_gate.py`) | 54 | 38 | 0 | 16 | 0 |
| New, area 2: formula checks (`test_h2_checkers.py`) | 75 | 57 | 0 | 18 | 0 |
| New, area 3: phases and time budget (`test_h3_phases.py`) | 31 | 28 | 0 | 3 | 0 |
| New, area 4: critic (`test_h4_critic.py`) | 23 | 18 | 0 | 5 | 0 |
| New, area 5: WebSocket protocol (`test_h5_protocol.py`) | 21 | 20 | 0 | 1 | 0 |
| New, area 6: submission.yaml (`test_h6_submission.py`) | 28 | 27 | 0 | 1 | 0 |
| **Total** | **257** | **213** | **0** | **44** | **0** |

The 44 XFAIL cases map to 25 distinct findings (F-01 to F-25); several findings have more than one parametrized case.

**Reliability.** `scripts/test.sh --flake 3` ran with the `ci` Hypothesis profile (300 examples, random seeds). The outcomes were identical across all 3 runs (213 passed, 44 xfailed each time), with no flakes. Wall time was about 14 s for all 3 runs.

**Coverage** (`scripts/test.sh`: pytest-cov, branch on, full suite):
| File | Lines | Branches | Note |
|---|---|---|---|
| `harness.py` | 531/565 (94%) | 184/208 (88%) | The original 25 tests alone gave 509/565 lines and 165/208 branches. |
| `agent_core.py` | 198/608 (33%) | 27/238 (11%) | The model client (streaming, retries, remedy, compaction) is not exercised offline. |
| `taskbridge.py` | 226/555 (41%) | 39/178 (22%) | Relay, MCP client and run_process are unused by our entry. |
| `serve.py` | n/a | n/a | 4 statements, run only as a subprocess (`test_real_serve_py_subprocess_speaks_protocol`, `test_filled_serve_command_listens_on_port`). Not measured in-process. |
| **Total (the 3 measured files)** | 955/1728 | 250/624 | coverage.py combined 51% |

**Mutation** (mutmut 3.10, `harness.py` limited to the checkers, `inspect_bytes`, `_contains`, `CompletionGate`, `Constraint.verdict`, `run_checker` and `_num`): 1,036 mutants, of which **695 were killed and 341 survived, a 67.1% score**. mutmut also reports 971 "checked" outside the selected functions.

| Function | Score | Function | Score |
|---|---|---|---|
| `check_beam_ss_udl` | 98% | `check_unit_convert` | 82% |
| `check_pump_affinity` | 97% | `check_present_worth` | 81% |
| `check_compare` | 96% | `CompletionGate.observe` | 66% |
| `check_voltage_drop_1ph` | 92% | `CompletionGate.note_tool_output` | 60% |
| `check_sum` | 91% | `_contains` | 55% |
| `run_checker`, `Constraint.verdict` | 88% | **`inspect_bytes`** | **45%** |
| `check_voltage_drop_3ph` | 84% | | |

**Docker.** Unavailable: `which docker` finds nothing and `docker` is "command not found", so `kit check` still stops at `build`.

## Weak areas (ranked)
1. **Gate content inspection (area 1).** It checks only that the format is valid, never that the content means anything. Placeholder text, NUL bytes, header-only sheets, header-only PDFs, files over 10 MB, symlinks and stale files all pass. `inspect_bytes` also has the lowest mutation score, 45%: its tests assert `not o.ok`, so the wrong `ok=None` survives, and its `detail`/`size` outputs are barely asserted.
2. **Checker input validation (area 2).** NaN/inf leak into the JSON, strings are iterated as sequences, `mW` is read as `MW`, physically impossible inputs are accepted, and `voltage_drop_1ph` cannot reproduce B-01 (it has no pf/X terms). One input shape crashes the agent loop (F-13).
3. **Robustness of the critic parse (area 4).** It fails open: prose braces, two JSON objects or an empty reply all mean "nothing unmet", with no log line.
4. **Exceptions in hooks (areas 2 and 5).** `run_tool`/`before_finish` let `AttributeError` (F-13) and `TaskError` (F-24) escape and end the run.
5. Phases, protocol and the start command are solid. Only edge cases failed: F-20, F-21 and F-25.

## Findings
Severity: **H** = can end a task or silently corrupt a result; **M** = wrong verdict in plausible cases; **L** = hygiene.

| ID | Sev | File / function | Input | Expected | Actual | Suggested fix |
|---|---|---|---|---|---|---|
| F-01 (**FIXED in 333a07f**) | M | `harness.py` `CompletionGate.observe` | A deliverable `a.json` that is a symlink to a valid file | FAIL or warn. `docs/artifacts.md` forbids symlinks in `artifacts/`; how `eval/run.py` exports a symlinked deliverable is **unverified** | OK | Run `exec("test -L path")`, or `stat -c %F` in a single batched exec, and fail with "is a symlink: write a real file". |
| F-02 (**FIXED in 333a07f**) | M | `inspect_bytes` | `a.xlsx` of 11,000,000 zero bytes (`truncated=True`) | FAIL (not a zip) | OK, "too large to inspect fully" | For truncated reads, still check magic bytes on the head (`PK\x03\x04` for xlsx/docx/pptx/zip, `%PDF-`, PNG/JPEG), and verify zips in the container with `exec python3 -c "import zipfile; zipfile.ZipFile(p).testzip()"`. |
| F-03 (**FIXED in 333a07f**) | M | `inspect_bytes` / `_contains` | `TODO`, `ca727d2`, `Lorem ipsum…`, `[placeholder]`, `{"result": null}`, CSV row `ca727d2,ca727d2` | FAIL "placeholder content" | OK (6 cases) | Add a placeholder detector: the whole content (or every data cell) matches `^(todo|tbd|tba|n/?a|lorem ipsum.*|\[?placeholder\]?|null|none|-)$`, case-insensitive. JSON whose leaf values are all null or empty fails. |
| F-04 (**FIXED in 333a07f**) | L | `inspect_bytes` | `r.md` = 64 NUL bytes | FAIL | OK (`data.strip()` keeps NULs) | Treat text with NUL, or with a share of non-printable characters above a threshold, as binary or garbage. |
| F-05 (**FIXED in 333a07f**) | L | `inspect_bytes` (pdf) | `b"%PDF-"` only | FAIL | OK | Also require `%%EOF` within the last 1 KB and at least one `obj`. |
| F-06 (**FIXED in 333a07f**) | M | `Harness.run_gate` / `CompletionGate` | `out/a.json` with an mtime 24 h before the harness started | FAIL or warn "not written during this task" | OK | Record the task start time, `stat -c %Y` each deliverable (one exec), and flag files older than the start, which may be template or input copies. |
| F-07 (**FIXED in b267cc8**) | M | `check_voltage_drop_1ph` | B-01 (193 ft, 13.4 A, R 0.764, X 0.0477, pf 0.98, 208 V) | drop_v 3.9218 (the public value; 2·L·I·(R·pf + X·sinφ)) | No pf/X parameters: 2·I·L·R = 3.9517 V | Add optional `power_factor` and `x_ohm_per_km` terms as in `voltage_drop_3ph` (default pf 1, X 0, which keeps the current results). |
| F-08 (**FIXED in 333a07f**) | L | `inspect_bytes` (xlsx) | Sheet `Schedule` containing only the header row `circuit, vd_pct` | FAIL "no data row" (the design says "a populated row") | OK | Count rows with at least one populated cell and require 2 or more when a `sheet` is declared, or add a `min_rows` field to the deliverable. |
| F-09 (**FIXED in 333a07f**) | M | `CompletionGate.observe` (action) | `evidence="1"`, tool output `{"error": "permission denied", "code": 401}` | FAIL | OK (substring match) | Require evidence of at least 4 characters that matches a whole token (`re.search(rf"(?<![\w-]){re.escape(ev)}(?![\w-])")`), and ignore outputs that look like errors (`"error"` key, `isError: true`). |
| F-10 (**FIXED in ca727d2**) | M | `extract_deliverables` | `Do not write to /app/input.csv; write results to /app/out.json.` | `["/app/out.json"]` | `["/app/input.csv", "/app/out.json"]` | Skip a path when the preceding clause (about 40 characters) holds a negation (`do not`, `don't`, `never`, `must not`, `without`). |
| F-11 (**FIXED in ca727d2**) | L | `extract_deliverables` | ``Save the report as `my report.md`.`` | `["/app/my report.md"]` | `["/app/report.md"]` (a wrong path, which would make the gate FAIL wrongly) | Extract backtick- or quote-delimited spans first, then fall back to `PATH_RE`. |
| F-12 (**FIXED in ca727d2**) | L | `extract_deliverables` | `Write output to ./out/a.json.` | `["/app/out/a.json"]` | `[]` | Allow a leading `./` (and `../`) in `PATH_RE`. |
| F-13 (**FIXED in 0832327**) | **H** | `check_sum` → `run_checker` → `PeleAgent.run_tool` | `pele_check{"name":"sum","args":[1,2]}` | `error: ...` tool result | `AttributeError` escapes `run_checker` (it catches only ValueError, TypeError, ZeroDivisionError and OverflowError) and `PeleAgent.run_tool` → the agent loop crashes → taskbridge sends `done` or `error` early | In `run_checker`, reject a non-dict `args` up front (`if not isinstance(args, dict): return "error: args must be an object"`). In `PeleAgent.run_tool`, wrap `harness.handle_tool` in `try/except Exception` and return `error: ...`. |
| F-14 (**FIXED in b267cc8**) | M | `check_voltage_drop_3ph`, `check_present_worth`, `check_sum`, `check_beam_ss_udl`, `check_compare` | `x_ohm_per_km="inf"`; `cash_flows=["nan"]`; `values=[inf]`; `w=1e300, span=1e10`; `tolerance="nan"` | `error: ...` (finite inputs and outputs only) | `NaN`/`Infinity` in the JSON (not strict JSON); a NaN tolerance makes every compare silently false | Route every numeric input through `_num`, including optional ones, lists and tolerance. In `run_checker`, call `json.dumps(result, allow_nan=False)` and return an error on `ValueError`. |
| F-15 (**FIXED in 0832327**) | **H** | `check_unit_convert` | `value=1, from="mW", to="W"` | 0.001, or an error for an ambiguous unit | 1,000,000 (`mW` lowercased to `mw`, which is the MW entry): a silent 10⁹ error | Make units case-sensitive with explicit aliases (`MW`, `mW`, `kW`, `W`, `Pa`, `kPa`, `MPa`, ...), and reject ambiguous lowercase input. |
| F-16 (**FIXED in b267cc8**) | L | `check_voltage_drop_1ph`, `check_unit_convert`, `check_pump_affinity` | current −10 A; length −50 m; −500 °C; speed −1450; `current_a=True` | `error: ...` | Computed silently (a negative drop, a temperature below absolute zero, ratio −1, True read as 1) | Add domain checks: current, length, voltage, R, speeds, span, E and I must be > 0 (or ≥ 0 where 0 makes sense); temperatures ≥ 0 K; reject `bool` in `_num`. |
| F-17 (**FIXED in b267cc8**) | M | `ConstraintRegister.upsert` | `hard: "false"` | `hard=False` | `hard=True` (`bool("false")`) | Parse it strictly: accept `True`/`False` or the strings `"true"`/`"false"` only, otherwise return an error. |
| F-18 (**FIXED in b267cc8**) | L | `check_present_worth`, `check_sum` | `cash_flows="123"`, `values="12"` | `error: ...` | Iterated as digits: [1, 2, 3] and [1, 2] | Require a `list` or `tuple`: `if not isinstance(x, (list, tuple)): raise ValueError`. |
| F-19 (**FIXED in b267cc8**) | M | `check_sum` | `{"limit": 5}` (no values) | `error: values must be a non-empty list` | `{"sum": 0, "count": 0, "ok": true, ...}`, so an empty cumulative check passes | Raise `ValueError` when `values` is missing or empty, as `present_worth` already does. |
| F-20 (**FIXED in ca727d2**) | L | `PhaseController.__init__` | `PhaseController(0)` and `PhaseController(-5)` | P5 finalize (no time left) | P2 draft (treated as untimed) | Use `self.total = None` only when `total_sec is None`, and make `phase_at` return P5 when `total <= 0`. |
| F-21 (**FIXED in 333a07f**) | M | `agent_core.Agent.finish` (with the harness) | The endpoint ignores `tool_choice="none"` and returns only tool calls during finish | A non-empty final message | `""`: `final_message` was never set, so taskbridge sends `done` with an empty message, and rubric graders read the final message | In `harness.solve` (not agent_core), when the result is empty, build a fallback summary from the gate's last report (deliverable paths and their OK/FAIL status). |
| F-22 (**FIXED in b267cc8**) | M | `parse_critic` | `I looked at {the schedule}. Verdict: {"unmet": ["missing report"]}`; or two JSON objects | `["missing report"]` | `[]` (the greedy `\{.*\}` match spans both braces, the JSON parse fails, and an empty list is returned) | Scan with `json.JSONDecoder().raw_decode` from each `{` and take the first dict that has an `unmet` key. |
| F-23 (**FIXED in b267cc8**) | M | `Harness.before_finish` / `parse_critic` | Critic reply `""`, `I cannot review this.`, `{"unmet": "the report"}` | Logged as unparseable (and optionally retried once) | Silently treated as "nothing unmet"; no log line | Have `parse_critic` return `None` on failure; `before_finish` logs `pele: critic output unparseable` and either accepts (current policy, but logged) or spends one retry if `critic_calls` allows. |
| F-24 (**FIXED in 0832327**) | **H** | `CompletionGate.observe` → `Harness.before_finish` | `pele_declare_deliverables` with path `/app/bad\x00name.json` (also unpaired surrogates) | A gate FAIL line, and the model is sent back | `taskbridge.TaskError: read_file: the path holds a NUL byte` escapes the hook; observed in the serve log as "harness error: TaskError…", and the run ends at the last answer | Catch `taskbridge.TaskError` (and `Exception`) per deliverable in `observe`, returning `Observation(path, False, f"cannot reopen: {exc}")`. Also validate paths in `Harness.declare` (no NUL, no control characters). |
| F-25 (**FIXED in ca727d2**) | L | `budget_level` | `PELE_BUDGET_LEVEL=L9` | A stderr or log line naming the bad value | Silent fallback to L1 | Print `pele-harness: unknown PELE_BUDGET_LEVEL 'L9', using L1` to stderr. |

## Observations (tested, not defects)
- **Protocol version.** A `task` with `protocol: 2` is accepted (taskbridge does not check the version). `docs/protocol.md` defines only version 1 and says nothing about rejecting others.
- **Binary frames.** A binary frame holding the task JSON is accepted. Every frame the harness sends is a text frame, as the protocol requires.
- **Oversize frames.** A frame over 16 MiB from the evaluator closes the connection (1009), the server keeps serving, and a mid-task oversize result ends the handler cleanly.
- **Cancel.** With an unanswered `exec`, `cancel` gives `done` with the last visible text within the 10 s grace.
- **Gate rounds need time.** The gate never sends the model back when `time_left < finish_margin + 120 s`. With a 60 s task budget, a premature "done" is accepted. This is by design, but it means very short tasks get no gate round.
- **The kit accepts typo'd placeholders.** `kit/spec.py` accepts an unknown placeholder such as `{source}` (only known-but-misplaced ones fail), and `fill` leaves it literal, so the server would fail at start. Our file uses only `{src}`, and there is a guard test for that.
- **Port handling.** With no `PORT`, the server listens on 8765, the kit's own default (`kit/protocol.py` `PORT = 8765`). An invalid `PORT` (`abc`, `-1`, `70000`) exits non-zero. The unmapped `/opt/harness/venv/bin/python` exits 127 at once instead of hanging.
- **Startup.** `harness` imports without `openai`, `import serve` has no side effects, and `serve.py` prints `listening on $PORT` in well under the 120 s window. Observed under 1 s here.

## Reviewer pass: coverage gaps
- **Not exercised in-process:**
  - `PeleAgent._critic_ask`, the production critic path through a fresh `agent_core.Agent` (harness.py around line 944).
  - The MCP evidence capture in `PeleAgent.run_tool` (line 961).
  - The `pele_constraint`/`pele_gate_status` dispatch through `handle_tool` (lines 832 and 836).
  - The `declare` validation errors (lines 786–797).
  - A constraint FAIL line in `GateReport.text` (line 637).
  - The valid pptx, png and jpg branches (lines 347 and 358).
- **No MCP server in any test.** Action deliverables are never proven end to end with a real `mcp_servers` entry and an `http` request. Next step: a stub MCP server in `MiniEvaluator`.
- **The model client is untested offline:** streaming, retry waits, `remedy()` on a 400, compaction. That needs the B16 chaos proxy (429/5xx/stream cuts) and a request linter (no unchanged 400 resend, model = `MODEL_NAME`).
- **Weak mutation assertions.** Tests assert `not o.ok` rather than `o.ok is False`, so `ok=None` mutants survive. `Observation.detail`/`size` are rarely asserted. Tightening them would raise `inspect_bytes` above 45%.
- **No concurrency test** of 8 in-flight requests from the harness itself (the gate is sequential), and no test of the 20-malformed-frame limit from the harness side. Our harness never sends one in the tested paths (`test_model_path_with_nul_never_reaches_the_wire`).
- **The 6-hour budget** is tested only through fake clocks and phase math. A real long run needs Docker and a model, so it is paid.


## Fix log (Fri Dec 4, 2026)
Commits (local only, not pushed): `0832327` (F-13, F-15, F-24), `12c42f0` (B11 atomic writes, B12 client fault-injection tests).

| ID | Status | What changed | Tests |
|---|---|---|---|
| F-13 | **FIXED** `0832327` | `run_checker` returns `error: args must be an object, not <type>` for any non-dict `args` (`None` still means `{}`) and no longer chokes on an unhashable checker name. `PeleAgent.run_tool` turns any exception into an `error:` result. `taskbridge.Cancelled` is deliberately re-raised: a first version swallowed it and broke the cancel test. | The 2 xfails became passing tests, plus 8 checkers x 7 bad arg shapes, 4 agent-level shapes, an injected `AttributeError`, and a guard that Cancelled propagates. |
| F-15 | **FIXED** `0832327` | Units are case-sensitive (`mW` is 1e-3 W, `MW` is 1e6 W). Explicit lowercase aliases only where one reading exists (`kw`, `kpa`, `pa`, `w`, `n`, `kn`, `l`, `v`, `kv`, `a`, `ka`, `ohms`). `mw`, `mpa`, `mv` and `ma` are refused as "ambiguous". Unknown spellings (`KW`, `MPA`, non-strings) give "unknown unit (units are case-sensitive)". Added V/mV/kV, A/mA/kA and ohm/mohm/kohm/Mohm/Ω/mΩ/kΩ/MΩ. Temperatures `c/f/k` stay case-insensitive. Temperature to non-temperature is an error. | The xfail became a passing test, plus 18 value cases, 4 ambiguous, 10 unknown, 2 temperature. |
| F-24 | **FIXED** `0832327` | `CompletionGate.observe` catches any exception per deliverable and returns a failed observation (`cannot reopen: <Type>: <msg>`); `taskbridge.Cancelled` still propagates. `Harness.declare` validates paths with `path_problem`: rejects empty, `/`, `.`, NUL or any control character, unpaired surrogates, any `..` segment, a relative path that leaves the workdir, and non-string paths; a bad item declares nothing. **Deviation from the brief:** absolute paths inside or outside the workdir are still accepted, because the task text often names absolute paths such as `/app/out.json` and `extract_deliverables` produces them. | The xfail was rewritten (the model is now told the path is bad at declare time, and the run continues), plus gate-level TaskError and ValueError tests, 13 bad paths, 6 clean paths, a no-partial-declare test and a Cancelled guard. |

**B11 (atomic writes), commit `12c42f0`.** The harness writes no local files in production, so there are two parts. (1) In the task container, `PeleAgent.put_file` (a new 4th hook in `agent_core.py`, default = the sample's plain write) writes `<path>.pele-tmp`, runs `sync -f` and `mv -f` through `exec` (the design in `RELIABILITY.md`), keeps the old file's mode, and falls back to a plain write on append, on a symlink target, or on any failed swap; `PELE_ATOMIC_WRITES=0` turns it off. Cost: one extra `exec` per overwrite. (2) `atomic_write_local` (temp file, fsync, `os.replace`, directory fsync) and `ArtifactLog.save` for local logs; nothing in production calls them yet. Tests: `test_h7_atomic.py`, 16 tests. **Not yet proven against the real evaluator** (needs Docker and a real run): that `sync -f` and `mv` behave in the task image, and that a temp file left by a kill does not matter to the graders.

**B12 (model client), commit `12c42f0`.** No client code changed (the sample client already retries, remedies a 400 and compacts). Added `test_h8_client.py`, 29 fault-injection tests of `Agent.complete` with a scripted `stream`: retry of 408/409/429/5xx with the sample's waits, no retry of 401/403/404/422, a 400 is resent only after the request changed and never twice with the same remedy, context overflow compacts first, retries are bounded, no wait that overruns the deadline (`OutOfTime`), early stream cuts, and in-stream error classification. Still open from B12/B09: a real request linter and a chaos proxy (B16); this does not exercise streaming or the network.

### Result after the fixes (observed Dec 4, 2026)
| Item | Dec 3 | Dec 4 |
|---|---|---|
| Tests | 257: 213 passed, 44 xfail, 0 failed | 420: 380 passed, 40 xfail, 0 failed |
| Open findings | 25 | 22 (F-13, F-15, F-24 fixed) |
| `scripts/test.sh --flake 3` | identical x3 | identical x3 (380 passed, 40 xfail each) |
| `harness.py` coverage | 531/565 lines, 184/208 branches | 636/673 lines (94.5%), 213/236 branches (90.3%) |
| Mutation (`harness.py`) | 695/1036 killed (67.1%, selected functions only) | 1440/2214 killed (65.0%, whole file), 764 survived, 10 with no tests. Not comparable: the scope is different. |

Per function now: `check_unit_convert` 73/89, `_resolve_unit` 15/18, `run_checker` 11/13, `path_problem` 34/55, `CompletionGate.observe` 8/11, `_observe` 67/113, `Harness.declare` 83/137, `atomic_write_local` 35/36, `atomic_write_container` 40/49 (killed/total).

### Fix log (Sat Dec 5, 2026, batch 1: checkers and critic)
Free, offline fixes (no model calls). Commit `b267cc8`. After this batch: 504 passed, 20 xfail, 0 failed.

| ID | Status | What changed | Tests |
|---|---|---|---|
| F-07 | **FIXED** `b267cc8` | `voltage_drop_1ph` takes optional `power_factor` (default 1, must be in (0,1]) and `x_ohm_per_km` (default 0): drop = 2 I L (R pf + X sin phi). B-01 now gives 3.9218 V. Defaults keep the old numbers exactly. | xfail became a passing test, plus defaults-unchanged, pct, pf=1 ignores X, 5 bad power factors. |
| F-14 | **FIXED** `b267cc8` | All checker inputs go through `_num`/`_opt`/`_nums` (finite, no bool, numeric strings still accepted), including the optional ones, lists and `tolerance` (>= 0). `run_checker` serialises with `allow_nan=False` and reports an overflowing result as a clear error. `Constraint` limit/value/tolerance use the same check. | 5 xfails became passing, plus 13 bad-input cases, an overflow test and a Hypothesis property that every output is strict JSON or an error. |
| F-16 | **FIXED** `b267cc8` | Domain checks: current, length, R, X, flow, head, power >= 0; voltage, speeds, span, E, I > 0; discount rate > -1; temperature not below absolute zero; booleans are not numbers. Load `w` stays signed (an upward load is legitimate). | 5 xfails became passing, plus bool, absolute-zero and register guards. The unit round-trip property now draws non-negative kelvin and Celsius. |
| F-17 | **FIXED** `b267cc8` | `hard` accepts true/false (any case, spaces trimmed) only; anything else is an error and registers nothing. | xfail became a passing test, plus 5 accepted spellings and 6 rejected ones. |
| F-18 | **FIXED** `b267cc8` | `cash_flows` and `values` must be a list or tuple of numbers. | 2 xfails became passing, plus 6 wrong types. |
| F-19 | **FIXED** `b267cc8` | `sum` with no, empty or non-list `values` is an error, so an empty cumulative check can no longer pass. | xfail became a passing test; the empty-args test now covers every checker including `sum`. |
| F-22 | **FIXED** `b267cc8` | `parse_critic` scans each `{` with `raw_decode` and takes the first object that holds an `unmet` list, so prose braces and extra objects no longer hide the verdict. | 2 xfails became passing, plus 11 scan cases (first verdict wins, truncated, null, non-str). |
| F-23 | **FIXED** `b267cc8` | `parse_critic` returns None when unreadable. `Critic.review` re-asks twice (3 replies in total, the bad reply and a nudge are appended), then fails closed with a conservative verdict (`CRITIC_UNREADABLE`: re-check every ask yourself). That sends the model back once, bounded by `critic_calls` (L1 = 1), so there is no loop, and logs `pele: critic output unparseable ...`. Transport errors are unchanged: still `critic skipped`, because retries on a down endpoint belong to the client and a dead reviewer should not block a finished task. Cost: at most 2 extra critic calls per review, only when the reply is unreadable. | 3 xfails became passing, plus bounded-retry, nudge, retry-then-clean, max_attempts=1, non-string reply and an exception-still-skipped guard. |

### Fix log (Sat Dec 5, 2026, batch 2: completion gate and final message)
Free, offline fixes (no model calls). Commit `333a07f`. After this batch: 581 passed, 6 xfail (F-10, F-11, F-12, F-20, F-25: now owned by the Codex branch `codex/extract-phase-budget`, not touched here), 0 failed. Two older tests changed on purpose: `test_xlsx_populated_and_sheet` now uses a sheet with a data row (a lone all-text row is a header, F-08), and the PDF format test uses a PDF with an object and an `%%EOF` trailer (F-05); `test_unicode_paths` writes a heading plus a body line (a heading alone is a stub, F-03).

| ID | Status | What changed | Tests |
|---|---|---|---|
| F-01 | **FIXED** `333a07f` | `CompletionGate.check` runs one batched `date; stat -c '%Y|%F|%n'` over the passing file deliverables; a symlink fails with "is a symlink: write a real file". Unverified: how `eval/run.py` exports a symlinked deliverable, so this errs on the safe side (a false FAIL costs one gate round and the message says how to fix it). The stat call is a hint: no exec, an exec error or odd output means no flag, never a failure. | xfail became a passing test, plus message check, a regular file still passes, folder members are not flagged, NoExec/OddExec sessions never fail a good file, and a one-extra-exec cost test. |
| F-02 | **FIXED** `333a07f` | A truncated (over 10 MB) read still gets a magic-byte check on its head (zip family `PK\x03\x04`, `%PDF-`, PNG, JPEG) and a NUL check for text types. The zip is not fully verified (that would need an exec in the container); noted as a limit. | xfail became a passing test, plus 4 bad and 4 good heads and a truncated-text NUL test. |
| F-03 | **FIXED** `333a07f` | Stub detection. Whole content that is only a stub word (TODO, ca727d2, TBA, N/A, none, null, ..., ???, placeholder, fill in, coming soon, lorem ipsum, insert X) or has no letters fails. Prose types (md, txt, tex, html, docx) also fail on lorem ipsum anywhere, unfilled markers (`{{ x }}`, `[INSERT ...]`, `<placeholder>`), a body of only headings, or a body of only stub lines. JSON fails when every leaf is null, empty or a stub; CSV and xlsx fail when every data cell is. Unchanged template files are caught by the F-06 stale-file check. Deliberately not flagged: a real small answer (`42`, `yes`), a numeric `0` or `false`, one stub word inside real prose. | 6 xfails became passing, plus 16 more stub shapes, 10 real small outputs that must still pass, docx and xlsx stubs. |
| F-04 | **FIXED** `333a07f` | Text content with a NUL byte fails as not text (md, txt, csv, json, and any other decoded type). | xfail became a passing test, plus NUL inside real text and CSV. |
| F-05 | **FIXED** `333a07f` | A PDF needs `%%EOF` in its last 1 KB and at least one `obj`. | xfail became a passing test, plus 5 trailer/object shapes. |
| F-06 | **FIXED** `333a07f` | The same batched stat compares the file's age with the task's elapsed time, using the container clock only as a difference (no clock-skew risk); a file older than the task start (plus 120 s slack) fails as an untouched template or input. The check is off when the gate has no clock, so direct gate use is unchanged. Residual: a file that legitimately predates the task and needs no edit will fail until the model touches it; this is bounded by the gate rounds. | xfail became a passing test, plus fresh file passes, no-clock gate skips, a long-running task accepts an old file. |
| F-08 | **FIXED** `333a07f` | xlsx cells are read (inline and shared strings). A sheet holding exactly one row with no number in it is a header-only sheet and fails; a sheet whose data cells are all stubs fails. With no sheet declared, one good populated sheet is enough. Residual: a one-row all-text sheet that is real data cannot be told from a header (a number in the row, or any second row, avoids it). | xfail became a passing test, plus 4 good sheet shapes, shared-string header-only and a two-sheet workbook. |
| F-09 | **FIXED** `333a07f` | Action evidence must be at least 3 characters, match as a whole token (digits inside a longer id do not count) and come from a tool result that did not fail (an `error` key, `isError`, or text starting with Error/Exception/Traceback/HTTP 4xx-5xx is ignored; `"error": null` is fine). One good result among several is enough. | xfail became a passing test, plus 13 evidence/output cases and an any-one-good-output test. |
| F-21 | **FIXED** `333a07f` | `PeleAgent.run` returns a harness-written summary (last gate report, or the declared list, plus constraint verdicts) when the model ended with no closing message, and stores it in `session.final_message`, which taskbridge sends. A real model message is never replaced. | xfail became a passing test (now also checks the message and `final_message`), plus summary shapes and empty/None/whitespace versus real output. |

### Result after the Dec 5 fixes (observed Sat Dec 5, 2026)
| Item | Dec 4 | Dec 5 |
|---|---|---|
| Tests | 420: 380 passed, 40 xfail, 0 failed (460 with the integrity tests: 420 passed, 40 xfail) | 587: 581 passed, 6 xfail, 0 failed |
| Open findings | 22 | 5 (F-10, F-11, F-12, F-20, F-25) were still open at the end of batch 2; they are fixed in the following log, leaving 0 open |
| `scripts/test.sh --flake 3` | identical x3 | identical x3 (581 passed, 6 xfail each) |
| `harness.py` coverage | 636/673 lines (94.5%), 213/236 branches (90.3%) | 894/940 lines (94.2%), 347/378 branches (91.8%) |
| Mutation (`harness.py`, whole file) | 1440/2214 killed (65.0%) | 2032/3088 killed, plus 6 timeouts (65.8%; 66.0% with timeouts); 1040 survived, 10 no tests. The new code adds about 870 mutants, so this is not a like-for-like gain. Biggest survivor groups: `inspect_bytes` 325 (its tests still assert `not o.ok` more than the detail), `build_agent` 62, `Harness.declare` 54, `CompletionGate._observe` 51, `handle_tool` 39. |

CI: https://github.com/johnsonjr/pele-harness/actions/runs/47565544233 (batch 1, green) and https://github.com/johnsonjr/pele-harness/actions/runs/47566010031 (batch 2, green).

### Fix log (Sat Dec 5, 2026, batch 3: extractor, phases, budget — drafted by Codex)
Drafted by Codex gpt-6.2-astra against `cf1f691`, then applied on `b9d31c8` (after batch 2), reviewed and tightened. Commit `ca727d2`. After this batch: 614 passed, 0 xfail, 0 failed.

| ID | Status | What changed | Tests |
|---|---|---|---|
| F-10 | **FIXED** `ca727d2` | A path is skipped only when a negation (`do not`, `don't`, `never`, `must not`, `without`, plus `cannot`/`can't`/`should not`) is in its current clause. Clauses end at `,;:`, at `but`/`instead`/`then`, and at `and` when `and` introduces a new output verb, so "Do not write A and write B" keeps B, while "Do not write A and B" skips both. | The original xfail plus Codex's 10 negation prefixes, plus clause-local cases (and-write vs and-path, semicolon, negation after a kept path). |
| F-11 | **FIXED** `ca727d2` | Quoted/backticked spans are tried first, so a name with spaces (`my report.md`) is kept whole. Each quote style forbids its own delimiter in the body, so the apostrophe in "Don't" cannot swallow `'old copy.md'`. Apostrophes inside backticks still work (`o'brien report.md`). | The original xfail, Codex's mixed quote-style order test, plus the Don't / o'brien guards. |
| F-12 | **FIXED** `ca727d2` | `./` and `../` prefixes are accepted, resolved with `posixpath` against the workdir, and then checked with `path_problem` on the resolved path (so a legal walk-up is kept, but a resolve into `/eval` or another forbidden location is dropped). | The original xfail, Codex's mixed `./` + quoted `../` + `../b.json` order test, plus resolve-and-forbidden and plain `./` guards. |
| F-20 | **FIXED** `ca727d2` | `PhaseController` keeps `total is None` as untimed (P2). A zero or negative total is exhausted and selects P5 immediately, including at a negative elapsed time. | The original xfail (0 and -5), Codex's announce-once parametrization, plus a guard that None stays P2 even at huge elapsed and that `total` is not rewritten to None. |
| F-25 | **FIXED** `ca727d2` | An unknown `PELE_BUDGET_LEVEL` prints `pele-harness: unknown PELE_BUDGET_LEVEL '<value>', using L1` on stderr and returns L1. Unset, empty, or whitespace-only values select L1 silently; known names are case-insensitive and stripped. | The original xfail, Codex's l2/empty/typo cases, plus whitespace, L9, no warning on known names, and an explicit argument that overrides env and still warns. |

All 25 findings are now FIXED (0 WONTFIX, 0 open). F-13, F-15 and F-24 were fixed Dec 4; the rest on Dec 5.

### Result after batch 3 (observed Sat Dec 5, 2026, evening)
| Item | After batch 2 | After batch 3 (`ca727d2` / `ebd1c91`) |
|---|---|---|
| Tests | 587: 581 passed, 6 xfail, 0 failed | 614: 614 passed, 0 xfail, 0 failed |
| Open findings | 5 (F-10, F-11, F-12, F-20, F-25) | 0 (all 25 FIXED, 0 WONTFIX) |
| `scripts/test.sh --flake 3` | identical x3 (581 passed, 6 xfail) | identical x3 (614 passed each) |
| `harness.py` coverage | 894/940 lines (94.2%), 347/378 branches (91.8%) | 913/959 lines (94.3%), 357/388 branches (92.0%) |
| Mutation (`harness.py`, whole file) | 2032/3088 killed, plus 6 timeouts (65.8%; 66.0% with timeouts); 1040 survived, 10 no tests | 2072/3122 killed, plus 6 timeouts (66.4%; 66.6% with timeouts); 1034 survived, 10 no tests. Scope is the whole file, same as batch 2. |

CI: https://github.com/johnsonjr/pele-harness/actions/runs/47567220502 (batch 3, green).

### Codex grind round 1 (Dec 5 night; no new findings, reviewed patches)
| Item | Commit | Outcome |
|---|---|---|
| g4 inspect_bytes exact-verdict tests | `df86358` | Landed as drafted (tests only). |
| g3 loopback chaos proxy (B16) | `52fcd39` | Landed as drafted (tests only). |
| g1 exec screen (B39) | `9d8a4e4` | Reworked: screen fails open on any exception; the `<workdir>/eval` rule was dropped (a folder named eval inside the workdir may be task data); ordinary-command corpus and fail-open tests added. |
| g2 request linter (B09) | `731d926` | Reworked: new `PELE_REQUEST_LINT` = `repair` (default: logged repairs, warn and send unchanged on the rest) / `strict` (Codex's raise) / `off`. |
| g5 canary switches + `tools/canary_compare.py` | `c20d98d` | Landed as drafted (switches default on, tool offline). |

After round 1: 957 passed, 0 xfail; flake x3 identical; `harness.py` coverage 96%; mutation 3,205 killed + 14 timeouts of 3,997 (80.5%), up from 66.4%.

### Codex round 2 (Dec 5 night; reviewed PRs, no new findings)
| PR | Merge | Outcome |
|---|---|---|
| #3 `codex/r2-tool-args` | `cba47ab` | Merged as drafted. PELE tool arguments are validated with short, actionable errors; unknown fields are rejected (not silently ignored). |
| #1 `codex/r2-shell-screen` | `070bc6a` | Merged as drafted. Probed 22 ordinary commands (0 false positives) and 10 protected writes (0 misses). |
| #4 `codex/r2-long-session` | `3938b19` | Merged as drafted. Compaction keeps the latest user instruction and unresolved tool-call blocks; a forced compaction that hits the deadline ends the run. |
| #2 `codex/r2-e2e-serve` | `358650a` | Merged; conflict with #3/#4 resolved. `temperature`/`top_p`/`top_k`/`budget_tokens` are removed in repair mode (logged) and raise in strict mode; the kit's `docs/models.md` says Claude Opus 5.5 returns 400 for them. |

After round 2: 1,243 passed; flake x3 identical; coverage harness 98%, agent_core 67%, serve 100%; mutation 3,886 killed + 18 timeouts of 4,487 (87.0%).
