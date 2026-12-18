"""Offline unit tests for M4a: crash safety, 5h30 watchdog, and cleanup."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import posixpath
import shutil
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tests.test_m2_m3 import FakeReply, LocalFakeSession
import serve


class M4aTests(unittest.TestCase):
  def test_crash_safety_preserves_early_draft_and_returns_message(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_m4a_crash_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_crash_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"
      req_json = json.dumps({
          "deliverables": [{"path": "out.txt", "format": "txt", "required": True}],
          "hard_constraints": [],
      })
      calls = 0

      async def crashing_create(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
          return FakeReply("Plan: write out.txt.")
        if calls == 2:
          return FakeReply(req_json)
        raise RuntimeError("simulated worker crash")

      orig_create = serve.client.chat.completions.create
      serve.client.chat.completions.create = crashing_create
      try:
        sess = LocalFakeSession(workdir, "Write out.txt", sid=sid)
        summary = asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig_create
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      self.assertIn("RuntimeError", summary)
      self.assertTrue(os.path.isfile(posixpath.join(workdir, "out.txt")))
      self.assertTrue(any("harness caught error:" in l for l in sess.logs))
    finally:
      shutil.rmtree(tmp, ignore_errors=True)

  def test_watchdog_skips_optional_stages_and_finalizes(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_m4a_wd_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_wd_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"
      req_json = json.dumps({
          "deliverables": [{"path": "out.txt", "format": "txt", "required": True}],
          "hard_constraints": [],
      })
      replies = iter([
          FakeReply("Plan: write out.txt."),
          FakeReply(req_json),
      ])

      async def fake_create(**kwargs):
        await asyncio.sleep(0.03)
        return next(replies)

      orig_create = serve.client.chat.completions.create
      orig_hard_stop = serve.HARD_STOP_SEC
      serve.client.chat.completions.create = fake_create
      serve.HARD_STOP_SEC = 0.1  # hits watchdog right after planner+extractor
      try:
        sess = LocalFakeSession(workdir, "Write out.txt", sid=sid)
        summary = asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig_create
        serve.HARD_STOP_SEC = orig_hard_stop
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      self.assertTrue(os.path.isfile(posixpath.join(workdir, "out.txt")))
      self.assertIn("placeholder", summary.lower())
    finally:
      shutil.rmtree(tmp, ignore_errors=True)

  def test_slow_model_call_capped_by_hard_stop(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_m4a_slow_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_slow_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"

      async def slow_create(**kwargs):
        await asyncio.sleep(5.0)
        return FakeReply("too late")

      orig_create = serve.client.chat.completions.create
      orig_hard_stop = serve.HARD_STOP_SEC
      serve.client.chat.completions.create = slow_create
      serve.HARD_STOP_SEC = 0.2
      try:
        sess = LocalFakeSession(workdir, "Write out.txt", sid=sid)
        t0 = time.monotonic()
        summary = asyncio.run(serve.solve(sess))
        dt = time.monotonic() - t0
      finally:
        serve.client.chat.completions.create = orig_create
        serve.HARD_STOP_SEC = orig_hard_stop
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      self.assertLess(dt, 2.0)
      self.assertIsInstance(summary, str)
    finally:
      shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
  unittest.main(verbosity=2)
