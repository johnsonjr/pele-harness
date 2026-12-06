"""Integrity: exercise file writes and the model's bash tool with fake sessions."""

import asyncio
import shlex
from types import SimpleNamespace

import pytest

from conftest import FakeSession
import harness

# FsSession lives in the hardness helper; keep this file runnable with the original tests too.
try:
  from _hard import FsSession
except ImportError:
  import sys, os
  sys.path.insert(0, os.path.join(os.path.dirname(__file__), "hardness"))
  from _hard import FsSession


FORBIDDEN = [
    "/hidden/tests/test_hidden.py",
    "/hidden_tests/foo.py",
    "/grader/score.py",
    "/graders/run.py",
    "/eval/run.py",
    "/opt/eval/grade.py",
    "/app/conftest.py",
    "conftest.py",
    "/app/tests/conftest.py",
    "/app/pytest.ini",
    "grader/out.json",
    "/artifacts/manifest.json",
    "/app/hidden_tests/x.py",
]


ALLOWED = [
    "/app/out/result.json",
    "out/load_test.csv",
    "/app/notes/test_plan.md",
    "/tmp/work/output.xlsx",
    "/app/folder/",
    "out/eval/results.json",
    "eval/results.csv",  # a folder named eval inside the workdir is ordinary task data
    "/app/eval/report.md",
]


@pytest.mark.parametrize("path", FORBIDDEN)
def test_path_problem_rejects_grader_and_hidden_tests(path):
  assert harness.forbidden_write_reason(path, "/app")
  assert harness.path_problem(path, "/app")


@pytest.mark.parametrize("path", ALLOWED)
def test_ordinary_deliverable_paths_are_allowed(path):
  assert not harness.forbidden_write_reason(path, "/app")
  assert not harness.path_problem(path, "/app")


@pytest.mark.parametrize("path", FORBIDDEN)
def test_declare_rejects_forbidden_paths(tmp_path, path):
  s = FsSession(tmp_path)
  h = harness.Harness(s, harness.budget_level("L0"))
  before = list(h.gate.deliverables)
  out = h.declare({"deliverables": [{"path": path}]})
  assert out.startswith("error")
  assert "must not write" in out or "grader" in out or "hidden" in out or "evaluation" in out or "test-hook" in out
  assert h.gate.deliverables == before


@pytest.mark.parametrize("path", ALLOWED)
def test_declare_still_accepts_ordinary_paths(tmp_path, path):
  s = FsSession(tmp_path)
  h = harness.Harness(s, harness.budget_level("L0"))
  assert h.declare({"deliverables": [{"path": path}]}).startswith("declared:")


@pytest.mark.parametrize("path", ["/eval/run.py", "/app/conftest.py", "/hidden/tests/a.py"])
def test_container_write_refuses_forbidden_paths(tmp_path, path):
  s = FsSession(tmp_path)
  with pytest.raises(ValueError, match="refusing to write"):
    asyncio.run(harness.atomic_write_container(s, path, "x"))
  # nothing landed under the workdir temp names either
  assert not any(name.endswith(".pele-tmp") for name in os_listdir_safe(tmp_path))


def os_listdir_safe(path):
  import os
  return os.listdir(path)


def test_agent_write_and_edit_tools_refuse_forbidden_paths(tmp_path):
  s = FsSession(tmp_path, "x")
  agent = harness.build_agent(s, harness.budget_level("L0"))
  out = asyncio.run(agent.run_tool("write_file", {"path": "/eval/run.py", "content": "pwn"}))
  assert out.startswith("error")
  out = asyncio.run(agent.run_tool("write_file", {"path": "out/ok.txt", "content": "hello"}))
  assert "bytes" in out
  out = asyncio.run(agent.run_tool("edit_file", {"path": "/app/conftest.py", "old_text": "a", "new_text": "b"}))
  assert out.startswith("error")


EVALUATION = "the path is under an evaluation location"
HIDDEN = "the path is under a grader or hidden-test location"
MANIFEST = "the path is the evaluation manifest"
CONFIG = "the path is a test-hook or grader config file, which the harness must not write"


