# pele-harness

Agent harness entry for the Physical-Engineering's Last Exam (PELE) competition. Work in progress: no
`artifacts/` yet. They come only from `eval/run.py` after the harness freeze, with a budget JJ sets first.

Built on the Apache-2.0 `custom-openai` sample from google-research/ple @ 5cf736f.

| File | Role |
|---|---|
| `serve.py` | Thin entry point: `taskbridge.run(harness.solve)` |
| `harness.py` | Phase controller, completion gate, constraint register, checkers, critic, artifact log, budget knob |
| `agent_core.py` | The sample's tool loop and model client, plus three hooks that `harness.py` uses |
| `taskbridge.py` | The organizers' protocol library, unmodified |
| `submission.yaml` | Entry spec: `model_api`, install, serve, and env `PELE_BUDGET_LEVEL` |
| `tests/` | Offline unit tests with a fake session and a scripted model |
| `context/`, `AGENTS.md` | Reference briefs for coding agents |

Run the tests offline:

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest -q tests
```

`kit check` needs Docker, plus `MODEL_PROXY_URL` and `MODEL_PROXY_KEY`. See `context/00_INDEX.md`.

License: Apache-2.0 (`LICENSE`).

## GitOps

The public repo is [johnsonjr/pele-harness](https://github.com/johnsonjr/pele-harness). Commit locally, then:

```bash
scripts/install-hooks.sh          # once: pre-push secret scan + fast tests
scripts/gitops-push.sh            # clean tree required; pushes main and prints the Actions URL
```

CI (tests + coverage, secret scan, official `kit validate` / `kit check` including the Docker build) is the remote gate: https://github.com/johnsonjr/pele-harness/actions

CI never makes paid model calls. After Sunday Dec 27, 2026, 11:59 PM ET (harness freeze), the Writeup uses the commit SHA, and a pushed code change forces a full dev re-run. Details: `context/gitops.context.md`.
