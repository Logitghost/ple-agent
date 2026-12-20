"""A reviewer's PASS must end the review loop, even with prose after it."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402


def test_plain_pass_and_empty():
  assert serve._verdict_is_pass("PASS")
  assert serve._verdict_is_pass("**PASS**")
  assert serve._verdict_is_pass("")


def test_pass_with_markdown_and_prose():
  assert serve._verdict_is_pass("## PASS\n\nThe solution is complete.")


def test_gap_lists_are_not_pass():
  assert not serve._verdict_is_pass("Based on my analysis, gaps remain.")
  assert not serve._verdict_is_pass("1. Missing check script for HC-1.")
  assert not serve._verdict_is_pass("PASS: but HC-9 is violated")
