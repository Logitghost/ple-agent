"""Offline unit tests for streaming model calls in serve.agent()."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import posixpath
import shutil
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

os.environ.setdefault("MODEL_NAME", "gemini-4-hydrogen")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

from tests.test_m2_m3 import FakeUsage, LocalFakeSession
import serve


def _chunk(content=None, tool_calls=None, finish_reason=None, usage=None):
  delta = types.SimpleNamespace(
      content=content,
      tool_calls=tool_calls,
      reasoning_content=None,
      reasoning=None,
  )
  choice = types.SimpleNamespace(delta=delta, finish_reason=finish_reason)
  return types.SimpleNamespace(choices=[choice] if (content is not None or tool_calls is not None or finish_reason is not None) else [], usage=usage)


def _tc_delta(index, cid=None, name=None, arguments=None):
  fn = types.SimpleNamespace(name=name, arguments=arguments)
  return types.SimpleNamespace(index=index, id=cid, function=fn)


async def _aiter(items):
  for item in items:
    yield item


class StreamingTests(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp(prefix="ple_stream_")
    self.workdir = posixpath.join(self.tmp.replace("\\", "/"), "work")
    os.makedirs(self.workdir, exist_ok=True)
    self.sess = LocalFakeSession(self.workdir, "Test streaming", sid="ut_stream")

  def tearDown(self):
    shutil.rmtree(self.tmp, ignore_errors=True)

  def test_stream_text_and_usage(self):
    async def fake_create(**kwargs):
      self.assertTrue(kwargs.get("stream"))
      return _aiter([
          _chunk(content="Hello "),
          _chunk(content="world!", finish_reason="stop"),
          _chunk(usage=FakeUsage(inp=120, out=30, cached=10)),
      ])

    orig = serve.client.chat.completions.create
    serve.client.chat.completions.create = fake_create
    try:
      totals = {"input": 0, "output": 0, "cache": 0}
      msgs = serve.conversation(serve.PLANNER, self.sess, "Say hello")
      out = asyncio.run(serve.agent(self.sess, msgs, serve.READ_ONLY, 60, usage_totals=totals))
    finally:
      serve.client.chat.completions.create = orig

    self.assertEqual(out, "Hello world!")
    self.assertEqual(totals, {"input": 120, "output": 30, "cache": 10})

  def test_stream_tool_calls(self):
    out_file = posixpath.join(self.workdir, "s.txt")
    streams = iter([
        _aiter([
            _chunk(tool_calls=[_tc_delta(0, cid="call_1", name="write_file", arguments='{"path": ')]),
            _chunk(tool_calls=[_tc_delta(0, arguments=json.dumps(out_file) + ', "content": "OK"}')]),
            _chunk(finish_reason="tool_calls", usage=FakeUsage(inp=50, out=20, cached=0)),
        ]),
        _aiter([
            _chunk(content="Wrote s.txt", finish_reason="stop", usage=FakeUsage(inp=80, out=10, cached=0)),
        ]),
    ])

    async def fake_create(**kwargs):
      return next(streams)

    orig = serve.client.chat.completions.create
    serve.client.chat.completions.create = fake_create
    try:
      msgs = serve.conversation(serve.WORKER, self.sess, "Write s.txt", checks_dir="/tmp/c")
      out = asyncio.run(serve.agent(self.sess, msgs, serve.TOOLS, 60))
    finally:
      serve.client.chat.completions.create = orig

    self.assertEqual(out, "Wrote s.txt")
    with open(out_file, "r", encoding="utf-8") as f:
      self.assertEqual(f.read(), "OK")

  def test_stream_cutoff_length_continues(self):
    streams = iter([
        _aiter([_chunk(content="Part 1 ", finish_reason="length")]),
        _aiter([_chunk(content="Part 2", finish_reason="stop")]),
    ])

    async def fake_create(**kwargs):
      return next(streams)

    orig = serve.client.chat.completions.create
    serve.client.chat.completions.create = fake_create
    try:
      msgs = serve.conversation(serve.PLANNER, self.sess, "Long reply")
      out = asyncio.run(serve.agent(self.sess, msgs, serve.READ_ONLY, 60))
    finally:
      serve.client.chat.completions.create = orig

    self.assertEqual(out, "Part 1 Part 2")

  def test_stream_error_mid_stream_retries_cleanly(self):
    attempt = 0

    async def broken_stream():
      yield _chunk(content="partial ")
      # Ends without finish_reason -> StreamCutError -> recover() retries

    async def fake_create(**kwargs):
      nonlocal attempt
      attempt += 1
      if attempt == 1:
        return broken_stream()
      return _aiter([_chunk(content="Recovered!", finish_reason="stop")])

    orig_create = serve.client.chat.completions.create
    orig_waits = serve.RETRY_WAITS
    serve.client.chat.completions.create = fake_create
    serve.RETRY_WAITS = (0.01,)
    try:
      msgs = serve.conversation(serve.PLANNER, self.sess, "Recover")
      out = asyncio.run(serve.agent(self.sess, msgs, serve.READ_ONLY, 60))
    finally:
      serve.client.chat.completions.create = orig_create
      serve.RETRY_WAITS = orig_waits

    self.assertEqual(out, "Recovered!")
    self.assertEqual(attempt, 2)
    self.assertFalse(any("partial" in str(m.get("content", "")) for m in msgs))


if __name__ == "__main__":
  unittest.main(verbosity=2)
