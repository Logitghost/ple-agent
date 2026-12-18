# Implementation Plan: `ple-agent`

Base template: copied from `ple/sample_submissions/plan-verify/` (`serve.py`, `taskbridge.py`, `submission.yaml`, `requirements.txt`, `README.md`, `.gitignore`).

---

## 1. Environment & Scoring Verification (from `ple/docs/` and `ple/kit/`)

Checking the numbers in your prompt against the official docs:

| Item | Prompt note | Verified in docs |
|---|---|---|
| **Serve container** | 2 CPU, 4 GB RAM | **Confirmed**: 2 CPUs, 4 GB RAM, 512 processes, 1 GB `/tmp`, 1 GB `$HOME`, read-only root filesystem, `uid 1000` (`kit/README.md`). |
| **Task container** | — | **2 to 4 CPUs and 4 to 12 GB RAM** depending on the task, no outbound network (`eval/README.md`, `kit/README.md`). |
| **Network** | No internet | **Confirmed for task container**. Serve container has outbound access **only** through the egress proxy to the single declared model API host (30 min = 1800s idle timeout, 256 MiB proxy RAM; `docs/protocol.md`, `kit/README.md`). Provider-hosted tools (search, URL fetch, code execution) are blocked (`400`). |
| **Model** | One sponsored model | **Confirmed**: one `google-cloud/<id>` model declared in `submission.yaml` (`model_api`); calling any other model returns `403` (`docs/models.md`). |
| **Time cap** | 6h cap per task | **Confirmed**: `agent_timeout_sec = 21600` (360 min) in `docs/protocol.md` and `eval/dev_set.yaml`. |
| **Scoring** | `s = 0.4*p + 0.6*G*O'` | **Confirmed** for constraint + objective (`paper_score.py`) tasks (`docs/rules.md`). Other tasks use `checks`, `rubric`, or `checks-judge` (`eval/dev_set.yaml`), and `final_message` is passed to graders alongside deliverables. |

---

## 2. What the Serve Protocol Requires (`docs/protocol.md`, `taskbridge.py`)

1. **WebSocket server**: Listen on `0.0.0.0:$PORT` and accept a connection within **120 seconds**, with `ping_interval=None` and `max_size=16 MiB`. (`taskbridge.py` handles this.)
2. **Task message**: Receive the initial JSON `task` frame containing `instruction`, `workdir`, `limits` (`agent_timeout_sec`, `exec_timeout_sec`, `max_output_bytes`, `max_write_bytes`), and `mcp_servers`.
3. **Requests** (up to 8 concurrent, max 20 malformed frames per task, max 16 MiB per frame):
   - `exec`: `bash -c <command>` in `workdir` (fresh subshell per call; files persist, `cd`/env vars do not; 100 KB output cap; `exec_timeout_sec` max 600s).
   - `read_file` / `write_file`: Base64 raw bytes, 10 MB per call (`write_file` supports `append: true` and auto-creates parent directories).
   - `http`: HTTP request inside the task container to URLs matching `mcp_servers` (Streamable HTTP JSON-RPC: `initialize`, `notifications/initialized`, `tools/list`, `tools/call` with `Mcp-Session-Id` and `MCP-Protocol-Version`).
4. **One-way messages**: `log` (progress line), `usage` (`model`, `input_tokens`, `output_tokens`, `cache_read_tokens`), `done` (`final_message`, up to 1 MiB), `error`.
5. **Timeout & process cleanup**: On `cancel` (`timeout`), stop in-flight work and send `done` within 10s. Before sending `done`, terminate any detached background processes started in the task container so files do not mutate during artifact export.
6. **Fair play**: Never read dev graders/references, never hardcode task answers, never bypass the egress proxy, and never use provider-hosted tools. Keep `taskbridge.py` unmodified.

---

## 3. What `plan-verify` Already Does

