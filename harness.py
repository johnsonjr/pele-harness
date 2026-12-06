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

"""pele-harness: phase control, a completion gate, checkers and a critic.

This module holds the harness logic and knows nothing about WebSockets. It
talks to the task through a small duck-typed session (the `taskbridge.Session`
API: `instruction`, `workdir`, `time_left()`, `read_result()`, `exec()`,
`log()`), so tests drive it with a fake session and a fake model.

Pieces (see context/harness.py.context.md):
  - `PhaseController`: P0 probe .. P5 finalize, by share of the time budget.
  - `extract_deliverables()` + `pele_declare_deliverables`: what must exist.
  - `inspect_bytes()` / `CompletionGate`: reopen each deliverable at its path
    and inspect its content (a populated sheet row, parseable JSON, ...).
  - `ConstraintRegister`: each hard limit with its source quote and value.
  - `CHECKERS`: deterministic engineering formulas the model can call.
  - `Critic`: one fresh-context review of the asks before `done`.
  - `lint_chat_messages()` / `check_chat_request()`: pre-send request checks.
  - `ArtifactLog`: when each deliverable first passed the gate.
  - `BudgetLevel`: L0 / L1 / L2 knob (env `PELE_BUDGET_LEVEL`).
  - `solve(session)`: builds the agent (agent_core.Agent + hooks) and runs it.

Nothing here reads graders, reference files or `artifacts/`, and nothing
branches on task identity (docs/rules.md, Fair play). Task text stays in
memory; only paths, check names and timings are logged.
"""

from __future__ import annotations

import ast
import asyncio
import base64
from collections import Counter
from collections.abc import Collection
import csv
import dataclasses
import io
import json
import math
import os
import posixpath
import re
import shlex
import sys
import time
import zipfile
from typing import Any, Callable

# -------------------------------------------------------- chat request lint

DEFAULT_MAX_REQUEST_BYTES = 8 * 1024 * 1024
TOOL_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
UNSUPPORTED_CHAT_PARAMETERS = ("temperature", "top_p", "top_k", "budget_tokens")


class RequestLintError(ValueError):
  """A Chat Completions request cannot be sent safely."""


def request_lint_mode() -> str:
  """`PELE_REQUEST_LINT`: repair (default: apply logged repairs, warn on the rest), strict, or off."""
  mode = os.environ.get("PELE_REQUEST_LINT", "repair").strip().lower()
  return mode if mode in ("repair", "strict", "off") else "repair"


def _chat_json_size(value: Any) -> int:
  # Match the pinned client's compact UTF-8 JSON encoder.
  try:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8"))
  except (TypeError, ValueError, RecursionError):
    raise RequestLintError("chat request must be JSON-serialisable as UTF-8") from None


def _has_chat_content(message: dict[str, Any], where: str) -> bool:
  content = message.get("content")
  if content is None:
    return False
  if isinstance(content, str):
    return bool(content.strip())
  if not isinstance(content, list):
    raise RequestLintError(f"{where} content must be text or a list of content parts")
  populated = False
  for part in content:
    kind = part.get("type") if isinstance(part, dict) else None
    if kind == "text" and isinstance(part.get("text"), str):
      populated |= bool(part["text"].strip())
    elif (message["role"] == "user" and kind in ("image_url", "input_audio", "file")
          and isinstance(part.get(kind), dict) and part[kind]):
      populated = True
    else:
      raise RequestLintError(f"{where} has an invalid content part")
  return populated


def lint_chat_messages(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], Counter[str]]:
  """Checks the conversation and repairs unambiguous tool-result gaps on a copy."""
  if not isinstance(messages, list):
    raise RequestLintError("chat messages must be a list")
  clean = []
  repairs = Counter()
  seen_calls = set()
  pending = {}  # IDs without results in the current block, in call order.
  results = {}
  has_user = False

  def fill_missing():
    for call_id in pending:
      clean.append({"role": "tool", "tool_call_id": call_id,
                    "content": "error: no result recorded"})
      repairs["missing tool results"] += 1
    pending.clear()

  for index, message in enumerate(messages):
    where = f"messages[{index}]"
    if not isinstance(message, dict):
      raise RequestLintError(f"{where} must be a JSON object")
    role = message.get("role")
    if role not in ("system", "developer", "user", "assistant", "tool"):
      raise RequestLintError(f"{where} has an invalid role")
    if role != "assistant" and "tool_calls" in message:
      raise RequestLintError(f"{where} tool_calls require an assistant role")
    if role == "tool":
      call_id = message.get("tool_call_id")
      if not isinstance(call_id, str) or not call_id.strip():
        raise RequestLintError(f"{where} tool_call_id must be a non-empty string")
      if call_id not in pending:
        # Dropped messages still live in history and may be counted by compaction.
        _chat_json_size(message)
        if call_id not in seen_calls:
          repairs["orphan tool results"] += 1
        elif call_id in results:
          if message != results[call_id]:
            raise RequestLintError(f"{where} has a conflicting duplicate tool result")
          repairs["duplicate tool results"] += 1
        else:
          raise RequestLintError(f"{where} tool result is outside its assistant turn")
        continue
      del pending[call_id]
      results[call_id] = message
      if not _has_chat_content(message, where):
        _chat_json_size(message)
        message = {**message, "content": "(empty tool result)"}
        repairs["empty tool results"] += 1
    else:
      fill_missing()
      if role in ("system", "developer") and has_user:
        raise RequestLintError(f"{where} instruction role must precede the conversation")
      if role == "user":
        if not _has_chat_content(message, where):
          raise RequestLintError(f"{where} user content is empty")
        has_user = True
      if role == "assistant":
        if not has_user:
          raise RequestLintError(f"{where} assistant role must follow a user message")
        calls = message.get("tool_calls")
        if calls is not None and not isinstance(calls, list):
          raise RequestLintError(f"{where} tool_calls must be a list")
        for call in calls or []:
          call_id = call.get("id") if isinstance(call, dict) else None
          if not isinstance(call_id, str) or not call_id.strip():
            raise RequestLintError(f"{where} tool call id must be a non-empty string")
          if call_id in seen_calls:
            raise RequestLintError(f"{where} repeats an assistant tool call id")
          seen_calls.add(call_id)
          pending[call_id] = None
    clean.append(message)
  fill_missing()
  if not has_user:
    raise RequestLintError("chat messages must include a user message")
  return clean, repairs


def lint_chat_parameters(request: dict[str, Any], model_name: str, *, strict: bool) -> Counter[str]:
  """Enforces the declared model and removes unsupported fields from the request copy."""
  repairs = Counter()
  if request.get("model") != model_name:
    if strict:
      raise RequestLintError("chat request model must match MODEL_NAME")
    request["model"] = model_name
    repairs["model set to MODEL_NAME"] += 1
  for field in UNSUPPORTED_CHAT_PARAMETERS:
    if field in request:
      if strict:
        raise RequestLintError(f"chat request must omit {field}")
      del request[field]
      repairs[f"removed {field}"] += 1
  return repairs


def check_chat_request(request: dict[str, Any]) -> None:
  """Validates function tools and bounds the complete JSON body before send."""
  tools = request["tools"]
  if not isinstance(tools, list):
    raise RequestLintError("chat tools must be a list")
  names = set()
  for index, tool in enumerate(tools):
    where = f"tools[{index}]"
    if not isinstance(tool, dict) or tool.get("type") != "function":
      raise RequestLintError(f"{where} must be a function tool object")
    function = tool.get("function")
    if not isinstance(function, dict):
      raise RequestLintError(f"{where}.function must be a JSON object")
    name = function.get("name")
    if not isinstance(name, str) or not TOOL_NAME_RE.fullmatch(name):
      raise RequestLintError(f"{where}.function.name is invalid")
    if name in names:
      raise RequestLintError(f"{where} repeats a tool name")
    names.add(name)
    if "parameters" in function:
      schema = function["parameters"]
      if not isinstance(schema, dict) or schema.get("type") != "object":
        raise RequestLintError(f"{where}.function.parameters must be an object schema")
  try:
    limit = int(os.environ.get("PELE_MAX_REQUEST_BYTES", DEFAULT_MAX_REQUEST_BYTES))
  except ValueError:
    limit = 0
  if limit <= 0:
    raise RequestLintError("PELE_MAX_REQUEST_BYTES must be a positive integer")
  size = _chat_json_size(request)
  if size > limit:
    raise RequestLintError(f"chat request size {size} bytes exceeds limit {limit} bytes")

# ---------------------------------------------------------------- budget knob


@dataclasses.dataclass(frozen=True)
class BudgetLevel:
  """How much extra checking the harness buys on top of the base loop."""

  name: str
  gate_rounds: int  # times a failed gate may send the model back to work
  critic_calls: int  # fresh-context critic calls per task
  gate_poll_sec: float  # least time between automatic gate checks


BUDGET_LEVELS = {
    "L0": BudgetLevel("L0", gate_rounds=1, critic_calls=0, gate_poll_sec=600),
    "L1": BudgetLevel("L1", gate_rounds=3, critic_calls=1, gate_poll_sec=300),
    "L2": BudgetLevel("L2", gate_rounds=3, critic_calls=2, gate_poll_sec=120),
}


def budget_level(value: str | None = None) -> BudgetLevel:
  """Returns the level named by `value` or env `PELE_BUDGET_LEVEL` (L1).

  An unknown or blank-but-nonempty typo warns on stderr and falls back to L1.
  Unset, empty, or whitespace-only values select L1 silently.
  """
  raw = value if (value is not None and str(value).strip()) else os.environ.get("PELE_BUDGET_LEVEL")
  if raw is None or not str(raw).strip():
    return BUDGET_LEVELS["L1"]
  raw = str(raw).strip()
  name = raw.upper()
  if name not in BUDGET_LEVELS:
    print(f"pele-harness: unknown PELE_BUDGET_LEVEL '{raw}', using L1", file=sys.stderr)
    return BUDGET_LEVELS["L1"]
  return BUDGET_LEVELS[name]


# ----------------------------------------------------------- phase controller


@dataclasses.dataclass(frozen=True)
class Phase:
  name: str
  end_share: float  # phase ends at this share of the total budget
  directive: str


PROBE_CAP_SEC = 300  # P0 lasts at most 5 minutes
REPAIR_MARGIN_SEC = 120  # Keep time to act on a gate or critic verdict.
PHASES = (
    Phase(
        "P0_probe",
        0.12,
        "PHASE P0 PROBE: read the whole task and list the given files. Call"
        " pele_declare_deliverables with every file or action the task asks"
        " for, and pele_constraint for every hard limit with its source quote.",
    ),
    Phase(
        "P1_plan",
        0.12,
        "PHASE P1 PLAN: choose the method, write a short plan, and make sure"
        " every deliverable and hard limit is declared.",
    ),
    Phase(
        "P2_draft",
        0.45,
        "PHASE P2 DRAFT: write a complete, compliant first version of every"
        " deliverable at its exact path now, then improve it. A populated file"
        " early beats a perfect file late.",
    ),
    Phase(
        "P3_optimize",
        0.65,
        "PHASE P3 OPTIMIZE: improve the design objective while keeping every"
        " hard limit met; record each new value with pele_constraint.",
    ),
    Phase(
        "P4_verify",
        0.88,
        "PHASE P4 VERIFY: recompute every hard limit with code or pele_check,"
        " reopen every deliverable, and fix what fails. No new features.",
    ),
    Phase(
        "P5_finalize",
        1.0,
        "PHASE P5 FINALIZE: stop changing the design. Make sure every"
        " deliverable is saved and readable, then answer with your summary.",
    ),
)