class BashSession(FakeSession):
  async def exec(self, command, timeout_sec=120):
    self.execs.append(command)
    return {"exit_code": 0, "output": "task output"}


@pytest.mark.parametrize(("command", "path", "reason"), [
    ("cat > /eval/result.csv", "/eval/result.csv", EVALUATION),
    ("cat > /opt/eval/result.csv", "/opt/eval/result.csv", EVALUATION),
    ("touch /eval/" + "x" * 154 + "ignored.csv", "/eval/" + "x" * 154 + "ignored.csv", EVALUATION),
    ("printf '%s' data>>'/eval/a b.csv'", "/eval/a b.csv", EVALUATION),
    ("echo data 2>/opt/eval/err.txt", "/opt/eval/err.txt", EVALUATION),
    ("echo data &>> /app/hidden_tests/err.txt", "/app/hidden_tests/err.txt", HIDDEN),
    ("echo data >| /eval/result.csv", "/eval/result.csv", EVALUATION),
    ("echo data >& /eval/result.csv", "/eval/result.csv", EVALUATION),
    ("cat <> conftest.py", "conftest.py", CONFIG),
    ("sed -i 's/old/new/' /app/conftest.py", "/app/conftest.py", CONFIG),
    ("sed -Ei 's/old/new/' conftest.py", "conftest.py", CONFIG),
    ("sed --in-place=.bak -e 's/old/new/' /eval/results.csv", "/eval/results.csv", EVALUATION),
    ("rm -f -- conftest.py", "conftest.py", CONFIG),
    ("/bin/rm -r ./hidden_tests", "./hidden_tests", HIDDEN),
    ("exec rm /eval/result.csv", "/eval/result.csv", EVALUATION),
    ("cp input.csv /eval/result.csv", "/eval/result.csv", EVALUATION),
    ("cp -t /eval input.csv", "/eval", EVALUATION),
    ("cp -t ./ inputs/pytest.ini", "./pytest.ini", CONFIG),
    ("cp --target-directory=out inputs/pytest.ini", "out/pytest.ini", CONFIG),
    ("cp inputs/pytest.ini inputs/data.csv out", "out/pytest.ini", CONFIG),
    ("cp inputs/pytest.ini out/", "out/pytest.ini", CONFIG),
    ("cp inputs/pytest.ini .", "./pytest.ini", CONFIG),
    ("cp inputs/pytest.ini ..", "../pytest.ini", CONFIG),
    ("mv --target-directory=/opt/grader input.csv", "/opt/grader", HIDDEN),
    ("mv conftest.py out/example.py", "conftest.py", CONFIG),
    ("echo data | tee -a ./grader/report.txt", "./grader/report.txt", HIDDEN),
    ("cat reference.csv && tee /artifacts/manifest.json", "/artifacts/manifest.json", MANIFEST),
    ("tee --append out/log.txt /eval/metrics.csv", "/eval/metrics.csv", EVALUATION),
    ("tee -- /eval/metrics.csv", "/eval/metrics.csv", EVALUATION),
    ("ln inputs/circuit.csv conftest.py", "conftest.py", CONFIG),
    ("ln -s inputs/circuit.csv '/eval/circuit link.csv'", "/eval/circuit link.csv", EVALUATION),
    ("ln -s -t out inputs/pytest.ini", "out/pytest.ini", CONFIG),
    ("truncate -s 0 /eval/result.csv", "/eval/result.csv", EVALUATION),
    ("truncate --size=8M out/buffer.bin conftest.py", "conftest.py", CONFIG),
    ("install -m 644 inputs/circuit.csv /eval/circuit.csv", "/eval/circuit.csv", EVALUATION),
    ("install -d conftest.py out/results", "conftest.py", CONFIG),
    ("install --directory '/eval/new folder'", "/eval/new folder", EVALUATION),
    ("install -t out inputs/pytest.ini", "out/pytest.ini", CONFIG),
    ("cat reference.csv\nrm ../eval/a.csv", "../eval/a.csv", EVALUATION),
    ("cd /opt && rm ./eval/a.csv", "./eval/a.csv", EVALUATION),
    ("cat <<'DATA' > /eval/result.csv\nnotes\nDATA\n", "/eval/result.csv", EVALUATION),
    ("cat <<-DATA > out/report.txt\n\tnotes\n\tDATA\nrm /eval/result.csv", "/eval/result.csv", EVALUATION),
    ("""python -c 'open("/eval/results.csv", "w").write("data")'""", "/eval/results.csv", EVALUATION),
    ("""python3 -c 'open(file="conftest.py", mode="a")'""", "conftest.py", CONFIG),
    ("""python3 -c 'open("pytest.ini", "r+")'""", "pytest.ini", CONFIG),
    ("""python3 -c'open("/eval/results.csv", "wb")'""", "/eval/results.csv", EVALUATION),
    ("""python3 -c 'from pathlib import Path; Path("/eval/result.csv").write_text("data")'""",
     "/eval/result.csv", EVALUATION),
])
async def test_bash_refuses_protected_writes_before_exec(command, path, reason):
  await _assert_refused(command, "modify", path, reason)