In `ple-agent/serve.py` (copied from `ple/sample_submissions/plan-verify/serve.py`):
- Wraps `taskbridge.run(solve)` and uses `openai.AsyncOpenAI(max_retries=5, timeout=1800)` with `MODEL_NAME`, `EFFORT` (`max` for Claude/GLM/GPT-6/DeepSeek-V4, `high` otherwise), and `CACHE_MARK` (Claude ephemeral cache breakpoints on system prompt + latest message).
- Runs a 3-role loop (`agent()` helper):
  1. **Planner** (`READ_ONLY`: `bash`, `read_file`) inspects files and produces a text plan (`PLAN_SHARE = 0.1`, i.e., wraps up after 10% of task time).
  2. **Worker** (`TOOLS`: `bash`, `read_file`, `write_file`) executes the plan (`CHECK_SHARE = 0.25`, wraps up with 25% of time remaining) and sets `session.final_message`.
  3. **Verifier** (`READ_ONLY`: `bash`, `read_file`) runs in a fresh conversation (`task + plan + summary`) up to `CHECK_SHARE / 2` (12.5% remaining), up to `MAX_FIX_ROUNDS = 2`. If not `PASS`, feeds gaps back to the worker (`work` conversation, wraps up at `WRAP_UP_SEC = 240`).
- Handles output-limit continuations (`MAX_NUDGES = 3`), `CONTEXT_FULL` (`shorten()` trims older half of long tool outputs to `CUT_KEEP = 1000`), transient retries (`RETRY_WAITS = (5, 15, 30, 60, 120)`), and reports `session.usage(...)`.

**Gaps in `plan-verify` vs. our target entry:**
- No structured `requirements.json` (units normalized + original preserved, unknowns, stricter reading of ambiguities).
- No early-draft deliverable creation before heavy work.
- No deterministic Python checks (`checks_report.json`) or programmatic repair loop.
- No `edit_file` tool, `append` on `write_file`, streaming (risks 30-min proxy idle disconnect on long calls and slower timeout cutoff), or proactive `compact()` with summarization notes (only reactive truncation).
- No MCP tool discovery/calling (`kit check` warns on `mcp`).
- No token/time budget guard, 5h30 hard stop, background process cleanup, `best_so_far` snapshot/restore, or crash-safe wrapper around `solve()`.
- No Improve stage when all checks pass and >25% time remains.
- No structured `final_message.md` summary or per-task decision/usage logs.

---

## 4. What I Will Add on Top (Incremental Milestones)

### M1: Baseline Verification
- Verify unchanged `plan-verify` copy passes `kit check` and runs one dev task via `eval/run.py` (checking local Docker / Harbor / model proxy / env setup first).

### M2: Requirements Register + Early Draft Files
- **Structured Requirements Extraction** (sub-step at the end of Planner, before Worker starts):
  - Parse `requirements.json` from the Planner's inspection (with 1 JSON-repair retry if invalid JSON, then safe fallback default):
    ```json
    {
      "deliverables": [{"path": "...", "format": "...", "required": true}],
      "hard_constraints": [{"id": "...", "description": "...", "value": ..., "unit": "...", "norm_value": ..., "norm_unit": "...", "limit_type": "min|max|eq|range", "source": "..."}],
      "objective": {"description": "...", "direction": "min|max"},
      "discipline_groups": ["..."],
      "assumptions": ["..."],
      "unknowns": ["..."]
    }
    ```
  - Enforce edge-case rules in prompts & parser: keep original unit string alongside normalized SI/base unit; record ambiguous/contradictory constraints in `unknowns` using the stricter reading (and prefer task text over secondary files); preserve exact deliverable spelling/case; log missing referenced files and continue; chunk/summarize large files instead of loading whole.
  - Store internal harness files in `/tmp/.ple_agent/<session_id>/` inside the task container (outside deliverable directories such as `/app/files/` or `/filesystem/`), and inject `requirements.json` into Planner, Worker, and Verifier prompts.
- **Early Draft Files**:
  - Immediately after `requirements.json` is built, run a lightweight Python script inside the task container (`session.exec`) to create missing parent directories and write a valid minimal stub at each deliverable path (e.g., valid `.xlsx` via `openpyxl`, valid `.docx` via `python-docx`, valid `.pdf`, valid `.zip`, valid `.ifc` header, `.py`, `.md`/`.txt`/`.json`/`.csv`, or empty-but-valid placeholder + log for unknown formats). Never overwrite an existing non-empty file during stubbing.