class PhaseController:
  """Maps elapsed time to a phase and reports each phase change once."""

  def __init__(self, total_sec: float | None):
    # None stays untimed (P2). 0 or a negative budget is exhausted, not untimed (F-20).
    self.total = total_sec
    self.current: Phase | None = None

  def ends_at(self, phase: Phase) -> float | None:
    """Returns the phase's end in seconds from the start, or None if untimed."""
    if self.total is None:
      return None
    end = phase.end_share * self.total
    if phase.name == "P0_probe":
      end = min(end, PROBE_CAP_SEC)
    return end

  def phase_at(self, elapsed: float) -> Phase:
    """Returns the phase for `elapsed` seconds (P2 when untimed)."""
    if self.total is None:
      return PHASES[2]
    if self.total <= 0:
      return PHASES[-1]
    for phase in PHASES:
      end = self.ends_at(phase)
      if end is not None and elapsed < end:
        return phase
    return PHASES[-1]

  def advance(self, elapsed: float) -> Phase | None:
    """Returns the new phase if `elapsed` moved into one, else None."""
    phase = self.phase_at(elapsed)
    if phase is self.current:
      return None
    self.current = phase
    return phase


# -------------------------------------------------------------- deliverables

DELIVERABLE_EXT = (
    "xlsx", "xlsm", "csv", "json", "md", "txt", "docx", "pdf", "pptx", "py",
    "ifc", "dxf", "svg", "png", "jpg", "html", "yaml", "yml", "xml", "zip",
    "step", "stp", "stl", "tex", "ipynb", "m", "inp", "dat",
)
PATH_RE = re.compile(
    r"(?<![\w./-])(?P<plain>(?:/[\w.-]+)+/?|(?:\.{1,2}/)*[\w-]+(?:/[\w.-]+)*\.(?:"
    + "|".join(DELIVERABLE_EXT)
    + r"))(?![\w/])",
    re.I,
)
# Quoted/backticked filenames may contain spaces (`my report.md`). Prefer a whole quoted
# span over the unquoted fallback, which would otherwise cut at the first space.
# The body of each quote style cannot contain its own delimiter, so an apostrophe
# in "Don't" does not open a single-quoted path.
_EXT = "|".join(DELIVERABLE_EXT)
_QFILE = r"\.(?:" + _EXT + r")/?"
DELIVERABLE_PATH_RE = re.compile(
    r"`(?P<quoted_bt>(?:(?:\.{1,2}/|/)[^`\n]+|[^`\n]+" + _QFILE + r"))`|"
    r'"(?P<quoted_dq>(?:(?:\.{1,2}/|/)[^"\n]+|[^"\n]+' + _QFILE + r'))"|'
    r"'(?P<quoted_sq>(?:(?:\.{1,2}/|/)[^'\n]+|[^'\n]+" + _QFILE + r"))'|"
    + PATH_RE.pattern,
    re.I,
)
# Only the current clause counts (F-10). A comma, colon, semicolon, or "but"/"instead"/"then"
# starts a new clause, as does "and" when it introduces a new output verb.
# Bare "not" is too broad ("is not written to X") and is not treated as a negation.
NEGATION = re.compile(
    r"\b(?:do\s+not|don['’]t|does\s+not|doesn['’]t|never|must\s+not|mustn['’]t|"
    r"should\s+not|shouldn['’]t|cannot|can['’]t|without)\b",
    re.I,
)
OUTPUT_WORDS = re.compile(
    r"\b(write|save|create|produce|deliver|output|generate|export|submit"
    r"|report|prepare|draft|place|put|store|return)\w*\b",
    re.I,
)
INPUT_WORDS = re.compile(
    r"\b(read|given|provided|attached|input|existing|located|found|use"
    r"|uses|using|reference|see|from)\b",
    re.I,
)
CLAUSE_SPLIT = re.compile(
    r"[,;:]|\b(?:but|instead|then)\b|\band\s+(?=" + OUTPUT_WORDS.pattern + r")",
    re.I,
)


@dataclasses.dataclass
class Deliverable:
  """One thing the task asks for: a file, a folder, or an app action."""

  path: str  # container path; ending in "/" means a folder; "" for actions
  kind: str = "file"  # file | folder | action
  sheet: str = ""  # xlsx: a sheet that must hold a populated row
  must_contain: tuple[str, ...] = ()  # text that must appear in a text file
  action: str = ""  # action: what was done (e.g. "create ticket")
  evidence: str = ""  # action: text from the tool result that proves it
  source: str = "extracted"  # extracted | declared


def _absolute(path: str, workdir: str) -> str:
  path = path.strip().strip("`'\"")
  if not path.startswith("/"):
    path = posixpath.join(workdir, path)
  folder = path.endswith("/")
  path = posixpath.normpath(path)
  return path + "/" if folder and path != "/" else path


def _cancelled() -> type[BaseException]:
  """taskbridge.Cancelled, imported lazily (the harness itself stays transport-free)."""
  import taskbridge  # pylint: disable=import-outside-toplevel
  return taskbridge.Cancelled



# Evaluation / grader paths the harness must never write (Gemma 4 L8).
# A PELE task may still ask for an ordinary file whose name contains "test"
# (for example /app/out/load_test.csv). Only the names and prefixes below
# are blocked.
FORBIDDEN_WRITE_NAMES = frozenset({
    "conftest.py", "pytest.ini", "tox.ini", "noxfile.py", ".coveragerc",
})
FORBIDDEN_WRITE_SEGMENTS = frozenset({
    "grader", "graders", "hidden_tests", "hidden_test", "__hidden_tests__",
    "hidden_eval",
})
FORBIDDEN_WRITE_PREFIXES = (
    "/eval", "/hidden", "/grader", "/graders", "/opt/eval", "/opt/grader",
    "/opt/hidden",
)


def forbidden_write_reason(raw: str, workdir: str = "/app") -> str:
  """Returns why a path is a grader or hidden-test hook, or "" if it is allowed."""
  return _protected_path_reason(raw, workdir, workdir, writing=True)


def _protected_path_reason(raw: str, cwd: str, workdir: str, *, writing: bool) -> str:
  if not isinstance(raw, str) or not raw.strip():
    return ""
  cleaned = raw.strip().strip("`'\"")
  full = posixpath.normpath(posixpath.join(cwd, cleaned))
  # Only the absolute evaluation prefixes. A folder named `eval` inside the task workdir is
  # ordinary task data until proven otherwise (an input set or a requested output folder), so
  # it is not blocked: a false positive there would cost a legitimate command or read.
  prefixes = FORBIDDEN_WRITE_PREFIXES
  for candidate in (cleaned, full):
    lowered = candidate.lower().rstrip("/")
    if lowered.startswith("/"):
      lowered = "/" + lowered.lstrip("/")
    name = posixpath.basename(lowered)
    if writing and name in FORBIDDEN_WRITE_NAMES:
      return "the path is a test-hook or grader config file, which the harness must not write"
    if name.endswith(".hidden_tests") or FORBIDDEN_WRITE_SEGMENTS.intersection(lowered.split("/")):
      return "the path is under a grader or hidden-test location"
    if any(lowered == prefix or lowered.startswith(prefix + "/") for prefix in prefixes):
      return "the path is under an evaluation location"
    if lowered.endswith("/artifacts/manifest.json"):
      return "the path is the evaluation manifest"
  return ""


# Recognize literal words and common operators. Keeping tokens' original
# quoting lets us distinguish a redirection from a word such as '>'.
_SHELL_TOKEN = re.compile(r"""
    (?P<space>[ \t]+|\\\n)
    | (?P<comment>\#[^\n]*)
    | (?P<redirect>&>>?|[0-9]*(?:<<<|<<-|<<|<>|<&|>>|>\||>&|[<>]))
    | (?P<boundary>\|&|\|\||&&|[\n;&|()])
    | (?P<word>(?:'[^']*'|"(?:\\[\s\S]|[^"\\])*"|\\[\s\S]|[^ \t\n'"\\<>;&|()])+)
    | .
""", re.VERBOSE)
_SHELL_READERS = frozenset({
    "cat", "head", "tail", "less", "more", "wc", "cut", "ls", "stat", "file",
    "diff", "cmp", "source", ".",
})
_SHELL_WRITERS = frozenset({
    "rm", "rmdir", "unlink", "tee", "touch", "mkdir", "truncate",
})
_SHELL_COPIERS = frozenset({"cp", "mv", "ln", "install"})
_SHELL_PATTERN_COMMANDS = frozenset({"sed", "grep", "rg"})
_SHELL_OPERAND_COMMANDS = (
    _SHELL_READERS | _SHELL_WRITERS | _SHELL_COPIERS | _SHELL_PATTERN_COMMANDS | {"cd"}
)
_SHELL_VALUE_OPTIONS = {
    "install": {"-g", "-m", "-o", "-S", "--group", "--mode", "--owner", "--suffix",
                "--strip-program"},
    "ln": {"-S", "--suffix"},
    "truncate": {"-r", "-s", "--reference", "--size"},
}


def _python_string(node, bindings):
  if isinstance(node, ast.Constant) and isinstance(node.value, str):
    return node.value
  if isinstance(node, ast.Name):
    return bindings.get(node.id)
  if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
    left = _python_string(node.left, bindings)
    right = _python_string(node.right, bindings)
    # Bound folding even when several assignments repeatedly double a string.
    if left is not None and right is not None and len(left) + len(right) <= 4096:
      return left + right
  return None


def _python_call_bindings(tree):
  """Resolve names only in direct calls after straight-line string assignments."""
  bindings = {}
  calls = {}
  for statement in tree.body:
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
      target = statement.targets[0]
      if isinstance(target, ast.Name):
        value = _python_string(statement.value, bindings)
        if value is not None:
          bindings[target.id] = value
          continue
    if bindings:
      if isinstance(statement, (ast.Expr, ast.Assign)):
        expression = statement.value
      elif isinstance(statement, ast.With):
        expression = statement.items[0].context_expr
      else:
        expression = None
      if isinstance(expression, ast.Call) and not any(
          isinstance(node, ast.NamedExpr) for node in ast.walk(expression)):
        calls[expression] = bindings
        # A direct open(path).write(...) evaluates open before its outer call.
        if isinstance(expression.func, ast.Attribute) and isinstance(expression.func.value, ast.Call):
          calls[expression.func.value] = bindings
      # A different statement can rebind a name or run arbitrary code.
      bindings = {}
  return calls


def _python_paths(code: str):
  """Yield (path, writes) from statically resolved Python file calls."""
  try:
    tree = ast.parse(code)
  except (SyntaxError, ValueError, RecursionError):
    return

  def argument(call, index, name, default=None):
    if len(call.args) > index:
      return call.args[index]
    return next((kw.value for kw in call.keywords if kw.arg == name), default)

  def named(node, name, module):
    return (isinstance(node, ast.Name) and node.id == name
            or isinstance(node, ast.Attribute) and node.attr == name
            and isinstance(node.value, ast.Name) and node.value.id in module)

  call_bindings = _python_call_bindings(tree)
  for node in ast.walk(tree):
    if not isinstance(node, ast.Call):
      continue
    func = node.func
    mode = ast.Constant("r")
    writes = False
    if named(func, "open", {"io", "builtins"}):
      path = argument(node, 0, "file")
      mode = argument(node, 1, "mode", mode)
    elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Call)
          and named(func.value.func, "Path", {"pathlib"})
          and len(func.value.args) == 1):
      path = func.value.args[0]
      if func.attr == "open":
        mode = argument(node, 0, "mode", mode)
      elif func.attr in {"write_text", "write_bytes", "unlink", "touch", "mkdir", "rmdir"}:
        writes = True
      elif func.attr not in {"read_text", "read_bytes"}:
        continue
    else:
      continue
    bindings = call_bindings.get(node, {})
    resolved = _python_string(path, bindings)
    if resolved is not None:
      mode = _python_string(mode, bindings)
      # Keep the existing conservative policy for literal paths. A newly
      # resolved path needs a known write mode before treating it as a write.
      write_mode = isinstance(path, ast.Constant) if mode is None else any(c in mode for c in "wax+")
      yield resolved, writes or write_mode


