"""A real deliverable must outrank a draft placeholder, even on a FAIL tie."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402


def test_real_content_beats_placeholder_on_tie():
  placeholder = {
      "summary": {"fail": 1, "unchecked": 0, "pass": 2},
      "failures": [{"id": "placeholder:hello.txt"}],
  }
  real = {
      "summary": {"fail": 1, "unchecked": 0, "pass": 2},
      "failures": [{"id": "HC-1"}],
  }
  assert serve._report_rank(real) < serve._report_rank(placeholder)


def test_fewer_fails_still_wins_without_placeholders():
  a = {"summary": {"fail": 0, "unchecked": 0, "pass": 3}, "failures": []}
  b = {"summary": {"fail": 2, "unchecked": 0, "pass": 1}, "failures": []}
  assert serve._report_rank(a) < serve._report_rank(b)
