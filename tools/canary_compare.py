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

"""Compare two saved PELE canary runs. See context/canary_compare.py.context.md."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import random
import re
from statistics import mean, quantiles


BOOTSTRAP_SAMPLES = 10_000
ARTIFACT_LOG_PREFIX = "harness: pele: artifact log "


@dataclass(frozen=True)
class TaskResult:
    reward: float
    tokens: int | None
    cost_usd: float | None
    gate_rounds: int | None
    status: str
    measured: bool
    delivery: str | None


def count(value, field: str) -> int | None:
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"{field} must be a nonnegative integer or null")
    return value


def number(value, field: str) -> float:
    if type(value) not in (int, float) or value < 0 or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite nonnegative number")
    return float(value)


def read_gate_rounds(root: Path, submission, trial) -> int | None:
    """Read the final harness counters from the evaluator transcript, when present."""
    if not isinstance(submission, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", submission):
        return None
    if not isinstance(trial, str) or not re.match(r"attempt[0-9]+/", trial):
        return None
    transcript = root / trial / "agent" / f"{submission}.txt"
    if transcript.resolve() != transcript or not transcript.is_file():
        return None
    with transcript.open(encoding="utf-8", errors="replace") as file:
        for line in file:
            if line.startswith(ARTIFACT_LOG_PREFIX):
                try:
                    summary = json.loads(line.removeprefix(ARTIFACT_LOG_PREFIX))
                except json.JSONDecodeError:
                    continue  # the evaluator can truncate long log frames
                if isinstance(summary, dict) and "gate_rounds" in summary:
                    return count(summary["gate_rounds"], "gate_rounds")
    return None


def read_rows(path: Path) -> tuple[list, str | None]:
    if path.suffix == ".jsonl":
        rows = []
        with path.open(encoding="utf-8") as file:
            for line_number, line in enumerate(file, 1):
                if line.strip():
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"line {line_number}: {exc.msg}") from exc
        return rows, None
    value = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(value, list):
        return value, None
    if isinstance(value, dict) and isinstance(value.get("tasks"), list):
        return value["tasks"], value.get("submission")
    raise ValueError("expected an array of tasks or an object with a tasks array")


def load_run(root: Path) -> dict[str, TaskResult]:
    root = root.resolve()
    paths = [root / name for name in ("results.json", "results.jsonl") if (root / name).is_file()]
    if len(paths) != 1:
        raise ValueError(f"{root}: expected exactly one of results.json and results.jsonl")
    path = paths[0]
    where = str(path)
    try:
        rows, submission = read_rows(path)
        if not rows:
            raise ValueError("no tasks")
        results = {}
        for index, row in enumerate(rows, 1):
            where = f"{path} (row {index})"
            if not isinstance(row, dict):
                raise ValueError("expected a task object")
            task_id = row.get("task_id", row.get("id"))
            if not isinstance(task_id, str) or not task_id.strip():
                raise ValueError("expected a nonempty task_id")
            where += f" {task_id!r}"
            if task_id in results:
                raise ValueError("duplicate task ID")
            status = row.get("final_status", row.get("status"))
            if not isinstance(status, str) or not status.strip():
                raise ValueError("expected a nonempty final_status")
            # The official evaluator's raw rewards can have different scales across tasks.
            reward = number(row.get("score", row.get("reward")), "reward/score")
            if reward > 1:
                raise ValueError("reward/score must be normalized to [0, 1]")
            tokens = row.get("tokens")
            if isinstance(tokens, dict):
                # Evaluator input already includes cache reads.
                keys = ("input", "output")
                tokens = (total([count(tokens.get(key, 0), f"tokens.{key}") for key in keys])
                          if tokens.keys() & set(keys) else None)
            tokens = count(tokens, "tokens")
            cost = row.get("cost_usd")
            rounds = count(row.get("gate_rounds"), "gate_rounds")
            if rounds is None:
                rounds = read_gate_rounds(root, submission, row.get("trial"))
            delivery = row.get("delivery")
            if delivery is not None and not isinstance(delivery, str):
                raise ValueError("delivery must be a string or null")
            measured = row.get("measured", True)
            if type(measured) is not bool:
                raise ValueError("measured must be a boolean")
            results[task_id] = TaskResult(
                reward, tokens, None if cost is None else number(cost, "cost_usd"),
                rounds, status, measured, delivery,
            )
        return results
    except (OSError, ValueError, OverflowError) as exc:
        raise ValueError(f"{where}: {exc}") from exc


def paired_interval(deltas: list[float]) -> tuple[float, float]:
    rng = random.Random(0)
    means = [mean(rng.choices(deltas, k=len(deltas))) for _ in range(BOOTSTRAP_SAMPLES)]
    cutoffs = quantiles(means, n=40, method="inclusive")
    return cutoffs[0], cutoffs[-1]


def display(value: float | int | None, signed: bool = False) -> str:
    if value is None:
        return "n/a"
    precision = ".6g" if isinstance(value, float) else "d"
    return format(value, ("+" if signed else "") + precision)


def paired_value(off: float | int | None, on: float | int | None) -> str:
    delta = "" if off is None or on is None else f" ({display(on - off, signed=True)})"
    return f"{display(off)} → {display(on)}{delta}"


def total(values: list[float | int | None]) -> float | int | None:
    known = [value for value in values if value is not None]
    return sum(known) if len(known) == len(values) else None


def per_point(cost, reward: float) -> float | None:
    return cost / reward if cost is not None and reward > 0 else None


def cell(value: str) -> str:
    return " ".join(value.split()).replace("\\", "\\\\").replace("|", r"\|")


def report(on: dict[str, TaskResult], off: dict[str, TaskResult]) -> str:
    if on.keys() != off.keys():
        only_on = ", ".join(sorted(on.keys() - off.keys())) or "none"
        only_off = ", ".join(sorted(off.keys() - on.keys())) or "none"
        raise ValueError(f"task IDs differ (gate on only: {only_on}; gate off only: {only_off})")
    ids = sorted(on)
    deltas = [on[key].reward - off[key].reward for key in ids]
    low, high = paired_interval(deltas)
    lines = [
        "# Paired canary comparison",
        "",
        f"{len(ids)} paired tasks. Values are gate off → gate on (delta = on − off).",
        "",
        f"- Mean reward delta {mean(deltas):+.6g} (paired bootstrap 95% CI [{low:+.6g}, {high:+.6g}]).",
        f"- Wins / losses / ties {sum(d > 0 for d in deltas)} / {sum(d < 0 for d in deltas)} / {deltas.count(0)}.",
        f"- Unmeasured tasks (off → on) {sum(not r.measured for r in off.values())} → "
        f"{sum(not r.measured for r in on.values())}.",
    ]
    reward_off = sum(r.reward for r in off.values())
    reward_on = sum(r.reward for r in on.values())
    for label, field in (("Tokens", "tokens"), ("Cost (USD)", "cost_usd")):
        off_total = total([getattr(r, field) for r in off.values()])
        on_total = total([getattr(r, field) for r in on.values()])
        lines.append(f"- {label} total {paired_value(off_total, on_total)}.")
        lines.append(f"- {label} per reward point "
                     f"{paired_value(per_point(off_total, reward_off), per_point(on_total, reward_on))}.")
        added = None if on_total is None or off_total is None else on_total - off_total
        incremental = per_point(added, sum(deltas))
        lines.append(f"- Incremental {label.lower()} per added reward point {display(incremental)}.")

    lines += [
        "",
        "| Task | Reward | Tokens | Cost (USD) | Gate rounds | Final status | Delivery |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for key in ids:
        before, after = off[key], on[key]
        columns = [cell(key)]
        for field in ("reward", "tokens", "cost_usd", "gate_rounds"):
            columns.append(paired_value(getattr(before, field), getattr(after, field)))
        columns.append(f"{cell(before.status)} → {cell(after.status)}")
        columns.append(f"{cell(before.delivery or 'n/a')} → {cell(after.delivery or 'n/a')}")
        lines.append("| " + " | ".join(columns) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate_on", type=Path, help="directory for the gate-on run")
    parser.add_argument("gate_off", type=Path, help="directory for the gate-off run")
    args = parser.parse_args(argv)
    try:
        print(report(load_run(args.gate_on), load_run(args.gate_off)))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
