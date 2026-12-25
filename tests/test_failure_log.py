"""Failing checks are written to the trace, in the worker's own wording."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402


def test_no_failures_no_line():
  assert serve._failure_log_line({"failures": []}) == ""
  assert serve._failure_log_line({}) == ""


def test_failures_are_listed_and_capped():
  report = {"failures": [{
      "id": "schema:model.ifc", "file": "/app/model.ifc",
      "expected": "no schema/EXPRESS violations", "actual": "12 violation(s)",
      "detail": "schema IfcBuilding.ObjectPlacement x12: wrong type " + "x" * 5000,
  }]}
  line = serve._failure_log_line(report)
  assert line.startswith("python check failures:")
  assert "schema:model.ifc" in line and "IfcBuilding.ObjectPlacement x12" in line
  assert len(line) <= 1800 + len("python check failures:\\n")
