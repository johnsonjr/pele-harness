"""Area 6: submission.yaml parsed with the organizers' kit/spec.py, and its start command run for real."""

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time

import pytest
from websockets.asyncio.client import connect

import harness
from _hard import KIT_REPO, ROOT, free_port

pytestmark = [pytest.mark.area6, pytest.mark.timeout(60)]
VENV_PY = sys.executable


@pytest.fixture(scope="module")
def spec():
  if not os.path.isdir(os.path.join(KIT_REPO, "kit")):
    pytest.skip("organizers' kit repo not present")
  sys.path.insert(0, KIT_REPO)
  import kit.spec as spec  # pylint: disable=import-outside-toplevel
  return spec


@pytest.fixture(scope="module")
def text():
  with open(os.path.join(ROOT, "submission.yaml"), encoding="utf-8") as fh:
    return fh.read()


def test_real_file_parses(spec, text):
  sub = spec.parse(text)
  assert sub.name == "pele-harness" and sub.model.api == "google-cloud/claude-opus-5-5"
  assert sub.serve == "/opt/harness/venv/bin/python {src}/serve.py"
  assert sub.env == {"PELE_BUDGET_LEVEL": "L1"}
  assert isinstance(sub.allowed_hosts, list)


def test_env_budget_level_is_a_real_level(spec, text):
  level = spec.parse(text).env["PELE_BUDGET_LEVEL"]
  assert level in harness.BUDGET_LEVELS


def test_file_is_lf_and_small(text):
  raw = open(os.path.join(ROOT, "submission.yaml"), "rb").read()
  assert b"\r\n" not in raw and len(raw) <= 16 * 1024


@pytest.mark.parametrize("old,new,needle", [
    ("serve: /opt/harness/venv/bin/python {src}/serve.py", "", "serve: required"),
    ('PELE_BUDGET_LEVEL: "L1"', 'PORT: "9000"', "env.PORT"),
    ('PELE_BUDGET_LEVEL: "L1"', 'MODEL_NAME: "x"', "env.MODEL_NAME"),
    ('PELE_BUDGET_LEVEL: "L1"', 'PELE_BUDGET_LEVEL: "${HOME}"', "never an API key"),
    ('PELE_BUDGET_LEVEL: "L1"', "PELE_BUDGET_LEVEL: 1", "quote the value"),
    ("{src}/requirements.txt", "{port}/requirements.txt", "{port} is not available"),
    ("google-cloud/claude-opus-5-5", "google-cloud/claude-opus-9", "claude-opus-9"),
    ("name: pele-harness", "name: Pele_Harness", "name:"),
    ("name: pele-harness", "name: pele-harness\nsecrets: x", "secrets"),
])
def test_mutated_spec_rejected(spec, text, old, new, needle):
  assert old in text
  with pytest.raises(spec.SpecError) as info:
    spec.parse(text.replace(old, new))
  assert needle.lower() in str(info.value).lower()


def test_our_placeholders_are_all_known(spec, text):
  """kit accepts an unknown {typo} silently (only known-but-misplaced ones fail), so guard ours."""
  assert spec.parse(text.replace("{src}/serve.py", "{source}/serve.py"))  # kit lets a typo through
  sub = spec.parse(text)
  for field in (sub.serve, sub.install, *sub.env.values()):
    assert set(spec.PLACEHOLDER_RE.findall(field)) <= spec.KNOWN


def test_fill_substitutes_src_and_port_only(spec, text):
  sub = spec.parse(text)
  assert spec.fill(sub.serve, 8765) == "/opt/harness/venv/bin/python /opt/harness/src/serve.py"
  assert "{src}" not in spec.fill(sub.install)
  assert spec.fill("${src} {port} {other}", 1) == "${src} 1 {other}"


def test_install_requirements_are_pinned(spec, text):
  install = spec.fill(spec.parse(text).install)
  assert "/opt/harness/src/requirements.txt" in install
  for line in open(os.path.join(ROOT, "requirements.txt")):
    if line.strip() and not line.startswith("#"):
      assert re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][\w.]*", line.strip()), line


def remap(cmd):
  return cmd.replace("/opt/harness/venv/bin/python", VENV_PY).replace("/opt/harness/src", ROOT)


def start(cmd, env):
  return subprocess.Popen(["bash", "-c", cmd], env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)


def base_env(**extra):
  env = {k: v for k, v in os.environ.items() if k != "PORT"}
  env.update(MODEL_NAME="claude-opus-5-5", MODEL_BASE_URL="http://127.0.0.1:9/v1", MODEL_API_KEY="none")
  env.update(extra)
  return env