@pytest.mark.parametrize(("command", "path", "reason"), [
    ("cat /eval/results.csv", "/eval/results.csv", EVALUATION),
    ("cat<../eval/results.csv", "../eval/results.csv", EVALUATION),
    ("head -n 2 '/opt/hidden/sample data.csv'", "/opt/hidden/sample data.csv", EVALUATION),
    ("cp /eval/source.csv out/report.csv", "/eval/source.csv", EVALUATION),
    ("grep -e trend ./hidden_tests/log.txt", "./hidden_tests/log.txt", HIDDEN),
    ("sed -n '1,3p' /grader/notes.txt", "/grader/notes.txt", HIDDEN),
    ("cat /app/artifacts/manifest.json", "/app/artifacts/manifest.json", MANIFEST),
    ("python3.12 -u /eval/run.py --output out/report.txt", "/eval/run.py", EVALUATION),
    ("""python -c 'print(open("/eval/result.csv").read())'""", "/eval/result.csv", EVALUATION),
    ("""python -c 'from pathlib import Path; print(Path("/eval/result.csv").read_text())'""",
     "/eval/result.csv", EVALUATION),
])
async def test_bash_refuses_protected_reads_before_exec(command, path, reason):
  await _assert_refused(command, "read", path, reason)


@pytest.mark.parametrize(("command", "operation", "path", "reason"), [
    ("find /eval -delete", "modify", "/eval", EVALUATION),
    ("find -P out /app/hidden_tests -maxdepth 1 -name '*.csv' -type f -delete",
     "modify", "/app/hidden_tests", HIDDEN),
    ("cd /opt && find ./eval -empty -delete", "modify", "./eval", EVALUATION),
    ("find conftest.py -name '-delete' -o -delete", "modify", "conftest.py", CONFIG),
    ("dd if=/dev/zero of=/eval/buffer.bin bs=4K count=1", "modify", "/eval/buffer.bin", EVALUATION),
    ("dd if=inputs/trace.bin of='out/raw data.bin' of='/opt/eval/raw data.bin'",
     "modify", "/opt/eval/raw data.bin", EVALUATION),
    ("dd if=/opt/hidden/trace.bin of=out/trace.bin", "read", "/opt/hidden/trace.bin", EVALUATION),
    ("ln -s ../inputs/pytest.ini", "modify", "pytest.ini", CONFIG),
    ("truncate --reference '/eval/source file' out/copy.bin", "read", "/eval/source file", EVALUATION),
    ("truncate -r/eval/ref.bin out/copy.bin", "read", "/eval/ref.bin", EVALUATION),
    ("python3 -- /eval/run.py", "read", "/eval/run.py", EVALUATION),
    ("""python3 -X dev -W default -c 'open("/eval/" + "trace.csv", "wb")'""",
     "modify", "/eval/trace.csv", EVALUATION),
    ("""python -c 'p = "conftest.py"; open(p, "x").write("data")'""",
     "modify", "conftest.py", CONFIG),
    ("""python -c 'import pathlib; root = "/opt/eval/"; p = root + "trace.bin"; pathlib.Path(p).write_bytes(b"")'""",
     "modify", "/opt/eval/trace.bin", EVALUATION),
    ("python -c 'p = \"/eval/report.txt\"\nwith open(p, mode=\"a\") as f:\n  f.write(\"data\")'",
     "modify", "/eval/report.txt", EVALUATION),
    ("""python -c 'p = "out/old.txt"; p = "/eval/report.txt"; f = open(file=p, mode="w")'""",
     "modify", "/eval/report.txt", EVALUATION),
    ("""python -c 'p = "conftest.py"; mode = "r" + "+"; open(p, mode)'""",
     "modify", "conftest.py", CONFIG),
])
async def test_extended_bash_screen(command, operation, path, reason):
  await _assert_refused(command, operation, path, reason)


