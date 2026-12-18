"""Live Streamable-HTTP MCP plumbing test (no model): initialize, tools/list, tools/call, mcp_calls.log."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import posixpath
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

os.environ.setdefault("MODEL_NAME", "llama-16k")
os.environ.setdefault("OPENAI_API_KEY", "ollama")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import mcp_tools
import serve
import taskbridge

TOOL_DEF = {
    "name": "get_estimate_item",
    "description": "Returns an estimate line item from the project app.",
    "inputSchema": {
        "type": "object",
        "properties": {"item_id": {"type": "string"}},
        "required": ["item_id"],
    },
}


class _Handler(BaseHTTPRequestHandler):
  def log_message(self, fmt, *args):
    pass

  def do_POST(self):
    length = int(self.headers.get("Content-Length") or 0)
    raw = self.rfile.read(length).decode("utf-8")
    msg = json.loads(raw)
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "notifications/initialized":
      self.send_response(202)
      self.end_headers()
      return
    if method == "initialize":
      res = {
          "protocolVersion": params.get("protocolVersion", "2025-06-18"),
          "capabilities": {"tools": {}},
          "serverInfo": {"name": "apps", "version": "1.0"},
      }
    elif method == "tools/list":
      res = {"tools": [TOOL_DEF]}
    elif method == "tools/call":
      item_id = (params.get("arguments") or {}).get("item_id", "")
      res = {
          "content": [{"type": "text", "text": json.dumps({"item_id": item_id, "cost_usd": 42500})}],
          "isError": False,
      }
    else:
      res = {}
    body = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': msg.get('id'), 'result': res})}\n\n".encode("utf-8")
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.send_header("Mcp-Session-Id", "sess-live-1")
    self.send_header("Content-Length", str(len(body)))
    self.end_headers()
    self.wfile.write(body)


class LiveMCPSession:
  def __init__(self, workdir: str, url: str):
    self.workdir = workdir
    self.mcp_servers = [{"name": "apps", "url": url, "transport": "streamable-http"}]
    self.logs: list[str] = []

  async def log(self, text: str) -> None:
    self.logs.append(text)

  async def write_file(self, path: str, data: bytes | str, append: bool = False) -> int:
    target = path if path.startswith("/") else posixpath.join(self.workdir, path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    with open(target, "ab" if append else "wb") as f:
      f.write(raw)
    return os.path.getsize(target)

  async def http(self, url, method="POST", headers=None, body=b"", timeout_sec=120):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
      return {
          "status": resp.status,
          "headers": dict(resp.headers),
          "body": resp.read(),
          "truncated": False,
      }


async def main() -> None:
  tmp = tempfile.mkdtemp(prefix="ple_mcp_live_")
  srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
  port = srv.server_address[1]
  t = threading.Thread(target=srv.serve_forever, daemon=True)
  t.start()
  try:
    url = f"http://127.0.0.1:{port}/mcp/"
    sess = LiveMCPSession(tmp, url)
    reg = mcp_tools.MCPRegistry(sess, serve.TOOLS)
    suffix = await reg.connect()
    mcp_log = posixpath.join(tmp, "mcp_calls.log")
    fn = {"name": "apps__get_estimate_item", "arguments": json.dumps({"item_id": "DIV-26-01"})}
    out = await serve.run_tool(sess, fn, mcp_reg=reg, mcp_log_path=mcp_log)
    with open(mcp_log, "r", encoding="utf-8") as f:
      log_entry = f.read().strip()
    print("DISCOVERED_TOOLS:", [tool["function"]["name"] for tool in reg.tools if tool["function"]["name"].startswith("apps__")])
    print("PROMPT_SUFFIX:", repr(suffix.strip()))
    print("CALL_REQUEST:", fn)
    print("CALL_RESPONSE:", out)
    print("MCP_CALLS_LOG:", log_entry)
  finally:
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
  asyncio.run(main())
