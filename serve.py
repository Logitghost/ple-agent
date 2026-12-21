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

"""Plan-work-verify harness with requirements register, early drafts, and Python checks.

1. The planner inspects the task's files and writes a plan describing each
   deliverable, its path and format, and how to verify it.
2. An extractor builds a normalized `requirements.json` register (with 1 JSON
   retry + safe fallback), and the harness creates rough-but-valid early draft
   files at every deliverable path.
3. The worker executes the task using the plan and `requirements.json`, and
   writes one small Python check script per hard constraint.
4. Pure-Python checks verify deliverable structure, spreadsheet errors/cached
   values, and per-constraint scripts into `checks_report.json`. Python repair
   rounds and fresh-context verifier fix rounds share a budget of
   `MAX_REPAIR_ROUNDS = 3`, keeping a `best_so_far` deliverable snapshot.
"""

import asyncio
import json
import os
import posixpath
import re
import time
from typing import Any

import checks
import mcp_tools
import openai
import requirements as reqmod
import taskbridge

MODEL = os.environ["MODEL_NAME"]
MODEL_API = os.environ.get("MODEL_API", "")
# The model's highest reasoning level: max for Claude, GLM, GPT-6 and
# DeepSeek-V4, high for the others (Gemini refuses max). REASONING_EFFORT
# overrides it. Omit for openai-compatible/ unless explicitly set.
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
if "REASONING_EFFORT" in os.environ:
  EFFORT = os.environ["REASONING_EFFORT"]
elif MODEL_API.startswith("openai-compatible/"):
  EFFORT = ""
else:
  EFFORT = "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS) else "high"
# a fix round wraps up this long before the time limit, and a wrap-up call may
# take as long
WRAP_UP_SEC = 240
WRAP_UP = {
    "role": "user",
    "content": "Time is up for this step. Stop and reply with your answer.",
}
RESULT_CHARS = 20_000  # a longer tool result loses its middle
# Seconds between retries once the SDK's own quick retries are exhausted.
RETRY_WAITS = (5, 15, 30, 60, 120)
# How endpoints word a 400 saying the conversation no longer fits the context
# window: Claude, OpenAI and vLLM, Gemini, xAI.
CONTEXT_FULL = re.compile(
    r"context.?(length|window)|prompt is too long|maximum prompt length"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
CUT_KEEP = 1000  # characters a tool result keeps once the context is full
# Proactive compaction: when the history passes COMPACT_AT_CHARS, old tool
# results are cut until it is under COMPACT_TO_CHARS. Cutting in batches (not
# every turn) keeps the prompt prefix stable, so prompt caching still works.
COMPACT_AT_CHARS = int(os.environ.get("COMPACT_AT_CHARS", "240000"))
COMPACT_TO_CHARS = int(os.environ.get("COMPACT_TO_CHARS", "120000"))
KEEP_RECENT = 8  # newest messages are never touched
CUT_MARK = "\n[... cut to save context; run the tool again if needed]"
# times in a row an empty or cut-off reply gets a "continue" before the run
# stops
MAX_NUDGES = 3
# lower it for a small context window
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
# Claude caches a prompt prefix only when marked with cache_control. Each call
# marks the system prompt and the latest message (using 2 of Claude's 4 cache
# breakpoints) so each turn reads the prior conversation from cache. Other
# providers cache automatically without markers.
CACHE_MARK = "claude" in MODEL.lower()
# the planner wraps up once it has used this share of the task's time
PLAN_SHARE = 0.1
# the worker wraps up when this share is left, to keep time for checking and
# fixing
CHECK_SHARE = 0.25
# a check or a fix round starts only with this long to work before its own
# wrap-up
MIN_STEP_SEC = 120
# A planner answer shorter than this counts as empty and is asked for again.
MIN_PLAN_CHARS = 20
# Shared repair budget across Python check repairs and verifier fix rounds.
MAX_REPAIR_ROUNDS = 3
MAX_CHECK_SCRIPT_ROUNDS = 2  # rounds that only write missing check scripts
# Hard-stop watchdog at 5h30 (19,800s) elapsed so finalization completes before 6h.
HARD_STOP_SEC = 19_800
SERVE_LOG_ROOT = os.environ.get("PLE_LOG_ROOT", "/tmp/ple_logs")

# The evaluator sets OPENAI_BASE_URL and OPENAI_API_KEY for every model.
# The SDK handles quick retries; recover() handles longer backoffs. Because
# calls are non-streaming, a max-effort response can take over 15 minutes
# before any bytes arrive, so the timeout matches the egress proxy's 30-minute
# idle limit.
client = openai.AsyncOpenAI(max_retries=5, timeout=1800)

PLANNER = """You plan an engineering task that another engineer will carry out in a Linux container with no internet \
access. Inspect the task's files with your tools (bash starts in {workdir}), but do not create or change any file. \
For very large files, inspect structure or read in chunks instead of loading whole files. If a referenced file is \
missing, note it and continue with what exists. Flag any unit differences, ambiguous/contradictory constraints, or \
multi-discipline shared values (dimensions, datum, coordinate frame). Then reply with the plan: each deliverable \
with its exact path, spelling, case, and format, what it must contain, the data and method to use, and how to check it."""

EXTRACTOR = """Extract a strict JSON requirements register from the engineering task and plan. Output ONLY valid JSON \
(no markdown prose) with this schema:
{{
  "deliverables": [{{"path": "exact path from task/plan", "format": "ext or dir", "required": true}}],
  "hard_constraints": [{{
    "id": "HC-1",
    "description": "what must hold",
    "value": 0.0,
    "unit": "original unit string",
    "limit_type": "min|max|eq|range",
    "source": "task|file_name",
    "discipline": "optional discipline group"
  }}],
  "objective": {{"description": "what to optimize", "direction": "min|max"}},
  "discipline_groups": ["optional discipline names"],
  "assumptions": ["..."],
  "unknowns": ["ambiguous, contradictory, or missing items"]
}}
Rules:
- Preserve exact deliverable spelling and letter case from the task text.
- Keep original unit strings verbatim; never mix units (e.g. mm vs m, W vs kW) silently.
- If a constraint is ambiguous or contradictory, record it in unknowns and use the stricter reading; prefer the task text if two sources disagree on the same quantity.
- For range limit_type, set value to [min, max]."""

WORKER = """You are an expert engineer working on a task in a Linux container with no internet access. Your tools \
act inside it, and bash starts in {workdir}. A plan and a structured requirements register (requirements.json) \
follow the task; use them, and correct the plan where files show it is wrong. Compute with code, not by hand, and \
keep units and shared quantities (dimensions, datum, coordinate frame) consistent across multi-discipline files. \
Early draft files already exist at every deliverable path as placeholders and MUST be overwritten with real content (never delete \
a valid deliverable). For large files, read in chunks.
Also, for EACH hard constraint id in requirements.json, write a small Python check script at \
{checks_dir}/<safe_id>.py (where <safe_id> replaces non-[A-Za-z0-9_-] with _). Each check script must recompute \
the actual value from the deliverable file(s) itself (never hardcode answers), compare against the limit with units, \
and print one JSON line to stdout: \
{{"id": "<id>", "status": "PASS"|"FAIL"|"UNCHECKED", "expected": "...", "actual": "...", "unit": "...", "file": "...", "detail": "..."}}. \
If a required Python library is missing, catch ImportError and output status "UNCHECKED".
Open every deliverable again to check it. When done, reply without calling a tool: a short summary of each \
deliverable, where it is, key results, and assumptions."""

VERIFIER = """You check an engineer's work on a task in a Linux container. You get the task, the plan, \
requirements.json, checks_report.json, and the engineer's summary. Open every deliverable with your tools (bash \
starts in {workdir}) and check it against the task and requirements.json: the exact path, format, every required \
part, and key numbers recomputed with Python code from the source files (do not trust the summary). Verify any \
UNCHECKED items in checks_report.json. Do not create or change any deliverable file. A check that passes only because nothing was built (an empty \
model, zero items to measure, a loop over nothing) is not a pass: list it as a gap, and list a stub or placeholder \
deliverable as a gap. If everything holds, reply with the single word PASS and nothing else. Otherwise reply with a numbered list of specific gaps to fix."""


def tool(name, description, **params):
  """Builds an OpenAI function-tool definition dictionary.

  Args:
    name: Tool function name.
    description: Human-readable tool description.
    **params: Parameter names mapped to their JSON Schema type strings.

  Returns:
    An OpenAI function-tool specification dictionary.
  """
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": {k: {"type": v} for k, v in params.items()},
              "required": list(params),
          },
      },
  }


