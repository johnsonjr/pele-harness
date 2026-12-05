# context brief: GitOps (local commit → GitHub → CI)

The public repo is [johnsonjr/pele-harness](https://github.com/johnsonjr/pele-harness). Only this entry repo is pushed. `pele-evidence` and the hackathon-harness run files stay local.

## Flow
1. Commit on `main` in `/workspace/pele-entry` (leave the tree clean).
2. Run `scripts/gitops-push.sh`. It refuses a dirty tree, runs a local secret scan, runs `scripts/test.sh --fast`, re-runs the integrity write-deny tests, then `git push origin main`.
3. GitHub Actions (`.github/workflows/ci.yml`) is the remote gate: offline tests with coverage, a gitleaks secret scan, and the official kit (`validate` + `check`, including the Docker build) against `google-research/ple` pinned at `5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2`.
4. Watch the run at https://github.com/johnsonjr/pele-harness/actions

A `pre-push` hook does the secret scan and fast tests if you push with plain `git push`. Install it once with `scripts/install-hooks.sh` (hooks in `.git/hooks` are not versioned).

Push auth is HTTPS only (SSH egress from the box is blocked). A repo-local credential helper reads `$PELE_GH_TOKEN`. Never print, log, or commit that value.

## CI rules
- No paid model calls. `MODEL_PROXY_URL` and `MODEL_PROXY_KEY` in the kit job are obvious dummy values in plain env, not secrets. After a successful Docker build, later model-connectivity stages are expected to fail without a real proxy; `scripts/ci-kit-check.sh` treats yaml + files + build as the CI bar.
- `kit artifacts` is skipped: there is no `artifacts/` yet; those come from `eval/run.py` after the freeze (a paid run).
- The entry checkout is unshallow (`fetch-depth: 0`) so the kit can measure full git history against the 1 GiB repo limit.
- Mutation testing is not run in CI.

## Freeze (after Sun Dec 27, 2026, 11:59 PM ET)
Stage 2 uses the commit SHA at the top of the Writeup. After the harness freeze (B25), any pushed code change forces a full 29-task re-run and a new SHA. Do not push harness changes after freeze unless JJ has approved that re-run.
