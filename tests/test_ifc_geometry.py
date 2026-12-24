"""The structural check reports IFC elements that have no 3D shape."""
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


def test_generated_script_has_the_geometry_check(tmp_path):
  src, _ = _script(tmp_path)
  compile(src, "run_checks.py", "exec")
  assert "def check_ifc_geometry" in src and "IFC_GEOMETRY_CODE" in src


ifcopenshell = pytest.importorskip("ifcopenshell")


def _model(with_shape, without_shape):
  f = ifcopenshell.file(schema="IFC4")
  ctx = f.createIfcGeometricRepresentationContext(
      None, "Model", 3, 1e-5,
      f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0))))
  body = f.createIfcGeometricRepresentationSubContext(
      "Body", "Model", None, None, None, None, ctx, None, "MODEL_VIEW", None)
  profile = f.createIfcRectangleProfileDef("AREA", None, None, 1000.0, 200.0)
  solid = f.createIfcExtrudedAreaSolid(
      profile, None, f.createIfcDirection((0.0, 0.0, 1.0)), 3000.0)
  shape = f.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid])
  pds = f.createIfcProductDefinitionShape(None, None, [shape])
  for _ in range(with_shape):
    f.createIfcWall(ifcopenshell.guid.new(), Representation=pds)
  for _ in range(without_shape):
    f.createIfcWall(ifcopenshell.guid.new())
  return f


def test_element_without_shape_fails(tmp_path):
  src, work = _script(tmp_path)
  _model(1, 1).write(str(work / "output" / "model.ifc"))
  item = _run(tmp_path, src)["geometry:model.ifc"]
  assert item["status"] == "FAIL"
  assert "1 of 2" in item["actual"] and "IfcWall x1" in item["detail"]


def test_all_elements_with_shape_pass(tmp_path):
  src, work = _script(tmp_path)
  _model(2, 0).write(str(work / "output" / "model.ifc"))
  assert _run(tmp_path, src)["geometry:model.ifc"]["status"] == "PASS"


def test_empty_model_is_a_failure(tmp_path):
  src, work = _script(tmp_path)
  (work / "output" / "model.ifc").write_text(
      "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('x'),'2;1');\n"
      "FILE_NAME('d.ifc','2026-01-01T00:00:00',(''),(''),'','','');\n"
      "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
  item = _run(tmp_path, src)["geometry:model.ifc"]
  assert item["status"] == "FAIL" and "no elements" in item["actual"]


def test_slow_geometry_check_is_unchecked(tmp_path):
  src, work = _script(tmp_path)
  _model(1, 0).write(str(work / "output" / "model.ifc"))
  src = src.replace("IFC_GEOMETRY_TIMEOUT = 60", "IFC_GEOMETRY_TIMEOUT = 0.001")
  item = _run(tmp_path, src)["geometry:model.ifc"]
  assert item["status"] == "UNCHECKED" and "timed out" in item["actual"]