TOOLS = [
    tool(
        "bash",
        "Run a bash command (120 s limit) and return its exit code and output.",
        command="string",
    ),
    tool("read_file", "Read a text file.", path="string"),
    tool(
        "write_file",
        "Create or overwrite a file; parent folders are created.",
        path="string",
        content="string",
    ),
]
READ_ONLY = TOOLS[:2]


def clip(text):
  """Truncates `text` in the middle if it exceeds `RESULT_CHARS` characters.

  Args:
    text: Tool output string to clip.

  Returns:
    The original string if within `RESULT_CHARS`, or a middle-truncated string.
  """
  if len(text) <= RESULT_CHARS:
    return text
  half = RESULT_CHARS // 2
  return (
      f"{text[:half]}\n[... {len(text) - RESULT_CHARS} characters cut"
      f" ...]\n{text[-half:]}"
  )


def marked(messages):
  """Returns the messages a model call sends.

  For Claude, this is a copy whose system prompt and newest message carry
  `cache_control`. The stored conversation stays as it is, so each turn marks
  its own newest message.

  Args:
    messages: The conversation so far, in OpenAI chat format.

  Returns:
    `messages` itself for other models, or the marked copy for Claude.
  """
  if not CACHE_MARK:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {
          **m,
          "content": [{
              "type": "text",
              "text": content,
              "cache_control": {"type": "ephemeral"},
          }],
      }
    else:
      out[i] = {**m, "cache_control": {"type": "ephemeral"}}
  return out


def _mcp_hint(output: str, mcp_names) -> str:
  """Tells the model that a 'command not found' word is really a task tool."""
  names = set()
  for word in dict.fromkeys(re.findall(r"([^\s:]+): command not found", output or "")):
    w = word.lower()
    for full in mcp_names:
      server, _, tool = full.lower().partition("__")
      if w in (full.lower(), tool, server):
        names.add(full)
  if not names:
    return ""
  return (
      "\n[hint: that is a task tool, not a shell command. Call it as a"
      " function tool, not through bash: " + ", ".join(sorted(names)) + "]"
  )


async def run_tool(session, fn, mcp_reg=None, mcp_log_path=None):
  """Executes a single tool call in the task container and returns its output.

  Rewrites `fn["arguments"]` as canonical JSON (or `"{}"` if invalid) so the
  conversation history remains valid for strict endpoints. Any tool failure is
  returned as an error string for the model.

  Args:
    session: Active `taskbridge.Session` connected to the task container.
    fn: Function-call dictionary containing `name` and `arguments`.

  Returns:
    The clipped tool output or error string to send back to the model.
  """
  name = fn["name"]
  try:
    args = json.loads(fn["arguments"] or "{}")
    if not isinstance(args, dict):
      raise TypeError("not a JSON object")
    fn["arguments"] = json.dumps(args, allow_nan=False)
  except (TypeError, ValueError) as exc:
    fn["arguments"] = "{}"
    return (
        f"error: the arguments are not a JSON object ({exc}); send the call"
        " again"
    )
  try:
    if mcp_reg is not None:
      mcp_out = await mcp_reg.maybe_call(name, args)
      if mcp_out is not None:
        clipped = clip(mcp_out)
        if mcp_log_path and name != "mcp_find":
          entry = json.dumps({
              "tool": name,
              "arguments": args,
              "result": clipped[:2000],
          })
          await session.write_file(mcp_log_path, entry + "\n", append=True)
        return clipped
    if name == "bash":
      result = await session.exec(args["command"])
      text = f"exit code {result['exit_code']}\n{result['output']}"
      if result["exit_code"] == 127 and mcp_reg is not None:
        text += _mcp_hint(result["output"], list(mcp_reg.mcp))
      return clip(text)
    if name == "read_file":
      return clip(
          (await session.read_file(args["path"])).decode("utf-8", "replace")
      )
    if name == "write_file":
      return (
          f"wrote {await session.write_file(args['path'], args['content'])}"
          f" bytes to {args['path']}"
      )
    return f"error: there is no tool named {name}"
  # ValueError: content with an unpaired surrogate
  except (taskbridge.TaskError, KeyError, ValueError) as exc:
    return f"error: {type(exc).__name__}: {exc}"


