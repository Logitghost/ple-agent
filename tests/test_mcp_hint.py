"""A shell 'command not found' that names an MCP tool gets a pointer to it."""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("MODEL_NAME", "test-model")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import serve  # noqa: E402

NAMES = ["apps__secret_word", "apps__other_tool"]


def test_tool_name_is_pointed_out():
  out = "/usr/bin/bash: line 1: secret_word: command not found\n"
  hint = serve._mcp_hint(out, NAMES)
  assert "apps__secret_word" in hint and "apps__other_tool" not in hint
  assert "not through bash" in hint


def test_server_name_lists_its_tools():
  hint = serve._mcp_hint("bash: apps: command not found", NAMES)
  assert "apps__secret_word" in hint and "apps__other_tool" in hint


def test_unrelated_missing_command_gets_no_hint():
  assert serve._mcp_hint("bash: foo: command not found", NAMES) == ""
  assert serve._mcp_hint("anything", []) == ""


class _Reg:
  mcp = {n: (None, {}) for n in NAMES}

  async def maybe_call(self, name, args):
    return None


class _Session:
  def __init__(self, code, output):
    self.code, self.output = code, output

  async def exec(self, command, **kw):
    return {"exit_code": self.code, "output": self.output}


def _bash(session, reg):
  fn = {"name": "bash", "arguments": json.dumps({"command": "secret_word"})}
  return asyncio.run(serve.run_tool(session, fn, mcp_reg=reg))


def test_run_tool_adds_the_hint_only_on_exit_127():
  missing = "bash: line 1: secret_word: command not found\n"
  assert "apps__secret_word" in _bash(_Session(127, missing), _Reg())
  # other exit codes and runs without MCP tools are unchanged
  assert _bash(_Session(1, missing), _Reg()) == f"exit code 1\n{missing}"
  assert _bash(_Session(127, missing), None) == f"exit code 127\n{missing}"
