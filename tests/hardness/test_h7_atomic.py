"""B11: atomic writes (local fsync + os.replace, and temp file + mv in the task container)."""

import asyncio
import json
import os
import stat

import pytest

import harness
from _hard import FsSession

pytestmark = pytest.mark.area5


def run(coro):
  return asyncio.run(coro)


# ------------------------------------------------------------ local files

def test_local_write_creates_and_replaces(tmp_path):
  path = str(tmp_path / "log.json")
  harness.atomic_write_local(path, "one")
  assert open(path, encoding="utf-8").read() == "one"
  harness.atomic_write_local(path, b"two\x00")
  assert open(path, "rb").read() == b"two\x00"
  assert os.listdir(tmp_path) == ["log.json"]  # no temp file left


def test_local_write_failure_keeps_old_content_and_cleans_temp(tmp_path, monkeypatch):
  path = str(tmp_path / "log.json")
  harness.atomic_write_local(path, "good")

  def boom(src, dst):
    raise OSError("replace failed")
  monkeypatch.setattr(os, "replace", boom)
  with pytest.raises(OSError):
    harness.atomic_write_local(path, "bad")
  monkeypatch.undo()
  assert open(path).read() == "good"
  assert os.listdir(tmp_path) == ["log.json"]


def test_local_write_fsyncs_file_then_replaces(tmp_path, monkeypatch):
  order = []
  real_fsync, real_replace = os.fsync, os.replace
  monkeypatch.setattr(os, "fsync", lambda fd: (order.append("fsync"), real_fsync(fd))[1])
  monkeypatch.setattr(os, "replace", lambda a, b: (order.append("replace"), real_replace(a, b))[1])
  harness.atomic_write_local(str(tmp_path / "a.txt"), "x")
  assert order[0] == "fsync" and order[1] == "replace"
  assert order.count("fsync") == 2  # file, then directory


def test_local_write_to_missing_directory_raises(tmp_path):
  with pytest.raises(OSError):
    harness.atomic_write_local(str(tmp_path / "nodir" / "a.txt"), "x")


def test_artifact_log_save_is_json(tmp_path):
  log = harness.ArtifactLog(clock=iter([0.0, 5.0, 6.0, 7.0]).__next__)
  log.record([harness.Observation("/app/a.json", True, "ok")])
  path = str(tmp_path / "artifact_log.json")
  log.save(path)
  assert json.load(open(path))["first_ok_sec"] == {"/app/a.json": 5.0}


# ------------------------------------------------------- container files

def test_container_write_replaces_atomically(tmp_path):
  s = FsSession(tmp_path)
  path = s.p("out/result.json")
  os.makedirs(os.path.dirname(path))
  assert run(harness.atomic_write_container(s, path, '{"v": 1}')) == 8
  assert open(path).read() == '{"v": 1}'
  assert os.listdir(os.path.dirname(path)) == ["result.json"]
  run(harness.atomic_write_container(s, path, '{"v": 22}'))
  assert open(path).read() == '{"v": 22}'
  assert os.listdir(os.path.dirname(path)) == ["result.json"]


def test_container_write_keeps_mode_of_existing_file(tmp_path):
  s = FsSession(tmp_path)
  path = s.p("run.sh")
  with open(path, "w") as fh:
    fh.write("#!/bin/sh\n")
  os.chmod(path, 0o755)
  run(harness.atomic_write_container(s, path, "#!/bin/sh\necho hi\n"))
  assert stat.S_IMODE(os.stat(path).st_mode) == 0o755
  assert "echo hi" in open(path).read()


def test_container_write_handles_quotes_and_spaces_in_path(tmp_path):
  s = FsSession(tmp_path)
  path = s.p("it's a file.txt")
  run(harness.atomic_write_container(s, path, "hello"))
  assert open(path).read() == "hello"
  assert os.listdir(tmp_path) == ["it's a file.txt"]


def test_container_write_through_symlink_falls_back_to_plain_write(tmp_path):
  s = FsSession(tmp_path)
  target = s.p("real.txt")
  with open(target, "w") as fh:
    fh.write("old")
  link = s.p("link.txt")
  os.symlink(target, link)
  run(harness.atomic_write_container(s, link, "new"))
  assert os.path.islink(link) and open(target).read() == "new"
  assert sorted(os.listdir(tmp_path)) == ["link.txt", "real.txt"]  # temp file removed


def test_container_append_is_a_plain_append(tmp_path):
  s = FsSession(tmp_path)
  path = s.p("a.log")
  run(harness.atomic_write_container(s, path, "one\n"))
  run(harness.atomic_write_container(s, path, "two\n", append=True))
  assert open(path).read() == "one\ntwo\n"
  assert len(s.execs) == 1  # only the first (non-append) write needed a swap


def test_container_write_failed_swap_falls_back(tmp_path):
  class NoMv(FsSession):
    async def exec(self, command, timeout_sec=120):
      self.execs.append(command)
      if command.startswith("rm -f"):
        return await super().exec(command, timeout_sec)
      return {"exit_code": 1, "output": "mv: cannot move", "truncated": False, "timed_out": False}
  s = NoMv(tmp_path)
  path = s.p("a.txt")
  run(harness.atomic_write_container(s, path, "data"))
  assert open(path).read() == "data"
  assert os.listdir(tmp_path) == ["a.txt"]


def test_container_write_exec_exception_falls_back(tmp_path):
  class Broken(FsSession):
    async def exec(self, command, timeout_sec=120):
      raise RuntimeError("exec down")
  s = Broken(tmp_path)
  path = s.p("a.txt")
  run(harness.atomic_write_container(s, path, "data"))
  assert open(path).read() == "data"


def test_container_write_does_not_swallow_cancel(tmp_path):
  import taskbridge  # pylint: disable=import-outside-toplevel

  class Cancelling(FsSession):
    async def exec(self, command, timeout_sec=120):
      raise taskbridge.Cancelled()
  with pytest.raises(taskbridge.Cancelled):
    run(harness.atomic_write_container(Cancelling(tmp_path), str(tmp_path / "a.txt"), "x"))


def test_container_write_error_on_temp_propagates(tmp_path):
  import taskbridge  # pylint: disable=import-outside-toplevel

  class Full(FsSession):
    async def write_file(self, path, data, append=False):
      raise taskbridge.TaskError("No space left on device")
  s = Full(tmp_path)
  with pytest.raises(taskbridge.TaskError):
    run(harness.atomic_write_container(s, s.p("a.txt"), "x"))
  assert s.execs == []


def test_env_switch_disables_atomic_writes(tmp_path, monkeypatch):
  monkeypatch.setenv("PELE_ATOMIC_WRITES", "0")
  s = FsSession(tmp_path)
  run(harness.atomic_write_container(s, s.p("a.txt"), "x"))
  assert s.execs == []


def test_agent_write_and_edit_tools_are_atomic(tmp_path):
  s = FsSession(tmp_path, "x")
  agent = harness.build_agent(s, harness.budget_level("L0"))
  out = run(agent.run_tool("write_file", {"path": "out/a.txt", "content": "hello world"}))
  assert "11 bytes" in out
  assert any("mv -f" in c for c in s.execs)
  s.execs.clear()
  out = run(agent.run_tool("edit_file", {"path": "out/a.txt", "old_text": "world", "new_text": "there"}))
  assert "replaced" in out and open(s.p("out/a.txt")).read() == "hello there"
  assert any("mv -f" in c for c in s.execs)
  assert os.listdir(s.p("out")) == ["a.txt"]
