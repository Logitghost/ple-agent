"""The reviewer prompt rejects checks that pass on an empty model."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402


def test_reviewer_is_told_about_vacuous_passes():
  text = serve.VERIFIER.format(workdir="/app")
  assert "passes only because nothing was built" in text
  assert "stub or placeholder" in text
  assert "reply with the single word PASS" in text  # the PASS protocol is kept
  assert "\\\n" not in text  # no stray line continuations left in the prompt