def _find_delete_roots(args):
  """Yield starting paths when a simple find expression reaches -delete."""
  roots = []
  remaining = iter(args)
  for arg in remaining:
    if not roots and arg in {"-H", "-L", "-P", "--"}:
      continue
    if arg.startswith("-") or arg in {"!", "("}:
      break
    roots.append(arg)
  else:
    return

  # A predicate's argument can itself be "-delete". Stop at expressions whose
  # arguments we cannot separate reliably, including -exec and -ok subcommands.
  while arg != "-delete":
    if arg in {"-name", "-iname", "-path", "-ipath", "-type", "-size", "-mtime", "-mmin",
               "-mindepth", "-maxdepth"}:
      next(remaining, None)
    elif arg not in {"!", "(", ")", "-not", "-a", "-and", "-o", "-or", "-empty", "-depth",
                     "-print", "-print0", "-xdev"}:
      return
    arg = next(remaining, None)
    if arg is None:
      return
  yield from (roots or ["."])


def _shell_command_paths(words: list[str]):
  """Yield literal filesystem operands for common simple commands."""
  start = 0
  while start < len(words) and (
      words[start] in {"!", "{", "then", "do", "else", "if", "command", "builtin", "exec", "env"}
      or re.match(r"[A-Za-z_]\w*=", words[start])):
    start += 1
  if start == len(words):
    return
  program = posixpath.basename(words[start])
  args = words[start + 1:]
  if re.fullmatch(r"python(?:[23](?:\.\d+)?)?", program):
    remaining = iter(args)
    for arg in remaining:
      if arg.startswith("-c"):
        code = arg[2:] or next(remaining, "")
        yield from _python_paths(code)
        break
      if arg == "-" or arg == "-m":
        break
      if arg == "--":
        script = next(remaining, "-")
        if script != "-":
          yield script, False
        break
      if arg in {"-W", "-X", "--check-hash-based-pycs"}:
        next(remaining, None)
      elif not arg.startswith("-"):
        yield arg, False
        break
    return

  if program == "find":
    yield from ((path, True) for path in _find_delete_roots(args))
    return
  if program == "dd":
    files = {}
    for arg in args:
      name, equals, path = arg.partition("=")
      if equals and name in {"if", "of"}:
        files[name] = path
    for name, writing in (("of", True), ("if", False)):
      if files.get(name):
        yield files[name], writing
    return
  if program not in _SHELL_OPERAND_COMMANDS:
    return
  operands = []
  patterns = in_place = False
  target_dir = None
  options = True
  remaining = iter(args)
  value_options = _SHELL_VALUE_OPTIONS.get(program, ())
  target_is_dir = False
  make_dirs = False
  for arg in remaining:
    if arg == "--" and options:
      options = False
    elif options and arg.startswith("-") and arg != "-":
      flag, equals, value = arg.partition("=")
      long_option = arg.startswith("--")
      value_option = flag if long_option else arg[:2]
      if program in _SHELL_COPIERS and flag in {"-t", "--target-directory"}:
        target_dir = value if equals else next(remaining, None)
        target_is_dir = True
      elif program == "install" and flag in {"-d", "--directory"}:
        make_dirs = True
      elif value_option in value_options:
        attached = value if long_option else arg[2:]
        if not attached and not (long_option and equals):
          attached = next(remaining, None)
        if attached is not None and value_option in {"-r", "--reference"}:
          yield attached, False
      elif program in _SHELL_PATTERN_COMMANDS:
        if flag in {"-e", "--expression", "--regexp", "-f", "--file"}:
          patterns = True
          value = value if equals else next(remaining, None)
          if value is not None and flag in {"-f", "--file"}:
            yield value, False
        elif flag.startswith(("-e", "-f")):
          patterns = True
          if flag.startswith("-f"):
            yield arg[2:], False
        elif program == "sed" and (flag == "--in-place" or re.match(r"-[bEnsruz]*i", flag)):
          in_place = True
        elif not equals and flag in {
            "-g", "--glob", "--iglob", "--include", "--exclude", "--exclude-dir",
        }:
          next(remaining, None)
    else:
      operands.append(arg)

  if program in _SHELL_COPIERS:
    if make_dirs:
      yield from ((path, True) for path in operands)
      return
    if target_dir is None and operands:
      if program == "ln" and len(operands) == 1:
        target_dir = posixpath.basename(operands[0].rstrip("/"))
      else:
        target_dir = operands.pop()
    if target_dir is not None:
      yield target_dir, True
      if target_is_dir or len(operands) > 1 or posixpath.basename(target_dir) in {"", ".", ".."}:
        for path in operands:
          yield posixpath.join(target_dir, posixpath.basename(path.rstrip("/"))), True
    yield from ((path, program == "mv") for path in operands)
  else:
    if program in _SHELL_PATTERN_COMMANDS and not patterns:
      operands = operands[1:]
    yield from ((path, in_place or program in _SHELL_WRITERS) for path in operands)


def forbidden_exec_reason(command: str, workdir: str) -> str:
  """Return an explanation for a visible protected file operation in bash."""
  def check(path, writing):
    reason = _protected_path_reason(path, cwd, workdir, writing=writing)
    if not reason:
      return ""
    operation = "modify" if writing else "read"
    return f"refusing to {operation} {path[:160]!r}: {reason}. Write outputs elsewhere."

  cwd = workdir
  words = []
  redirect = ""
  heredocs = []
  pos = 0
  while pos < len(command):
    token = _SHELL_TOKEN.match(command, pos)
    if token is None:
      break
    pos = token.end()
    kind, raw = token.lastgroup, token.group()
    if kind == "word":
      word = shlex.split(raw)[0]
      if redirect in {"<<", "<<-"}:
        heredocs.append((word, redirect == "<<-"))
      elif redirect and redirect != "<<<":
        fd = redirect in {">&", "<&"} and (word.isdecimal() or word == "-")
        if not fd and (reason := check(word, ">" in redirect)):
          return reason
      elif not redirect:
        words.append(word)
      redirect = ""
    elif kind == "redirect":
      redirect = raw.lstrip("0123456789")
    elif kind == "boundary":
      for path, writing in _shell_command_paths(words):
        if reason := check(path, writing):
          return reason
      if len(words) == 2 and words[0] == "cd":
        cwd = posixpath.normpath(posixpath.join(cwd, words[1]))
      words.clear()
      redirect = ""
      if raw == "\n":
        # A here-document's body is data at this layer, even when it looks like shell.
        for delimiter, strip_tabs in heredocs:
          while pos < len(command):
            end = command.find("\n", pos)
            end = len(command) if end == -1 else end
            line = command[pos:end]
            pos = end + 1
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
              break
        heredocs.clear()
  for path, writing in _shell_command_paths(words):
    if reason := check(path, writing):
      return reason
  return ""


def path_problem(raw: str, workdir: str) -> str:
  """Returns why a declared deliverable path is unusable, or "" when it is fine.

  Absolute paths are allowed (a task may name any container path) but must be
  clean; relative paths must stay inside the workdir.
  """
  path = raw.strip().strip("`'\"")
  if not path or path in ("/", "."):
    return "the path is empty or the root"
  if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
    return "the path holds a NUL or control character"
  try:
    path.encode("utf-8")
  except UnicodeEncodeError:
    return "the path is not valid text (unpaired surrogate)"
  if ".." in path.split("/"):
    return "the path holds a '..' segment"
  if not path.startswith("/"):
    full = posixpath.normpath(posixpath.join(workdir, path))
    root = posixpath.normpath(workdir)
    if full != root and not full.startswith(root.rstrip("/") + "/"):
      return "the relative path leaves the workdir"
  blocked = forbidden_write_reason(path, workdir)
  if blocked:
    return blocked
  return ""


def extract_deliverables(instruction: str, workdir: str = "/app") -> list[Deliverable]:
  """Finds output paths in the task text by wording, never by task identity.

  A path counts when its sentence uses an output verb (write, save, ...) and
  the words just before it are not input wording (read, given, ...). A negation
  in the same clause (`do not`, `without`, ...) suppresses that path only.
  Quoted names may contain spaces; `./` and `../` resolve against `workdir`,
  and the resolved path still has to pass `path_problem`. The model corrects
  the list with pele_declare_deliverables.

  Args:
    instruction: The task text.
    workdir: The task container's working directory.

  Returns:
    Deliverables in order of first mention, without duplicates.
  """
  found: dict[str, Deliverable] = {}
  for sentence in re.split(r"(?<=[.!?:;])\s+|\n", instruction):
    if not OUTPUT_WORDS.search(sentence):
      continue
    for match in DELIVERABLE_PATH_RE.finditer(sentence):
      raw = (match.group("quoted_bt") or match.group("quoted_dq") or match.group("quoted_sq")
             or match.group("plain")).rstrip(".,;:")
      if raw.startswith("/") and "." not in posixpath.basename(raw.rstrip("/")) \
          and not raw.endswith("/"):
        continue  # a bare absolute name like /app is a directory hint
      before = sentence[max(0, match.start() - 40) : match.start()]
      clause = CLAUSE_SPLIT.split(before)[-1]
      if NEGATION.search(clause):
        continue
      after_verb = OUTPUT_WORDS.search(before)
      if INPUT_WORDS.search(before) and not after_verb:
        continue
      path = _absolute(raw, workdir)
      if path.rstrip("/") == workdir.rstrip("/"):
        continue
      # path_problem is applied to the resolved path so a legal `../` prefix is
      # kept after normpath, while grader paths and control characters still fail.
      if path_problem(path, workdir):
        continue
      kind = "folder" if path.endswith("/") else "file"
      found.setdefault(path, Deliverable(path=path, kind=kind))
  return list(found.values())


# ----------------------------------------------------- content inspection


@dataclasses.dataclass
class Observation:
  """What the gate saw when it reopened one deliverable."""

  path: str
  ok: bool
  detail: str
  size: int = 0


SHEET_ROW_RE = re.compile(rb"<(?:\w+:)?c\b[^>]*>(?:(?!</(?:\w+:)?c>).)*?<(?:\w+:)?(?:v|t)\b[^>]*>[^<]+", re.S)


def _xlsx_sheets(z: zipfile.ZipFile) -> dict[str, str]:
  """Maps sheet names to their part paths in an xlsx package."""
  wb = z.read("xl/workbook.xml").decode("utf-8", "replace")
  rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace") \
      if "xl/_rels/workbook.xml.rels" in z.namelist() else ""
  targets = {}
  for rel in re.finditer(r"<Relationship\b[^>]*>", rels):
    tag = rel.group(0)
    rid = re.search(r'Id="([^"]+)"', tag)
    target = re.search(r'Target="([^"]+)"', tag)
    if rid and target:
      t = target.group(1)
      t = t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join("xl", t))
      targets[rid.group(1)] = t
  sheets = {}
  for sheet in re.finditer(r"<(?:\w+:)?sheet\b[^>]*>", wb):
    tag = sheet.group(0)
    name = re.search(r'name="([^"]*)"', tag)
    rid = re.search(r'r:id="([^"]+)"', tag) or re.search(r'\bid="([^"]+)"', tag)
    if name and rid and rid.group(1) in targets:
      sheets[_xml_unescape(name.group(1))] = targets[rid.group(1)]
  return sheets


def _xml_unescape(text: str) -> str:
  return (text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
          .replace("&apos;", "'").replace("&amp;", "&"))


