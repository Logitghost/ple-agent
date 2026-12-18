# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Worker-only MCP server discovery, direct/catalog tool registration, and execution."""

from __future__ import annotations

import json
import re
from typing import Any

import taskbridge

DIRECT_MCP_CHARS = 40_000
MAX_TOOLS = 128
TOOL_RESULT_CHARS = 20_000

MCP_DIRECT = (
    "\n\nThe task also offers its own tools (the functions named <server>__<tool>)."
)
MCP_CATALOG = (
    "\n\nThe task also offers its own tools, listed below by server. Call"
    " mcp_find to see a tool's parameters, then mcp_call to run it.\n{catalog}"
)

MCP_FIND_CALL_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "mcp_find",
            "description": (
                "Show the description and parameters of the task's own tools"
                " that match a query."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "A tool name, or words describing what you need."
                        ),
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mcp_call",
            "description": "Run one of the task's own tools.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool": {
                        "type": "string",
                        "description": "The tool's name as listed.",
                    },
                    "arguments": {"type": "object"},
                },
                "required": ["tool", "arguments"],
            },
        },
    },
]


def unique_name(name: str, taken: Any) -> str:
  """Truncates `name` to 64 chars and appends `_2`, `_3`, ... if in `taken`."""
  candidate, n = name[:64], 1
  while candidate in taken:
    n += 1
    candidate = f"{name[:63 - len(str(n))]}_{n}"
  return candidate


class MCPServer(taskbridge.MCPClient):
  """Client wrapper for a single task MCP server and its discovered tools."""

  def __init__(self, session: taskbridge.Session, spec: dict[str, Any]):
    super().__init__(session, spec["url"], client="ple-agent")
    self.name = spec["name"]
    self.tools: list[dict[str, Any]] = []

  async def start(self) -> None:
    """Initializes the MCP session and fetches the server's tool list."""
    await self.initialize()
    self.tools = await self.list_tools()

  async def call(self, name: str, arguments: dict[str, Any]) -> str:
    """Calls tool `name` on the MCP server and formats the result as text."""
    result = await self.call_tool(name, arguments)
    parts = []
    content = (
        result.get("content") if isinstance(result.get("content"), list) else []
    )
    for item in content:
      kind = item.get("type") if isinstance(item, dict) else None
      if kind == "text":
        parts.append(str(item.get("text", "")))
      elif kind == "resource":
        parts.append(json.dumps(item.get("resource"))[:TOOL_RESULT_CHARS])
      elif kind == "resource_link":
        parts.append(json.dumps(item)[:TOOL_RESULT_CHARS])
      else:
        parts.append(f"[{kind or 'unknown'} content not shown]")
    if not parts and result.get("structuredContent") is not None:
      parts.append(json.dumps(result["structuredContent"]))
    text = "\n".join(parts) or "(no content)"
    return f"error: {text}" if result.get("isError") else text


class MCPRegistry:
  """Manages MCP servers and tool dispatch for the Worker role."""

  def __init__(self, session: taskbridge.Session, base_tools: list[dict[str, Any]]):
    self.session = session
    self.tools = list(base_tools)
    self.mcp: dict[str, tuple[MCPServer, dict[str, Any]]] = {}
    self.prompt_suffix = ""

  async def connect(self) -> str:
    """Connects to `session.mcp_servers` and registers direct or catalog tools."""
    for spec in getattr(self.session, "mcp_servers", []) or []:
      server = MCPServer(self.session, spec)
      try:
        await server.start()
      except (taskbridge.TaskError, RuntimeError, ValueError) as exc:
        await self.session.log(f"MCP server {server.name} unavailable: {exc}")
        continue
      for t in server.tools:
        name = re.sub(r"[^A-Za-z0-9_-]", "_", f"{server.name}__{t['name']}")
        self.mcp[unique_name(name, self.mcp)] = (server, t)
      await self.session.log(
          f"MCP server {server.name}: {len(server.tools)} tools"
      )
    if not self.mcp:
      return ""
    functions = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": (t.get("description") or t["name"])[:1024],
                "parameters": (
                    {
                        k: v
                        for k, v in (t.get("inputSchema") or {}).items()
                        if k != "$schema"
                    }
                    or {"type": "object", "properties": {}}
                ),
            },
        }
        for name, (_, t) in self.mcp.items()
    ]
    if (
        len(json.dumps(functions)) <= DIRECT_MCP_CHARS
        and len(self.tools) + len(functions) <= MAX_TOOLS
    ):
      self.tools += functions
      self.prompt_suffix = MCP_DIRECT
    else:
      self.tools += MCP_FIND_CALL_TOOLS
      servers: dict[str, list[str]] = {}
      for name, (server, _) in self.mcp.items():
        servers.setdefault(server.name, []).append(name)
      self.prompt_suffix = MCP_CATALOG.format(
          catalog="\n".join(
              f"{s}: {', '.join(names)}" for s, names in servers.items()
          )
      )
    return self.prompt_suffix

  def find_mcp(self, query: str) -> str:
    """Finds MCP tools matching `query` and formats their schemas."""
    words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if w]

    def score(item):
      name, (_, t) = item
      text = f"{name} {t.get('description') or ''}".lower()
      return (
          (query == name) * 100
          + sum(w in name.lower() for w in words) * 3
          + sum(w in text for w in words)
      )

    best = [
        item
        for item in sorted(self.mcp.items(), key=score, reverse=True)[:8]
        if score(item) > 0
    ]
    if not best:
      return (
          f"no tool matches {query!r}; the names are listed in the system"
          " prompt"
      )
    found = [
        f"{name}: {(t.get('description') or '')[:400]}\nparameters:"
        f" {json.dumps(t.get('inputSchema') or {})}"
        for name, (_, t) in best
    ]
    while len(found) > 1 and len("\n\n".join(found)) > TOOL_RESULT_CHARS:
      found.pop()
    return "\n\n".join(found)

  async def maybe_call(self, name: str, args: dict[str, Any]) -> str | None:
    """Dispatches `mcp_find`, `mcp_call`, or a direct `<server>__<tool>` call."""
    if name == "mcp_find":
      return self.find_mcp(str(args.get("query", "")))
    if name == "mcp_call":
      target = str(args.get("tool", ""))
      raw_args = args.get("arguments") or {}
      if isinstance(raw_args, str):
        raw_args = json.loads(raw_args)
      if target not in self.mcp:
        return f"error: no tool named {target!r}; use mcp_find"
      server, t = self.mcp[target]
      return await server.call(t["name"], raw_args)
    if name in self.mcp:
      server, t = self.mcp[name]
      return await server.call(t["name"], args)
    return None