async def recover(session, messages, exc, waits, until):
  """Handles a failed model call and returns whether to retry.

  On a 400 context-overflow error, shortens the oldest tool results. On a rate
  limit, server error, or connection drop, sleeps for the next interval in
  `RETRY_WAITS` (capped at the step's wrap-up deadline). Errors are logged
  rather than added to the conversation.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: The conversation, shortened in place when the context is full.
    exc: The `openai.APIError` the call raised.
    waits: Iterator over the remaining intervals in `RETRY_WAITS`.
    until: Seconds before the time limit at which the step wraps up.

  Returns:
    `True` to retry the call, `False` to re-raise.
  """
  status = getattr(exc, "status_code", None)  # None: no HTTP answer
  if status == 400 and CONTEXT_FULL.search(str(exc)):
    return await shorten(session, messages)
  wait = next(waits, None)
  if wait is None or not (
      status is None or status in (408, 409, 429) or status >= 500
  ):
    return False
  left = session.time_left()
  if left is not None and left > until:
    wait = min(wait, left - until)
  await session.log(
      f"model call failed ({str(exc)[:200]}); again in {wait:.0f} s"
  )
  await asyncio.sleep(wait)
  return True


def _history_chars(messages) -> int:
  """Rough size of the conversation: text, tool results and call arguments."""
  total = 0
  for m in messages:
    content = m.get("content")
    if isinstance(content, str):
      total += len(content)
    elif isinstance(content, list):
      total += sum(len(p.get("text", "")) for p in content if isinstance(p, dict))
    for call in m.get("tool_calls") or []:
      total += len((call.get("function") or {}).get("arguments") or "")
  return total


def compact_history(messages, at=None, to=None, keep_recent=None):
  """Cuts old tool results once the conversation is too long.

  Does nothing below `at` characters. Above it, cuts the oldest tool results
  (first the long ones to `CUT_KEEP` characters, then any over 300 to 300) until
  the size is under `to`. The system prompt, the task prompt and the newest
  `keep_recent` messages are never touched, and message order and tool-call ids
  stay as they were, so the conversation remains valid for the API.

  Returns:
    A tuple (results cut, size before, size after) in characters.
  """
  at = COMPACT_AT_CHARS if at is None else at
  to = COMPACT_TO_CHARS if to is None else to
  keep_recent = KEEP_RECENT if keep_recent is None else keep_recent
  before = size = _history_chars(messages)
  if before <= at:
    return 0, before, before
  end = max(2, len(messages) - keep_recent)
  cut = 0
  for limit, keep in ((2 * CUT_KEEP, CUT_KEEP), (300, 300)):
    for n in range(2, end):
      m = messages[n]
      c = m.get("content")
      if m.get("role") != "tool" or not isinstance(c, str) or len(c) <= limit:
        continue
      if c.endswith(CUT_MARK) and len(c) <= keep + len(CUT_MARK):
        continue
      new = c[:keep] + CUT_MARK
      m["content"] = new
      size -= len(c) - len(new)
      cut += 1
      if size <= to:
        return cut, before, size
  return cut, before, size


