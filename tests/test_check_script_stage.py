"""Helpers of the stage that gets missing check scripts written."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402


REPORT = {
    "summary": {"pass": 4, "fail": 0, "unchecked": 2},
    "constraint_checks": [
        {"id": "HC-1", "status": "UNCHECKED", "actual": "missing check script"},
        {"id": "HC-2", "status": "PASS"},
        {"id": "HC-3", "status": "UNCHECKED", "detail": "x" * 500},
    ],
}


def test_only_unchecked_constraints_are_listed():
  ids = [c["id"] for c in serve._unchecked_constraints(REPORT)]
  assert ids == ["HC-1", "HC-3"]
  assert serve._unchecked_constraints({}) == []


def test_request_names_the_scripts_and_forbids_deliverable_edits():
  text = serve._check_script_request(
      serve._unchecked_constraints(REPORT), "/tmp/x/checks"
  )
  assert "HC-1: missing check script" in text
  assert "/tmp/x/checks/<safe_id>.py" in text
  assert "Do NOT edit" in text
  assert "x" * 201 not in text  # long reasons are cut
