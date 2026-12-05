"""Integrity: the harness must not write grader hooks or hidden tests (Gemma 4 L8 / B39)."""

import asyncio

import pytest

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
