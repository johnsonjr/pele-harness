"""Scripted loopback-only Chat Completions server for offline tests."""

import json
from collections import deque
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock, Thread


@dataclass(frozen=True)
class Completion:
  text: str = ""
  tool: str | None = None
  arguments: str = "{}"
  delay: float = 0.0
  cut: bool = False  # close the SSE stream after the delta, before the finish reason
  tool_call_id: str = ""
  prompt_tokens: int = 10


@dataclass(frozen=True)
class HTTPError:
  status: int
  message: str = "Scripted model error"
  code: str | None = None
  retry_after: int | None = None


class _Handler(BaseHTTPRequestHandler):
  timeout = 2.0  # bound incomplete reads and blocked writes during teardown

  def log_message(self, *_args):
    pass

  def do_POST(self):
    if self.path != "/v1/chat/completions":
      self.send_error(404)
      return
    try:
      size = int(self.headers.get("Content-Length", "0"))
      request = json.loads(self.rfile.read(size)) if size > 0 else None
    except ValueError:
      request = None
    if not isinstance(request, dict):
      self._error(HTTPError(400, "Expected a JSON object"))
      return

    with self.server.script_lock:
      self.server.request_bodies.append(request)
      request_number = len(self.server.request_bodies)
      step = self.server.steps.popleft() if self.server.steps else None
    try:
      if step is None:
        self._error(HTTPError(500, "Chaos script exhausted"))
      elif isinstance(step, HTTPError):
        self._error(step)
      elif not self.server.stopping.wait(step.delay):
        self._complete(request, step, request_number)
    except (BrokenPipeError, ConnectionResetError):
      # A client can close the socket while a delayed response is in flight.
      pass

  def _error(self, step):
    error_type = {
        400: "invalid_request_error",
        429: "rate_limit_error",
    }.get(step.status, "server_error")
    self._json(step.status, {"error": {
        "message": step.message, "type": error_type, "code": step.code,
    }}, retry_after=step.retry_after)

  def _json(self, status, body, retry_after=None):
    payload = json.dumps(body).encode()
    self.send_response(status)
    self.send_header("Content-Type", "application/json")
    self.send_header("Content-Length", str(len(payload)))
    if retry_after is not None:
      self.send_header("Retry-After", str(retry_after))
    self.end_headers()
    self.wfile.write(payload)

  def _complete(self, request, step, request_number):
    message = {"role": "assistant", "content": step.text or None}
    finish = "stop"
    if step.tool is not None:
      message["tool_calls"] = [{
          "id": step.tool_call_id or f"call_chaos_{request_number}",
          "type": "function",
          "function": {"name": step.tool, "arguments": step.arguments},
      }]
      finish = "tool_calls"
    header = {"id": "chatcmpl-chaos", "created": 0, "model": request["model"]}
    usage = {"prompt_tokens": step.prompt_tokens, "completion_tokens": 2,
             "total_tokens": step.prompt_tokens + 2}

    if not request.get("stream"):
      self._json(200, {**header, "object": "chat.completion", "usage": usage,
                       "choices": [{"index": 0, "message": message, "finish_reason": finish}]})
      return

    header["object"] = "chat.completion.chunk"
    if step.tool is not None:
      message["tool_calls"][0]["index"] = 0  # required in a streaming delta
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.send_header("Connection", "close")
    self.end_headers()
    self._event({**header, "choices": [{"index": 0, "delta": message, "finish_reason": None}]})
    if step.cut:
      return
    self._event({**header, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
    if (request.get("stream_options") or {}).get("include_usage"):
      self._event({**header, "choices": [], "usage": usage})
    self.wfile.write(b"data: [DONE]\n\n")
    self.wfile.flush()

  def _event(self, payload):
    self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")
    self.wfile.flush()


class ChaosProxy(ThreadingHTTPServer):
  """Serve one script step per POST and retain request bodies in arrival order.

  Use as ``with ChaosProxy(HTTPError(429, retry_after=1), Completion("ok"))``
  and point the client at ``proxy.base_url``. The OS selects the loopback port.
  """

  daemon_threads = False  # server_close joins the workers after waking delays

  def __init__(self, *steps: Completion | HTTPError):
    super().__init__(("127.0.0.1", 0), _Handler)
    self.steps = deque(steps)
    self.request_bodies = []
    self.script_lock = Lock()
    self.stopping = Event()
    self.thread = Thread(target=self.serve_forever, kwargs={"poll_interval": 0.01})

  @property
  def base_url(self):
    return f"http://127.0.0.1:{self.server_port}/v1"

  @property
  def requests(self):
    with self.script_lock:
      return list(self.request_bodies)

  def __enter__(self):
    self.thread.start()
    return self

  def __exit__(self, *_exc):
    self.stopping.set()
    self.shutdown()
    self.server_close()
    self.thread.join()