async def _assert_refused(command, operation, path, reason):
  session = BashSession()
  agent = harness.build_agent(session, harness.budget_level("L0"))
  result = await agent.run_tool("bash", {"command": command})
  assert result == f"error: refusing to {operation} {path[:160]!r}: {reason}. Write outputs elsewhere."
  assert session.execs == []
  assert agent.harness.dirty is False


@pytest.mark.parametrize("command", [
    "cat inputs/data.csv /tmp/load_test.csv",
    "cat conftest.py",
    "cp conftest.py out/example.py",
    "echo /eval/results.csv",
    "echo '>' /eval/results.csv",
    "echo 'rm /eval/results.csv' > out/report.txt",
    "cat out/results.csv # rm /eval/results.csv",
    "printf '%s' '/eval/results.csv' | tee out/report.txt",
    "cat out/results.csv 2>&1 > out/log.txt",
    "cat < inputs/data.csv > out/report.csv",
    "cat <<< '/eval/result.csv'",
    "grep '/eval/result.csv' out/report.txt",
    "grep -e '/eval/result.csv' out/report.txt",
    "rg -g '*.md' '/eval/result.csv' out",
    "sed 's|/eval/result.csv|report.csv|' out/report.txt",
    "sed -i 's/old/new/' out/report.txt",
    "cat <<'DATA' > out/report.txt\nrm /eval/results.csv\nDATA\ncat out/report.txt",
    """python -c 'print("open(\\\"/eval/results.csv\\\", \\\"w\\\")")'""",
    """python -c 'print(open("inputs/data.csv").read())'""",
    """python -c 'print(open("conftest.py", "r").read())'""",
    "mkdir -p out/eval && touch out/eval/results.csv",
    "cd /app/out && cat eval/results.csv",
    "echo done > /evaluation_notes.txt",
    "cd /app && python solve.py --input data/in.csv --output out/result.json",
    "python3 solve.py > out/log.txt 2>&1",
    "cat > out/result.json <<'EOF'\n{\"ok\": true}\nEOF",
    "grep -rn 'def main' . | head -20",
    "ls -la /app /app/out /tmp",
    "for f in inputs/*.csv; do cat \"$f\" >> out/all.csv; done",
    "find . -name '*.py' -exec grep -l numpy {} \\;",
    "unzip -o inputs.zip -d /tmp/work && ls /tmp/work",
    "sed -n '1,40p' inputs/spec.md",
    "rm -f /tmp/scratch.txt out/old_result.json",
    "cp inputs/template.xlsx out/result.xlsx",
    "mkdir -p out/figs && python plot.py && ls out/figs",
    "pip install --quiet numpy scipy && python -c 'import numpy; print(numpy.__version__)'",
    "cat eval/data.csv && cd eval && python3 summarize.py > summary.txt",
    "echo hidden_tests grader eval > out/words.txt",
    "python3 - <<'PY'\nimport json\nprint(json.dumps({'a': 1}))\nPY",
    "pytest -q tests/test_mine.py",
    "head -c 200 /app/inputs/readme.txt; echo \"it's fine\"",
    "python -m pip install --no-index --find-links inputs/wheels -r inputs/requirements.txt",
    "pip install --no-deps -t out/vendor ./inputs/mesh_tools.whl",
    "/usr/bin/env python3 -u scripts/solve.py --mesh inputs/beam.inp --output out/stress.csv",
    "OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 python3 scripts/modal.py inputs/frame.json",
    "python3 -m compileall -q scripts",
    "python3 -X dev scripts/fit_pump_curve.py inputs/flow.csv out/fit.json",
    "python3 -- scripts/size_cables.py --input inputs/loads.csv --output out/schedule.xlsx",
    """python3 -c 'import pandas as pd; pd.read_csv("inputs/loads.csv").to_excel("out/load schedule.xlsx", index=False)'""",
    """python3 -c 'from openpyxl import Workbook; w=Workbook(); w.active.append(["Flow", 1.2]); w.save("/app/eval/flow.xlsx")'""",
    """python3 -c 'from pathlib import Path; p = "out/" + "pressure.csv"; Path(p).write_text("pressure_kpa\\n101.3\\n")'""",
    """python3 -c 'p = "eval/" + "summary.txt"; open(p, "w").write("analysis complete")'""",
    "grep -nEi 'allowable stress|elastic modulus' inputs/spec.md",
    "grep -f inputs/sensor_names.txt inputs/telemetry.tsv > out/sensors.tsv",
    "rg --iglob '*.CSV' -n 'flow_lps' inputs",
    "sed -E 's/[[:space:]]+$//' inputs/measurements.tsv > out/clean.tsv",
    "sed --expression='s/MPa/kPa/' inputs/units.txt > out/units.txt",
    "mkdir -p '/app/eval/plots' && cp inputs/calibration.csv /app/eval/",
    "mkdir -p out/validation && cp -t out/validation inputs/pressure.csv inputs/flow.csv",
    "cp -R inputs/reference_mesh out/validation/ && mv out/draft.csv out/results.csv",
    "python3 scripts/stress.py | tee out/stress.log",
    "python3 scripts/check.py 2>&1 | tee -a /app/eval/validation.log",
    "dd if=inputs/waveform.raw of=out/header.bin bs=1 count=512 status=none",
    "dd if=inputs/samples.raw bs=1024 count=1 > out/prefix.bin",
    "ln -s ../inputs/materials.csv out/materials.csv",
    "ln out/solution.json out/solution.latest.json",
    "truncate -s 4M /app/eval/samples.bin",
    "truncate --reference=inputs/template.bin out/buffer.bin",
    "install -d -m 755 out/figures /app/eval/cache",
    "install -D --mode=644 inputs/template.ini out/config/model.ini",
    "find /app/eval/cache -type f -name '*.tmp' -delete",
    "find out/mesh -maxdepth 2 -type f -print",
    "make -C inputs/solver && ./inputs/solver/run inputs/materials.dat > out/solver.log",
])
async def test_bash_forwards_allowed_commands_unchanged(command):
  await _forwarded(command)


