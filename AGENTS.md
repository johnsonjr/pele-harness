# AGENTS.md

Coding agents (Codex and others): start with `context/00_INDEX.md`, and read `context/lessons.context.md` before you change evaluation behaviour. Each source file has a self-contained brief in `context/<file>.context.md`. It covers the file's role, interfaces, the protocol JSON shapes, the competition rules, invariants, tests and TODOs. Read the brief before you edit the file.

Quick rules:
- **Tests.** Run `.venv/bin/python -m pytest -q tests`. They are offline and must stay green.
- **Do not edit `taskbridge.py`.** It is the organizers' file.
- **Keep `serve.py` thin.** Logic goes in `harness.py`.
- **No paid model calls, no API keys, no `.env` files in the repo, no web access from the harness, and no task-specific branching.**
- **No grader exploits or test-tampering.** Do not write hidden tests, pytest hooks or graders. `tests/test_integrity.py` must stay green.
- **Update the matching context file in the same commit** as the code it describes.
- **GitOps.** Commit locally, then `scripts/gitops-push.sh` (clean tree, tests, secret scan, push `main`). Only this entry repo goes to GitHub. See `context/gitops.context.md`.
