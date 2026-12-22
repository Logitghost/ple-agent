"""The structural check validates .ifc files against the schema."""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import checks  # noqa: E402


def _script(tmp_path):
  req = tmp_path / "req.json"
  work = tmp_path / "work"
  (work / "output").mkdir(parents=True)
  req.write_text(json.dumps({"deliverables": [{
      "path": "output/model.ifc",
      "resolved_path": str(work / "output" / "model.ifc"),
      "format": "ifc", "required": True}], "hard_constraints": []}))
  src = checks.build_check_script(
      str(req), str(work), str(tmp_path / "checks"), str(tmp_path / "report.json"))
  return src, work


def _run(tmp_path, src):
  path = tmp_path / "run_checks.py"
  path.write_text(src)
  subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True)
  report = json.loads((tmp_path / "report.json").read_text())
  return {c["id"]: c for c in report["structural_checks"]}


def test_generated_script_is_valid_python(tmp_path):
  src, _ = _script(tmp_path)
  compile(src, "run_checks.py", "exec")
  assert "def validate_ifc" in src and "IFC_VALIDATE_CODE" in src


ifcopenshell = pytest.importorskip("ifcopenshell")


def test_invalid_ifc_fails_with_grouped_details(tmp_path):
  src, work = _script(tmp_path)
  f = ifcopenshell.file(schema="IFC4")
  ax = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0)))
  for i in range(3):
    f.createIfcBuilding(ifcopenshell.guid.new(), None, f"B{i}", None, None, ax)
  f.write(str(work / "output" / "model.ifc"))
  item = _run(tmp_path, src)["schema:model.ifc"]
  assert item["status"] == "FAIL"
  assert "IfcBuilding.ObjectPlacement x3" in item["detail"]
  assert "IfcObjectPlacement" in item["detail"]


def test_empty_valid_ifc_passes(tmp_path):
  src, work = _script(tmp_path)
  (work / "output" / "model.ifc").write_text(
      "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\n"
      "FILE_NAME('d.ifc','2026-01-01T00:00:00',(''),(''),'','','');\n"
      "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
  assert _run(tmp_path, src)["schema:model.ifc"]["status"] == "PASS"


def test_slow_validation_is_unchecked_not_a_crash(tmp_path):
  src, work = _script(tmp_path)
  (work / "output" / "model.ifc").write_text(
      "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('x'),'2;1');\n"
      "FILE_NAME('d.ifc','2026-01-01T00:00:00',(''),(''),'','','');\n"
      "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
  src = src.replace("IFC_VALIDATE_TIMEOUT = 90", "IFC_VALIDATE_TIMEOUT = 0.001")
  item = _run(tmp_path, src)["schema:model.ifc"]
  assert item["status"] == "UNCHECKED" and "timed out" in item["actual"]


def test_missing_validator_is_unchecked_not_a_pass(tmp_path):
  src, work = _script(tmp_path)
  (work / "output" / "model.ifc").write_text(
      "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('x'),'2;1');\n"
      "FILE_NAME('d.ifc','2026-01-01T00:00:00',(''),(''),'','','');\n"
      "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
  src = src.replace("import ifcopenshell.validate as v", "import no_such_module as v")
  item = _run(tmp_path, src)["schema:model.ifc"]
  assert item["status"] == "UNCHECKED" and "unavailable" in item["actual"]
