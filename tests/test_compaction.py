"""Proactive context compaction: trims in batches and keeps the chat valid."""
import asyncio
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import serve  # noqa: E402
from test_m2_m3 import FakeReply, LocalFakeSession  # noqa: E402


def _history(pairs, size=5000):
  msgs = [
      {"role": "system", "content": "S" * 100},
      {"role": "user", "content": "T" * 100},
  ]
  for i in range(pairs):
    msgs.append({
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": f"c{i}", "type": "function",
            "function": {"name": "bash", "arguments": '{"command": "ls"}'},
        }],
    })
    msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": ("R" * size)})
  return msgs


def test_below_threshold_nothing_changes():
  msgs = _history(3)
  snapshot = [dict(m) for m in msgs]
  assert serve.compact_history(msgs, at=10**9) == (0, serve._history_chars(msgs), serve._history_chars(msgs))
  assert msgs == snapshot


def test_cuts_old_results_down_to_target_and_keeps_structure():
  msgs = _history(20)
  before = serve._history_chars(msgs)
  cut, b, after = serve.compact_history(msgs, at=40000, to=30000, keep_recent=8)
  assert b == before and cut > 0 and after <= 30000
  assert serve._history_chars(msgs) == after
  # untouched: system, task prompt and the newest 8 messages
  assert msgs[0]["content"] == "S" * 100 and msgs[1]["content"] == "T" * 100
  assert all(len(m["content"]) == 5000 for m in msgs[-8:] if m["role"] == "tool")
  # structure: every tool result still follows its call, ids unchanged
  for i, m in enumerate(msgs):
    if m["role"] == "tool":
      assert msgs[i - 1]["tool_calls"][0]["id"] == m["tool_call_id"]
  # oldest are cut first
  assert msgs[3]["content"].endswith(serve.CUT_MARK)


def test_second_call_is_a_no_op_until_history_grows_again():
  msgs = _history(20)
  serve.compact_history(msgs, at=40000, to=20000)
  size = serve._history_chars(msgs)
  assert serve.compact_history(msgs, at=40000, to=20000) == (0, size, size)


def test_marker_is_not_cut_again():
  msgs = _history(30)
  serve.compact_history(msgs, at=1000, to=1)  # cut as far as possible
  again = serve.compact_history(msgs, at=1000, to=1)
  assert again[0] == 0


def test_agent_compacts_before_sending_and_logs_it():
  tmp = tempfile.mkdtemp(prefix="ple_cmp_")
  sid = f"ut_cmp_{os.getpid()}"
  sent = {}
  old = (serve.COMPACT_AT_CHARS, serve.COMPACT_TO_CHARS)
  serve.COMPACT_AT_CHARS, serve.COMPACT_TO_CHARS = 30000, 15000

  async def fake_create(**kwargs):
    sent["tool_lens"] = [len(m["content"]) for m in kwargs["messages"] if m.get("role") == "tool"]
    return FakeReply("done")

  orig = serve.client.chat.completions.create
  serve.client.chat.completions.create = fake_create
  try:
    sess = LocalFakeSession(tmp, "task", sid=sid)
    msgs = _history(20)
    asyncio.run(serve.agent(sess, msgs, None, 0))
  finally:
    serve.client.chat.completions.create = orig
    serve.COMPACT_AT_CHARS, serve.COMPACT_TO_CHARS = old
    shutil.rmtree(tmp, ignore_errors=True)
  assert min(sent["tool_lens"]) < 2000          # old results were cut
  assert sent["tool_lens"][-1] == 5000          # newest kept whole
  assert any(l.startswith("context compacted:") for l in sess.logs)