# ---- placeholder and template-stub detection (F-03)
PLACEHOLDER_RE = re.compile(
    r"(?:todo|tbd|tba|tbc|n/?a|none|null|nil|undefined|placeholder|x{3,}|\?+|\.{2,}|\u2026|"
    r"fill(?: me)? in|to be (?:determined|done|completed|filled in|decided)|coming soon|"
    r"lorem ipsum.*|insert\b.{0,40}|your .{0,30} here|replace (?:me|this).{0,30})",
    re.I | re.S,
)
LOREM_RE = re.compile(r"lorem\s+ipsum", re.I)
TEMPLATE_MARKER_RE = re.compile(
    r"\{\{[^}\n]*\}\}|\[(?:insert|placeholder|todo|tbd|fill)[^\]\n]*\]|<(?:placeholder|insert)[^>\n]*>",
    re.I,
)
HEADING_RE = re.compile(r"\s{0,3}#{1,6}(?:\s|$)")
PROSE_EXT = ("md", "txt", "tex", "html", "docx", "")
TEXT_MAGIC = {
    "zip": b"PK\x03\x04", "xlsx": b"PK\x03\x04", "xlsm": b"PK\x03\x04", "docx": b"PK\x03\x04",
    "pptx": b"PK\x03\x04", "pdf": b"%PDF-", "png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8", "jpeg": b"\xff\xd8",
}


def _is_placeholder(cell: Any) -> bool:
  """True for empty text, bare punctuation and stub words such as TODO, TBD, N/A, lorem ipsum."""
  if cell is None:
    return True
  if not isinstance(cell, str):
    return False  # a number or boolean is content
  cleaned = cell.strip().strip("[](){}<>*_`#>\"' \t\r\n.:;-")
  return cleaned == "" or PLACEHOLDER_RE.fullmatch(cleaned) is not None


def _json_leaves(value: Any) -> list[Any]:
  if isinstance(value, dict):
    return [leaf for v in value.values() for leaf in _json_leaves(v)]
  if isinstance(value, list):
    return [leaf for v in value for leaf in _json_leaves(v)]
  return [value]


def _prose_problem(text: str, ext: str) -> str:
  """Why a text deliverable is a stub, or "". Checks the whole text, not single words."""
  if _is_placeholder(text):
    return "content is only placeholder text or empty"
  if ext not in PROSE_EXT:
    return ""
  if LOREM_RE.search(text):
    return "contains lorem ipsum filler"
  marker = TEMPLATE_MARKER_RE.search(text)
  if marker:
    return f"contains an unfilled template marker {marker.group(0)[:40]!r}"
  body = [ln for ln in text.splitlines() if ln.strip() and not HEADING_RE.match(ln)]
  if not body:
    return "only headings, no body text"
  if all(_is_placeholder(ln) for ln in body):
    return "the body is only placeholder lines"
  return ""


def _magic_problem(ext: str, head: bytes) -> str:
  magic = TEXT_MAGIC.get(ext)
  if magic and not head.startswith(magic):
    return f"not a valid .{ext} file (bad header)"
  return ""


def _shared_strings(z: zipfile.ZipFile) -> list[str]:
  if "xl/sharedStrings.xml" not in z.namelist():
    return []
  xml = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
  return [_xml_unescape("".join(re.findall(r"<(?:\w+:)?t\b[^>]*>([^<]*)", si)))
          for si in re.findall(r"<(?:\w+:)?si\b[^>]*>(.*?)</(?:\w+:)?si>", xml, re.S)]


def _xlsx_rows(xml: bytes, shared: list[str]) -> list[list[tuple[str, bool]]]:
  """Rows of (text, is_number) cells of one worksheet part; empty cells are dropped."""
  rows = []
  text = xml.decode("utf-8", "replace")
  for row in re.findall(r"<(?:\w+:)?row\b[^>]*>(.*?)</(?:\w+:)?row>", text, re.S):
    cells = []
    for attrs, inner in re.findall(r"<(?:\w+:)?c\b([^>]*?)(?:/>|>(.*?)</(?:\w+:)?c>)", row, re.S):
      kind = re.search(r'\bt="([^"]*)"', attrs)
      kind = kind.group(1) if kind else "n"
      if kind == "inlineStr":
        value = _xml_unescape("".join(re.findall(r"<(?:\w+:)?t\b[^>]*>([^<]*)", inner or "")))
      else:
        v = re.search(r"<(?:\w+:)?v\b[^>]*>([^<]*)", inner or "")
        value = _xml_unescape(v.group(1)) if v else ""
        if kind == "s" and value.isdigit() and int(value) < len(shared):
          value = shared[int(value)]
      if value.strip():
        is_num = kind in ("n", "b") or bool(re.fullmatch(r"[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?%?", value.strip()))
        cells.append((value, is_num))
    if cells:
      rows.append(cells)
  return rows


def _sheet_problem(rows: list[list[tuple[str, bool]]]) -> str:
  """Why a sheet holds no real data, or "" (a lone all-text row is taken for a header)."""
  if not rows:
    return "no populated cell"
  if len(rows) == 1 and not any(is_num for _, is_num in rows[0]):
    return "only a header row, no data row"
  data = rows[1:] if len(rows) > 1 else rows
  if all(_is_placeholder(v) for row in data for v, _ in row):
    return "every data cell is a placeholder"
  return ""


def inspect_bytes(d: Deliverable, data: bytes, size: int | None = None,
                  truncated: bool = False) -> Observation:
  """Checks that a reopened deliverable has real content of its format.

  Args:
    d: The deliverable.
    data: Its bytes (possibly the first 10 MB only).
    size: Its full size, if known.
    truncated: Whether `data` is only the start of the file.

  Returns:
    An Observation; `ok` is False with the reason when the content fails.
  """
  size = len(data) if size is None else size
  path = d.path
  ext = posixpath.splitext(path)[1].lower().lstrip(".")
  if size == 0 or not data.strip():
    return Observation(path, False, "file is empty", size)
  if truncated:
    bad = _magic_problem(ext, data[:16])
    if not bad and ext in ("md", "txt", "csv", "json", "py", "tex", "html") and b"\x00" in data[:4096]:
      bad = "contains NUL bytes (not text)"
    if bad:
      return Observation(path, False, bad, size)
    return Observation(path, True, f"{size} bytes (too large to inspect fully)", size)
  try:
    if ext in ("xlsx", "xlsm", "docx", "pptx", "zip"):
      try:
        z = zipfile.ZipFile(io.BytesIO(data))
      except zipfile.BadZipFile:
        return Observation(path, False, f"not a valid .{ext} (zip) file", size)
      with z:
        names = set(z.namelist())
        if ext in ("xlsx", "xlsm"):
          if "xl/workbook.xml" not in names:
            return Observation(path, False, "xlsx has no xl/workbook.xml", size)
          sheets = _xlsx_sheets(z)
          populated = [n for n, part in sheets.items()
                       if part in names and SHEET_ROW_RE.search(z.read(part))]
          if d.sheet and d.sheet not in sheets:
            return Observation(path, False, f"sheet {d.sheet!r} is missing (sheets: {sorted(sheets)})", size)
          if d.sheet and d.sheet not in populated:
            return Observation(path, False, f"sheet {d.sheet!r} has no populated cell", size)
          if not populated:
            return Observation(path, False, "no sheet has a populated cell", size)
          shared = _shared_strings(z)
          problems = {}
          for n in ([d.sheet] if d.sheet else populated):
            problems[n] = _sheet_problem(_xlsx_rows(z.read(sheets[n]), shared))
          good = [n for n in populated if not problems.get(n, "") and (not d.sheet or n == d.sheet)]
          if (d.sheet and problems[d.sheet]) or (not d.sheet and not good):
            n = d.sheet or populated[0]
            return Observation(path, False, f"sheet {n!r}: {problems[n]}", size)
          return Observation(path, True, f"xlsx, populated sheets: {populated}", size)
        if ext == "docx":
          if "word/document.xml" not in names:
            return Observation(path, False, "docx has no word/document.xml", size)
          text = re.sub(rb"<[^>]+>", b"", z.read("word/document.xml")).strip()
          if not text:
            return Observation(path, False, "docx has no text", size)
          text = text.decode("utf-8", "replace")
          reason = _prose_problem(_xml_unescape(text), "docx")
          if reason:
            return Observation(path, False, reason, size)
          return _contains(d, text, size, "docx")
        if ext == "pptx":
          slides = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
          if not slides:
            return Observation(path, False, "pptx has no slides", size)
          return Observation(path, True, f"pptx, {len(slides)} slides", size)
        return Observation(path, True, f"zip, {len(names)} entries", size)
    if ext == "pdf":
      if not data.startswith(b"%PDF-"):
        return Observation(path, False, "does not start with %PDF-", size)
      if b"%%EOF" not in data[-1024:] or b"obj" not in data:
        return Observation(path, False, "pdf is cut short (no %%EOF trailer or no objects)", size)
      return Observation(path, True, "pdf", size)
    if ext == "png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
      return Observation(path, False, "not a PNG file", size)
    if ext in ("jpg", "jpeg") and not data.startswith(b"\xff\xd8"):
      return Observation(path, False, "not a JPEG file", size)
    if ext in ("png", "jpg", "jpeg", "stl", "dat"):
      return Observation(path, True, f"{ext}, {size} bytes", size)
    text = data.decode("utf-8")
    if "\x00" in text:
      return Observation(path, False, "contains NUL bytes (not text)", size)
    if ext in ("json", "ipynb"):
      value = json.loads(text)
      if value in ({}, [], None, ""):
        return Observation(path, False, "JSON is empty", size)
      if all(_is_placeholder(leaf) for leaf in _json_leaves(value)):
        return Observation(path, False, "JSON holds only null, empty or placeholder values", size)
    elif ext == "csv":
      rows = [r for r in text.splitlines() if r.strip().strip(",;")]
      if len(rows) < 2:
        return Observation(path, False, "CSV has a header but no data row", size)
      try:
        cells = [c for r in list(csv.reader(io.StringIO(text)))[1:] for c in r]
      except csv.Error:
        cells = []
      if cells and all(_is_placeholder(c) for c in cells):
        return Observation(path, False, "every CSV data cell is a placeholder", size)
    elif ext == "py":
      compile(text, path, "exec")
    elif ext == "ifc" and "ISO-10303-21" not in text[:200]:
      return Observation(path, False, "IFC lacks the ISO-10303-21 header", size)
    elif ext == "dxf" and "SECTION" not in text:
      return Observation(path, False, "DXF has no SECTION", size)
    reason = _prose_problem(text, ext)
    if reason:
      return Observation(path, False, reason, size)
    return _contains(d, text, size, ext or "text")
  except (ValueError, SyntaxError, KeyError) as exc:
    return Observation(path, False, f"cannot parse as .{ext}: {type(exc).__name__}: {str(exc)[:200]}", size)


def _contains(d: Deliverable, text: str, size: int, kind: str) -> Observation:
  missing = [m for m in d.must_contain if m.lower() not in text.lower()]
  if missing:
    return Observation(d.path, False, f"{kind} lacks required text: {missing}", size)
  return Observation(d.path, True, f"{kind}, {size} bytes", size)


# ------------------------------------------------------- constraint register

COMPARATORS: dict[str, Callable[[float, float, float], bool]] = {
    "<=": lambda v, lim, tol: v <= lim + tol,
    "<": lambda v, lim, tol: v < lim + tol,
    ">=": lambda v, lim, tol: v >= lim - tol,
    ">": lambda v, lim, tol: v > lim - tol,
    "==": lambda v, lim, tol: abs(v - lim) <= tol,
}


@dataclasses.dataclass
class Constraint:
  """One limit from the task, with its quote and the design's current value."""

  id: str
  quantity: str
  comparator: str
  limit: float
  unit: str = ""
  hard: bool = True
  source_quote: str = ""
  value: float | None = None
  tolerance: float = 0.0

  def verdict(self) -> str:
    if self.value is None:
      return "unknown"
    ok = COMPARATORS[self.comparator](self.value, self.limit, self.tolerance)
    return "met" if ok else "violated"