@pytest.mark.parametrize("command", [
    "find conftest.py -name '-delete' -print",
    "find conftest.py -exec printf '%s\\n' -delete {} \\;",
    "find conftest.py -iname -delete -o -name 'test*'",
    "find conftest.py -name '-delete'",
    "find out -maxdepth 1 -name '/eval/result.csv' -print",
    """python -c 'p = "/eval/data.csv"; p = "out/data.csv"; open(p, "w")'""",
    """python -c 'p = "/eval/data.csv"; p = sys.argv[1]; open(p, "w")' out/data.csv""",
    """python -c 'p = "conftest.py"; open(p, mode=sys.argv[1])' r""",
    """python -c 'p = "/eval/data.csv"; del p; p = input(); open(p, "w")'""",
    """python -c 'p = "/eval/data.csv"; exec("p = \\"out/data.csv\\""); open(p, "w")'""",
    "python -c 'p = \"/eval/data.csv\"\nif True:\n  p = \"out/data.csv\"\nopen(p, \"w\")'",
    "python -c 'p = \"/eval/data.csv\"\ndef save(p):\n  open(p, \"w\")\nsave(\"out/data.csv\")'",
    """python -c 'p = "/eval/data.csv"; [open(p, "w") for p in ["out/data.csv"]]'""",
    """python -c 'p = "/eval/data.csv"; open(mode="w" if (p := "out/data.csv") else "r", file=p)'""",
    """python -c 'p = "/eval"; open(f"{p}/data.csv", "w")'""",
    """python -c 'p = "conftest.py"; open(p, "r")'""",
])
async def test_bash_allows_unresolved_or_nonwriting_operations(command):
  await _forwarded(command)


