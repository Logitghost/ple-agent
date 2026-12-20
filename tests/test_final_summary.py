"""The final message must be a delivery note, with safe fallbacks."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402

REPORT = {"summary": {"pass": 3, "fail": 1, "unchecked": 0}, "failures": []}


def _run(coro):
  return asyncio.run(coro)


def test_uses_the_delivery_reply(monkeypatch):
  seen = {}

  async def fake_agent(session, messages, tools, until, **kw):
    seen["tools"] = tools
    seen["last"] = messages[-1]["content"]
    return "  Delivered /app/out.txt with the results.  "

  monkeypatch.setattr(serve, "agent", fake_agent)
  work = [{"role": "user", "content": "task"}]
  out = _run(serve.write_final_summary(None, work, REPORT, "old", {}, None))
  assert out == "Delivered /app/out.txt with the results."
  assert seen["tools"] is None
  assert "final delivery message" in seen["last"]
  assert "3 pass, 1 fail" in seen["last"]


def test_keeps_old_summary_on_empty_reply(monkeypatch):
  async def fake_agent(*a, **kw):
    return "   "

  monkeypatch.setattr(serve, "agent", fake_agent)
  work = [{"role": "user", "content": "x"}]
  assert _run(serve.write_final_summary(None, work, REPORT, "old", {}, None)) == "old"


def test_keeps_old_summary_on_error(monkeypatch):
  async def fake_agent(*a, **kw):
    raise RuntimeError("endpoint down")

  monkeypatch.setattr(serve, "agent", fake_agent)
  work = [{"role": "user", "content": "x"}]
  assert _run(serve.write_final_summary(None, work, REPORT, "old", {}, None)) == "old"


def test_no_conversation_means_no_call(monkeypatch):
  async def fake_agent(*a, **kw):
    raise AssertionError("must not be called")

  monkeypatch.setattr(serve, "agent", fake_agent)
  assert _run(serve.write_final_summary(None, [], REPORT, "old", {}, None)) == "old"


def test_unchecked_constraints_are_listed(monkeypatch):
  seen = {}

  async def fake_agent(session, messages, tools, until, **kw):
    seen["last"] = messages[-1]["content"]
    return "ok"

  monkeypatch.setattr(serve, "agent", fake_agent)
  report = {
      "summary": {"pass": 4, "fail": 0, "unchecked": 2},
      "constraint_checks": [
          {"id": "HC-1", "status": "UNCHECKED"},
          {"id": "HC-2", "status": "PASS"},
          {"id": "HC-3", "status": "UNCHECKED"},
      ],
  }
  _run(serve.write_final_summary(None, [{"role": "user", "content": "x"}], report, "old", {}, None))
  assert "HC-1, HC-3" in seen["last"]
  assert "write not checked" in seen["last"]