class ConstraintRegister:
  """Holds constraints by id; re-declaring an id updates it."""

  def __init__(self):
    self.items: dict[str, Constraint] = {}

  def upsert(self, args: dict[str, Any]) -> Constraint:
    cid = str(args.get("id") or "").strip()
    if not cid:
      raise ValueError("id is required")
    old = self.items.get(cid)
    fields = dataclasses.asdict(old) if old else {"id": cid}
    for key in ("quantity", "comparator", "unit", "source_quote"):
      if args.get(key) is not None:
        if problem := _tool_text_problem(key, args[key]):
          raise ValueError(problem)
        fields[key] = args[key]
    for key in ("limit", "value", "tolerance"):
      if args.get(key) is not None:
        fields[key] = _finite(args[key], key)
    if args.get("hard") is not None:
      fields["hard"] = _strict_bool(args["hard"])
    if fields.get("comparator") not in COMPARATORS:
      raise ValueError(f"comparator must be one of {list(COMPARATORS)}")
    if "limit" not in fields or "quantity" not in fields:
      raise ValueError("quantity and limit are required the first time")
    c = Constraint(**fields)
    self.items[cid] = c
    return c

  def verdicts(self) -> dict[str, str]:
    return {cid: c.verdict() for cid, c in self.items.items()}

  def blocking(self) -> list[Constraint]:
    """Hard constraints that are violated or still have no value."""
    return [c for c in self.items.values() if c.hard and c.verdict() != "met"]


# -------------------------------------------------------- deterministic checks


def _finite(raw: Any, key: str) -> float:
  """A finite float from a number or numeric string; a bool or non-finite value is an error."""
  if isinstance(raw, bool):
    raise ValueError(f"{key} must be a number, not a boolean")
  try:
    value = float(raw)
  except (TypeError, ValueError, OverflowError):
    raise ValueError(f"{key} must be a finite number") from None
  if not math.isfinite(value):
    raise ValueError(f"{key} must be finite")
  return value


def _strict_bool(raw: Any) -> bool:
  if isinstance(raw, bool):
    return raw
  if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
    return raw.strip().lower() == "true"
  raise ValueError("hard must be true or false")


def _num(args: dict[str, Any], key: str, *, min: float | None = None, positive: bool = False) -> float:
  """A required finite number; `min` is an inclusive lower bound, `positive` means > 0."""
  if key not in args:
    raise ValueError(f"missing argument {key}")
  return _bounded(_finite(args[key], key), key, min, positive)


def _opt(args: dict[str, Any], key: str, default: float, *, min: float | None = None,
         positive: bool = False) -> float:
  """An optional finite number (the default when absent or null)."""
  if args.get(key) is None:
    return default
  return _bounded(_finite(args[key], key), key, min, positive)


def _bounded(value: float, key: str, min: float | None, positive: bool) -> float:
  if positive and value <= 0:
    raise ValueError(f"{key} must be greater than 0")
  if min is not None and value < min:
    raise ValueError(f"{key} must be at least {min:g}")
  return value


def _nums(args: dict[str, Any], key: str) -> list[float]:
  """A required non-empty list of finite numbers (a string is not a list)."""
  raw = args.get(key)
  if not isinstance(raw, (list, tuple)):
    raise ValueError(f"{key} must be a non-empty list of numbers")
  if not raw:
    raise ValueError(f"{key} must be a non-empty list of numbers")
  return [_finite(x, f"{key}[{i}]") for i, x in enumerate(raw)]


def check_compare(a):
  value, limit = _num(a, "value"), _num(a, "limit")
  op = a.get("comparator", "<=")
  if not isinstance(op, str) or op not in COMPARATORS:
    raise ValueError(f"comparator must be one of {list(COMPARATORS)}")
  tol = _opt(a, "tolerance", 0.0, min=0.0)
  return {"ok": COMPARATORS[op](value, limit, tol), "margin": limit - value}


def check_voltage_drop_1ph(a):
  """Two-wire drop: 2 * I * L * (R cos(phi) + X sin(phi)) (R, X in ohm/km, L one-way in m).

  `power_factor` (default 1) and `x_ohm_per_km` (default 0) are optional; without them this is
  the plain 2 * I * L * R. B-01 (193, 13.4 A, R 0.764, X 0.0477, pf 0.98) gives 3.9218 V.
  """
  i, l = _num(a, "current_a", min=0), _num(a, "length_m", min=0)
  r, v = _num(a, "r_ohm_per_km", min=0), _num(a, "voltage_v", positive=True)
  x = _opt(a, "x_ohm_per_km", 0.0, min=0)
  pf = _opt(a, "power_factor", 1.0)
  if not 0 < pf <= 1:
    raise ValueError("power_factor must be in (0, 1]")
  sin = math.sqrt(1 - pf * pf)
  drop = 2 * i * (l / 1000.0) * (r * pf + x * sin)
  return {"drop_v": drop, "drop_pct": 100.0 * drop / v}


def check_voltage_drop_3ph(a):
  """Three-phase drop: sqrt(3) * I * L * (R cos(phi) + X sin(phi))."""
  i, l, v = _num(a, "current_a", min=0), _num(a, "length_m", min=0), _num(a, "voltage_v", positive=True)
  r, x = _num(a, "r_ohm_per_km", min=0), _opt(a, "x_ohm_per_km", 0.0, min=0)
  pf = _opt(a, "power_factor", 1.0)
  if not 0 < pf <= 1:
    raise ValueError("power_factor must be in (0, 1]")
  sin = math.sqrt(1 - pf * pf)
  drop = math.sqrt(3) * i * (l / 1000.0) * (r * pf + x * sin)
  return {"drop_v": drop, "drop_pct": 100.0 * drop / v}


def check_pump_affinity(a):
  """Affinity laws for a speed change: Q ~ n, H ~ n^2, P ~ n^3."""
  ratio = _num(a, "speed_new", positive=True) / _num(a, "speed_old", positive=True)
  out = {"ratio": ratio}
  if "flow" in a:
    out["flow"] = _num(a, "flow", min=0) * ratio
  if "head" in a:
    out["head"] = _num(a, "head", min=0) * ratio**2
  if "power" in a:
    out["power"] = _num(a, "power", min=0) * ratio**3
  return out


def check_beam_ss_udl(a):
  """Simply supported beam, uniform load w over span L (consistent units)."""
  w, l = _num(a, "w"), _num(a, "span", positive=True)
  if ("e" in a) != ("i" in a):
    raise ValueError("supply both e and i for deflection, or omit both")
  out = {"m_max": w * l**2 / 8.0, "v_max": w * l / 2.0}
  if "e" in a and "i" in a:
    out["deflection_max"] = 5 * w * l**4 / (384.0 * _num(a, "e", positive=True) * _num(a, "i", positive=True))
  return out


def check_present_worth(a):
  """Present worth of cash flows [c0, c1, ...] at discount rate r per period."""
  rate = _num(a, "rate")
  if rate <= -1:
    raise ValueError("rate must be greater than -1")
  flows = _nums(a, "cash_flows")
  return {"present_worth": sum(c / (1 + rate) ** t for t, c in enumerate(flows))}


def check_sum(a):
  values = _nums(a, "values")
  total = math.fsum(values)
  out = {"sum": total, "count": len(values)}
  if "limit" in a:
    out.update(check_compare({**a, "value": total}))
  elif "comparator" in a or "tolerance" in a:
    raise ValueError("supply limit when using comparator or tolerance")
  return out


# Exact or standard conversion factors to SI base units. Unit names are CASE-SENSITIVE
# (mW is a milliwatt, MW a megawatt); only the aliases below are accepted in another case.
UNITS = {
    "m": ("length", 1.0), "mm": ("length", 1e-3), "cm": ("length", 1e-2),
    "km": ("length", 1e3), "in": ("length", 0.0254), "ft": ("length", 0.3048),
    "Pa": ("pressure", 1.0), "kPa": ("pressure", 1e3), "MPa": ("pressure", 1e6),
    "bar": ("pressure", 1e5), "psi": ("pressure", 6894.757293168361),
    "W": ("power", 1.0), "mW": ("power", 1e-3), "kW": ("power", 1e3), "MW": ("power", 1e6),
    "hp": ("power", 745.6998715822702),
    "N": ("force", 1.0), "kN": ("force", 1e3), "lbf": ("force", 4.4482216152605),
    "kg": ("mass", 1.0), "lb": ("mass", 0.45359237), "t": ("mass", 1e3),
    "m3": ("volume", 1.0), "L": ("volume", 1e-3), "gal_us": ("volume", 0.003785411784),
    "V": ("voltage", 1.0), "mV": ("voltage", 1e-3), "kV": ("voltage", 1e3),
    "A": ("current", 1.0), "mA": ("current", 1e-3), "kA": ("current", 1e3),
    "ohm": ("resistance", 1.0), "mohm": ("resistance", 1e-3), "kohm": ("resistance", 1e3),
    "Mohm": ("resistance", 1e6),
    "\u03a9": ("resistance", 1.0), "m\u03a9": ("resistance", 1e-3),
    "k\u03a9": ("resistance", 1e3), "M\u03a9": ("resistance", 1e6),
}
# Explicit aliases for other spellings. Only spellings with one possible reading appear here.
UNIT_ALIASES = {
    "pa": "Pa", "kpa": "kPa", "w": "W", "kw": "kW", "n": "N", "kn": "kN", "l": "L",
    "v": "V", "kv": "kV", "a": "A", "ka": "kA", "ohms": "ohm",
}
# Spellings that differ only in case and mean different things: refuse instead of guessing.
AMBIGUOUS_UNITS = {"mw": ("mW", "MW"), "mpa": ("mPa is not supported", "MPa"),
                   "mv": ("mV", "MV (not supported)"), "ma": ("mA", "MA (not supported)")}
TEMPERATURES = {"c": "c", "C": "c", "f": "f", "F": "f", "k": "k", "K": "k"}


def _resolve_unit(raw: Any, key: str) -> str:
  """Returns the canonical unit name or raises ValueError with a clear message."""
  if not isinstance(raw, str) or not raw.strip():
    raise ValueError(f"{key} must be a unit string")
  name = raw.strip()
  if name in UNITS or name in TEMPERATURES:
    return name
  if name in UNIT_ALIASES:
    return UNIT_ALIASES[name]
  if name in AMBIGUOUS_UNITS:
    raise ValueError(f"{key}: ambiguous unit {name!r} (units are case-sensitive; did you mean"
                     f" {' or '.join(AMBIGUOUS_UNITS[name])}?)")
  raise ValueError(f"{key}: unknown unit (units are case-sensitive); use one of "
                   f"{sorted(UNITS) + sorted(set(TEMPERATURES.values()))}")


def check_unit_convert(a):
  value = _num(a, "value")
  src, dst = _resolve_unit(a.get("from"), "from"), _resolve_unit(a.get("to"), "to")
  if src in TEMPERATURES and dst in TEMPERATURES:
    src, dst = TEMPERATURES[src], TEMPERATURES[dst]
    kelvin = {"c": value + 273.15, "f": (value - 32) * 5 / 9 + 273.15, "k": value}[src]
    if kelvin < -1e-9:
      raise ValueError("temperature is below absolute zero")
    out = {"c": kelvin - 273.15, "f": (kelvin - 273.15) * 9 / 5 + 32, "k": kelvin}[dst]
    return {"value": out, "unit": dst}
  if src in TEMPERATURES or dst in TEMPERATURES:
    other = UNITS[dst if src in TEMPERATURES else src][0]
    raise ValueError(f"cannot convert temperature to {other}")
  if UNITS[src][0] != UNITS[dst][0]:
    raise ValueError(f"cannot convert {UNITS[src][0]} to {UNITS[dst][0]}")
  return {"value": value * UNITS[src][1] / UNITS[dst][1], "unit": dst}


CHECKERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "compare": check_compare,
    "sum": check_sum,
    "voltage_drop_1ph": check_voltage_drop_1ph,
    "voltage_drop_3ph": check_voltage_drop_3ph,
    "pump_affinity": check_pump_affinity,
    "beam_ss_udl": check_beam_ss_udl,
    "present_worth": check_present_worth,
    "unit_convert": check_unit_convert,
}


