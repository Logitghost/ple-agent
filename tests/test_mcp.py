"""Offline unit tests for Worker-only MCP tools (direct and catalog modes)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

import mcp_tools


class FakeMCPSession:
  def __init__(self, servers):
    self.mcp_servers = servers
    self.logs = []

  async def log(self, text):
    self.logs.append(text)


class FakeMCPServer:
  def __init__(self, session, spec):
    self.name = spec["name"]
    self.tools = spec["tools"]

  async def start(self):
    pass

  async def call(self, name, arguments):
    return f"called {self.name}.{name} with {json.dumps(arguments)}"


class MCPToolsTests(unittest.TestCase):
  def test_direct_mode_for_small_catalog(self):
    orig = mcp_tools.MCPServer
    mcp_tools.MCPServer = FakeMCPServer
    try:
      sess = FakeMCPSession([{
          "name": "apps",
          "url": "http://127.0.0.1:8000/mcp/",
          "tools": [{"name": "secret_word", "description": "Get word", "inputSchema": {"type": "object", "properties": {}}}],
      }])
      reg = mcp_tools.MCPRegistry(sess, [])
      suffix = asyncio.run(reg.connect())
      self.assertIn("<server>__<tool>", suffix)
      self.assertTrue(any(t["function"]["name"] == "apps__secret_word" for t in reg.tools))
      out = asyncio.run(reg.maybe_call("apps__secret_word", {}))
      self.assertIn("called apps.secret_word", out)
    finally:
      mcp_tools.MCPServer = orig

  def test_catalog_mode_with_mcp_find_and_mcp_call(self):
    orig_srv = mcp_tools.MCPServer
    orig_lim = mcp_tools.DIRECT_MCP_CHARS
    mcp_tools.MCPServer = FakeMCPServer
    mcp_tools.DIRECT_MCP_CHARS = 10  # force catalog mode
    try:
      sess = FakeMCPSession([{
          "name": "cad",
          "url": "http://127.0.0.1:8000/mcp/",
          "tools": [
              {"name": "get_beam", "description": "Read beam", "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}},
              {"name": "get_wall", "description": "Read wall", "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}},
          ],
      }])
      reg = mcp_tools.MCPRegistry(sess, [])
      suffix = asyncio.run(reg.connect())
      self.assertIn("mcp_find", suffix)
      names = {t["function"]["name"] for t in reg.tools}
      self.assertEqual(names, {"mcp_find", "mcp_call"})
      found = asyncio.run(reg.maybe_call("mcp_find", {"query": "beam"}))
      self.assertIn("cad__get_beam", found)
      out = asyncio.run(reg.maybe_call("mcp_call", {"tool": "cad__get_beam", "arguments": {"id": "B1"}}))
      self.assertIn("called cad.get_beam", out)
    finally:
      mcp_tools.MCPServer = orig_srv
      mcp_tools.DIRECT_MCP_CHARS = orig_lim


if __name__ == "__main__":
  unittest.main(verbosity=2)