async def shorten(session, messages):
  """Truncates the older half of long tool results to `CUT_KEEP` characters.

  Repeated calls truncate progressively newer results. Claude's thinking blocks
  are kept intact because each block's signature is self-contained and Claude
  rejects tool loops if the latest assistant turn loses its thinking block.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: The conversation, modified in place.

  Returns:
    Whether any tool result was truncated.
  """
  long = [
      n
      for n, m in enumerate(messages)
      if m["role"] == "tool" and len(m["content"]) > 2 * CUT_KEEP
  ]
  if not long:
    return False
  cut = long[: max(1, len(long) // 2)]
  for n in cut:
    messages[n]["content"] = (
        messages[n]["content"][:CUT_KEEP]
        + "\n[... cut to save context; run the tool again if needed]"
    )
  await session.log(f"context full: cut {len(cut)} old tool results")
  return True


def conversation(system, session, prompt, **fmt_kwargs):
  """Creates the initial `[system, user]` message list for a role.

  Args:
    system: System prompt template containing `{workdir}` (and optional fields).
    session: Active `taskbridge.Session` providing `workdir`.
    prompt: Initial user message content.
    **fmt_kwargs: Additional format fields for `system`.

  Returns:
    A two-element list of OpenAI chat message dictionaries.
  """
  return [
      {
          "role": "system",
          "content": system.format(workdir=session.workdir, **fmt_kwargs),
      },
      {"role": "user", "content": prompt},
  ]


_CALL_FIELDS = {"index", "id", "type", "function"}
_FUNCTION_FIELDS = {"name", "arguments"}
_DELTA_FIELDS = {
    "role",
    "content",
    "tool_calls",
    "function_call",
    "refusal",
    "audio",
    "annotations",
    "reasoning_content",
    "reasoning",
}


class StreamCutError(openai.APIError):
  """Raised when an SSE stream ends without a finish_reason."""

  def __init__(self, message: str = "stream ended without finish_reason"):
    super().__init__(message, request=None, body=None)


def _extra_fields(part: Any, known: set[str]) -> dict[str, Any]:
  """Extracts non-null provider-specific extra fields from a streamed delta."""
  fields = getattr(part, "model_extra", None) or {}
  return {k: v for k, v in fields.items() if k not in known and v is not None}


def _merge_extra(old: Any, new: Any) -> Any:
  """Merges streamed extra field deltas into `old`."""
  if isinstance(old, dict) and isinstance(new, dict):
    return {**old, **{k: _merge_extra(old.get(k), v) for k, v in new.items()}}
  if isinstance(old, list) and isinstance(new, list):
    return old + new
  return new


async def _collect_stream(stream: Any) -> tuple[dict[str, Any], str | None, Any]:
  """Consumes a streaming chat completion and returns `(turn, finish_reason, usage)`."""
  text = ""
  reasoning = ""
  extra: dict[str, Any] = {}
  calls: dict[int, dict[str, Any]] = {}
  by_id: dict[str, int] = {}
  finish_reason: str | None = None
  usage: Any = None

  async for chunk in stream:
    if getattr(chunk, "usage", None) is not None:
      usage = chunk.usage
    choices = getattr(chunk, "choices", None) or []
    if not choices:
      continue
    choice = choices[0]
    if getattr(choice, "finish_reason", None):
      finish_reason = choice.finish_reason
    delta = getattr(choice, "delta", None)
    if delta is None:
      continue
    text += getattr(delta, "content", None) or ""
    reasoning += (
        getattr(delta, "reasoning_content", None)
        or getattr(delta, "reasoning", None)
        or ""
    )
    extra = _merge_extra(extra, _extra_fields(delta, _DELTA_FIELDS))
    for part in getattr(delta, "tool_calls", None) or []:
      idx = getattr(part, "index", None)
      cid = getattr(part, "id", None) or ""
      if idx is None:
        idx = by_id.get(cid, len(calls))
      if idx not in calls:
        calls[idx] = {
            "id": "",
            "name": "",
            "arguments": "",
            "extra": {},
            "function_extra": {},
        }
      if cid:
        by_id[cid] = idx
      c = calls[idx]
      c["id"] = c["id"] or cid
      fn = getattr(part, "function", None)
      if fn is not None:
        c["name"] = c["name"] or (getattr(fn, "name", None) or "")
        c["arguments"] += getattr(fn, "arguments", None) or ""
        c["function_extra"] = _merge_extra(
            c["function_extra"], _extra_fields(fn, _FUNCTION_FIELDS)
        )
      c["extra"] = _merge_extra(c["extra"], _extra_fields(part, _CALL_FIELDS))

  if finish_reason is None:
    raise StreamCutError()

  turn: dict[str, Any] = {**extra, "role": "assistant"}
  if text:
    turn["content"] = text
  if reasoning:
    turn["reasoning_content"] = reasoning
  if calls:
    turn["tool_calls"] = [
        {
            **c["extra"],
            "id": c["id"] or f"call_{i}",
            "type": "function",
            "function": {
                **c["function_extra"],
                "name": c["name"],
                "arguments": c["arguments"],
            },
        }
        for i, c in sorted(calls.items())
    ]
  return turn, finish_reason, usage


async def agent(
    session,
    messages,
    tools,
    until,
    final=False,
    usage_totals=None,
    hard_stop_at=None,
    mcp_reg=None,
    mcp_log_path=None,
):
  """Runs the tool-calling loop on `messages` until the model answers.

  Prompts the model to wrap up immediately once fewer than `until` seconds
  remain on the task clock or `hard_stop_at` is reached. When `final` is
  `True`, updates `session.final_message` with each non-empty response.
  """
  # head: the start of an answer cut off at the output limit
  nudges, head, waits = 0, "", iter(RETRY_WAITS)
  while True:
    left = session.time_left()  # None when the task has no time limit
    if hard_stop_at is not None:
      hs_left = hard_stop_at - time.monotonic()
      if hs_left <= 0:
        return head
      left = hs_left if left is None else min(left, hs_left)
    wrap_up = left is not None and left < until
    if wrap_up and messages[-1:] != [WRAP_UP]:  # asked once, also on a retry
      messages.append(dict(WRAP_UP))
    # A call still running when the wrap-up starts is stopped. The wrap-up call
    # itself gets at most WRAP_UP_SEC and stops at the time limit; if it takes
    # longer, the step returns head, its answer so far.
    if left is None:
      timeout = None
    elif wrap_up:
      timeout = min(WRAP_UP_SEC, left)
    else:
      timeout = left - until
    cut_n, size_before, size_after = compact_history(messages)
    if cut_n:
      await session.log(
          f"context compacted: {cut_n} old tool results,"
          f" {size_before} -> {size_after} chars"
      )
    kwargs: dict[str, Any] = {
        "model": MODEL,
        "messages": marked(messages),
        "max_completion_tokens": MAX_OUTPUT_TOKENS,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if EFFORT:
      kwargs["reasoning_effort"] = EFFORT
    if os.environ.get("DISABLE_THINKING"):
      # Nemotron on NVIDIA's API: chat template switch, local testing only.
      kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
    if tools:
      kwargs["tools"] = tools
      kwargs["tool_choice"] = "none" if wrap_up else "auto"
    try:
      raw_reply = await asyncio.wait_for(
          client.chat.completions.create(**kwargs),
          timeout,
      )
      if hasattr(raw_reply, "__aiter__"):
        turn, finish_reason, reply_usage = await asyncio.wait_for(
            _collect_stream(raw_reply),
            timeout,
        )
      else:
        reply_usage = raw_reply.usage
        msg = raw_reply.choices[0].message
        finish_reason = raw_reply.choices[0].finish_reason
        turn = msg.model_dump(exclude_none=True)
    except asyncio.TimeoutError:
      if wrap_up:
        return head
      continue
    except openai.APIError as exc:
      if await recover(session, messages, exc, waits, until):
        continue
      raise
    waits = iter(RETRY_WAITS)
    if reply_usage:
      details = getattr(reply_usage, "prompt_tokens_details", None)
      cached = getattr(details, "cached_tokens", 0) or 0
      if usage_totals is not None:
        usage_totals["input"] += reply_usage.prompt_tokens or 0
        usage_totals["output"] += reply_usage.completion_tokens or 0
        usage_totals["cache"] += cached
      await session.usage(
          MODEL,
          reply_usage.prompt_tokens,
          reply_usage.completion_tokens,
          cached,
      )
    msg_content = turn.get("content") or ""
    msg_tool_calls = turn.get("tool_calls") or []
    cut = finish_reason == "length"
    text = head + msg_content
    if final and text:
      session.final_message = text
    if not msg_content.strip() and not msg_tool_calls:
      await session.log(
          f"empty model reply (finish_reason={finish_reason},"
          f" fields={sorted(turn)})"
      )
    if wrap_up or not msg_tool_calls:
      turn.pop("tool_calls", None)  # calls made at the wrap-up are not run
      if msg_content.strip():
        # a fix round, or the request to go on after a cut-off reply, continues
        # from this answer
        messages.append(turn)
      if wrap_up or (msg_content.strip() and not cut) or nudges == MAX_NUDGES:
        return text
      nudges, head = nudges + 1, text
      messages.append({
          "role": "user",
          "content": (
              "Your reply was cut off; continue where it stopped."
              if cut
              else "Continue, and finish with your answer."
          ),
      })
      continue
    nudges, head = 0, ""
    messages.append(turn)
    for call in msg_tool_calls:
      await session.log(
          f"{call['function']['name']} {call['function']['arguments'][:200]}"
      )
      content = await run_tool(
          session, call["function"], mcp_reg=mcp_reg, mcp_log_path=mcp_log_path
      )
      messages.append(
          {"role": "tool", "tool_call_id": call["id"], "content": content}
      )
    if left is not None:
      messages[-1]["content"] += (
          f"\n[{int((session.time_left() - until) // 60)} minutes left for this"
          " step]"
      )


def _session_id(session) -> str:
  """Returns a filesystem-safe session identifier string."""
  raw = str(getattr(session, "task", {}).get("session") or "default")
  return re.sub(r"[^A-Za-z0-9_-]", "_", raw) or "default"


def _write_serve_log(log_dir: str, filename: str, data: Any) -> None:
  """Writes JSON telemetry/artifacts to writable `/tmp` in the serve container."""
  try:
    os.makedirs(log_dir, exist_ok=True)
    path = posixpath.join(log_dir, filename)
    with open(path, "w", encoding="utf-8") as f:
      json.dump(data, f, indent=2)
  except OSError:
    pass


async def extract_requirements(
    session,
    task: str,
    plan: str,
    until: float,
    usage_totals: dict[str, int],
    hard_stop_at: float | None = None,
) -> dict[str, Any]:
  """Extracts and normalizes `requirements.json` from `task` and `plan`.

  Re-asks once with the JSON error if invalid; falls back to default on failure.
  """
  prompt = f"## Task\n{task}\n\n## Plan\n{plan}"
  msgs = conversation(EXTRACTOR, session, prompt)
  raw_reply = await agent(
      session,
      msgs,
      None,
      until,
      usage_totals=usage_totals,
      hard_stop_at=hard_stop_at,
  )
  for attempt in range(2):
    try:
      parsed = reqmod.extract_json_object(raw_reply)
      return reqmod.normalize_requirements(parsed, session.workdir)
    except ValueError as exc:
      await session.log(f"requirements JSON parse error (attempt {attempt + 1}): {exc}")
      if attempt == 0:
        msgs.append({
            "role": "user",
            "content": (
                f"Invalid JSON ({exc}). Reply ONLY with a valid JSON object"
                " matching the schema."
            ),
        })
        raw_reply = await agent(
            session,
            msgs,
            None,
            until,
            usage_totals=usage_totals,
            hard_stop_at=hard_stop_at,
        )
  return reqmod.default_requirements(
      "Extractor returned invalid JSON twice; using default register."
  )


async def create_early_drafts(
    session, req_path: str, agent_dir: str
) -> dict[str, Any]:
  """Writes rough-but-valid draft deliverable files inside the task container."""
  script_path = f"{agent_dir}/drafts.py"
  await session.write_file(
      script_path, checks.build_draft_script(req_path, session.workdir)
  )
  res = await session.exec(f"python3 {script_path}", timeout_sec=60)
  try:
    out = json.loads((res.get("output") or "{}").strip().splitlines()[-1])
  except (ValueError, IndexError):
    out = {"raw_output": res.get("output", ""), "exit_code": res.get("exit_code")}
  await session.log(f"early drafts: {json.dumps(out)[:1000]}")
  return out


async def run_python_checks(
    session,
    req_path: str,
    agent_dir: str,
    checks_dir: str,
    report_path: str,
    log_dir: str,
    prev_status: dict[str, str] | None = None,
) -> dict[str, Any]:
  """Runs deterministic deliverable, spreadsheet, and constraint checks."""
  script_path = f"{agent_dir}/run_checks.py"
  await session.write_file(
      script_path,
      checks.build_check_script(req_path, session.workdir, checks_dir, report_path),
  )
  await session.exec(f"mkdir -p {checks_dir}", timeout_sec=30)
  exec_res = await session.exec(f"python3 {script_path}", timeout_sec=180)
  try:
    raw = await session.read_file(report_path)
    report = json.loads(raw.decode("utf-8", "replace"))
  except (taskbridge.TaskError, ValueError) as exc:
    report = {
        "summary": {"pass": 0, "fail": 1, "unchecked": 0, "total": 1},
        "structural_checks": [],
        "spreadsheet_checks": [],
        "constraint_checks": [],
        "failures": [{
            "id": "check_runner",
            "status": "FAIL",
            "file": report_path,
            "expected": "valid checks_report.json",
            "actual": str(exc),
            "unit": "",
            "detail": (exec_res.get("output") or "")[:500],
        }],
    }
  if prev_status is not None:
    report = harden_report(report, prev_status)
  _write_serve_log(log_dir, "checks_report.json", report)
  await session.log(f"python checks: {json.dumps(report.get('summary'))}")
  return report


def _unchecked_constraints(report: dict[str, Any]) -> list[dict[str, Any]]:
  """Hard constraints whose check script is missing, broken or inconclusive."""
  return [
      c
      for c in (report.get("constraint_checks") or [])
      if c.get("status") == "UNCHECKED"
  ]


def _check_script_request(todo: list[dict[str, Any]], checks_dir: str) -> str:
  """Builds the message asking the worker to write only the missing checks."""
  lines = [
      f"- {c.get('id')}: {str(c.get('actual') or c.get('detail') or 'no result')[:200]}"
      for c in todo
  ]
  return (
      "These hard constraints have no working check script yet:\n"
      + "\n".join(lines)
      + f"\n\nNow write or fix ONLY the check scripts, at {checks_dir}/<safe_id>.py"
      " (<safe_id> replaces characters outside [A-Za-z0-9_-] with _). Each script"
      " must recompute the value from the deliverable file(s) itself, compare it"
      " with the limit and its unit, and print one JSON line:"
      ' {"id": "...", "status": "PASS"|"FAIL"|"UNCHECKED", "expected": "...",'
      ' "actual": "...", "unit": "...", "file": "...", "detail": "..."}.'
      " Run each script once and fix any error. Do NOT edit, move or delete any"
      " deliverable file: the harness puts the deliverables back afterwards."
      " If a constraint cannot be computed from the files, print status"
      " UNCHECKED and say why in detail. Reply with one line listing the"
      " scripts you wrote."
  )


def _report_rank(report: dict[str, Any]) -> tuple[int, int, int, int]:
  """Lower tuple is better: fewer FAILs, then fewer UNCHECKEDs, then more PASSes."""
  summary = report.get("summary") or {}
  # A deliverable that still holds the draft placeholder is always worse than
  # one with real content, whatever the other FAIL counts say.
  placeholders = sum(
      1
      for f in (report.get("failures") or [])
      if str(f.get("id") or "").startswith("placeholder:")
  )
  return (
      placeholders,
      int(summary.get("fail", 0)),
      int(summary.get("unchecked", 0)),
      -int(summary.get("pass", 0)),
  )


async def snapshot_best(
    session, req_path: str, agent_dir: str, best_dir: str, mode: str
) -> dict[str, Any]:
  """Saves or restores `best_so_far` deliverables in the task container."""
  script_path = f"{agent_dir}/snapshot_{mode}.py"
  await session.write_file(
      script_path,
      checks.build_snapshot_script(req_path, session.workdir, best_dir, mode=mode),
  )
  res = await session.exec(f"python3 {script_path}", timeout_sec=120)
  try:
    return json.loads((res.get("output") or "{}").strip().splitlines()[-1])
  except (ValueError, IndexError):
    return {"mode": mode, "raw_output": res.get("output", "")[:300]}


def _format_failures(report: dict[str, Any]) -> str:
  """Formats `checks_report.json` failures concisely for the Worker."""
  lines = []
  for item in report.get("failures") or []:
    lines.append(
        f"- {item.get('id')} [{item.get('file')}]: expected"
        f" {item.get('expected')!r}, got {item.get('actual')!r}"
        + (f" ({item.get('detail')})" if item.get("detail") else "")
    )
  return "\n".join(lines) or "(no failure details)"


# Runs inside the task container. `baseline` records the PIDs that already
# belong to our user; `cleanup` terminates only PIDs that appeared since then
# (never ourselves, our ancestors, or anything that was already running, such
# as the task's own exec or MCP services).
PROCESS_GUARD_SCRIPT = r'''
import json, os, signal, sys, time

mode, base_path = sys.argv[1], sys.argv[2]
uid = os.getuid()


def user_pids():
  out = set()
  try:
    names = os.listdir("/proc")
  except OSError:
    return out
  for name in names:
    if not name.isdigit():
      continue
    try:
      with open(f"/proc/{name}/status") as f:
        for line in f:
          if line.startswith("Uid:"):
            if int(line.split()[1]) == uid:
              out.add(int(name))
            break
    except (OSError, ValueError):
      pass
  return out


def parent(pid):
  try:
    with open(f"/proc/{pid}/stat") as f:
      return int(f.read().rsplit(")", 1)[1].split()[1])
  except (OSError, ValueError, IndexError):
    return 0


if mode == "baseline":
  os.makedirs(os.path.dirname(base_path), exist_ok=True)
  pids = sorted(user_pids())
  with open(base_path, "w") as f:
    json.dump(pids, f)
  print(json.dumps({"baseline": len(pids)}))
  sys.exit(0)

try:
  with open(base_path) as f:
    base = set(json.load(f))
except (OSError, ValueError):
  print(json.dumps({"killed": 0, "note": "no baseline; nothing killed"}))
  sys.exit(0)

protect, p = set(), os.getpid()
while p > 1 and p not in protect:
  protect.add(p)
  p = parent(p)
targets = sorted(user_pids() - base - protect)
killed = len(targets)
for sig in (signal.SIGTERM, signal.SIGKILL):
  for pid in targets:
    try:
      os.kill(pid, sig)
    except OSError:
      pass
  if sig == signal.SIGTERM:
    time.sleep(1)
print(json.dumps({"killed": killed}))
'''


async def _process_guard(session, agent_dir: str, mode: str) -> dict[str, Any]:
  """Runs the process-guard script in the task container (best effort)."""
  try:
    script = f"{agent_dir}/process_guard.py"
    await session.write_file(script, PROCESS_GUARD_SCRIPT)
    res = await session.exec(
        f"python3 {script} {mode} {agent_dir}/pids_before.json", timeout_sec=30
    )
    return json.loads((res.get("output") or "{}").strip().splitlines()[-1])
  except Exception as exc:  # cleanup must never crash the run
    await session.log(f"process guard ({mode}) skipped: {exc}"[:300])
    return {}


async def mark_process_baseline(session, agent_dir: str) -> None:
  """Records which processes exist before the agent starts anything."""
  await _process_guard(session, agent_dir, "baseline")


async def cleanup_background_processes(session, agent_dir: str) -> None:
  """Terminates only processes started since `mark_process_baseline`."""
  res = await _process_guard(session, agent_dir, "cleanup")
  try:
    await session.log(f"process cleanup: {json.dumps(res)}")
  except Exception:  # the connection may already be closed
    pass


def harden_report(
    report: dict[str, Any], prev_status: dict[str, str]
) -> dict[str, Any]:
  """Stops a constraint from improving by losing its check script.

  A constraint that was PASS or FAIL in an earlier run and is UNCHECKED now
  (script deleted, broken or timed out) counts as FAIL. `prev_status` is
  updated in place with the latest PASS or FAIL per constraint id.
  """
  changed = False
  for c in report.get("constraint_checks") or []:
    cid = str(c.get("id"))
    prev = prev_status.get(cid)
    if c.get("status") == "UNCHECKED" and prev in ("PASS", "FAIL"):
      c["status"] = "FAIL"
      c["detail"] = (
          f"was {prev} in an earlier run but is UNCHECKED now"
          f" ({c.get('actual') or 'no result'}); counted as FAIL. "
          + str(c.get("detail") or "")
      ).strip()
      changed = True
    if c.get("status") in ("PASS", "FAIL"):
      prev_status[cid] = c["status"]
  if changed:
    items = (
        (report.get("structural_checks") or [])
        + (report.get("spreadsheet_checks") or [])
        + (report.get("constraint_checks") or [])
    )
    report["summary"] = {
        "pass": sum(1 for x in items if x.get("status") == "PASS"),
        "fail": sum(1 for x in items if x.get("status") == "FAIL"),
        "unchecked": sum(1 for x in items if x.get("status") == "UNCHECKED"),
        "total": len(items),
    }
    report["failures"] = [x for x in items if x.get("status") == "FAIL"]
  return report


def _verdict_is_pass(verdict: str) -> bool:
  """True if the reviewer's first line is just PASS, e.g. '## PASS' + prose."""
  first = next((ln for ln in (verdict or "").splitlines() if ln.strip()), "")
  return first.strip("*_#. \r\n\t").upper() in ("", "PASS")


FINAL_SUMMARY_PROMPT = (
    "Write the final delivery message for the client now. Plain text, no tool"
    " calls, no questions. State: (1) each deliverable with its exact path and"
    " what it contains; (2) the key results and the assumptions you made; (3)"
    " honestly, every requirement or check that is still failing, unchecked or"
    " unverified. Do not repeat the reviewer's instructions or write a to-do"
    " list. The files on disk may be a previously saved version if your last"
    " changes made the automated checks worse, so claim nothing about the files"
    " beyond what you saw in this conversation and the check status below."
    " Use the words verified or validated only for what a passing automated"
    " check covers; for everything else write not checked."
)


async def write_final_summary(
    session, work, report, summary, usage_totals, hard_stop_at
):
  """Asks the worker for a delivery message instead of a reply to the reviewer.

  Returns the old `summary` unchanged if there is no conversation, the call
  fails, or the reply is empty.
  """
  if not work:
    return summary
  counts = report.get("summary") or {}
  state = (
      f"Automated check status: {counts.get('pass', 0)} pass,"
      f" {counts.get('fail', 0)} fail, {counts.get('unchecked', 0)} unchecked."
  )
  unchecked = [
      str(c.get("id"))
      for c in (report.get("constraint_checks") or [])
      if c.get("status") == "UNCHECKED"
  ]
  if unchecked:
    state += " Constraints with no working check: " + ", ".join(unchecked) + "."
  if counts.get("fail", 0):
    state += "\n" + _format_failures(report)
  work.append({"role": "user", "content": f"{FINAL_SUMMARY_PROMPT}\n\n{state}"})
  try:
    text = await agent(
        session,
        work,
        None,
        0,
        final=True,
        usage_totals=usage_totals,
        hard_stop_at=hard_stop_at,
    )
  except Exception:  # pylint: disable=broad-except
    return summary
  return (text or "").strip() or summary


async def solve(session):
  """Executes the planner, requirements, draft, worker, check, and verify loop.

  Wrapped in a crash-safe try/except/finally with a 5h30 hard-stop watchdog
  and `best_so_far` deliverable protection.

  Args:
    session: Active `taskbridge.Session` for the task.

  Returns:
    The final summary message from the worker.
  """
  t_start = time.monotonic()
  hard_stop_at = t_start + HARD_STOP_SEC
  total = session.time_left()
  sid = _session_id(session)
  agent_dir = f"/tmp/.ple_agent/{sid}"
  req_path = f"{agent_dir}/requirements.json"
  checks_dir = f"{agent_dir}/checks"
  report_path = f"{agent_dir}/checks_report.json"
  best_dir = f"{agent_dir}/best_so_far"
  mcp_log_path = f"{agent_dir}/mcp_calls.log"
  log_dir = posixpath.join(SERVE_LOG_ROOT, sid)
  usage_totals = {"input": 0, "output": 0, "cache": 0}
  decisions: list[dict[str, Any]] = []
  summary = ""
  report: dict[str, Any] = {}
  best_report: dict[str, Any] = {}
  best_rank: tuple[int, int, int, int] | None = None
  has_req = False
  has_snapshot = False
  work: list[dict[str, Any]] = []
  check_state: dict[str, str] = {}

  def log_decision(stage: str, detail: Any) -> None:
    decisions.append({
        "stage": stage,
        "elapsed_sec": round(time.monotonic() - t_start, 2),
        "tokens": dict(usage_totals),
        "detail": detail,
    })
    _write_serve_log(log_dir, "decisions.json", decisions)

  def elapsed() -> float:
    return time.monotonic() - t_start

  def watchdog_hit() -> bool:
    if elapsed() >= HARD_STOP_SEC:
      return True
    left = session.time_left()
    return left is not None and left <= WRAP_UP_SEC

  def until(share):
    """Computes the remaining seconds when `share` of total task time is left."""
    return 0 if total is None else total * share

  def time_for(wrap_up):
    """Checks whether at least `MIN_STEP_SEC` remains before `wrap_up` and watchdog."""
    if watchdog_hit():
      return False
    left = session.time_left()
    return left is None or left - wrap_up >= MIN_STEP_SEC

  try:
    await mark_process_baseline(session, agent_dir)
    task = session.instruction
    plan_msgs = conversation(PLANNER, session, task)
    plan = await agent(
        session,
        plan_msgs,
        READ_ONLY,
        until(1 - PLAN_SHARE),
        usage_totals=usage_totals,
        hard_stop_at=hard_stop_at,
    )
    if len(plan.strip()) < MIN_PLAN_CHARS:
      await session.log(
          f"planner wrote {len(plan.strip())} chars; asking once for the plan"
      )
      plan_msgs.append({
          "role": "user",
          "content": (
              "You have not written the plan yet. Reply now with the full"
              " written plan as plain text: each deliverable with its exact"
              " path and format, what it must contain, the data and method to"
              " use, and how to check it. Do not call any tool."
          ),
      })
      plan = await agent(
          session,
          plan_msgs,
          None,
          until(CHECK_SHARE),
          usage_totals=usage_totals,
          hard_stop_at=hard_stop_at,
      )
    if len(plan.strip()) < MIN_PLAN_CHARS:
      plan = (
          "(The planner produced no written plan. Inspect the files in the"
          " working directory yourself and plan as you go.)"
      )
    await session.log(f"plan: {plan[:1000]}")
    log_decision("planner", {"plan_chars": len(plan)})

    req = await extract_requirements(
        session, task, plan, until(CHECK_SHARE), usage_totals, hard_stop_at=hard_stop_at
    )
    await session.write_file(req_path, json.dumps(req, indent=2))
    has_req = True
    _write_serve_log(log_dir, "requirements.json", req)
    await session.log(
        f"requirements: {len(req['deliverables'])} deliverables,"
        f" {len(req['hard_constraints'])} hard constraints,"
        f" {len(req['unknowns'])} unknowns"
    )
    log_decision("requirements", {
        "deliverables": len(req["deliverables"]),
        "hard_constraints": len(req["hard_constraints"]),
        "unknowns": len(req["unknowns"]),
    })

    draft_res = await create_early_drafts(session, req_path, agent_dir)
    log_decision("early_drafts", draft_res)

    if not watchdog_hit():
      mcp_reg = mcp_tools.MCPRegistry(session, TOOLS)
      mcp_suffix = await mcp_reg.connect()
      req_json = json.dumps(req, indent=2)
      mcp_note = (
          "\n\nNote: the task's own tools are function calls you make directly,"
          " never shell commands, even if the plan says to run a command."
          if mcp_suffix
          else ""
      )
      worker_prompt = (
          f"{task}{mcp_suffix}\n\n## Plan\n{plan}{mcp_note}\n\n## Requirements Register"
          f" (requirements.json)\n```json\n{req_json}\n```"
      )
      work = conversation(WORKER, session, worker_prompt, checks_dir=checks_dir)
      summary = await agent(
          session,
          work,
          mcp_reg.tools,
          until(CHECK_SHARE),
          final=True,
          usage_totals=usage_totals,
          hard_stop_at=hard_stop_at,
          mcp_reg=mcp_reg,
          mcp_log_path=mcp_log_path,
      )
      log_decision("worker", {"summary_chars": len(summary or "")})
    else:
      mcp_reg = None
      req_json = json.dumps(req, indent=2)
      work = []
      log_decision("watchdog_skip_worker", {"elapsed_sec": round(elapsed(), 2)})

    report = await run_python_checks(
        session, req_path, agent_dir, checks_dir, report_path, log_dir, check_state
    )
    best_rank = _report_rank(report)
    best_report = report
    snap = await snapshot_best(session, req_path, agent_dir, best_dir, "save")
    has_snapshot = True
    log_decision("python_checks_initial", {"summary": report.get("summary"), "snapshot": snap})

    cs_rounds = 0
    while (
        cs_rounds < MAX_CHECK_SCRIPT_ROUNDS
        and has_snapshot
        and _unchecked_constraints(report)
        and time_for(until(CHECK_SHARE / 2))
    ):
      cs_rounds += 1
      todo = _unchecked_constraints(report)
      work.append(
          {"role": "user", "content": _check_script_request(todo, checks_dir)}
      )
      await agent(
          session,
          work,
          mcp_reg.tools if mcp_reg else TOOLS,
          until(CHECK_SHARE / 2),
          usage_totals=usage_totals,
          hard_stop_at=hard_stop_at,
          mcp_reg=mcp_reg,
      )
      # Only check scripts may change here: put the saved deliverables back.
      await snapshot_best(session, req_path, agent_dir, best_dir, "restore")
      report = await run_python_checks(
          session, req_path, agent_dir, checks_dir, report_path, log_dir, check_state
      )
      best_report = report
      best_rank = _report_rank(report)
      still = _unchecked_constraints(report)
      log_decision(f"check_scripts_{cs_rounds}", {
          "unchecked_before": [str(c.get("id")) for c in todo],
          "unchecked_after": [str(c.get("id")) for c in still],
          "summary": report.get("summary"),
      })
      if len(still) >= len(todo):
        break

    repairs_used = 0
    while (
        (report.get("summary") or {}).get("fail", 0) > 0
        and repairs_used < MAX_REPAIR_ROUNDS
        and time_for(until(CHECK_SHARE / 2))
    ):
      repairs_used += 1
      failures_text = _format_failures(report)
      work.append({
          "role": "user",
          "content": (
              f"Automated Python checks failed (repair round {repairs_used} of"
              f" {MAX_REPAIR_ROUNDS}):\n{failures_text}\n\nFix these exact"
              " failures in the deliverables or check scripts, then reply with"
              " your updated summary."
          ),
      })
      summary = (
          await agent(
              session,
              work,
              mcp_reg.tools if mcp_reg else TOOLS,
              until(CHECK_SHARE / 2),
              final=True,
              usage_totals=usage_totals,
              hard_stop_at=hard_stop_at,
              mcp_reg=mcp_reg,
          )
          or summary
      )
      report = await run_python_checks(
          session, req_path, agent_dir, checks_dir, report_path, log_dir, check_state
      )
      rank = _report_rank(report)
      if rank < best_rank:
        best_rank = rank
        best_report = report
        await snapshot_best(session, req_path, agent_dir, best_dir, "save")
        log_decision(f"python_repair_{repairs_used}", {"improved": True, "summary": report.get("summary")})
      else:
        restore_res = await snapshot_best(session, req_path, agent_dir, best_dir, "restore")
        report = best_report
        log_decision(f"python_repair_{repairs_used}", {"improved": False, "restored": restore_res, "summary": report.get("summary")})

    while repairs_used < MAX_REPAIR_ROUNDS and time_for(until(CHECK_SHARE / 2)):
      review = (
          f"## Task\n{task}\n\n## Plan\n{plan}\n\n## Requirements Register"
          f"\n```json\n{req_json}\n```\n\n## Python Checks Report"
          f"\n```json\n{json.dumps(report, indent=2)}\n```\n\n## Worker MCP"
          f" Call Log (read-only)\n{mcp_log_path} (if present)\n\n## The"
          f" engineer's summary\n{summary}"
      )
      verdict = await agent(
          session,
          conversation(VERIFIER, session, review),
          READ_ONLY,
          until(CHECK_SHARE / 2),
          usage_totals=usage_totals,
          hard_stop_at=hard_stop_at,
      )
      await session.log(f"verifier: {verdict[:1000]}")
      if _verdict_is_pass(verdict) or not time_for(
          WRAP_UP_SEC
      ):
        log_decision("verifier", {"verdict": "PASS"})
        break
      repairs_used += 1
      log_decision(f"verifier_fix_{repairs_used}", {"verdict_preview": verdict[:300]})
      unchecked_only = (
          (report.get("summary") or {}).get("fail", 0) == 0
          and (report.get("summary") or {}).get("unchecked", 0) > 0
          and ("unchecked" in verdict.lower() or "check script" in verdict.lower())
      )
      extra_rule = (
          " Write/fix only the missing check script(s) and do NOT modify deliverables."
          if unchecked_only
          else ""
      )
      work.append({
          "role": "user",
          "content": (
              f"A reviewer checked your files (repair round {repairs_used} of"
              f" {MAX_REPAIR_ROUNDS}) and found these"
              f" gaps:\n{verdict}\n\nFix them,{extra_rule} then reply with your"
              " updated summary."
          ),
      })
      summary = (
          await agent(
              session,
              work,
              mcp_reg.tools if mcp_reg else TOOLS,
              WRAP_UP_SEC,
              final=True,
              usage_totals=usage_totals,
              hard_stop_at=hard_stop_at,
              mcp_reg=mcp_reg,
          )
          or summary
      )
      report = await run_python_checks(
          session, req_path, agent_dir, checks_dir, report_path, log_dir, check_state
      )
      rank = _report_rank(report)
      if rank < best_rank:
        log_decision(f"accepted_after_review_{repairs_used}", {
            "rank": list(rank), "best_rank": list(best_rank),
        })
        best_rank = rank
        best_report = report
        await snapshot_best(session, req_path, agent_dir, best_dir, "save")
      else:
        restore_res = await snapshot_best(session, req_path, agent_dir, best_dir, "restore")
        report = best_report
        log_decision("restore_best_after_verifier_fix", {
            "restored": restore_res, "rank": list(rank), "best_rank": list(best_rank),
        })
    if work and not watchdog_hit() and time_for(WRAP_UP_SEC):
      summary = await write_final_summary(
          session, work, report, summary, usage_totals, hard_stop_at
      )
      log_decision("final_summary", {"chars": len(summary or "")})
  except Exception as exc:
    err_msg = f"harness caught error: {type(exc).__name__}: {exc}"
    await session.log(err_msg[:2000])
    log_decision("crash_recovery", {"error": err_msg[:500]})
    if has_snapshot:
      await snapshot_best(session, req_path, agent_dir, best_dir, "restore")
      report = best_report
    elif has_req:
      await create_early_drafts(session, req_path, agent_dir)
    if not summary and not session.final_message:
      cause = (
          " (the model endpoint was unreachable or rate-limited)"
          if isinstance(exc, openai.APIError)
          else ""
      )
      summary = f"Task stopped early due to {type(exc).__name__}{cause}: {exc}"
  finally:
    await cleanup_background_processes(session, agent_dir)
    try:
      await session.log("decisions: " + json.dumps(decisions)[:15000])
    except Exception:  # pylint: disable=broad-except
      pass

  final = summary or session.final_message
  placeholder_fails = [
      f.get("file")
      for f in (report.get("failures") or [])
      if str(f.get("id") or "").startswith("placeholder:")
  ]
  if placeholder_fails:
    final = (
        (final or "")
        + "\n\n[WARNING: The following deliverable(s) still contain draft"
        f" placeholder markers: {', '.join(placeholder_fails)}]"
    ).strip()
  unchecked_items = [
      f"{c.get('id')} ({c.get('actual') or c.get('detail') or 'UNCHECKED'})"
      for c in (report.get("constraint_checks") or [])
      if c.get("status") == "UNCHECKED"
  ]
  if unchecked_items:
    final = (
        (final or "")
        + "\n\nUNCHECKED constraints: "
        + ", ".join(unchecked_items)
    ).strip()
  return final


if __name__ == "__main__":
  taskbridge.run(solve)