# Hardness test plan (pele-harness)

Written Dec 3, 2026 (America/Toronto). Scope: `harness.py`, `serve.py`, `agent_core.py` (hooks only), `taskbridge.py` (as used by `serve.py`), and `submission.yaml`. Rules for this suite:
- Offline only: no Docker, no model, no paid calls, nothing pushed.
- Harness code is **not** changed to make tests pass. A test that shows a defect is marked `xfail(strict=True, reason="F-xx ...")`. It shows as XFAIL while the defect exists, and turns into a failing XPASS once someone fixes the code, which forces the marker to be removed. Each `F-xx` is written up in `FINDINGS.md`.

## How the role passes were run
This was planned as a multi-agent run. The executor that ran it had no tool for starting sub-agents, so each role ran as a separate pass in this one session, one after another. The record below is honest about that.

| # | Role | Output | Status |
|---|---|---|---|
| 1 | Test Architect | This plan: frameworks, area-to-technique map, fixtures, marker scheme | done |
| 2 | Implementer A: gate and formulas | `test_h1_gate.py`, `test_h2_checkers.py` | done |
| 3 | Implementer B: phases and critic | `test_h3_phases.py`, `test_h4_critic.py` | done |
| 4 | Implementer C: protocol and submission.yaml | `test_h5_protocol.py`, `test_h6_submission.py` | done |
| 5 | Reliability | Full suite 3 times in a row, with random Hypothesis seeds; flake table in `FINDINGS.md` | done |
| 6 | Reviewer | Coverage (line + branch) and mutation score; gap critique in `FINDINGS.md` ("Reviewer pass") | done |

## Frameworks chosen
| Tool | Why |
|---|---|
| **pytest** 9.2 | The de facto Python runner. It has fixtures, markers and parametrize, and the 25 original tests already use it. |
| **Hypothesis** 6.x | The standard property-based tester for Python. It explores numeric edge cases (NaN, inf, subnormals, huge values) and arbitrary text for the extractor and critic parser. Profiles: `dev` (100 examples), and `ci` (300 examples, no deadline) selected with `HYPOTHESIS_PROFILE`. |
| **pytest-asyncio** 1.x + **websockets** 15.0.1 | `asyncio_mode = auto` runs `async def` tests. The protocol tests use the same websockets version the entry ships, acting as an in-process evaluator client against `taskbridge.serve_forever`, plus one real `serve.py` subprocess. |
| **pytest-cov** (coverage.py 7) | Line and branch coverage of `harness`, `agent_core`, `serve` and `taskbridge`. |
| **pytest-timeout** | A hung WebSocket test must fail, not stall the suite. 60 s default, set per test where needed. |
| **mutmut** 3.x (optional) | Mutation testing on `harness.py`, aimed at the formula checks and the gate. It measures whether the tests notice wrong arithmetic or a flipped comparison. Run with `scripts/test.sh --mutation`. |

The config lives in `pyproject.toml` (`[tool.pytest.ini_options]`, `[tool.coverage.*]`, `[tool.mutmut]`). The single entry point is `scripts/test.sh` (`--flake N`, `--mutation`).

## Area map
| Area | Marker | Techniques | Fixtures and helpers (`tests/hardness/_hard.py`) |
|---|---|---|---|
| 1. Completion gate | `area1` | Table-driven parametrize over edge-case deliverables, using a **real temp-dir filesystem** that stands in for the task container (symlinks, directories, sparse files over 10 MB, unicode names, mtimes). Hypothesis on extractor robustness: it never raises, and every path it returns is absolute and normalized. | `FsSession` (tmp_path-backed `read_result`/`exec find`/`write_file` with the evaluator's 10 MB truncation), `make_xlsx` |
| 2. Formula checks | `area2` | Hand-computed oracles, exact-limit boundaries (5.000%, ±1e-9), zero, negative, NaN, inf, wrong types, missing keys, the B-01 public values (3.9218 V, 1.885%, 4.633%, 5.562% at 20 A). Hypothesis: results are finite or an `error:` string, never an exception; scaling laws hold (affinity, linearity in I and L); unit round-trip identity. | `run(name, **args)`, which returns parsed JSON or an error string |
| 3. Phases and time budget | `area3` | Fake clock, budgets of 0, negative, 1 s, 60 s, 600 s and 6 h, and an exceeded budget. Hypothesis: phase order never goes backwards over elapsed time, and the end of the budget is always P5. Agent-loop runs with a shrinking `time_left` check that the run still ends with a final message and the artifact log. | `ClockSession` (scripted `time_left`), scripted `complete()` |
| 4. Critic | `area4` | A deterministic fake critic that lists unmet asks. Checks: weak outputs are sent back and strong ones accepted; monotonicity (more good deliverables never means more FAIL lines, a Hypothesis property); keyword stuffing in the answer cannot pass the gate; empty or garbage critic output; the parser against prose braces, fences and two JSON objects. | `FakeCritic` |
| 5. WebSocket protocol | `area5` | An in-process evaluator client against `taskbridge.serve_forever(harness.solve)` with a scripted model. Cases: malformed JSON, missing or unknown type, wrong protocol version, an oversize frame over 16 MiB, binary frames, a drop mid-task, results answered out of order, unknown or duplicate result ids, cancel when a request is never answered, a full task loop. Plus one real `serve.py` subprocess on `$PORT`. | `server` fixture (free port), `MiniEvaluator` (answers `read_file`/`write_file`/`exec` from an in-memory FS) |
| 6. submission.yaml | `area6` | `kit.spec.parse`/`validate`/`fill` from the organizers' repo on the real file and on mutated copies (reserved env, `${}`, unknown placeholder, missing serve, bad model). The `{src}`/`{port}` substitution is run as a real process under `bash -c` with `/opt/harness` remapped to the repo. Cases: the server listens on `$PORT`; with no `PORT` it falls back to 8765; a bad venv path exits 127. | `kit_spec` fixture (skips if the kit repo is missing) |

## Pass criteria
- The original 25 tests stay green.
- Every new test passes or is a strict xfail linked to a finding. No unexplained failures.
- Coverage is reported, not gated.
- 3 consecutive runs give identical outcomes.