async def ws_probe(port):
  async with connect(f"ws://127.0.0.1:{port}", ping_interval=None) as ws:
    await ws.send("not json")
    return json.loads(await asyncio.wait_for(ws.recv(), 10))


def test_filled_serve_command_listens_on_port(spec, text):
  port = free_port()
  proc = start(remap(spec.fill(spec.parse(text).serve, port)), base_env(PORT=str(port)))
  try:
    t0 = time.monotonic()
    line = proc.stdout.readline()
    assert line.strip() == f"listening on {port}" and time.monotonic() - t0 < 120
    assert asyncio.run(ws_probe(port))["type"] == "error"
  finally:
    proc.terminate()
    proc.wait(10)


def test_missing_port_falls_back_to_8765(spec, text):
  with socket.socket() as s:
    if s.connect_ex(("127.0.0.1", 8765)) == 0:
      pytest.skip("8765 busy on this box")
  proc = start(remap(spec.fill(spec.parse(text).serve, None)), base_env())
  try:
    assert proc.stdout.readline().strip() == "listening on 8765"
  finally:
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("port", ["abc", "-1", "70000"])
def test_invalid_port_exits_nonzero(spec, text, port):
  proc = start(remap(spec.fill(spec.parse(text).serve, None)), base_env(PORT=port))
  out, _ = proc.communicate(timeout=30)
  assert proc.returncode != 0, out


def test_unremapped_venv_path_fails_fast(spec, text):
  """On this box /opt/harness does not exist: the real command must fail, not hang."""
  if os.path.exists("/opt/harness/venv/bin/python"):
    pytest.skip("/opt/harness exists here")
  proc = start(spec.fill(spec.parse(text).serve, 8765), base_env(PORT=str(free_port())))
  out, _ = proc.communicate(timeout=30)
  assert proc.returncode == 127 and "No such file" in out


def test_serve_py_import_has_no_side_effects():
  out = subprocess.run([VENV_PY, "-c", "import sys; sys.path.insert(0, %r); import serve; print('imported')" % ROOT],
                       capture_output=True, text=True, timeout=30, env=base_env())
  assert out.returncode == 0 and out.stdout.strip() == "imported"


def test_harness_import_needs_no_openai():
  code = ("import sys, builtins; sys.path.insert(0, %r); real = builtins.__import__\n"
          "def guard(n, *a, **k):\n  assert n != 'openai', 'openai imported'\n  return real(n, *a, **k)\n"
          "builtins.__import__ = guard; import harness; print('ok')") % ROOT
  out = subprocess.run([VENV_PY, "-c", code], capture_output=True, text=True, timeout=30)
  assert out.stdout.strip() == "ok", out.stderr


@pytest.mark.parametrize("value,expected", [("L0", "L0"), ("l2", "L2"), ("", "L1"), ("L9", "L1")])
def test_budget_env_parsing(monkeypatch, value, expected):
  monkeypatch.setenv("PELE_BUDGET_LEVEL", value)
  assert harness.budget_level().name == expected


def test_unknown_budget_level_is_reported(monkeypatch, capsys):
  monkeypatch.setenv("PELE_BUDGET_LEVEL", "L9")
  harness.budget_level()
  assert "PELE_BUDGET_LEVEL" in capsys.readouterr().err


@pytest.mark.parametrize("value,expected,warns", [
    ("l2", "L2", False), ("L1", "L1", False), ("", "L1", False),
    ("  L0  ", "L0", False), ("typo", "L1", True), ("L9", "L1", True),
])
def test_budget_env_diagnostic(monkeypatch, capsys, value, expected, warns):  # F-25
  monkeypatch.setenv("PELE_BUDGET_LEVEL", value)
  assert harness.budget_level().name == expected
  err = capsys.readouterr().err
  if warns:
    assert err == f"pele-harness: unknown PELE_BUDGET_LEVEL '{value.strip()}', using L1\n"
  else:
    assert err == ""


def test_budget_level_argument_overrides_env_and_still_warns(monkeypatch, capsys):  # F-25
  monkeypatch.setenv("PELE_BUDGET_LEVEL", "L2")
  assert harness.budget_level("L9").name == "L1"
  assert "unknown PELE_BUDGET_LEVEL 'L9'" in capsys.readouterr().err
  assert harness.budget_level("L0").name == "L0"
  assert capsys.readouterr().err == ""