### M3: Python Checks + Repair Loop (Pure Code, No LLM)
- Add `checks.py` (or a self-contained check runner script uploaded to `/tmp/.ple_agent/<session_id>/run_checks.py` and executed inside the task container via `session.exec` so it uses the task container's installed engineering/office libraries):
  1. **Structural & Path Checks**: Verify every required deliverable path exists, is non-empty, has no `..` / path traversal, matches expected extension, and opens cleanly with the proper library (`zipfile`, `openpyxl`, `python-docx`, `pypdf`/`fitz`, `ifcopenshell`, `json`, `ast.parse` for `.py`, etc.).
  2. **Spreadsheet Formula/Error Checks**: Scan all `.xlsx`/`.xlsm` sheets (including inside `.zip` deliverables) for `#REF!`, `#VALUE!`, `#DIV/0!`, `#NAME?`, `#N/A`, `#NUM!`, and formula cells lacking cached/evaluated values (`data_only=True` check or LibreOffice recalculation check if available).
  3. **Hard Constraint Verification**: Run check expressions/inspectors for each constraint in `requirements.json`, comparing recomputed values + units against limits and marking strictly `PASS`, `FAIL`, or `UNCHECKED` (`UNCHECKED` is never counted as `PASS`).
  4. **Cross-file Consistency**: For multi-discipline deliverables, flag mismatched shared quantities/dimensions/datums across files.
  5. Output `/tmp/.ple_agent/<session_id>/checks_report.json` with exact `{id, status, expected, actual, unit, file, detail}`.
- **Repair Loop**:
  - Before invoking the LLM Verifier, run Python checks. If any `FAIL`s exist, feed the exact failure items to the Worker to fix (max **3 repair rounds total**, sharing/tracking a repair budget).
  - Snapshot `best_so_far/` (minimum `FAIL` count, breaking ties by more `PASS`es and valid deliverables) after each passing/improving round. Never overwrite a passing output with a failing one; restore `best_so_far` if a later edit breaks files or exceeds repair rounds.

### M4: Upgraded Verifier + Streaming/Compaction + Budget Guard + Watchdog + Crash Safety
- **Client & Context Upgrades** (borrowing proven patterns from `custom-openai/serve.py`):
  - Add `edit_file` tool and `append` support on `write_file` (with chunked reading helpers for large files).
  - Switch model calls to streaming (`stream=True`) with `custom-openai`'s `Reply` accumulator, `OutOfTime`/`CutOff` handling, and `RESPONSES_MODELS` fallback so long reasoning calls don't hit the 30-min proxy idle disconnect.
  - Add proactive context compaction (`compact()` summarizing older turns when prompt tokens pass threshold, plus `cut_unread()` fallback).
- **Upgraded Verifier**:
  - Fresh-context Verifier receives: task text, `requirements.json`, `checks_report.json`, and deliverable paths.
  - Prompt instructs it to **re-derive critical numbers with Python code** from source input files + deliverables (never trust the worker's summary), verify every `UNCHECKED` constraint, and check drawings/images using available reader tools (or explicitly report inability in `final_message.md` instead of guessing).
  - If the Verifier returns issues and budget remains, feed back to Worker -> re-run Python checks -> Verifier (respecting max 3 repair rounds total and `best_so_far` guard).
- **Budget Guard & Watchdog**:
  - Track cumulative tokens (input, output, cached) and elapsed wall time per stage.
  - Enforce hard stop at **5h30 (19,800s)** elapsed (or `deadline - WRAP_UP_SEC` if task limit < 6h): stop optional stages when budget is low, run Python checks once if needed, restore `best_so_far` if current state is worse, kill any background processes started during the session (`pkill`/process-group cleanup), and finalize.
- **Crash Safety & Structured `final_message`**:
  - Wrap `solve()` in `try/except/finally`: catch unexpected exceptions, log traceback, verify early-draft / `best_so_far` deliverables exist on disk, clean up background processes, assemble structured `final_message` (what was delivered + paths, constraints `PASS`/`FAIL`/`UNCHECKED`, assumptions/unknowns), write container copy if requested, and return cleanly so `taskbridge.py` sends `done`.

### M5: MCP Tools
- Port `MCPServer(taskbridge.MCPClient)` from `custom-openai/serve.py`:
  - Connect to all `session.mcp_servers` at session start.
  - Expose `<server>__<tool>` directly when `<= 128` tools and `<= 40,000` schema JSON chars; otherwise expose `mcp_find` + `mcp_call` + server/tool catalog in system prompt.
  - Verify against `kit check`'s `mcp` stage.

### M6: Improve Stage
- Run **only** if:
  1. All Python checks have `0 FAIL`s and Verifier passed (`PASS`), AND
  2. More than **25%** of total task time remains (and hard-stop watchdog is not near).
- Try at most **3 design variants** targeting `requirements.json["objective"]` (`min`/`max`).
- After each variant, run Python checks (and quick verification): keep the variant **only** if it passes all checks AND strictly improves the objective metric; otherwise restore `best_so_far`.

### M7: Full Dev-Set Evaluation & Reporting
- Run all 29 dev tasks via `eval/run.py` and produce the requested summary table: task, constraints pass/unchecked/fail, time, tokens, and score.

---

## 5. Planned File Layout (`ple-agent/`)

Keep it plain Python, few files, no agent frameworks:
```
ple-agent/
├── submission.yaml      # model_api (google-cloud/claude-opus-5-5), build & serve commands
├── requirements.txt     # pinned openai==3.26.1, websockets==15.0.1 (no extra heavy deps)
├── taskbridge.py        # UNCHANGED copy from plan-verify
├── serve.py             # Entrypoint, streaming/retry/compaction agent loop, stage orchestration, watchdog
├── prompts.py           # Lean role prompts (Extractor, Planner, Worker, Verifier, Improver) + final message formatter
├── tools.py             # Container tools (bash, read_file, write_file, edit_file) + MCPServer / mcp_find / mcp_call
├── checks.py            # Pure-Python deliverable & constraint checker script + draft stub generator (runs in task container)
├── budget.py            # Token/time tracking, stage deadlines, 5h30 watchdog, decision/usage logger
├── PLAN.md              # This plan
└── README.md            # Entry documentation
```

*(Note: Per-task runtime logs — `requirements.json`, `checks_report.json`, usage, and a concise `decisions.json` — are emitted to `session.log(...)` / stderr and written under `/tmp/ple_logs/<session>/` inside the serve container so we respect the read-only root filesystem and avoid polluting the entry repo or task deliverable directories.)*

---

## 6. ASSUMPTIONs & Questions for Your Confirmation

1. **Model choice**: `plan-verify/submission.yaml` sets `model_api: google-cloud/claude-opus-5-5`. **ASSUMPTION**: Keep `google-cloud/claude-opus-5-5` unless you want a different model from `docs/models.md` (e.g., `gemini-4-argon` or `gemini-4-hydrogen`).
2. **Where internal task files live**: Because some tasks in `eval/dev_set.yaml` grade entire directories like `/app/files/` or `/filesystem/`, **ASSUMPTION**: Store internal harness files (`requirements.json`, `checks_report.json`, `best_so_far/`, check scripts) inside `/tmp/.ple_agent/<session>/` in the task container—never inside `/app/files/` or `/filesystem/`—and pass `final_message.md` content back via `done` (which `eval/run.py` automatically saves to `artifacts/<task-id>/final_message.md`). Let me know if you also want a copy written to a specific path in `/tmp` or elsewhere.
3. **Per-task logging location**: The serve container root filesystem is read-only (`/opt/harness/src` is read-only at runtime) and `docs/rules.md` forbids storing/publishing hidden test prompts or files. **ASSUMPTION**: Write structured per-task logs (`requirements.json`, `checks_report.json`, token/time usage, decision log) to `/tmp/ple_logs/<session>/` in the serve container AND emit concise decision/usage summaries via `session.log(...)` / stderr (which Harbor captures per trial in `serve.log` and `<name>.txt`), without modifying `taskbridge.py`'s protocol messages.
4. **MCP tool access across roles**: **ASSUMPTION**: Expose task MCP servers (`mcp_servers`) to the **Worker** (and Improver) since MCP tools can mutate external app state (e.g., email, case tracking, CAD/docs), while keeping **Planner** and **Verifier** read-only unless read-only MCP inspection is explicitly helpful. Please confirm if you want Planner/Verifier to also have MCP read access (or none).
5. **Deliverable path discovery at runtime**: The `task` protocol message does not include `eval/dev_set.yaml`'s `deliverables` array, and reading `eval/dev_set.yaml` or graders at runtime is forbidden by `docs/rules.md`. **ASSUMPTION**: `requirements.json` discovers deliverable paths strictly from `session.instruction` and inspecting `workdir` in the task container.
6. **Local execution environment on Windows**: `eval/README.md` notes Windows setups typically run Docker/Harbor inside WSL 2 (and need `MODEL_PROXY_URL`, `MODEL_PROXY_KEY`, `HF_TOKEN`, `JUDGE_*` in `local.env` / environment). **ASSUMPTION**: Before M1, I will check what tools (`docker`, `uv`, `harbor`, WSL) and credentials/env files are currently configured on this machine and report to you before running M1.