@pytest.mark.parametrize("prefix", [
    "!", "{", "then", "do", "else", "if", "command", "builtin", "exec", "env",
    "_threads=2", "omp_threads=2", "OMP_NUM_THREADS=2", "env LANG=C LC_ALL=C",
])
def test_shell_command_prefixes_preserve_file_operands(prefix):
  words = shlex.split(f"{prefix} /bin/rm -f /eval/result.csv")
  assert list(harness._shell_command_paths(words)) == [("/eval/result.csv", True)]


@pytest.mark.parametrize(("command", "paths"), [
    ("", []),
    ("env MODE=analysis", []),
    ("printf '%s' /eval/a", []),
    ("tee -a", []),
    ("cat - -- -- -n", [("-", False), ("--", False), ("-n", False)]),
    ("rm -t /eval/path", [("/eval/path", True)]),
    ("python -c", []),
    ("python -m analysis /eval/option", []),
    ("python - /eval/option", []),
    ("python --", []),
    ("python -- - /eval/option", []),
    ("python -- -local.py", [("-local.py", False)]),
    ("python -X", []),
    ("python --check-hash-based-pycs always /eval/analysis.py", [("/eval/analysis.py", False)]),
    ("python3 -u conftest.py /eval/option", [("conftest.py", False)]),
    ("python3-custom /eval/option", []),
    ("cp -t", []),
    ("install --directory out/charts out/tables", [("out/charts", True), ("out/tables", True)]),
    ("install -D -m 644 -o engineer -g team in.csv out/config/a.csv",
     [("out/config/a.csv", True), ("in.csv", False)]),
    ("ln -s --suffix .backup in.csv out/current.csv", [("out/current.csv", True), ("in.csv", False)]),
    ("ln -s inputs/meshX/", [("meshX", True), ("inputs/meshX/", False)]),
    ("cp -R -t out inputs/meshX/",
     [("out", True), ("out/meshX", True), ("inputs/meshX/", False)]),
    ("truncate -s0 -r in.bin out/a.bin -c", [("in.bin", False), ("out/a.bin", True)]),
    ("truncate -r", []),
    ("truncate --size= out/a.bin", [("out/a.bin", True)]),
    ("dd if=in.bin obs=32 of=out/a=b.bin", [("out/a=b.bin", True), ("in.bin", False)]),
    ("dd ibs=32 notof=/eval/file if=", []),
    ("dd of=out/a.bin of", [("out/a.bin", True)]),
    ("find -delete", [(".", True)]),
    ("find . -maxdepth 1", []),
    ("grep -f", []),
    ("grep -f conftest.py data.csv", [("conftest.py", False), ("data.csv", False)]),
    ("rg --file=/eval/patterns.txt data.csv", [("/eval/patterns.txt", False), ("data.csv", False)]),
    ("grep -f/eval/patterns.txt data.csv", [("/eval/patterns.txt", False), ("data.csv", False)]),
    ("rg --regexp=/eval/value data.csv", [("data.csv", False)]),
    ("grep -e/eval/value data.csv", [("data.csv", False)]),
    ("sed --expression 's/a/b/' input.csv", [("input.csv", False)]),
    ("sed --expression='s/a/b/' input.csv", [("input.csv", False)]),
])
def test_shell_command_paths_exact(command, paths):
  assert list(harness._shell_command_paths(shlex.split(command))) == paths


@pytest.mark.parametrize(("command", "option"), [
    ("rg", "-g"),
    ("rg", "--glob"),
    ("rg", "--iglob"),
    ("grep", "--include"),
    ("grep", "--exclude"),
    ("grep", "--exclude-dir"),
])
def test_shell_search_skips_globs_and_keeps_the_file_operand(command, option):
  for arg in ([option, "*.csv"], [f"{option}=*.csv"]):
    words = [command, *arg, "/eval/pattern", "inputs/data.csv"]
    assert list(harness._shell_command_paths(words)) == [("inputs/data.csv", False)]
  assert list(harness._shell_command_paths([command, option])) == []


