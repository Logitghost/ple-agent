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

"""Offline unit and integration tests for M2 and M3 (no network or API calls)."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import posixpath
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

os.environ.setdefault("MODEL_NAME", "gemini-4-hydrogen")
os.environ.setdefault("OPENAI_API_KEY", "test-dummy-key")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")

import checks
import requirements as reqmod
import serve
import taskbridge


async def _no_process_guard(*_args, **_kwargs):
  """Fake sessions run commands on this machine, so never touch real processes."""


serve.mark_process_baseline = _no_process_guard
serve.cleanup_background_processes = _no_process_guard


class FakeUsage:
  def __init__(self, inp=100, out=50, cached=10):
    self.prompt_tokens = inp
    self.completion_tokens = out
    self.prompt_tokens_details = types.SimpleNamespace(cached_tokens=cached)


class FakeFunction:
  def __init__(self, name, arguments):
    self.name = name
    self.arguments = arguments


class FakeToolCall:
  def __init__(self, cid, name, arguments):
    self.id = cid
    self.type = "function"
    self.function = FakeFunction(name, arguments)

  def model_dump(self):
    return {
        "id": self.id,
        "type": self.type,
        "function": {
            "name": self.function.name,
            "arguments": self.function.arguments,
        },
    }


class FakeMessage:
  def __init__(self, content=None, tool_calls=None):
    self.content = content
    self.tool_calls = tool_calls

  def model_dump(self, exclude_none=True):
    d = {"role": "assistant"}
    if self.content is not None or not exclude_none:
      d["content"] = self.content
    if self.tool_calls is not None:
      d["tool_calls"] = [tc.model_dump() for tc in self.tool_calls]
    return d


class FakeReply:
  def __init__(self, content=None, tool_calls=None, finish_reason="stop"):
    self.choices = [
        types.SimpleNamespace(
            message=FakeMessage(content=content, tool_calls=tool_calls),
            finish_reason=finish_reason,
        )
    ]
    self.usage = FakeUsage()


class LocalFakeSession:
  """In-process fake `taskbridge.Session` backed by a real temp directory."""

  def __init__(self, workdir: str, instruction: str, sid: str = "test_sess"):
    self.workdir = workdir
    self.instruction = instruction
    self.task = {"session": sid, "instruction": instruction, "workdir": workdir}
    self.limits = {"agent_timeout_sec": 21600, "exec_timeout_sec": 600}
    self.mcp_servers = []
    self.final_message = ""
    self.logs: list[str] = []
    self.usages: list[tuple[str, int, int, int]] = []
    self._deadline = 1e12

  def time_left(self):
    return 20000.0

  def _resolve(self, path: str) -> str:
    return path if path.startswith("/") else posixpath.join(self.workdir, path)

  async def exec(self, command: str, timeout_sec: int = 120):
    proc = subprocess.run(
        ["bash", "-c", command],
        cwd=self.workdir,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    return {
        "exit_code": proc.returncode,
        "output": (proc.stdout or "") + (proc.stderr or ""),
        "truncated": False,
        "timed_out": False,
    }

  async def read_file(self, path: str) -> bytes:
    target = self._resolve(path)
    if not os.path.isfile(target):
      raise taskbridge.TaskError(f"missing file: {target}")
    with open(target, "rb") as f:
      return f.read()

  async def write_file(self, path: str, data: bytes | str, append: bool = False) -> int:
    target = self._resolve(path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    mode = "ab" if append else "wb"
    with open(target, mode) as f:
      f.write(raw)
    return os.path.getsize(target)

  async def log(self, text: str) -> None:
    self.logs.append(text)

  async def usage(self, model: str, inp: int, out: int, cache: int = 0) -> None:
    self.usages.append((model, inp, out, cache))


class RequirementsTests(unittest.TestCase):
  def test_unit_normalization_and_original_preserved(self):
    raw = {
        "deliverables": [
            {"path": "Out/Report_Final.XLSX", "format": "xlsx", "required": True},
            {"path": "../escape.txt", "format": "txt", "required": True},
        ],
        "hard_constraints": [
            {
                "id": "HC-1",
                "description": "Min capacity",
                "value": 2.5,
                "unit": "kW",
                "limit_type": "min",
                "source": "task",
            },
            {
                "id": "HC-1",
                "description": "Contradictory capacity",
                "value": 3000,
                "unit": "W",
                "limit_type": "min",
                "source": "spec.pdf",
            },
            {
                "id": "HC-2",
                "description": "Max deflection",
                "value": 25,
                "unit": "mm",
                "limit_type": "max",
                "source": "task",
            },
        ],
        "objective": {"description": "Minimize cost", "direction": "min"},
    }
    norm = reqmod.normalize_requirements(raw, "/work")
    self.assertEqual(len(norm["deliverables"]), 1)
    self.assertEqual(norm["deliverables"][0]["path"], "Out/Report_Final.XLSX")
    self.assertEqual(norm["deliverables"][0]["resolved_path"], "/work/Out/Report_Final.XLSX")
    self.assertTrue(any("escape.txt" in u for u in norm["unknowns"]))
    self.assertTrue(any("Duplicate constraint id" in u for u in norm["unknowns"]))
    hc1 = norm["hard_constraints"][0]
    self.assertEqual(hc1["unit"], "kW")
    self.assertEqual(hc1["value"], 2.5)
    self.assertEqual(hc1["norm_unit"], "W")
    self.assertEqual(hc1["norm_value"], 2500.0)
    hc2 = norm["hard_constraints"][1]
    self.assertEqual(hc2["norm_unit"], "m")
    self.assertEqual(hc2["norm_value"], 0.025)


class DraftsAndChecksTests(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp(prefix="ple_m2m3_")

  def tearDown(self):
    shutil.rmtree(self.tmp, ignore_errors=True)

  def test_drafts_valid_and_keep_existing(self):
    workdir = posixpath.join(self.tmp.replace("\\", "/"), "work")
    os.makedirs(workdir, exist_ok=True)
    existing = posixpath.join(workdir, "existing.txt")
    with open(existing, "w", encoding="utf-8") as f:
      f.write("KEEP ME")

    req = reqmod.normalize_requirements(
        {
            "deliverables": [
                {"path": "existing.txt", "format": "txt", "required": True},
                {"path": "sub/out.json", "format": "json", "required": True},
                {"path": "sub/sheet.xlsx", "format": "xlsx", "required": True},
                {"path": "sub/memo.pdf", "format": "pdf", "required": True},
                {"path": "sub/pkg.zip", "format": "zip", "required": True},
                {"path": "sub/model.ifc", "format": "ifc", "required": True},
                {"path": "sub/blob.xyz", "format": "xyz", "required": True},
            ]
        },
        workdir,
    )
    req_path = posixpath.join(self.tmp.replace("\\", "/"), "req.json")
    with open(req_path, "w", encoding="utf-8") as f:
      json.dump(req, f)
    draft_py = posixpath.join(self.tmp.replace("\\", "/"), "drafts.py")
    with open(draft_py, "w", encoding="utf-8") as f:
      f.write(checks.build_draft_script(req_path, workdir))
    proc = subprocess.run([sys.executable, draft_py], capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout.strip())
    self.assertTrue(any(k["path"] == existing for k in out["kept"]))
    with open(existing, "r", encoding="utf-8") as f:
      self.assertEqual(f.read(), "KEEP ME")
    self.assertTrue(os.path.isfile(posixpath.join(workdir, "sub/out.json")))
    with open(posixpath.join(workdir, "sub/memo.pdf"), "rb") as f:
      pdf_bytes = f.read()
      self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
      self.assertIn(b"%%EOF", pdf_bytes)
    self.assertTrue(zipfile.is_zipfile(posixpath.join(workdir, "sub/pkg.zip")))
    self.assertTrue(zipfile.is_zipfile(posixpath.join(workdir, "sub/sheet.xlsx")))
    self.assertTrue(any("unknown format" in n for n in out["notes"]))

  def test_checks_missing_lib_is_unchecked_and_failures_detected(self):
    workdir = posixpath.join(self.tmp.replace("\\", "/"), "work")
    checks_dir = posixpath.join(self.tmp.replace("\\", "/"), "checks")
    os.makedirs(workdir, exist_ok=True)
    os.makedirs(checks_dir, exist_ok=True)
    with open(posixpath.join(workdir, "data.json"), "w", encoding="utf-8") as f:
      json.dump({"shear_plf": 120}, f)
    with open(posixpath.join(workdir, "broken.json"), "w", encoding="utf-8") as f:
      f.write("{not json")

    # HC-1: passes; HC-2: fails; HC-3: missing library -> UNCHECKED; HC-4: no script -> UNCHECKED
    with open(posixpath.join(checks_dir, "HC-1.py"), "w", encoding="utf-8") as f:
      f.write(
          "import json\n"
          "d = json.load(open('data.json'))\n"
          "ok = d['shear_plf'] >= 100\n"
          "print(json.dumps({'id':'HC-1','status':'PASS' if ok else 'FAIL','expected':'>= 100 plf','actual':str(d['shear_plf']),'unit':'plf','file':'data.json'}))\n"
      )
    with open(posixpath.join(checks_dir, "HC-2.py"), "w", encoding="utf-8") as f:
      f.write(
          "import json\n"
          "d = json.load(open('data.json'))\n"
          "ok = d['shear_plf'] <= 100\n"
          "print(json.dumps({'id':'HC-2','status':'PASS' if ok else 'FAIL','expected':'<= 100 plf','actual':str(d['shear_plf']),'unit':'plf','file':'data.json'}))\n"
      )
    with open(posixpath.join(checks_dir, "HC-3.py"), "w", encoding="utf-8") as f:
      f.write("import some_missing_cad_library_xyz\n")

    req = reqmod.normalize_requirements(
        {
            "deliverables": [
                {"path": "data.json", "format": "json", "required": True},
                {"path": "broken.json", "format": "json", "required": True},
            ],
            "hard_constraints": [
                {"id": "HC-1", "description": "Min shear", "value": 100, "unit": "plf", "limit_type": "min"},
                {"id": "HC-2", "description": "Max shear", "value": 100, "unit": "plf", "limit_type": "max"},
                {"id": "HC-3", "description": "CAD check", "value": 1, "unit": "bool", "limit_type": "eq"},
                {"id": "HC-4", "description": "No script", "value": 1, "unit": "bool", "limit_type": "eq"},
            ],
        },
        workdir,
    )
    req_path = posixpath.join(self.tmp.replace("\\", "/"), "req.json")
    report_path = posixpath.join(self.tmp.replace("\\", "/"), "report.json")
    check_py = posixpath.join(self.tmp.replace("\\", "/"), "run_checks.py")
    with open(req_path, "w", encoding="utf-8") as f:
      json.dump(req, f)
    with open(check_py, "w", encoding="utf-8") as f:
      f.write(checks.build_check_script(req_path, workdir, checks_dir, report_path))
    subprocess.run([sys.executable, check_py], capture_output=True, text=True, check=True)
    with open(report_path, "r", encoding="utf-8") as f:
      report = json.load(f)
    by_id = {x["id"]: x for x in report["constraint_checks"]}
    self.assertEqual(by_id["HC-1"]["status"], "PASS")
    self.assertEqual(by_id["HC-2"]["status"], "FAIL")
    self.assertEqual(by_id["HC-3"]["status"], "UNCHECKED")
    self.assertEqual(by_id["HC-4"]["status"], "UNCHECKED")
    self.assertTrue(any(f["file"].endswith("broken.json") for f in report["failures"]))

  def test_snapshot_save_and_restore(self):
    workdir = posixpath.join(self.tmp.replace("\\", "/"), "work")
    best_dir = posixpath.join(self.tmp.replace("\\", "/"), "best")
    os.makedirs(workdir, exist_ok=True)
    target = posixpath.join(workdir, "out.txt")
    extra = posixpath.join(workdir, "scratch_not_deliverable.txt")
    with open(target, "w", encoding="utf-8") as f:
      f.write("GOOD")
    with open(extra, "w", encoding="utf-8") as f:
      f.write("EXTRA")
    req = reqmod.normalize_requirements(
        {"deliverables": [{"path": "out.txt", "format": "txt", "required": True}]},
        workdir,
    )
    req_path = posixpath.join(self.tmp.replace("\\", "/"), "req.json")
    with open(req_path, "w", encoding="utf-8") as f:
      json.dump(req, f)
    save_py = posixpath.join(self.tmp.replace("\\", "/"), "save.py")
    rest_py = posixpath.join(self.tmp.replace("\\", "/"), "rest.py")
    with open(save_py, "w", encoding="utf-8") as f:
      f.write(checks.build_snapshot_script(req_path, workdir, best_dir, "save"))
    with open(rest_py, "w", encoding="utf-8") as f:
      f.write(checks.build_snapshot_script(req_path, workdir, best_dir, "restore"))
    subprocess.run([sys.executable, save_py], check=True, capture_output=True)
    with open(target, "w", encoding="utf-8") as f:
      f.write("CORRUPTED")
    subprocess.run([sys.executable, rest_py], check=True, capture_output=True)
    with open(target, "r", encoding="utf-8") as f:
      self.assertEqual(f.read(), "GOOD")
    # Only deliverables were copied into best_dir
    self.assertFalse(any("scratch_not_deliverable" in fn for fn in os.listdir(best_dir)))

  def test_xlsx_error_and_uncalculated_formula_scan(self):
    workdir = posixpath.join(self.tmp.replace("\\", "/"), "work_xlsx")
    checks_dir = posixpath.join(self.tmp.replace("\\", "/"), "checks_xlsx")
    os.makedirs(workdir, exist_ok=True)
    os.makedirs(checks_dir, exist_ok=True)
    xlsx_path = posixpath.join(workdir, "calc.xlsx")
    with open(xlsx_path, "wb") as f:
      f.write(b"PK\x03\x04dummy")
    req = reqmod.normalize_requirements(
        {"deliverables": [{"path": "calc.xlsx", "format": "xlsx", "required": True}]},
        workdir,
    )
    req_path = posixpath.join(self.tmp.replace("\\", "/"), "req_x.json")
    report_path = posixpath.join(self.tmp.replace("\\", "/"), "rep_x.json")
    check_py = posixpath.join(self.tmp.replace("\\", "/"), "run_x.py")
    with open(req_path, "w", encoding="utf-8") as f:
      json.dump(req, f)
    with open(check_py, "w", encoding="utf-8") as f:
      f.write(checks.build_check_script(req_path, workdir, checks_dir, report_path))

    # 1. Without openpyxl in container -> must be UNCHECKED, never crash.
    # A stub module that fails to import simulates the missing library even
    # when openpyxl is installed on this machine.
    missing_dir = posixpath.join(self.tmp.replace("\\", "/"), "missing_pkg")
    os.makedirs(missing_dir, exist_ok=True)
    with open(posixpath.join(missing_dir, "openpyxl.py"), "w", encoding="utf-8") as f:
      f.write("raise ImportError('simulated missing openpyxl')\n")
    subprocess.run(
        [sys.executable, check_py],
        check=True,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": missing_dir},
    )
    with open(report_path, "r", encoding="utf-8") as f:
      rep_missing = json.load(f)
    self.assertEqual(rep_missing["summary"]["fail"], 0)
    self.assertGreaterEqual(rep_missing["summary"]["unchecked"], 1)

    # 2. With openpyxl returning #DIV/0! and an uncalculated formula -> both FAIL
    fake_openpyxl_dir = posixpath.join(self.tmp.replace("\\", "/"), "fake_pkg")
    os.makedirs(fake_openpyxl_dir, exist_ok=True)
    with open(posixpath.join(fake_openpyxl_dir, "openpyxl.py"), "w", encoding="utf-8") as f:
      f.write(
          "class _WS:\n"
          "  def __init__(self, data_only):\n"
          "    self._d = data_only\n"
          "  def iter_rows(self, values_only=True):\n"
          "    if self._d:\n"
          "      return iter([('#DIV/0!', None)])\n"
          "    return iter([('=1/0', '=A1*2')])\n"
          "class _WB:\n"
          "  def __init__(self, data_only):\n"
          "    self.sheetnames = ['Sheet1']\n"
          "    self._ws = _WS(data_only)\n"
          "  def __getitem__(self, k):\n"
          "    return self._ws\n"
          "  def close(self):\n"
          "    pass\n"
          "def load_workbook(src, data_only=False, read_only=True):\n"
          "  return _WB(data_only)\n"
      )
    env = {**os.environ, "PYTHONPATH": fake_openpyxl_dir}
    subprocess.run([sys.executable, check_py], check=True, capture_output=True, env=env)
    with open(report_path, "r", encoding="utf-8") as f:
      rep_err = json.load(f)
    fail_ids = {x["id"] for x in rep_err["failures"]}
    self.assertTrue(any(fid.startswith("xlsx_errors:") for fid in fail_ids))
    self.assertTrue(any(fid.startswith("xlsx_cached_values:") for fid in fail_ids))


class ServeSolveIntegrationTests(unittest.TestCase):
  def test_solve_full_m2_m3_loop_with_fake_model(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_solve_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"
      checks_dir = f"{agent_dir}/checks"
      out_path = posixpath.join(workdir, "result.json")

      # Scripted sequence of fake model responses:
      # 1. Planner reply
      # 2. Extractor invalid JSON -> triggers 1 retry
      # 3. Extractor valid JSON
      # 4. Worker writes bad result.json + HC-1 check script
      # 5. Worker finishes initial summary
      # 6. Python repair round 1 fixes result.json
      # 7. Worker finishes repaired summary
      # 8. Verifier replies PASS
      valid_req_json = json.dumps({
          "deliverables": [{"path": "result.json", "format": "json", "required": True}],
          "hard_constraints": [{
              "id": "HC-1",
              "description": "Load must be >= 10 kN",
              "value": 10,
              "unit": "kN",
              "limit_type": "min",
              "source": "task",
          }],
          "objective": {"description": "Minimize weight", "direction": "min"},
          "assumptions": ["Dry condition"],
          "unknowns": [],
      })
      check_script = (
          "import json\n"
          f"d = json.load(open({out_path!r}))\n"
          "val = d.get('load_kN', 0)\n"
          "ok = val >= 10\n"
          "print(json.dumps({'id':'HC-1','status':'PASS' if ok else 'FAIL',"
          "'expected':'>= 10 kN','actual':str(val),'unit':'kN','file':'result.json'}))\n"
      )
      replies = iter([
          FakeReply("Plan: write result.json and verify load_kN >= 10 kN."),
          FakeReply("NOT VALID JSON"),
          FakeReply(valid_req_json),
          FakeReply(
              None,
              tool_calls=[
                  FakeToolCall(
                      "c1",
                      "write_file",
                      json.dumps({"path": out_path, "content": json.dumps({"load_kN": 5})}),
                  ),
                  FakeToolCall(
                      "c2",
                      "write_file",
                      json.dumps({"path": f"{checks_dir}/HC-1.py", "content": check_script}),
                  ),
              ],
              finish_reason="tool_calls",
          ),
          FakeReply("Initial summary: wrote result.json with load_kN=5."),
          FakeReply(
              None,
              tool_calls=[
                  FakeToolCall(
                      "c3",
                      "write_file",
                      json.dumps({"path": out_path, "content": json.dumps({"load_kN": 12})}),
                  ),
              ],
              finish_reason="tool_calls",
          ),
          FakeReply("Updated summary: fixed result.json with load_kN=12."),
          FakeReply("PASS"),
      ])

      async def fake_create(**kwargs):
        return next(replies)

      orig_create = serve.client.chat.completions.create
      serve.client.chat.completions.create = fake_create
      try:
        sess = LocalFakeSession(workdir, "Deliver result.json with load_kN >= 10 kN.", sid=sid)
        summary = asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig_create
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      self.assertIn("load_kN=12", summary)
      with open(out_path, "r", encoding="utf-8") as f:
        self.assertEqual(json.load(f)["load_kN"], 12)
      self.assertTrue(any("python checks:" in l and '"fail": 0' in l for l in sess.logs))
      self.assertTrue(any("verifier: PASS" in l for l in sess.logs))
    finally:
      shutil.rmtree(tmp, ignore_errors=True)

  def test_shared_repair_budget_cap_and_best_restore(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_budget_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_budget_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"
      checks_dir = f"{agent_dir}/checks"
      out_path = posixpath.join(workdir, "result.json")

      valid_req_json = json.dumps({
          "deliverables": [{"path": "result.json", "format": "json", "required": True}],
          "hard_constraints": [{
              "id": "HC-1",
              "description": "Load >= 10 kN",
              "value": 10,
              "unit": "kN",
              "limit_type": "min",
              "source": "task",
          }],
          "objective": {"description": "Minimize weight", "direction": "min"},
      })
      check_script = (
          "import json\n"
          f"d = json.load(open({out_path!r}))\n"
          "val = d.get('load_kN', 0)\n"
          "ok = val >= 10\n"
          "print(json.dumps({'id':'HC-1','status':'PASS' if ok else 'FAIL',"
          "'expected':'>= 10 kN','actual':str(val),'unit':'kN','file':'result.json'}))\n"
      )
      # Worker starts with load_kN=15 (PASS), Verifier complains 3 times -> 3 repair rounds max,
      # and on round 2 Worker breaks load_kN=3 (FAIL) -> best_so_far restores load_kN=15!
      replies = iter([
          FakeReply("Plan: write result.json."),
          FakeReply(valid_req_json),
          FakeReply(
              None,
              tool_calls=[
                  FakeToolCall(
                      "c1",
                      "write_file",
                      json.dumps({"path": out_path, "content": json.dumps({"load_kN": 15})}),
                  ),
                  FakeToolCall(
                      "c2",
                      "write_file",
                      json.dumps({"path": f"{checks_dir}/HC-1.py", "content": check_script}),
                  ),
              ],
              finish_reason="tool_calls",
          ),
          FakeReply("Initial summary: load_kN=15."),
          FakeReply("1. Add units detail."),   # Verifier 1 -> repair 1
          FakeReply("Updated summary 1."),     # Worker repair 1
          FakeReply("1. Still missing note."), # Verifier 2 -> repair 2
          FakeReply(
              None,
              tool_calls=[
                  FakeToolCall(
                      "c3",
                      "write_file",
                      json.dumps({"path": out_path, "content": json.dumps({"load_kN": 3})}),
                  ),
              ],
              finish_reason="tool_calls",
          ),
          FakeReply("Updated summary 2 (accidentally broke load_kN=3)."),
          FakeReply("1. Still an issue."),     # Verifier 3 -> repair 3 (hits MAX_REPAIR_ROUNDS=3)
          FakeReply("Updated summary 3."),
      ])

      async def fake_create(**kwargs):
        return next(replies)

      orig_create = serve.client.chat.completions.create
      serve.client.chat.completions.create = fake_create
      try:
        sess = LocalFakeSession(workdir, "Deliver result.json with load_kN >= 10 kN.", sid=sid)
        asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig_create
        decisions_file = f"{serve.SERVE_LOG_ROOT}/{sid}/decisions.json"
        decisions = []
        if os.path.isfile(decisions_file):
          with open(decisions_file, "r", encoding="utf-8") as df:
            decisions = json.load(df)
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      # Best passing value (15) must be preserved/restored rather than corrupted (3)
      with open(out_path, "r", encoding="utf-8") as f:
        self.assertEqual(json.load(f)["load_kN"], 15)
      fix_stages = [d["stage"] for d in decisions if d["stage"].startswith("verifier_fix_")]
      self.assertEqual(len(fix_stages), 3)
    finally:
      shutil.rmtree(tmp, ignore_errors=True)

  def test_empty_plan_is_asked_for_once_more(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_emptyplan_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_ep_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"
      seen = []
      replies = iter([
          FakeReply("\n"),  # planner: empty answer (3 nudges follow)
          FakeReply("\n"),
          FakeReply("\n"),
          FakeReply("\n"),
          FakeReply("Plan: write /out/a.txt with the result and check it."),
          FakeReply("garbage 1"),
          FakeReply("still not json"),
          FakeReply("Worker summary."),
          FakeReply("PASS"),
      ])

      async def fake_create(**kwargs):
        seen.append(kwargs.get("tools"))
        return next(replies)

      orig_create = serve.client.chat.completions.create
      serve.client.chat.completions.create = fake_create
      try:
        sess = LocalFakeSession(workdir, "Simple task", sid=sid)
        asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig_create
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      self.assertTrue(any("asking once for the plan" in l for l in sess.logs))
      self.assertIsNone(seen[4])  # the retry call offers no tools
    finally:
      shutil.rmtree(tmp, ignore_errors=True)

  def test_invalid_json_twice_uses_default_fallback(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_fallback_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_fb_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"
      replies = iter([
          FakeReply("Plan: inspect and reply."),
          FakeReply("garbage 1"),
          FakeReply("still not json"),
          FakeReply("Worker summary with default requirements."),
          FakeReply("PASS"),
      ])

      async def fake_create(**kwargs):
        return next(replies)

      orig_create = serve.client.chat.completions.create
      serve.client.chat.completions.create = fake_create
      try:
        sess = LocalFakeSession(workdir, "Simple task", sid=sid)
        summary = asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig_create
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      self.assertIn("default requirements", summary)
      self.assertTrue(any("requirements JSON parse error" in l for l in sess.logs))
    finally:
      shutil.rmtree(tmp, ignore_errors=True)

  def test_same_rank_bad_overwrite_restores_best_and_lists_unchecked(self):
    if shutil.which("bash") is None:
      self.skipTest("bash required for LocalFakeSession")
    tmp = tempfile.mkdtemp(prefix="ple_same_rank_")
    try:
      workdir = posixpath.join(tmp.replace("\\", "/"), "work")
      os.makedirs(workdir, exist_ok=True)
      sid = f"ut_samerank_{os.getpid()}"
      agent_dir = f"/tmp/.ple_agent/{sid}"
      out_path = posixpath.join(workdir, "hello.txt")

      valid_req_json = json.dumps({
          "deliverables": [{"path": "hello.txt", "format": "txt", "required": True}],
          "hard_constraints": [{
              "id": "HC-1",
              "description": "Content is HELLO",
              "value": "HELLO",
              "unit": "",
              "limit_type": "eq",
              "source": "task",
          }],
      })
      # Worker writes GOOD "HELLO" (HC-1 missing -> UNCHECKED).
      # Verifier 1 flags "Missing check script for HC-1".
      # Worker fix round overwrites hello.txt with "File does not exist" without fixing HC-1 (same rank!).
      # Verifier 2 says PASS. Harness must restore "HELLO" AND list HC-1 in final_message.
      replies = iter([
          FakeReply("Plan: write hello.txt."),
          FakeReply(valid_req_json),
          FakeReply(
              None,
              tool_calls=[
                  FakeToolCall(
                      "c1",
                      "write_file",
                      json.dumps({"path": out_path, "content": "HELLO"}),
                  ),
              ],
              finish_reason="tool_calls",
          ),
          FakeReply("Initial summary."),
          FakeReply("1. Missing check script for HC-1."),
          FakeReply(
              None,
              tool_calls=[
                  FakeToolCall(
                      "c2",
                      "write_file",
                      json.dumps({"path": out_path, "content": "File does not exist"}),
                  ),
              ],
              finish_reason="tool_calls",
          ),
          FakeReply("Updated summary."),
          FakeReply("PASS"),
      ])

      async def fake_create(**kwargs):
        return next(replies)

      orig_create = serve.client.chat.completions.create
      serve.client.chat.completions.create = fake_create
      try:
        sess = LocalFakeSession(workdir, "Write HELLO to hello.txt", sid=sid)
        summary = asyncio.run(serve.solve(sess))
      finally:
        serve.client.chat.completions.create = orig_create
        shutil.rmtree(agent_dir, ignore_errors=True)
        shutil.rmtree(f"{serve.SERVE_LOG_ROOT}/{sid}", ignore_errors=True)

      with open(out_path, "r", encoding="utf-8") as f:
        self.assertEqual(f.read(), "HELLO")
      self.assertIn("UNCHECKED constraints:", summary)
      self.assertIn("HC-1", summary)
    finally:
      shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
  unittest.main(verbosity=2)