"""End to end: a worker that wrote no check scripts is asked for them."""
import asyncio
import json
import os
import posixpath
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import serve  # noqa: E402
from test_m2_m3 import FakeReply, FakeToolCall, LocalFakeSession  # noqa: E402

REQ = json.dumps({
    "deliverables": [{"path": "result.json", "format": "json", "required": True}],
    "hard_constraints": [{
        "id": "HC-1", "description": "Load >= 10 kN", "value": 10,
        "unit": "kN", "limit_type": "min", "source": "task",
    }],
    "objective": {"description": "Minimize weight", "direction": "min"},
})


def _write(path, content):
  return FakeToolCall("c-" + posixpath.basename(path), "write_file",
                      json.dumps({"path": path, "content": content}))


class CheckScriptStageTest(unittest.TestCase):
  def test_missing_check_script_is_written_and_deliverable_is_protected(self):
    tmp = tempfile.mkdtemp(prefix="ple_cs_")
    sid = f"ut_cs_{os.getpid()}"
    agent_dir = f"/tmp/.ple_agent/{sid}"
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      out_path = posixpath.join(workdir, "result.json")
      script = "\n".join([
          "import json",
          f"d = json.load(open({out_path!r}))",
          "val = d.get('load_kN', 0)",
          "print(json.dumps({'id': 'HC-1', 'status': 'PASS' if val >= 10 else 'FAIL',",
          "  'expected': '>= 10 kN', 'actual': str(val), 'unit': 'kN',",
          "  'file': 'result.json'}))",
      ])
      replies = iter([
          FakeReply("Plan: write result.json."),
          FakeReply(REQ),
          # Worker delivers a good file but forgets the check script.
          FakeReply(None, tool_calls=[_write(out_path, json.dumps({"load_kN": 15}))],
                    finish_reason="tool_calls"),
          FakeReply("Initial summary."),
          # Check-script round: writes the script AND wrongly damages the file.
          FakeReply(None, tool_calls=[
              _write(f"{agent_dir}/checks/HC-1.py", script),
              _write(out_path, json.dumps({"load_kN": 1})),
          ], finish_reason="tool_calls"),
          FakeReply("Wrote HC-1.py."),
          FakeReply("PASS"),
          FakeReply("Delivered result.json with load_kN=15."),
      ])

      async def fake_create(**kwargs):
        return next(replies)

      orig = serve.client.chat.completions.create
      serve.client.chat.completions.create = fake_create
      try:
        sess = LocalFakeSession(workdir, "Deliver result.json with load_kN >= 10 kN.", sid=sid)
        asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig

      with open(out_path, "r", encoding="utf-8") as f:
        self.assertEqual(json.load(f)["load_kN"], 15)  # damage was undone
      check_logs = [l for l in sess.logs if l.startswith("python checks:")]
      self.assertIn('"unchecked": 1', check_logs[0])   # blind at first
      self.assertIn('"unchecked": 0', check_logs[-1])  # sighted afterwards
      self.assertIn('"fail": 0', check_logs[-1])
      self.assertTrue(any("verifier: PASS" in l for l in sess.logs))
    finally:
      shutil.rmtree(agent_dir, ignore_errors=True)
      shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)
      shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
  unittest.main()
