"""The worker prompt carries general advice only: no task names, no graders."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402


def test_worker_prompt_is_general():
  text = serve.WORKER.format(workdir="/app", checks_dir="/tmp/c")
  assert "valid body shape" in text
  for banned in ("data-hall", "cable_tray", "busway", "chw", "grader", "verifier/"):
    assert banned not in text.lower(), banned