def run_checker(name: str, args: dict[str, Any]) -> str:
  """Runs one checker and returns its JSON result or an error string."""
  fn = CHECKERS.get(name) if isinstance(name, str) else None
  if fn is None:
    return f"error: no checker by that name; available: {', '.join(sorted(CHECKERS))}"
  if args is None:
    args = {}
  if not isinstance(args, dict):
    return f"error: args must be an object, not {type(args).__name__}"
  try:
    result = fn(args)
    # A result that overflowed to inf or NaN must not reach the model as non-JSON text.
    return json.dumps(result, allow_nan=False)
  except (ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
    if "JSON compliant" in str(exc):
      return "error: ValueError: the result is not a finite number (inputs too large?)"
    return f"error: {type(exc).__name__}: {exc}"


# ------------------------------------------------------------ artifact log


class ArtifactLog:
  """Records when each deliverable first passed the gate (paths only)."""

  def __init__(self, clock: Callable[[], float] = time.monotonic):
    self.clock = clock
    self.start = clock()
    self.first_ok: dict[str, float] = {}
    self.first_all_ok: float | None = None

  def record(self, observations: list[Observation]) -> list[str]:
    """Notes newly passing paths; returns them."""
    now = self.clock() - self.start
    new = []
    for o in observations:
      if o.ok and o.path not in self.first_ok:
        self.first_ok[o.path] = now
        new.append(o.path)
    if observations and all(o.ok for o in observations) and self.first_all_ok is None:
      self.first_all_ok = now
    return new

  def save(self, path: str) -> None:
    """Writes the summary as JSON, atomically (a reader never sees a partial log)."""
    atomic_write_local(path, json.dumps(self.summary(), indent=2, sort_keys=True))

  def summary(self) -> dict[str, Any]:
    return {
        "first_ok_sec": {p: round(t, 1) for p, t in self.first_ok.items()},
        "first_all_ok_sec": None if self.first_all_ok is None else round(self.first_all_ok, 1),
    }


# ---------------------------------------------------------- completion gate


@dataclasses.dataclass
class GateReport:
  observations: list[Observation]
  blocking_constraints: list[Constraint]

  @property
  def passed(self) -> bool:
    return all(o.ok for o in self.observations) and not self.blocking_constraints

  def text(self) -> str:
    lines = []
    for o in self.observations:
      lines.append(f"- {'OK  ' if o.ok else 'FAIL'} {o.path or '(action)'}: {o.detail}")
    for c in self.blocking_constraints:
      lines.append(
          f"- FAIL constraint {c.id} ({c.quantity} {c.comparator} {c.limit:g} {c.unit}):"
          f" {c.verdict()}, value {c.value}"
      )
    return "\n".join(lines) or "- no deliverables declared"


MIN_EVIDENCE_CHARS = 3
MAX_EVIDENCE_CHARS = 20000
STALE_SLACK_SEC = 120  # container and harness clocks are compared only as a difference; allow some play
ERROR_OUTPUT_RE = re.compile(r"\s*(?:error|exception|traceback|http\s*(?:4|5)\d\d)\b", re.I)


def _looks_like_error(output: str) -> bool:
  """A tool result that reports a failure cannot prove an action happened."""
  if ERROR_OUTPUT_RE.match(output):
    return True
  try:
    value = json.loads(output)
  except ValueError:
    return False
  if isinstance(value, dict):
    return bool(value.get("isError") or value.get("is_error") or value.get("error"))
  return False


def _evidence_in(evidence: str, output: str) -> bool:
  """Whole-token match of the evidence in a tool result that did not fail."""
  if _looks_like_error(output):
    return False
  ev = evidence.strip()
  head = r"(?<![\w-])" if re.match(r"\w", ev) else ""
  tail = r"(?![\w-])" if re.search(r"\w$", ev) else ""
  return re.search(head + re.escape(ev) + tail, output) is not None


class CompletionGate:
  """Reopens every deliverable at its path through the session."""

  def __init__(self, session: Any, constraints: ConstraintRegister,
               elapsed: Callable[[], float] | None = None):
    self.session = session
    self.constraints = constraints
    self.elapsed = elapsed  # seconds since the task started; None turns the stale-file check off
    self.deliverables: list[Deliverable] = []
    self.tool_outputs: list[str] = []  # recent MCP results, for action evidence
    self.history: list[GateReport] = []  # failed observations are kept

  def note_tool_output(self, text: str) -> None:
    self.tool_outputs.append(text[-MAX_EVIDENCE_CHARS:])
    del self.tool_outputs[:-50]

  async def _observe(self, d: Deliverable) -> Observation:
    if d.kind == "action":
      if not d.evidence:
        return Observation("", False, f"action {d.action!r} has no recorded evidence")
      if len(d.evidence.strip()) < MIN_EVIDENCE_CHARS:
        return Observation("", False, f"action {d.action!r}: evidence is too short to prove anything"
                                      f" (quote at least {MIN_EVIDENCE_CHARS} characters of a tool result)")
      if not any(_evidence_in(d.evidence, out) for out in self.tool_outputs):
        return Observation("", False, f"action {d.action!r}: evidence not found in any successful tool result")
      return Observation("", True, f"action {d.action!r} confirmed by a tool result")
    if d.kind == "folder":
      result = await self.session.exec(
          f"find {_quote(d.path)} -type f -size +0 2>/dev/null | head -n 1000 | wc -l",
          timeout_sec=60,
      )
      count = int((result.get("output") or "0").strip().splitlines()[-1] or 0) \
          if result.get("exit_code") == 0 else 0
      ok = count > 0
      return Observation(d.path, ok, f"folder with {count} non-empty files" if ok else "folder missing or empty")
    result = await self.session.read_result(d.path)
    if not result.get("ok"):
      return Observation(d.path, False, f"cannot reopen: {str(result.get('error'))[:200]}")
    data = base64.b64decode(result.get("content_b64") or "")
    return inspect_bytes(d, data, result.get("size"), bool(result.get("truncated")))

  async def observe(self, d: Deliverable) -> Observation:
    """Reopens one deliverable; a per-deliverable error becomes a failed observation."""
    try:
      return await self._observe(d)
    except _cancelled():
      raise  # a cancelled session must stop the run, not fail one deliverable
    except Exception as exc:  # pylint: disable=broad-exception-caught
      return Observation(d.path, False, f"cannot reopen: {type(exc).__name__}: {str(exc)[:200]}")

  async def _file_problems(self, paths: list[str]) -> dict[str, str]:
    """One exec: symlinks (F-01) and files older than the task (F-06, an untouched template).

    Anything unexpected (no exec, odd output) yields no problems: this is a hint, not a verdict.
    """
    if not paths:
      return {}
    try:
      result = await self.session.exec(
          "date +%s; stat -c '%Y|%F|%n' -- " + " ".join(_quote(p) for p in paths) + " 2>/dev/null; true",
          timeout_sec=30)
    except _cancelled():
      raise
    except Exception:  # pylint: disable=broad-exception-caught
      return {}
    lines = str(result.get("output") or "").splitlines()
    try:
      now = int(lines[0])
    except (IndexError, ValueError):
      return {}
    found = {}
    for line in lines[1:]:
      parts = line.split("|", 2)
      if len(parts) != 3 or not parts[0].isdigit():
        continue
      mtime, kind, path = int(parts[0]), parts[1], parts[2]
      if "symbolic link" in kind:
        found[path] = "is a symlink: write a real file (a symlink is not exported as a file)"
      elif self.elapsed is not None:
        age = now - mtime
        if age > self.elapsed() + STALE_SLACK_SEC:
          found[path] = (f"was last modified {age // 60} min ago, before this task started: it looks like an"
                         " untouched template or input; write the real result to it")
    return found

  async def check(self) -> GateReport:
    observations = [await self.observe(d) for d in self.deliverables]
    passing = [o.path for d, o in zip(self.deliverables, observations)
               if d.kind == "file" and o.ok and o.path]
    problems = await self._file_problems(passing)
    for i, o in enumerate(observations):
      if o.ok and o.path in problems:
        observations[i] = Observation(o.path, False, problems[o.path], o.size)
    report = GateReport(observations, self.constraints.blocking())
    self.history.append(report)
    return report


def _quote(path: str) -> str:
  return "'" + path.replace("'", "'\\''") + "'"


# ------------------------------------------------------------ atomic writes

TMP_SUFFIX = ".pele-tmp"


def atomic_write_local(path: str, data: bytes | str) -> None:
  """Writes a local file so a reader sees the old or the new content, never a part.

  Temp file in the same directory, flush + fsync, os.replace, then fsync of the
  directory. The temp file is removed if anything fails.
  """
  raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
  directory = os.path.dirname(os.path.abspath(path))
  tmp = os.path.join(directory, f".{os.path.basename(path)}.{os.getpid()}{TMP_SUFFIX}")
  try:
    with open(tmp, "wb") as fh:
      fh.write(raw)
      fh.flush()
      os.fsync(fh.fileno())
    os.replace(tmp, path)
  except BaseException:
    try:
      os.unlink(tmp)
    except OSError:
      pass
    raise
  try:
    dir_fd = os.open(directory, os.O_RDONLY)
    try:
      os.fsync(dir_fd)
    finally:
      os.close(dir_fd)
  except OSError:
    pass  # directory fsync is not supported everywhere; the data is already durable


async def atomic_write_container(session: Any, path: str, data: bytes | str,
                                 append: bool = False) -> int:
  """Writes `path` in the task container through a temp file and an atomic mv.

  The data goes to `<path>.pele-tmp` in the same directory, is synced, and then
  replaces the target with `mv -f`, so a kill at cancel leaves the previous good
  file, not a truncated one. Appends, symlink targets and any failure of the
  swap fall back to a plain write (the old behaviour).
  """
  workdir = getattr(session, "workdir", "/app")
  blocked = forbidden_write_reason(path, workdir)
  if blocked:
    raise ValueError(f"refusing to write {path!r}: {blocked}")
  if append or os.environ.get("PELE_ATOMIC_WRITES", "1") == "0":
    return await session.write_file(path, data, append=append)
  tmp = path + TMP_SUFFIX
  size = await session.write_file(tmp, data)
  q_tmp, q_path = _quote(tmp), _quote(path)
  swap = (f'if [ -L {q_path} ]; then exit 3; fi; (sync -f {q_tmp} 2>/dev/null || sync); '
          f'if [ -e {q_path} ]; then chmod --reference={q_path} {q_tmp} 2>/dev/null; fi; '
          f'mv -f {q_tmp} {q_path}')
  try:
    result = await session.exec(swap, timeout_sec=60)
    if result.get("exit_code") == 0:
      return size
  except _cancelled():
    raise
  except Exception:  # pylint: disable=broad-exception-caught
    pass
  size = await session.write_file(path, data)  # fallback: plain write
  try:
    await session.exec(f"rm -f {q_tmp}", timeout_sec=30)
  except _cancelled():
    raise
  except Exception:  # pylint: disable=broad-exception-caught
    pass
  return size


# --------------------------------------------------------------------- critic

CRITIC_SYSTEM = """You are a strict reviewer. You see a task, the list of its deliverables with the harness's \
inspection of each, and its registered constraints. You cannot run tools. List every explicit ask in the task that \
the evidence does not show as done (a missing file, a missing sheet or section, an unmet limit, an unanswered \
question). Answer with JSON only: {"unmet": ["..."]}, an empty list when everything is covered."""


def parse_critic(text: str) -> list[str] | None:
  """Reads the critic's JSON answer.

  Returns the unmet list ([] means the critic found nothing), or None when no JSON object with
  an `unmet` list can be found. Prose braces and extra JSON objects around the verdict are fine:
  the first object that holds an `unmet` list wins.
  """
  text = text or ""
  decoder = json.JSONDecoder()
  pos = text.find("{")
  while pos != -1:
    try:
      value, _ = decoder.raw_decode(text, pos)
    except ValueError:
      value = None
    if isinstance(value, dict) and isinstance(value.get("unmet"), list):
      return [str(u)[:500] for u in value["unmet"]][:20]
    pos = text.find("{", pos + 1)
  return None


CRITIC_RETRY = ("Your last reply was not the JSON object asked for. Answer again with JSON only, exactly"
                ' {"unmet": ["..."]}, or {"unmet": []} when every ask is covered.')
CRITIC_UNREADABLE = ("The reviewer's reply could not be read, so the harness cannot confirm every ask is done."
                     " Re-check each explicit ask in the task against your deliverables yourself.")


class Critic:
  """One fresh-context model call (no conversation history) per use.

  `ask` is an async callable(messages) -> text; in production it is a second
  agent_core.Agent's `complete(tool_choice="none")`, which keeps the base
  loop's retry rules (a 400 is never resent unchanged).
  """

  def __init__(self, ask: Callable[[list[dict[str, Any]]], Any], max_attempts: int = 3):
    self.ask = ask
    self.max_attempts = max(1, max_attempts)  # replies asked for per review (1 + retries)
    self.calls = 0
    self.unreadable = False  # the last review ended on the conservative verdict

  async def review(self, instruction: str, report: GateReport | None,
                   constraints: ConstraintRegister, answer: str) -> list[str]:
    self.calls += 1
    self.unreadable = False
    inspection = report.text() if report is not None else "The harness did not inspect the deliverables."
    body = (
        f"TASK:\n{instruction}\n\nINSPECTION OF DELIVERABLES:\n{inspection}\n\n"
        "CONSTRAINTS:\n"
        + json.dumps([dataclasses.asdict(c) | {"verdict": c.verdict()}
                      for c in constraints.items.values()])
        + f"\n\nTHE AGENT'S FINAL ANSWER:\n{answer[:8000]}"
    )
    messages = [
        {"role": "system", "content": CRITIC_SYSTEM},
        {"role": "user", "content": body},
    ]
    for attempt in range(self.max_attempts):
      text = await self.ask(messages)
      unmet = parse_critic(text if isinstance(text, str) else "")
      if unmet is not None:
        return unmet
      if attempt + 1 < self.max_attempts:
        messages = messages[:2] + [{"role": "assistant", "content": str(text or "")[:2000]},
                                   {"role": "user", "content": CRITIC_RETRY}]
    # Fail closed: an unreadable reviewer is not "nothing unmet". Send the model back once
    # (critic_calls bounds how often) with a conservative verdict.
    self.unreadable = True
    return [CRITIC_UNREADABLE]


# ------------------------------------------------------------ harness state

PELE_PROMPT = """

Harness protocol (pele-harness):
- Early, call pele_declare_deliverables with every file (exact path) and every app action the task asks for.
- Call pele_constraint for every hard limit, quoting the task text in source_quote; call it again with value= \
whenever the design's value changes.
- Use pele_check for standard engineering formulas and comparisons instead of mental arithmetic."""

GATE_PROMPT = """
- When you answer without a tool, the harness reopens every deliverable and checks every hard limit. If something \
fails, you are sent back with the failures."""


TOOL_ARGUMENTS_ERROR = "the arguments are not a valid JSON object; resend the call with an object"


def parse_tool_arguments(raw: Any) -> dict[str, Any]:
  """Accept a tool argument object or its JSON encoding."""
  def reject_constant(_):
    raise ValueError("non-JSON number")

  try:
    args = json.loads(raw, parse_constant=reject_constant) if isinstance(raw, str) else raw
    if isinstance(args, dict):
      return args
  except (ValueError, RecursionError):
    pass
  raise ValueError(TOOL_ARGUMENTS_ERROR)


def _unknown_argument(args: dict[str, Any], allowed: Collection[str], label: str = "argument") -> str:
  for key in args:
    if not isinstance(key, str):
      return f"use string names for each {label}"
    if key not in allowed:
      # Keep feedback short even when the model puts file contents in a key.
      preview = repr(key if len(key) <= 40 else key[:40] + "…")[:80]
      return f"remove unknown {label} {preview}"
  return ""


def _tool_text_problem(key: str, value: Any, *, nonempty: bool = False) -> str:
  if not isinstance(value, str) or (nonempty and not value.strip()):
    return f"{key} must be a {'non-empty ' if nonempty else ''}string"
  try:
    value.encode("utf-8")
  except UnicodeEncodeError:
    return f"{key} must be valid UTF-8 text"
  return ""


def _evidence_problem(key: str, value: Any, *, required: bool = False) -> str:
  if problem := _tool_text_problem(key, value, nonempty=required):
    return problem
  if len(value.strip()) > MAX_EVIDENCE_CHARS:
    return f"{key} must be at most {MAX_EVIDENCE_CHARS} characters; quote a shorter tool result excerpt"
  return ""


def _declared_path_problem(raw: str, path: str, workdir: str) -> str:
  if problem := path_problem(raw, workdir):
    return problem
  if posixpath.normpath(raw.strip().strip("`'\"")) == "." or not path.strip("/"):
    return "the path is empty or the root"
  encoded = path.encode("utf-8")
  if len(encoded) > 4095:
    return "keep the absolute path within 4095 UTF-8 bytes"
  if any(len(part) > 255 for part in encoded.split(b"/")):
    return "keep each path component within 255 UTF-8 bytes"
  return ""


class Harness:
  """Transport-free state and decisions shared by the agent hooks."""

  def __init__(self, session: Any, level: BudgetLevel | None = None,
               critic: Critic | None = None,
               clock: Callable[[], float] = time.monotonic):
    self.session = session
    self.level = level or budget_level()
    self.gate_enabled = os.environ.get("PELE_GATE", "1") != "0"
    self.clock = clock
    self.start = clock()
    left = session.time_left()
    self.phases = PhaseController(left)
    self.constraints = ConstraintRegister()
    self.gate = CompletionGate(session, self.constraints, self.elapsed)
    self.gate.deliverables = extract_deliverables(session.instruction, session.workdir)
    self.log = ArtifactLog(clock)
    self.critic = critic if os.environ.get("PELE_CRITIC", "1") != "0" else None
    self.gate_rounds = 0
    self.last_gate = -math.inf
    self.dirty = False  # a write happened since the last gate check

  def elapsed(self) -> float:
    return self.clock() - self.start

  # --- tools
  def declare(self, args: Any) -> str:
    try:
      args = parse_tool_arguments(args)
    except ValueError as exc:
      return f"error: {exc}"
    if problem := _unknown_argument(args, ("deliverables",)):
      return f"error: {problem}"
    items = args.get("deliverables")
    if not isinstance(items, list) or not items:
      return "error: deliverables must be a non-empty list"
    out = []
    seen = {}
    for i, item in enumerate(items):
      field = f"deliverables[{i}]"
      if not isinstance(item, dict):
        return f"error: {field} must be an object"
      raw = item.get("path")
      kind = item.get("kind", "folder" if isinstance(raw, str) and raw.endswith("/") else "file")
      if kind not in ("file", "folder", "action"):
        return f"error: {field}.kind must be 'file', 'folder' or 'action' (or omit it)"
      if kind == "action":
        if problem := _unknown_argument(item, ("kind", "action", "evidence")):
          return f"error: {field}: {problem}"
        action, evidence = item.get("action"), item.get("evidence", "")
        if problem := _tool_text_problem(f"{field}.action", action, nonempty=True):
          return f"error: {problem}"
        if problem := _evidence_problem(f"{field}.evidence", evidence):
          return f"error: {problem}"
        out.append(Deliverable("", "action", action=action, evidence=evidence, source="declared"))
        continue
      if problem := _unknown_argument(item, ("kind", "path", "sheet", "must_contain")):
        return f"error: {field}: {problem}"
      if not isinstance(raw, str) or not raw:
        return f"error: {field}.path must be a non-empty string"
      path = _absolute(raw, self.session.workdir)
      if problem := _declared_path_problem(raw, path, self.session.workdir):
        return f"error: {field}.path: {problem}; use a valid output path"
      key = path.strip("/")
      if key in seen:
        return f"error: {field}.path duplicates deliverables[{seen[key]}].path; declare each path once"
      seen[key] = i
      sheet, required = item.get("sheet", ""), item.get("must_contain", [])
      if problem := _tool_text_problem(f"{field}.sheet", sheet):
        return f"error: {problem}"
      if not isinstance(required, list) or any(not isinstance(text, str) for text in required):
        return f"error: {field}.must_contain must be a list of strings"
      for j, text in enumerate(required):
        if problem := _tool_text_problem(f"{field}.must_contain[{j}]", text):
          return f"error: {problem}"
      out.append(Deliverable(path, kind, sheet=sheet, must_contain=tuple(required), source="declared"))
    self.gate.deliverables = out
    return "declared:\n" + "\n".join(
        f"- {d.kind} {d.path or d.action}" + (f" sheet={d.sheet}" if d.sheet else "") for d in out)

  def constraint(self, args: dict[str, Any]) -> str:
    try:
      c = self.constraints.upsert(args)
    except (ValueError, TypeError) as exc:
      return f"error: {exc}"
    return json.dumps({"id": c.id, "verdict": c.verdict(), "registered": len(self.constraints.items)})

  async def gate_status(self) -> str:
    if not self.gate_enabled:
      return "error: completion gate is disabled"
    report = await self.run_gate()
    return ("PASS" if report.passed else "FAIL") + "\n" + report.text()

  async def run_gate(self) -> GateReport:
    report = await self.gate.check()
    self.last_gate = self.elapsed()
    self.dirty = False
    new = self.log.record(report.observations)
    for path in new:
      await self.session.log(f"pele: first OK {path or '(action)'} at {self.log.first_ok[path]:.0f}s")
    return report

  async def handle_tool(self, name: str, args: Any) -> str | None:
    """Runs a PELE tool; returns None for tools handled by the base agent."""
    if not isinstance(name, str) or not name:
      return "error: use a tool name from the tool list"
    if name not in PELE_TOOL_FIELDS:
      return ("error: unknown PELE tool; use " + ", ".join(PELE_TOOL_FIELDS)
              if name.startswith("pele_") else None)
    if name == "pele_declare_deliverables":
      return self.declare(args)
    try:
      args = parse_tool_arguments(args)
    except ValueError as exc:
      return f"error: {exc}"
    if problem := _unknown_argument(args, PELE_TOOL_FIELDS[name]):
      return f"error: {problem}"
    if name == "pele_constraint":
      if problem := _tool_text_problem("id", args.get("id"), nonempty=True):
        return f"error: {problem}"
      return self.constraint(args)
    if name == "pele_check":
      checker, inputs = args.get("name"), args.get("args")
      if problem := _tool_text_problem("name", checker, nonempty=True):
        return f"error: {problem}"
      if not isinstance(inputs, dict):
        return "error: args must be an object containing the checker inputs"
      fields = CHECKER_FIELDS.get(checker)
      if fields and (problem := _unknown_argument(inputs, fields, "checker argument")):
        return f"error: {problem}; use: {', '.join(fields)}"
      return run_checker(checker, inputs)
    if name == "pele_gate_status":
      return await self.gate_status()
    if name == "pele_record_action":
      action, evidence = args.get("action"), args.get("evidence")
      if problem := _tool_text_problem("action", action, nonempty=True):
        return f"error: {problem}"
      if problem := _evidence_problem("evidence", evidence, required=True):
        return f"error: {problem}"
      for d in self.gate.deliverables:
        if d.kind == "action" and d.action == action:
          d.evidence = evidence
          return "recorded"
      self.gate.deliverables.append(Deliverable("", "action", action=action, evidence=evidence, source="declared"))
      return "recorded (new action deliverable)"
    return None

  # --- hooks
  async def phase_note(self) -> str | None:
    phase = self.phases.advance(self.elapsed())
    if phase is not None:
      await self.session.log(f"pele: phase {phase.name} at {self.elapsed():.0f}s")
      return f"[{phase.directive}]"
    return None

  async def after_tools(self, work_reserve: float = 0) -> str | None:
    note = await self.phase_note()
    notes = [note] if note else []
    if (self.gate_enabled and self.dirty and self.gate.deliverables
        and self.elapsed() - self.last_gate >= self.level.gate_poll_sec):
      report = await self.check_gate_in_time(work_reserve)
      if (report is not None and not report.passed and note
          and self.phases.current.name in ("P4_verify", "P5_finalize")):
        notes.append("[Gate check]\n" + report.text())
    return "\n".join(notes) or None

  def fallback_summary(self) -> str:
    """A final message built from the gate's last report, for a run that ended with none (F-21)."""
    lines = ["Final status (written by the harness: the model gave no closing message)."]
    if self.gate.history:
      lines.append("Deliverables at the last completion check:")
      lines.append(self.gate.history[-1].text())
    elif self.gate.deliverables:
      lines.append("Deliverables (not checked):")
      lines += [f"- {d.path or d.action}" for d in self.gate.deliverables]
    else:
      lines.append("No deliverables were declared or found in the task text.")
    verdicts = self.constraints.verdicts()
    if verdicts:
      lines.append("Constraints: " + ", ".join(f"{cid} {v}" for cid, v in verdicts.items()))
    return "\n".join(lines)

  def seconds_for_review(self, margin_sec: float) -> float | None:
    left = self.session.time_left()
    return None if left is None else left - margin_sec

  async def skip_review_if_late(self, margin_sec: float) -> bool:
    window = self.seconds_for_review(margin_sec)
    if window is None or window >= 0:
      return False
    if self.gate_enabled:
      await self.session.log("pele: gate skipped (too little time remaining)")
    if self.critic is not None and self.critic.calls < self.level.critic_calls:
      await self.session.log("pele: critic skipped (too little time remaining)")
    return True

  async def check_gate_in_time(self, margin_sec: float) -> GateReport | None:
    window = self.seconds_for_review(margin_sec)
    if window is None or window >= 0:
      timer = asyncio.timeout(window)
      try:
        async with timer:
          return await self.run_gate()
      except TimeoutError:
        if not timer.expired():
          raise
    await self.session.log("pele: gate skipped (too little time remaining)")
    return None

  async def before_finish(self, answer: str, margin_sec: float) -> str | None:
    if await self.skip_review_if_late(margin_sec):
      return None
    report = await self.check_gate_in_time(margin_sec) if self.gate_enabled else None
    if report is not None and not report.passed:
      if self.gate_rounds >= self.level.gate_rounds:
        await self.session.log("pele: gate still failing; out of gate rounds")
        return None
      self.gate_rounds += 1
      await self.session.log(f"pele: gate FAIL round {self.gate_rounds}")
      return ("The completion gate reopened your deliverables and found problems:\n"
              + report.text()
              + "\nFix them (or correct the list with pele_declare_deliverables if a path is not a"
              " deliverable), then answer again with your summary.")
    if self.critic is not None and self.critic.calls < self.level.critic_calls:
      window = self.seconds_for_review(margin_sec)
      if (self.gate_enabled and report is None) or (window is not None and window <= 0):
        await self.session.log("pele: critic skipped (too little time remaining)")
        return None
      timer = asyncio.timeout(window)
      try:
        async with timer:
          unmet = await self.critic.review(self.session.instruction, report, self.constraints, answer)
      except Exception as exc:  # pylint: disable=broad-exception-caught
        reason = "too little time remaining" if timer.expired() else type(exc).__name__
        await self.session.log(f"pele: critic skipped ({reason})")
        return None
      if self.critic.unreadable:
        await self.session.log(
            f"pele: critic output unparseable after {self.critic.max_attempts} attempts;"
            " using the conservative verdict")
      if unmet:
        await self.session.log(f"pele: critic listed {len(unmet)} unmet asks")
        return ("A reviewer with fresh eyes says these asks are not shown as done:\n"
                + "\n".join(f"- {u}" for u in unmet)
                + "\nDo the ones that are real; ignore any that are wrong. Then answer again.")
    return None


PELE_TOOLS_SPEC = [
    ("pele_declare_deliverables",
     "Declare every deliverable the task asks for (replaces the harness's guess). Items are"
     " {path, kind?: file|folder, sheet?: string, must_contain?: array of strings} or"
     " {kind: action, action: string, evidence?: string}. Declare each path once.",
     ["deliverables"],
     {"deliverables": {"type": "array", "items": {"type": "object"}}}),
    ("pele_constraint",
     "Register or update one task limit: id, quantity, comparator (<=,<,>=,>,==), limit, unit, hard,"
     " source_quote (the task's words), value (the design's current value), tolerance.",
     ["id"],
     {"id": {"type": "string"}, "quantity": {"type": "string"}, "comparator": {"type": "string"},
      "limit": {"type": "number"}, "unit": {"type": "string"}, "hard": {"type": "boolean"},
      "source_quote": {"type": "string"}, "value": {"type": "number"}, "tolerance": {"type": "number"}}),
    ("pele_check",
     "Run a deterministic checker. name: one of " + ", ".join(sorted(CHECKERS)) + "; args: its inputs.",
     ["name", "args"],
     {"name": {"type": "string"}, "args": {"type": "object"}}),
    ("pele_gate_status",
     "Reopen every declared deliverable and check every hard limit now.", [], {}),
    ("pele_record_action",
     "Record an app action deliverable as done, with evidence: exact text from the tool result (e.g. a record id).",
     ["action", "evidence"],
     {"action": {"type": "string"}, "evidence": {"type": "string"}}),
]
PELE_TOOL_FIELDS = {name: props for name, _, _, props in PELE_TOOLS_SPEC}

VOLTAGE_DROP_FIELDS = (
    "current_a", "length_m", "r_ohm_per_km", "voltage_v", "x_ohm_per_km", "power_factor",
)
CHECKER_FIELDS = {
    "compare": ("value", "limit", "comparator", "tolerance"),
    "sum": ("values", "limit", "comparator", "tolerance"),
    "voltage_drop_1ph": VOLTAGE_DROP_FIELDS,
    "voltage_drop_3ph": VOLTAGE_DROP_FIELDS,
    "pump_affinity": ("speed_old", "speed_new", "flow", "head", "power"),
    "beam_ss_udl": ("w", "span", "e", "i"),
    "present_worth": ("rate", "cash_flows"),
    "unit_convert": ("value", "from", "to"),
}


def pele_tools(gate_enabled: bool = True) -> list[dict[str, Any]]:
  return [
      {"type": "function", "function": {
          "name": name, "description": desc,
          "parameters": {"type": "object", "properties": props, "required": req}}}
      for name, desc, req, props in PELE_TOOLS_SPEC
      if gate_enabled or name != "pele_gate_status"
  ]


# ------------------------------------------------------------- agent wiring


def build_agent(session: Any, level: BudgetLevel | None = None):
  """Returns an agent_core.Agent subclass instance wired to a Harness."""
  import agent_core  # pylint: disable=import-outside-toplevel

  class PeleAgent(agent_core.Agent):
    """The base tool loop plus the harness hooks."""

    # Split the final phase between tool-capable finalization and the summary.
    finish_fraction = (1 - PHASES[-2].end_share) / 2

    def __init__(self, session):
      super().__init__(session)
      lvl = level or budget_level()
      critic = Critic(self._critic_ask) if lvl.critic_calls else None
      self.harness = Harness(session, lvl, critic)
      total = self.harness.phases.total
      self.handoff_margin = min(1, max(0, total) * 0.02) if total is not None else 0
      self.tools += pele_tools(self.harness.gate_enabled)
      self.system_extra = PELE_PROMPT + (GATE_PROMPT if self.harness.gate_enabled else "")

    async def _critic_ask(self, messages):
      fresh = agent_core.Agent(self.session)
      fresh.messages = messages
      fresh.finish_margin = self.finish_margin
      left = self.session.time_left()
      reserve = None if left is None else max(self.finish_margin, left - 900)
      reply = await fresh.complete(tool_choice="none", reserve=reserve, head="")
      return agent_core.visible(reply.text)

    def work_reserve(self):
      phases = self.harness.phases
      finalize_at = phases.ends_at(PHASES[-2])
      if finalize_at is not None and self.harness.elapsed() < finalize_at:
        return max(self.finish_margin, phases.total - finalize_at)
      return self.finish_margin

    async def complete_work(self, head):
      finalize_at = self.harness.phases.ends_at(PHASES[-2])
      if finalize_at is not None and (until_finalize := finalize_at - self.harness.elapsed()) > 0:
        timer = asyncio.timeout(until_finalize)
        try:
          async with timer:
            return await self.complete(head=head)
        except TimeoutError:
          if not timer.expired():
            raise
        # A slow work turn crossed into P5. Give the model a turn to save files.
      if self.harness.phases.phase_at(self.harness.elapsed()) is PHASES[-1]:
        if note := await self.harness.phase_note():
          self.messages.append({"role": "user", "content": note})
      return await self.complete(head=head)

    async def run_tool(self, name, args):
      try:
        return await self._run_tool(name, args)
      except _cancelled():
        raise  # the evaluator cancelled or closed the socket: the run must stop
      except Exception as exc:  # pylint: disable=broad-exception-caught
        # one tool error must never end the run; the model sees it and goes on
        return f"error: {type(exc).__name__}: {str(exc)[:300]}"

    async def _run_tool(self, name, args):
      handled = None
      if not isinstance(name, str) or name not in self.mcp:
        handled = await self.harness.handle_tool(name, args)
      if handled is not None:
        if handled.startswith("error: "):
          await self.session.log(f"pele: rejected tool call: {handled[7:200]}")
        else:
          await self.session.log(f"{name} {json.dumps(args)[:200]}")
        return handled
      result = await super().run_tool(name, args)
      if name in ("write_file", "edit_file", "mcp_call") or name in self.mcp:
        self.harness.dirty = True
      if self.harness.gate_enabled and (name == "mcp_call" or name in self.mcp):
        self.harness.gate.note_tool_output(result)
      return result

    async def put_file(self, path, data, append=False):
      return await atomic_write_container(self.session, path, data, append)

    async def bash(self, command, timeout_sec=120):
      if isinstance(command, str):
        try:
          reason = forbidden_exec_reason(command, self.session.workdir)
        except Exception:  # pylint: disable=broad-exception-caught
          reason = ""  # the screen is a heuristic: if it cannot parse a command it must not block it
        if reason:
          return f"error: {reason}"
      self.harness.dirty = True
      return await super().bash(command, timeout_sec)

    async def run(self):
      out = await super().run()
      if isinstance(out, str) and out.strip():
        return out
      # The endpoint ignored tool_choice=none at finish (F-21): rubric graders read the final message.
      out = self.harness.fallback_summary()
      self.session.final_message = out
      return out

    async def after_tools(self):
      return await self.harness.after_tools(self.work_reserve())

    async def finish(self, why):
      await self.harness.skip_review_if_late(self.finish_margin + REPAIR_MARGIN_SEC)
      return await super().finish(why)

    async def before_finish(self, answer):
      return await self.harness.before_finish(answer, self.finish_margin + REPAIR_MARGIN_SEC)

  return PeleAgent(session)


async def solve(session: Any) -> str:
  """Runs one task; returns the final message (the taskbridge handler)."""
  level = budget_level()
  print(f"pele-harness: workdir {session.workdir}, level {level.name},"
        f" model {os.environ.get('MODEL_NAME', '')}", file=sys.stderr)
  agent = build_agent(session, level)
  left = session.time_left()
  timer = asyncio.timeout(None if left is None else left - agent.handoff_margin)
  try:
    async with timer:
      try:
        answer = await agent.run()
        session.final_message = answer
        return answer
      finally:
        if not timer.expired():
          try:
            summary = agent.harness.log.summary()
            summary["gate_rounds"] = agent.harness.gate_rounds
            await session.log("pele: artifact log " + json.dumps(summary))
          except Exception:  # pylint: disable=broad-exception-caught
            pass
  except TimeoutError:
    if not timer.expired():
      raise
    return session.final_message or agent.harness.fallback_summary()
