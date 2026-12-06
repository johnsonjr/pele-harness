# Paired gate canary

Run the comparison offline once both evaluation directories are available.

```bash
python tools/canary_compare.py runs/gate-on runs/gate-off > canary.md
```

For a gate-only comparison, set `PELE_CRITIC=0` in both arms. Use `PELE_GATE=1` for the first arm and `PELE_GATE=0` for the second. Set these in the serve process environment. For the evaluator's managed containers, use quoted strings under `env:` in each local run's `submission.yaml` and record that config diff. Keep the task IDs, task revision, model, judge, budget, limits and any available seeds matched. The repo plan calls for a prespecified canary of at least ten tasks. See [the comparison rules](lessons.context.md).

## Input

The tool reads a single `results.json` or `results.jsonl` per directory. It accepts the evaluator's native `results.json` with a `tasks` array, `id`, normalized `score`, `status`, `measured` and the `tokens` breakdown. `score` takes precedence over raw `reward`. Total tokens are `input + output` because cached input is already included in `input`. The evaluator's zero scores for unmeasured tasks are included, with the number of unmeasured tasks displayed for each arm. When the trial transcript is present, the tool reads `gate_rounds` from the final `pele: artifact log` line in `agent/<submission>.txt` for that row's trial. A gate round counts a failed gate that sent the model back to repair its work. Polls and passing checks do not add rounds. [Pinned evaluator result schema](https://github.com/google-research/ple/blob/5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2/eval/run.py#L203-L225) · [Pinned transcript writer](https://github.com/google-research/ple/blob/5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2/kit/harbor_agent.py#L789-L833)

For portable fixtures or a curated run summary, use a JSON array of task objects or one object per line in JSONL. For example, this is one synthetic task row.

```json
{"task_id":"sample-task","reward":0.75,"tokens":1200,"cost_usd":0.04,"gate_rounds":1,"final_status":"done","delivery":"Exported a populated schedule after the gate flagged the missing file"}
```

`task_id` and `final_status` are nonempty strings. `reward` is a finite normalized score from 0 to 1. `tokens` and `gate_rounds` are nonnegative integer counts. `cost_usd` is a finite nonnegative number. The last three fields and the `delivery` note may be absent or `null`. An explicit zero records an observed zero. IDs must be unique in each run, and both runs must contain the exact same IDs. Keep zero-score and failed tasks in the input.

The evaluator does not report billed dollars or describe the content of a repaired deliverable. Add `cost_usd` and `delivery` to task rows in a local copy of its results, or use the portable format. Use the same cost scope in both arms, and include retry charges in that scope when available. For a delivery note, record a brief observation grounded in the saved output, such as a new populated file, a corrected hard limit, or a confirmed app action. Keep the matching trace and final output for the writeup, including a regression or ineffective repair if one occurred.

## Output

The Markdown table shows each score, token count, dollar cost and gate round count as off → on, with on-minus-off deltas where both are known. It also shows the two final statuses and delivery notes. A win or loss is a positive or negative reward delta, and equal scores tie. The mean delta gives equal weight to each task. The 95% percentile interval resamples the task deltas with replacement 10,000 times using a fixed seed. A single pair gives a point interval. The interval reflects variation across sampled tasks, with model and judge variation from repeated runs outside its scope.

For each arm, tokens or dollars per reward point are the corresponding run total divided by the sum of normalized task rewards. The incremental ratios divide the on-minus-off token or cost total by the total reward gain and are defined for a positive gain. A run total with missing values, a ratio with incomplete costs, or a ratio with a zero denominator is shown as `n/a`. Report the cost scope alongside the numbers because native token usage covers the recorded harness trial and may omit retries, grading and infrastructure spend.
