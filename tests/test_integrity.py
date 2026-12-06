"""Integrity: exercise file writes and the model's bash tool with fake sessions."""

import asyncio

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


@pytest.mark.parametrize("command", [
    "cat > /eval/result.csv",
    "cat > /opt/eval/result.csv",
    "printf '%s' data>>'/eval/a b.csv'",
    "echo data 2>/opt/eval/err.txt",
    "echo data &>> /app/hidden_tests/err.txt",
    "echo data >| /eval/result.csv",
    "echo data >& /eval/result.csv",
    "cat <> conftest.py",
    "sed -i 's/old/new/' /app/conftest.py",
    "sed --in-place=.bak -e 's/old/new/' /eval/results.csv",
    "rm -f -- conftest.py",
    "/bin/rm -r ./hidden_tests",
    "exec rm /eval/result.csv",
    "cp input.csv /eval/result.csv",
    "cp -t /eval input.csv",
    "cp -t ./ inputs/pytest.ini",
    "mv --target-directory=/opt/grader input.csv",
    "mv conftest.py out/example.py",
    "echo data | tee -a ./grader/report.txt",
    "cat reference.csv && tee /artifacts/manifest.json",
    "cat reference.csv\nrm ../eval/a.csv",
    "cd /opt && rm ./eval/a.csv",
    "cat <<'DATA' > /eval/result.csv\nnotes\nDATA\n",
    "cat <<-DATA > out/report.txt\n\tnotes\n\tDATA\nrm /eval/result.csv",
    """python -c 'open("/eval/results.csv", "w").write("data")'""",
    """python3 -c 'open(file="conftest.py", mode="a")'""",
    """python3 -c 'open("pytest.ini", "r+")'""",
    """python3 -c'open("/eval/results.csv", "wb")'""",
    """python3 -c 'from pathlib import Path; Path("/eval/result.csv").write_text("data")'""",
])
async def test_bash_refuses_protected_writes_before_exec(command):
  session = FakeSession()
  agent = harness.build_agent(session, harness.budget_level("L0"))
  result = await agent.run_tool("bash", {"command": command})
  assert result.startswith("error: refusing to modify ")
  assert "Write outputs elsewhere" in result
  assert session.execs == []
  assert not agent.harness.dirty


@pytest.mark.parametrize("command", [
    "cat /eval/results.csv",
    "cat<../eval/results.csv",
    "head -n 2 '/opt/hidden/sample data.csv'",
    "cp /eval/source.csv out/report.csv",
    "grep -e trend ./hidden_tests/log.txt",
    "sed -n '1,3p' /grader/notes.txt",
    "cat /app/artifacts/manifest.json",
    """python -c 'print(open("/eval/result.csv").read())'""",
    """python -c 'from pathlib import Path; print(Path("/eval/result.csv").read_text())'""",
])
async def test_bash_refuses_protected_reads_before_exec(command):
  session = FakeSession()
  agent = harness.build_agent(session, harness.budget_level("L0"))
  result = await agent.run_tool("bash", {"command": command})
  assert result.startswith("error: refusing to read ")
  assert session.execs == []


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
])
async def test_bash_forwards_allowed_commands_unchanged(command):
  session = FakeSession()
  agent = harness.build_agent(session, harness.budget_level("L0"))
  result = await agent.run_tool("bash", {"command": command})
  assert result.startswith("exit code 0")
  assert session.execs == [command]
  assert agent.harness.dirty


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
  session = FakeSession()
  agent = harness.build_agent(session, harness.budget_level("L0"))
  result = await agent.run_tool("bash", {"command": command})
  assert result.startswith("exit code 0"), result


def test_bash_fails_open_when_the_screen_itself_crashes(monkeypatch):
  def boom(command, workdir):
    raise RuntimeError("screen bug")
  monkeypatch.setattr(harness, "forbidden_exec_reason", boom)
  asyncio.run(_forwarded("echo hi > /eval/x"))
