# ple-agent

Entry for the Physical-Engineering's Last Exam (PLE) harness competition.
It extends the official `plan-verify` sample. `taskbridge.py` is unchanged.

## What it does

1. **Planner** (read-only tools) inspects the project files and writes a plan.
2. **Extractor** turns task and plan into `requirements.json` (deliverable
   paths, hard constraints with original units kept, unknowns).
3. **Early drafts**: valid placeholder files at each deliverable path, so a
   crash still leaves something gradable. Placeholders are flagged if left.
4. **Worker** does the task, and writes one check script per hard constraint.
5. **Python checks**: deliverables exist, open, no spreadsheet errors, and the
   worker's check scripts run. A constraint that was checked before and is
   UNCHECKED now (script deleted or broken) counts as FAIL.
6. **Repair loop and verifier**: up to 3 shared repair rounds, a fresh-context
   verifier, and a `best_so_far` snapshot restored if a fix makes things worse.
7. **Safety**: 5h30 hard stop, crash-safe wrapper, and cleanup that only kills
   processes started during the run (never the task's own services).
8. **MCP**: task MCP servers are available to the worker, directly or through
   `mcp_find` / `mcp_call` when there are many tools.

## Not implemented yet

Streaming model calls, an `edit_file` tool, proactive context compaction, an
improve-for-cost stage, discipline-specific solvers, and dev-set results.

## Config files

| File | Use |
|---|---|
| `submission.local-nemotron.yaml` | local development (OpenRouter, Nemotron) |
| `submission.google-cloud.yaml` | the real submission model |
| `submission.yaml` | whichever is active; switch with `./switch.sh local\|final\|check` |

Only `google-cloud/<id>` models are accepted by the competition.

## Tests

`python -m pytest tests --ignore=tests/test_mcp_live.py`
