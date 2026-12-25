"""Plans written without the task's tools must not stop the worker from using them."""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402


def test_planner_is_told_about_tools_it_cannot_see():
  text = serve.PLANNER.format(workdir="/app")
  assert "cannot see or call" in text
  assert "Never report them as unavailable" in text


def test_worker_note_prefers_its_own_tool_list():
  source = inspect.getsource(serve.solve)
  assert "trust your own tool list" in source