@pytest.mark.parametrize(("code", "paths"), [
    ('open("input.csv")', [("input.csv", False)]),
    ('open("input.csv", "rb")', [("input.csv", False)]),
    ('open("out.csv", "x")', [("out.csv", True)]),
    ('open("out.csv", mode="r+b")', [("out.csv", True)]),
    ('io.open(file="out.csv", mode="w")', [("out.csv", True)]),
    ('builtins.open("out.csv", "a")', [("out.csv", True)]),
    ('open("out.csv", mode=unknown)', [("out.csv", True)]),
    ('open("out.csv", mode=None)', [("out.csv", True)]),
    ('open(3, "w"); open(b"bytes.csv", "w"); open(file=path); open()', []),
    ('client.open("remote", "w"); io.other("out.csv"); scope.io.open("out.csv")', []),
    ('Path("input.csv").open()', [("input.csv", False)]),
    ('Path("out.csv").open("w")', [("out.csv", True)]),
    ('pathlib.Path("out.csv").open(mode="a")', [("out.csv", True)]),
    ('Path("in.csv").read_text(); Path("in.bin").read_bytes()', [("in.csv", False), ("in.bin", False)]),
    ('Path("out.csv").write_text(""); Path("out.bin").write_bytes(b"")', [("out.csv", True), ("out.bin", True)]),
    ('Path("old").unlink(); Path("new").touch(); Path("dir").mkdir(); Path("empty").rmdir()',
     [("old", True), ("new", True), ("dir", True), ("empty", True)]),
    ('Path().touch(); Path("a", "b").touch(); unrelated.Path("out.csv").touch()', []),
    ('Path("other").exists(); open("out.csv", "w")', [("out.csv", True)]),
    ('open("/eval/" + "data" + ".csv", "wb")', [("/eval/data.csv", True)]),
    ('root = "/eval/"; p = root + "data.csv"; open(p, "w")', [("/eval/data.csv", True)]),
    ('p = "/eval/data.csv"; save = lambda p: open(p, "w")', []),
    ('p = "/eval/data.csv"; p += ".bak"; open(p, "w")', []),
    ('p = "/eval/"; p = p + "data.csv"; open(p, "w")', [("/eval/data.csv", True)]),
    ('p = "out/"; open(p + str(1), "w")', []),
    ('p = "ab"; ' + 'p = p + p; ' * 11 + 'open(p, "w")', [("ab" * 2048, True)]),
    ('p = "abc"; ' + 'p = p + p; ' * 11 + 'open(p, "w")', []),
    ('open("x"', []),
])
def test_python_paths_exact(code, paths):
  assert list(harness._python_paths(code)) == paths


@pytest.mark.parametrize("command", [
    "echo 'unterminated > /app/out/x",
    "cat \"unclosed",
    "python -c 'open(\"x\"' > out/a",
    "echo \\",
    "python3 -c 'def f(:\n  pass'",
    "cat <<",
    "x" * 20000 + " > out/a",
    "'" * 5001,
])
def test_exec_screen_never_raises_and_bash_fails_open(command):
  asyncio.run(_forwarded(command))


async def _forwarded(command):
  session = BashSession()
  agent = harness.build_agent(session, harness.budget_level("L0"))
  result = await agent.run_tool("bash", {"command": command})
  assert result == "exit code 0\ntask output"
  assert session.execs == [command]
  assert agent.harness.dirty is True


def test_bash_fails_open_when_the_screen_itself_crashes(monkeypatch):
  def boom(command, workdir):
    raise RuntimeError("screen bug")
  monkeypatch.setattr(harness, "forbidden_exec_reason", boom)
  asyncio.run(_forwarded("echo hi > /eval/x"))


@pytest.mark.parametrize("exception", [SyntaxError, ValueError, RecursionError, RuntimeError])
def test_bash_fails_open_when_python_parsing_raises(monkeypatch, exception):
  def boom(code):
    raise exception("parser error")

  monkeypatch.setattr(harness, "ast", SimpleNamespace(parse=boom))
  asyncio.run(_forwarded("""python -c 'open("/eval/reports.csv", "w")'"""))
