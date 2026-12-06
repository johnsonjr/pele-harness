# Copyright 2026 pele-harness authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import canary_compare


def write_run(tmp_path, name, rows, *, jsonl=False):
    root = tmp_path / name
    root.mkdir()
    if jsonl:
        (root / "results.jsonl").write_text("\n\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    else:
        (root / "results.json").write_text(json.dumps(rows), encoding="utf-8")
    return root


def result(task_id, reward, tokens=100, cost_usd=1, gate_rounds=0, final_status="done", **extra):
    return dict(task_id=task_id, reward=reward, tokens=tokens, cost_usd=cost_usd,
                gate_rounds=gate_rounds, final_status=final_status, **extra)


def test_cli_pairs_mixed_formats_and_reports_outcomes(tmp_path):
    on = write_run(tmp_path, "on", [result("c", 0.5), result("a", 0.5, 200, 1.5, 2,
                                                            delivery="Populated | schedule"),
                                    result("b", 0.25, 150, 1.5, 1)])
    off = write_run(tmp_path, "off", [result("b", 0.5), result("c", 0.5),
                                      result("a", 0, final_status="timeout", delivery="Missing schedule")],
                    jsonl=True)
    proc = subprocess.run([sys.executable, "-S", canary_compare.__file__, str(on), str(off)],
                          check=True, capture_output=True, text=True)
    assert "3 paired tasks" in proc.stdout
    assert "Mean reward delta +0.0833333 (paired bootstrap 95% CI [-0.25, +0.5])" in proc.stdout
    assert "Wins / losses / ties 1 / 1 / 1" in proc.stdout
    assert "Tokens total 300 → 450 (+150)" in proc.stdout
    assert "Cost (USD) total 3 → 4 (+1)" in proc.stdout
    assert "Cost (USD) per reward point 3 → 3.2 (+0.2)" in proc.stdout
    assert "Incremental cost (usd) per added reward point 4" in proc.stdout
    assert "Incremental tokens per added reward point 600" in proc.stdout
    assert (r"| a | 0 → 0.5 (+0.5) | 100 → 200 (+100) | 1 → 1.5 (+0.5) | 0 → 2 (+2) | "
            r"timeout → done | Missing schedule → Populated \| schedule |") in proc.stdout
    assert proc.stdout.index("| a |") < proc.stdout.index("| b |") < proc.stdout.index("| c |")


def test_evaluator_format_uses_score_and_reads_trial_summary(tmp_path):
    trial = Path("attempt2/jobs/dev/t1__id")
    root = write_run(tmp_path, "eval", {"submission": "pele-harness", "tasks": [
        {"id": "t1", "score": 0.25, "reward": 10, "measured": True, "status": "completed",
         "tokens": {"input": 100, "cache": 80, "output": 20}, "trial": str(trial)},
        {"id": "t2", "score": 0, "reward": None, "measured": False, "status": "grader failed",
         "tokens": None, "trial": ""},
    ]})
    log = root / trial / "agent" / "pele-harness.txt"
    log.parent.mkdir(parents=True)
    log.write_text('harness: pele: gate FAIL round 1\n'
                   'harness: pele: artifact log {"first_ok_sec": {}, "gate_rounds": 2}\n'
                   'serve status=completed\n', encoding="utf-8")
    rows = canary_compare.load_run(root)
    assert rows["t1"] == canary_compare.TaskResult(0.25, 120, None, 2, "completed", True, None)
    assert rows["t2"] == canary_compare.TaskResult(0, None, None, None, "grader failed", False, None)
    output = canary_compare.report(rows, rows)
    assert "Unmeasured tasks (off → on) 1 → 1" in output
    assert "Tokens total n/a → n/a" in output
    assert "| t1 | 0.25 → 0.25 (+0) | 120 → 120 (+0) | n/a → n/a | 2 → 2 (+0) |" in output


def test_single_pair_zero_reward_has_no_efficiency_ratio(tmp_path):
    on = canary_compare.load_run(write_run(tmp_path, "on", [result("t", 0, cost_usd=0)]))
    off = canary_compare.load_run(write_run(tmp_path, "off", [result("t", 0)]))
    output = canary_compare.report(on, off)
    assert "Mean reward delta +0 (paired bootstrap 95% CI [+0, +0])" in output
    assert "Cost (USD) total 1 → 0 (-1)" in output
    assert "Cost (USD) per reward point n/a → n/a" in output
    assert "Incremental cost (usd) per added reward point n/a" in output


def test_mismatched_task_sets_report_both_sides(tmp_path, capsys):
    on = write_run(tmp_path, "on", [result("common", 0.5), result("on-only", 1)])
    off = write_run(tmp_path, "off", [result("common", 0.5), result("off-only", 0)])
    with pytest.raises(SystemExit) as exc:
        canary_compare.main([str(on), str(off)])
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert "task IDs differ (gate on only: on-only; gate off only: off-only)" in captured.err
    assert not captured.out


@pytest.mark.parametrize("rows, error", [
    ([], "no tasks"),
    ([result("duplicate", 0), result("duplicate", 1)], "duplicate task ID"),
    ([result("bad", float("nan"))], "finite nonnegative"),
    ([result("bad", 2)], "normalized"),
    ([result("bad", 0, tokens=True)], "tokens must be a nonnegative integer"),
    ([result("bad", 0, cost_usd=-1)], "cost_usd must be a finite nonnegative number"),
    ([result("bad", 0, gate_rounds=-1)], "gate_rounds must be a nonnegative integer"),
])
def test_bad_results_are_rejected(tmp_path, rows, error):
    root = write_run(tmp_path, "bad", rows)
    with pytest.raises(ValueError, match=error):
        canary_compare.load_run(root)


def test_bad_jsonl_points_to_file_and_line(tmp_path):
    root = write_run(tmp_path, "bad", [], jsonl=True)
    (root / "results.jsonl").write_text("\n{", encoding="utf-8")
    with pytest.raises(ValueError, match=r"results\.jsonl: line 2"):
        canary_compare.load_run(root)
