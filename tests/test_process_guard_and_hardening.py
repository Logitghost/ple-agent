"""Tests for the process guard (replaces the old pkill) and report hardening."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

os.environ.setdefault("MODEL_NAME", "gemini-4-hydrogen")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import asyncio
import shutil

import httpx
import openai

from tests.test_m2_m3 import LocalFakeSession
import serve


@unittest.skipUnless(os.path.isdir("/proc"), "needs Linux /proc")
class ProcessGuardTests(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp(prefix="ple_guard_")
    self.script = os.path.join(self.tmp, "guard.py")
    with open(self.script, "w", encoding="utf-8") as f:
      f.write(serve.PROCESS_GUARD_SCRIPT)
    self.base = os.path.join(self.tmp, "pids_before.json")
    self.procs = []

  def tearDown(self):
    for p in self.procs:
      if p.poll() is None:
        p.kill()
        p.wait()

  def _run(self, mode):
    out = subprocess.run(
        [sys.executable, self.script, mode, self.base],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip().splitlines()[-1]
    return json.loads(out)

  def _sleeper(self):
    p = subprocess.Popen(["sleep", "300"])
    self.procs.append(p)
    return p

  def test_kills_only_processes_started_after_baseline(self):
    old = self._sleeper()
    self._run("baseline")
    new = self._sleeper()
    res = self._run("cleanup")
    self.assertGreaterEqual(res["killed"], 1)
    for _ in range(30):
      if new.poll() is not None:
        break
      time.sleep(0.1)
    self.assertIsNotNone(new.poll(), "new process should have been killed")
    self.assertIsNone(old.poll(), "pre-existing process must survive")

  def test_without_baseline_nothing_is_killed(self):
    other = self._sleeper()
    res = self._run("cleanup")
    self.assertEqual(res["killed"], 0)
    time.sleep(0.3)
    self.assertIsNone(other.poll())


@unittest.skipUnless(os.path.isdir("/proc"), "needs Linux /proc")
class GuardThroughSessionTests(unittest.TestCase):
  def test_real_serve_functions_via_session(self):
    tmp = tempfile.mkdtemp(prefix="ple_guard_sess_")
    procs = []
    try:
      sess = LocalFakeSession(tmp, "task", sid="guard_sess")
      agent_dir = os.path.join(tmp, "agent")
      old = subprocess.Popen(["sleep", "300"])
      procs.append(old)
      asyncio.run(serve._process_guard(sess, agent_dir, "baseline"))
      new = subprocess.Popen(["sleep", "301"])
      procs.append(new)
      res = asyncio.run(serve._process_guard(sess, agent_dir, "cleanup"))
      self.assertGreaterEqual(res.get("killed", 0), 1)
      for _ in range(30):
        if new.poll() is not None:
          break
        time.sleep(0.1)
      self.assertIsNotNone(new.poll())
      self.assertIsNone(old.poll())
    finally:
      for p in procs:
        if p.poll() is None:
          p.kill()
          p.wait()
      shutil.rmtree(tmp, ignore_errors=True)


class ModelUnreachableTests(unittest.TestCase):
  def test_final_message_says_endpoint_unreachable(self):
    tmp = tempfile.mkdtemp(prefix="ple_unreach_")
    orig_create = serve.client.chat.completions.create
    orig_waits = serve.RETRY_WAITS

    async def failing_create(**kwargs):
      raise openai.APIConnectionError(
          request=httpx.Request("POST", "http://127.0.0.1:9/v1")
      )

    try:
      sess = LocalFakeSession(tmp, "do the task", sid=f"unreach_{os.getpid()}")
      serve.client.chat.completions.create = failing_create
      serve.RETRY_WAITS = ()
      summary = asyncio.run(serve.solve(sess))
      self.assertIn("unreachable or rate-limited", summary)
    finally:
      serve.client.chat.completions.create = orig_create
      serve.RETRY_WAITS = orig_waits
      shutil.rmtree(tmp, ignore_errors=True)


class HardenReportTests(unittest.TestCase):
  def _report(self, status):
    item = {"id": "HC-1", "status": status, "actual": "missing check script", "detail": ""}
    return {
        "summary": {"pass": 0, "fail": 0, "unchecked": 1, "total": 1},
        "structural_checks": [],
        "spreadsheet_checks": [],
        "constraint_checks": [item],
        "failures": [],
    }

  def test_losing_a_check_script_counts_as_fail(self):
    state = {}
    serve.harden_report(
        {
            **self._report("FAIL"),
            "summary": {"pass": 0, "fail": 1, "unchecked": 0, "total": 1},
        },
        state,
    )
    self.assertEqual(state["HC-1"], "FAIL")
    out = serve.harden_report(self._report("UNCHECKED"), state)
    self.assertEqual(out["constraint_checks"][0]["status"], "FAIL")
    self.assertEqual(out["summary"]["fail"], 1)
    self.assertEqual(out["summary"]["unchecked"], 0)
    self.assertEqual(len(out["failures"]), 1)

  def test_first_time_unchecked_stays_unchecked(self):
    out = serve.harden_report(self._report("UNCHECKED"), {})
    self.assertEqual(out["constraint_checks"][0]["status"], "UNCHECKED")
    self.assertEqual(out["summary"]["unchecked"], 1)

  def test_pass_is_remembered(self):
    state = {}
    serve.harden_report(self._report("PASS"), state)
    self.assertEqual(state["HC-1"], "PASS")


if __name__ == "__main__":
  unittest.main()
