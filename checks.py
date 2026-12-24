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

"""Container-side draft stub generator, pure-Python deliverable checks, and snapshot helpers.

The script builders here emit self-contained Python 3 scripts that run inside the
task container (via `session.exec`) so they can inspect deliverables directly
using the libraries installed in that task's container without copying large
files over WebSocket.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_BEST_FILE_BYTES = 50 * 1024 * 1024
MAX_BEST_TOTAL_BYTES = 100 * 1024 * 1024
DRAFT_MARKER = "__PLE_DRAFT_PLACEHOLDER__"


def safe_constraint_filename(cid: str) -> str:
  """Returns a safe filesystem stem for a hard constraint ID."""
  cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", (cid or "constraint").strip())
  return cleaned or "constraint"


def build_draft_script(
    req_path: str, workdir: str
) -> str:
  """Builds a self-contained script to create rough-but-valid draft files.

  Never overwrites an existing non-empty file. Unknown formats produce an
  empty-but-valid file and log a note.

  Args:
    req_path: Container path to `requirements.json`.
    workdir: Task container working directory.

  Returns:
    Python source code to upload and execute in the task container.
  """
  return f'''#!/usr/bin/env python3
"""Creates rough-but-valid draft deliverable files from requirements.json."""

import json
import os
import posixpath
import zipfile

REQ_PATH = {req_path!r}
WORKDIR = {workdir!r}

MINIMAL_PDF = (
    b"%PDF-1.4\\n"
    b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\\n"
    b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\\n"
    b"3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R>>endobj\\n"
    b"xref\\n0 4\\n"
    b"0000000000 65535 f \\n"
    b"0000000009 00000 n \\n"
    b"0000000052 00000 n \\n"
    b"0000000101 00000 n \\n"
    b"trailer<</Size 4/Root 1 0 R>>\\nstartxref\\n163\\n%%EOF\\n"
)


def write_minimal_xlsx(path: str) -> None:
  try:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Draft"
    ws["A1"] = "Draft placeholder"
    wb.save(path)
    return
  except ImportError:
    pass
  content_types = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.worksheet+xml"/>'
      '</Types>'
  )
  rels = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
      '</Relationships>'
  )
  wb_rels = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
      '</Relationships>'
  )
  workbook = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
      '<sheets><sheet name="Draft" sheetId="1" r:id="rId1"/></sheets></workbook>'
  )
  sheet1 = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
      '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Draft</t></is></c></row></sheetData>'
      '</worksheet>'
  )
  with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
    zf.writestr("[Content_Types].xml", content_types)
    zf.writestr("_rels/.rels", rels)
    zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
    zf.writestr("xl/workbook.xml", workbook)
    zf.writestr("xl/worksheets/sheet1.xml", sheet1)


def write_minimal_docx(path: str) -> None:
  try:
    import docx
    doc = docx.Document()
    doc.add_paragraph("Draft placeholder")
    doc.save(path)
    return
  except ImportError:
    pass
  content_types = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
      '</Types>'
  )
  rels = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
      '</Relationships>'
  )
  doc_xml = (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
      '<w:body><w:p><w:r><w:t>Draft placeholder</w:t></w:r></w:p></w:body></w:document>'
  )
  with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
    zf.writestr("[Content_Types].xml", content_types)
    zf.writestr("_rels/.rels", rels)
    zf.writestr("word/document.xml", doc_xml)


def create_draft(path: str, fmt: str) -> str:
  ext = (posixpath.splitext(path)[1].lstrip(".") or fmt or "").lower()
  if ext == "json":
    with open(path, "w", encoding="utf-8") as f:
      f.write(json.dumps({{"_draft": {DRAFT_MARKER!r}}}) + "\\n")
    return "json"
  if ext in ("yaml", "yml"):
    with open(path, "w", encoding="utf-8") as f:
      f.write(f"_draft: {DRAFT_MARKER}\\n")
    return ext
  if ext == "csv":
    with open(path, "w", encoding="utf-8") as f:
      f.write(f"item,value\\n{DRAFT_MARKER},0\\n")
    return "csv"
  if ext in ("txt", "md"):
    with open(path, "w", encoding="utf-8") as f:
      f.write(f"# Draft Deliverable ({DRAFT_MARKER})\\n")
    return ext
  if ext == "py":
    with open(path, "w", encoding="utf-8") as f:
      f.write(f'"""Draft deliverable ({DRAFT_MARKER})."""\\n')
    return "py"
  if ext in ("html", "htm"):
    with open(path, "w", encoding="utf-8") as f:
      f.write(f"<!DOCTYPE html><html><body><p>{DRAFT_MARKER}</p></body></html>\\n")
    return ext
  if ext == "xml":
    with open(path, "w", encoding="utf-8") as f:
      f.write(f'<?xml version="1.0" encoding="UTF-8"?><root>{DRAFT_MARKER}</root>\\n')
    return "xml"
  if ext == "zip":
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED):
      pass
    return "zip"
  if ext in ("xlsx", "xlsm"):
    write_minimal_xlsx(path)
    return ext
  if ext == "docx":
    write_minimal_docx(path)
    return "docx"
  if ext == "pdf":
    with open(path, "wb") as f:
      f.write(MINIMAL_PDF)
    return "pdf"
  if ext == "ifc":
    with open(path, "w", encoding="utf-8") as f:
      f.write(
          "ISO-10303-21;\\nHEADER;\\n"
          "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');\\n"
          "FILE_NAME('draft.ifc','2026-01-01T00:00:00',(''),(''),'','','');\\n"
          "FILE_SCHEMA(('IFC4'));\\nENDSEC;\\nDATA;\\nENDSEC;\\nEND-ISO-10303-21;\\n"
      )
    return "ifc"
  with open(path, "wb") as f:
    pass
  return f"unknown({{ext or 'none'}})"


def main() -> None:
  with open(REQ_PATH, "r", encoding="utf-8") as f:
    req = json.load(f)
  report = {{"created": [], "kept": [], "skipped": [], "notes": []}}
  for item in req.get("deliverables") or []:
    raw_path = (item.get("path") or "").strip()
    resolved = item.get("resolved_path") or (
        raw_path if raw_path.startswith("/") else posixpath.join(WORKDIR, raw_path)
    )
    if ".." in resolved.split("/") or "\\\\" in resolved or "\\x00" in resolved:
      report["skipped"].append({{"path": resolved, "reason": "unsafe_path"}})
      continue
    if raw_path.endswith("/") or item.get("format") == "dir":
      os.makedirs(resolved, exist_ok=True)
      report["kept"].append({{"path": resolved, "reason": "directory"}})
      continue
    parent = posixpath.dirname(resolved)
    if parent:
      os.makedirs(parent, exist_ok=True)
    if os.path.exists(resolved) and os.path.getsize(resolved) > 0:
      report["kept"].append({{"path": resolved, "reason": "existing_nonempty"}})
      continue
    kind = create_draft(resolved, item.get("format") or "")
    report["created"].append({{"path": resolved, "format": kind}})
    if kind.startswith("unknown("):
      report["notes"].append(
          f"Created empty-but-valid placeholder for unknown format at {{resolved}} ({{kind}})"
      )
  print(json.dumps(report))


if __name__ == "__main__":
  main()
'''


def build_check_script(
    req_path: str,
    workdir: str,
    checks_dir: str,
    report_path: str,
) -> str:
  """Builds the pure-Python deliverable, spreadsheet, and constraint check runner.

  Args:
    req_path: Container path to `requirements.json`.
    workdir: Task container working directory.
    checks_dir: Container directory holding Worker-written per-constraint `.py` scripts.
    report_path: Container path where `checks_report.json` is written.

  Returns:
    Python source code to upload and execute in the task container.
  """
  return f'''#!/usr/bin/env python3
"""Pure-Python deliverable, spreadsheet, and hard-constraint check runner."""

import ast
import csv
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

REQ_PATH = {req_path!r}
WORKDIR = {workdir!r}
CHECKS_DIR = {checks_dir!r}
REPORT_PATH = {report_path!r}
DRAFT_MARKER_BYTES = {DRAFT_MARKER.encode("ascii")!r}

EXCEL_ERRORS = ("#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A", "#NUM!", "#NULL!")
IFC_VALIDATE_TIMEOUT = 90
IFC_GEOMETRY_TIMEOUT = 60
IFC_GEOMETRY_CODE = """
import json, sys
import ifcopenshell, ifcopenshell.geom
model = ifcopenshell.open(sys.argv[1])
settings = ifcopenshell.geom.settings()
total = 0
bad = dict()
for e in model.by_type("IfcElement"):
  if e.is_a("IfcFeatureElement") or e.is_a("IfcElementAssembly"):
    continue
  total += 1
  try:
    if not e.Representation:
      raise ValueError("no representation")
    ifcopenshell.geom.create_shape(settings, e)
  except Exception:
    bad[e.is_a()] = bad.get(e.is_a(), 0) + 1
print(json.dumps([total, bad, len(model.by_type("IfcProduct"))]))
"""
# Runs in its own process so a huge model cannot stall the whole check run.
IFC_VALIDATE_CODE = """
import json, re, sys
import ifcopenshell.validate as v
lg = v.json_logger()
v.validate(sys.argv[1], lg, express_rules=True)
groups = dict()
order = []
total = 0
for s in lg.statements:
  if str(s.get("level", "error")).lower() not in ("error", "critical"):
    continue
  total += 1
  m = re.search("=(Ifc[A-Za-z0-9]+)[(]", str(s.get("instance", "")))
  key = "%s %s.%s" % (s.get("type", "?"), m.group(1) if m else "?", s.get("attribute", "?"))
  if key not in groups:
    text = " ".join(str(s.get("message", "")).split())
    groups[key] = [0, re.sub("#[0-9]+", "#", text)[:200]]
    order.append(key)
  groups[key][0] += 1
print(json.dumps([total, [[k, groups[k][0], groups[k][1]] for k in order[:8]]]))
"""


def check_ifc_geometry(path: str, bucket: list) -> None:
  name = posixpath.basename(path)
  cid = f"geometry:{{name}}"
  expected = "every physical element has a valid 3D shape"
  try:
    proc = subprocess.run(
        [sys.executable, "-c", IFC_GEOMETRY_CODE, path],
        capture_output=True,
        text=True,
        timeout=IFC_GEOMETRY_TIMEOUT,
    )
  except subprocess.TimeoutExpired:
    add_item(bucket, cid, "UNCHECKED", path, expected, f"geometry check timed out ({{IFC_GEOMETRY_TIMEOUT}} s)")
    return
  try:
    total, bad, products = json.loads((proc.stdout or "").strip().splitlines()[-1])
  except (ValueError, IndexError, TypeError):
    add_item(bucket, cid, "UNCHECKED", path, expected, "geometry library unavailable", (proc.stderr or "")[-200:])
    return
  if total == 0:
    if products == 0:
      add_item(bucket, cid, "FAIL", path, expected, "the model has no elements", "The file holds no products: the deliverable was never built.")
    else:
      add_item(bucket, cid, "UNCHECKED", path, expected, "no physical elements to check")
    return
  missing = sum(bad.values())
  if missing:
    detail = ", ".join(f"{{k}} x{{n}}" for k, n in sorted(bad.items()))
    add_item(bucket, cid, "FAIL", path, expected, f"{{missing}} of {{total}} elements have no valid 3D shape", detail[:600])
  else:
    add_item(bucket, cid, "PASS", path, expected, f"{{total}} elements, all with geometry")


def validate_ifc(path: str, bucket: list) -> None:
  name = posixpath.basename(path)
  cid = f"schema:{{name}}"
  expected = "no schema/EXPRESS violations"
  try:
    proc = subprocess.run(
        [sys.executable, "-c", IFC_VALIDATE_CODE, path],
        capture_output=True,
        text=True,
        timeout=IFC_VALIDATE_TIMEOUT,
    )
  except subprocess.TimeoutExpired:
    add_item(bucket, cid, "UNCHECKED", path, expected, f"validation timed out ({{IFC_VALIDATE_TIMEOUT}} s)")
    return
  try:
    total, groups = json.loads((proc.stdout or "").strip().splitlines()[-1])
  except (ValueError, IndexError, TypeError):
    add_item(bucket, cid, "UNCHECKED", path, expected, "validator unavailable", (proc.stderr or "")[-200:])
    return
  if total == 0:
    add_item(bucket, cid, "PASS", path, expected, "0 violations")
    return
  detail = "; ".join(f"{{k}} x{{n}}: {{ex}}" for k, n, ex in groups)
  add_item(bucket, cid, "FAIL", path, expected, f"{{total}} violation(s)", detail[:1800])


def safe_id(cid: str) -> str:
  cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", (cid or "constraint").strip())
  return cleaned or "constraint"


def add_item(bucket: list, cid: str, status: str, file_path: str, expected: str, actual: str, detail: str = "", unit: str = "") -> None:
  bucket.append({{
      "id": cid,
      "status": status,
      "file": file_path,
      "expected": expected,
      "actual": actual,
      "unit": unit,
      "detail": detail,
  }})


def scan_xlsx_source(src, label: str, bucket: list) -> None:
  try:
    import openpyxl
  except ImportError as exc:
    add_item(bucket, f"xlsx_scan:{{label}}", "UNCHECKED", label, "valid spreadsheet", "openpyxl missing", f"ImportError: {{exc}}")
    return
  try:
    if isinstance(src, (bytes, bytearray)):
      wb_f = openpyxl.load_workbook(io.BytesIO(src), data_only=False, read_only=True)
      wb_v = openpyxl.load_workbook(io.BytesIO(src), data_only=True, read_only=True)
    else:
      wb_f = openpyxl.load_workbook(src, data_only=False, read_only=True)
      wb_v = openpyxl.load_workbook(src, data_only=True, read_only=True)
  except Exception as exc:
    add_item(bucket, f"xlsx_open:{{label}}", "FAIL", label, "valid openpyxl workbook", f"error: {{exc}}")
    return

  error_hits = []
  uncalc_hits = []
  try:
    for sname in wb_f.sheetnames:
      ws_f = wb_f[sname]
      ws_v = wb_v[sname] if sname in wb_v.sheetnames else None
      rows_v = ws_v.iter_rows(values_only=True) if ws_v else None
      for r_idx, row_f in enumerate(ws_f.iter_rows(values_only=True), 1):
        row_v = next(rows_v, ()) if rows_v is not None else ()
        for c_idx, val_f in enumerate(row_f, 1):
          val_v = row_v[c_idx - 1] if c_idx - 1 < len(row_v) else None
          coord = f"{{sname}}!R{{r_idx}}C{{c_idx}}"
          for v in (val_f, val_v):
            if isinstance(v, str) and any(err in v for err in EXCEL_ERRORS):
              error_hits.append(f"{{coord}}={{v[:60]}}")
          if isinstance(val_f, str) and val_f.startswith("=") and val_v is None:
            uncalc_hits.append(f"{{coord}} ({{val_f[:50]}})")
  finally:
    wb_f.close()
    wb_v.close()

  if error_hits:
    add_item(
        bucket,
        f"xlsx_errors:{{label}}",
        "FAIL",
        label,
        "no #REF!/#VALUE!/#DIV/0!/#NAME? errors",
        f"{{len(error_hits)}} error cell(s)",
        "; ".join(error_hits[:10]),
    )
  else:
    add_item(bucket, f"xlsx_errors:{{label}}", "PASS", label, "no spreadsheet errors", "0 errors")

  if uncalc_hits:
    add_item(
        bucket,
        f"xlsx_cached_values:{{label}}",
        "FAIL",
        label,
        "all formula cells have cached/evaluated values",
        f"{{len(uncalc_hits)}} formula cell(s) have None cached value",
        "; ".join(uncalc_hits[:10]),
    )
  else:
    add_item(bucket, f"xlsx_cached_values:{{label}}", "PASS", label, "formulas evaluated", "ok")


def check_library_open(path: str, ext: str, struct_bucket: list, xlsx_bucket: list) -> None:
  cid = f"open:{{posixpath.basename(path)}}"
  if ext == "zip":
    try:
      with zipfile.ZipFile(path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
          add_item(struct_bucket, cid, "FAIL", path, "valid zip archive", f"corrupt member: {{bad}}")
          return
        names = zf.namelist()
        if not names:
          add_item(struct_bucket, cid, "FAIL", path, "non-empty zip archive", "0 entries in zip")
          return
        add_item(struct_bucket, cid, "PASS", path, "valid zip archive", f"{{len(names)}} entries")
        for name in names:
          lower = name.lower()
          if lower.endswith((".xlsx", ".xlsm")):
            scan_xlsx_source(zf.read(name), f"{{path}}::{{name}}", xlsx_bucket)
          elif lower.endswith(".json"):
            try:
              json.loads(zf.read(name).decode("utf-8"))
            except Exception as exc:
              add_item(struct_bucket, f"zip_json:{{name}}", "FAIL", f"{{path}}::{{name}}", "valid JSON", f"error: {{exc}}")
          elif lower.endswith(".py"):
            try:
              ast.parse(zf.read(name).decode("utf-8"))
            except Exception as exc:
              add_item(struct_bucket, f"zip_py:{{name}}", "FAIL", f"{{path}}::{{name}}", "valid Python syntax", f"error: {{exc}}")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid zip archive", f"error: {{exc}}")
    return

  if ext in ("xlsx", "xlsm"):
    try:
      import openpyxl  # noqa: F401
    except ImportError as exc:
      add_item(struct_bucket, cid, "UNCHECKED", path, "valid xlsx", "openpyxl missing", f"ImportError: {{exc}}")
      return
    try:
      wb = openpyxl.load_workbook(path, read_only=True)
      sheets = wb.sheetnames
      wb.close()
      add_item(struct_bucket, cid, "PASS", path, "valid xlsx", f"{{len(sheets)}} sheet(s)")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid xlsx", f"error: {{exc}}")
      return
    scan_xlsx_source(path, path, xlsx_bucket)
    return

  if ext == "docx":
    try:
      import docx
    except ImportError as exc:
      add_item(struct_bucket, cid, "UNCHECKED", path, "valid docx", "python-docx missing", f"ImportError: {{exc}}")
      return
    try:
      d = docx.Document(path)
      add_item(struct_bucket, cid, "PASS", path, "valid docx", f"{{len(d.paragraphs)}} paragraph(s)")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid docx", f"error: {{exc}}")
    return

  if ext == "pdf":
    try:
      import pymupdf
      doc = pymupdf.open(path)
      pages = len(doc)
      doc.close()
      add_item(struct_bucket, cid, "PASS", path, "valid pdf", f"{{pages}} page(s)")
      return
    except ImportError:
      pass
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid pdf", f"error: {{exc}}")
      return
    try:
      import pypdf
      reader = pypdf.PdfReader(path)
      add_item(struct_bucket, cid, "PASS", path, "valid pdf", f"{{len(reader.pages)}} page(s)")
    except ImportError as exc:
      add_item(struct_bucket, cid, "UNCHECKED", path, "valid pdf", "pymupdf/pypdf missing", f"ImportError: {{exc}}")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid pdf", f"error: {{exc}}")
    return

  if ext == "ifc":
    try:
      import ifcopenshell
    except ImportError as exc:
      add_item(struct_bucket, cid, "UNCHECKED", path, "valid IFC", "ifcopenshell missing", f"ImportError: {{exc}}")
      return
    try:
      model = ifcopenshell.open(path)
      add_item(struct_bucket, cid, "PASS", path, "valid IFC", f"schema={{model.schema}}")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid IFC", f"error: {{exc}}")
      return
    validate_ifc(path, struct_bucket)
    check_ifc_geometry(path, struct_bucket)
    return

  if ext == "json":
    try:
      with open(path, "r", encoding="utf-8") as f:
        json.load(f)
      add_item(struct_bucket, cid, "PASS", path, "valid JSON", "ok")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid JSON", f"error: {{exc}}")
    return

  if ext == "py":
    try:
      with open(path, "r", encoding="utf-8") as f:
        ast.parse(f.read(), filename=path)
      add_item(struct_bucket, cid, "PASS", path, "valid Python syntax", "ok")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid Python syntax", f"error: {{exc}}")
    return

  if ext in ("yaml", "yml"):
    try:
      import yaml
    except ImportError as exc:
      add_item(struct_bucket, cid, "UNCHECKED", path, "valid YAML", "pyyaml missing", f"ImportError: {{exc}}")
      return
    try:
      with open(path, "r", encoding="utf-8") as f:
        yaml.safe_load(f)
      add_item(struct_bucket, cid, "PASS", path, "valid YAML", "ok")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid YAML", f"error: {{exc}}")
    return

  if ext == "xml":
    try:
      ET.parse(path)
      add_item(struct_bucket, cid, "PASS", path, "valid XML", "ok")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid XML", f"error: {{exc}}")
    return

  if ext == "csv":
    try:
      with open(path, "r", encoding="utf-8") as f:
        rows = list(csv.reader(f))
      if not rows:
        add_item(struct_bucket, cid, "FAIL", path, "non-empty CSV", "0 rows")
      else:
        add_item(struct_bucket, cid, "PASS", path, "valid CSV", f"{{len(rows)}} row(s)")
    except Exception as exc:
      add_item(struct_bucket, cid, "FAIL", path, "valid CSV", f"error: {{exc}}")
    return

  try:
    with open(path, "r", encoding="utf-8") as f:
      text = f.read()
    add_item(struct_bucket, cid, "PASS", path, "readable text", f"{{len(text)}} chars")
  except Exception:
    add_item(struct_bucket, cid, "UNCHECKED", path, f"valid {{ext or 'file'}}", "no parser for extension")


def run_constraint_script(hc: dict) -> dict:
  cid = str(hc.get("id") or "HC")
  unit = str(hc.get("unit") or "")
  expected = f"{{hc.get('limit_type', 'eq')}} {{hc.get('value')}} {{unit}}".strip()
  script = posixpath.join(CHECKS_DIR, f"{{safe_id(cid)}}.py")
  if not os.path.isfile(script):
    return {{
        "id": cid,
        "status": "UNCHECKED",
        "file": script,
        "expected": expected,
        "actual": "missing check script",
        "unit": unit,
        "detail": f"Worker did not write {{script}}",
    }}
  try:
    proc = subprocess.run(
        [sys.executable, script],
        cwd=WORKDIR if os.path.isdir(WORKDIR) else None,
        capture_output=True,
        text=True,
        timeout=30,
    )
  except subprocess.TimeoutExpired:
    return {{
        "id": cid,
        "status": "UNCHECKED",
        "file": script,
        "expected": expected,
        "actual": "timeout (30s)",
        "unit": unit,
        "detail": "Check script timed out",
    }}
  except Exception as exc:
    return {{
        "id": cid,
        "status": "UNCHECKED",
        "file": script,
        "expected": expected,
        "actual": f"runner error: {{exc}}",
        "unit": unit,
        "detail": str(exc),
    }}

  stderr = (proc.stderr or "").strip()
  stdout = (proc.stdout or "").strip()
  if "ModuleNotFoundError" in stderr or "ImportError" in stderr:
    return {{
        "id": cid,
        "status": "UNCHECKED",
        "file": script,
        "expected": expected,
        "actual": "missing library",
        "unit": unit,
        "detail": stderr[-300:],
    }}

  parsed = None
  for line in reversed(stdout.splitlines()):
    line = line.strip()
    if line.startswith("{{") and line.endswith("}}"):
      try:
        parsed = json.loads(line)
        break
      except ValueError:
        pass

  if not isinstance(parsed, dict) or parsed.get("status") not in ("PASS", "FAIL", "UNCHECKED"):
    if proc.returncode != 0:
      return {{
          "id": cid,
          "status": "FAIL",
          "file": script,
          "expected": expected,
          "actual": f"exit_code={{proc.returncode}}",
          "unit": unit,
          "detail": (stderr or stdout)[-300:] or "non-zero exit without JSON",
      }}
    return {{
        "id": cid,
        "status": "UNCHECKED",
        "file": script,
        "expected": expected,
        "actual": "invalid check output",
        "unit": unit,
        "detail": (stdout or stderr)[-300:] or "missing JSON output",
    }}

  status = parsed["status"]
  if proc.returncode != 0 and status == "PASS":
    status = "FAIL"
  return {{
      "id": cid,
      "status": status,
      "file": str(parsed.get("file") or script),
      "expected": str(parsed.get("expected") or expected),
      "actual": str(parsed.get("actual") or ""),
      "unit": str(parsed.get("unit") or unit),
      "detail": str(parsed.get("detail") or ""),
  }}


def main() -> None:
  with open(REQ_PATH, "r", encoding="utf-8") as f:
    req = json.load(f)

  structural = []
  spreadsheet = []
  constraints = []

  for item in req.get("deliverables") or []:
    raw_path = (item.get("path") or "").strip()
    resolved = item.get("resolved_path") or (
        raw_path if raw_path.startswith("/") else posixpath.join(WORKDIR, raw_path)
    )
    required = bool(item.get("required", True))
    if ".." in resolved.split("/") or "\\\\" in resolved or "\\x00" in resolved:
      add_item(structural, f"path:{{raw_path}}", "FAIL", resolved, "safe path", "unsafe traversal")
      continue
    is_dir = raw_path.endswith("/") or item.get("format") == "dir"
    if is_dir:
      if not os.path.isdir(resolved):
        add_item(structural, f"dir:{{raw_path}}", "FAIL" if required else "UNCHECKED", resolved, "existing directory", "missing")
      else:
        entries = [
            posixpath.join(root, fn)
            for root, _, files in os.walk(resolved)
            for fn in files
        ]
        if not entries and required:
          add_item(structural, f"dir:{{raw_path}}", "FAIL", resolved, "non-empty directory", "0 files")
        else:
          add_item(structural, f"dir:{{raw_path}}", "PASS", resolved, "non-empty directory", f"{{len(entries)}} file(s)")
      continue

    if not os.path.isfile(resolved):
      add_item(structural, f"exists:{{posixpath.basename(resolved)}}", "FAIL" if required else "UNCHECKED", resolved, "existing file", "missing")
      continue
    size = os.path.getsize(resolved)
    if size <= 0:
      add_item(structural, f"nonempty:{{posixpath.basename(resolved)}}", "FAIL", resolved, "size > 0", "0 bytes")
      continue

    ext = posixpath.splitext(resolved)[1].lstrip(".").lower()
    exp_fmt = (item.get("format") or "").lower().lstrip(".")
    if exp_fmt and exp_fmt not in ("unknown", "dir", "file", "text") and ext != exp_fmt:
      add_item(structural, f"ext:{{posixpath.basename(resolved)}}", "FAIL", resolved, f".{{exp_fmt}}", f".{{ext or 'none'}}")
    else:
      add_item(structural, f"exists:{{posixpath.basename(resolved)}}", "PASS", resolved, "non-empty matching extension", f"{{size}} bytes")
    try:
      with open(resolved, "rb") as df:
        if DRAFT_MARKER_BYTES in df.read():
          add_item(structural, f"placeholder:{{posixpath.basename(resolved)}}", "FAIL", resolved, "real deliverable content", "still placeholder")
    except OSError:
      pass
    check_library_open(resolved, ext, structural, spreadsheet)

  for hc in req.get("hard_constraints") or []:
    constraints.append(run_constraint_script(hc))

  all_items = structural + spreadsheet + constraints
  summary = {{
      "pass": sum(1 for x in all_items if x["status"] == "PASS"),
      "fail": sum(1 for x in all_items if x["status"] == "FAIL"),
      "unchecked": sum(1 for x in all_items if x["status"] == "UNCHECKED"),
      "total": len(all_items),
  }}
  failures = [x for x in all_items if x["status"] == "FAIL"]
  report = {{
      "summary": summary,
      "structural_checks": structural,
      "spreadsheet_checks": spreadsheet,
      "constraint_checks": constraints,
      "failures": failures,
  }}
  os.makedirs(posixpath.dirname(REPORT_PATH), exist_ok=True)
  with open(REPORT_PATH, "w", encoding="utf-8") as f:
    json.dump(report, f, indent=2)
  print(json.dumps(summary))


if __name__ == "__main__":
  main()
'''


def build_snapshot_script(
    req_path: str, workdir: str, best_dir: str, mode: str = "save"
) -> str:
  """Builds a Python script to save or restore deliverable files only, with a size cap.

  Args:
    req_path: Container path to `requirements.json`.
    workdir: Task container working directory.
    best_dir: Container directory holding the `best_so_far` snapshot.
    mode: `"save"` to copy deliverables into `best_dir`, `"restore"` to copy them back.

  Returns:
    Python source code to execute inside the task container.
  """
  return f'''#!/usr/bin/env python3
"""Saves or restores only deliverable paths under a strict size cap."""

import json
import os
import posixpath
import shutil

REQ_PATH = {req_path!r}
WORKDIR = {workdir!r}
BEST_DIR = {best_dir!r}
MODE = {mode!r}
MAX_FILE = {MAX_BEST_FILE_BYTES}
MAX_TOTAL = {MAX_BEST_TOTAL_BYTES}


def deliverables(req: dict) -> list:
  out = []
  for item in req.get("deliverables") or []:
    raw = (item.get("path") or "").strip()
    if not raw:
      continue
    res = item.get("resolved_path") or (
        raw if raw.startswith("/") else posixpath.join(WORKDIR, raw)
    )
    if ".." in res.split("/") or "\\\\" in res:
      continue
    out.append((res, raw.endswith("/") or item.get("format") == "dir"))
  return out


def save_best(req: dict) -> dict:
  staging = BEST_DIR + ".staging"
  shutil.rmtree(staging, ignore_errors=True)
  os.makedirs(staging, exist_ok=True)
  manifest = []
  total = 0
  skipped = []
  for idx, (path, is_dir) in enumerate(deliverables(req)):
    if is_dir and os.path.isdir(path):
      for root, _, files in os.walk(path):
        for fn in files:
          src = posixpath.join(root, fn)
          if os.path.islink(src):
            continue
          sz = os.path.getsize(src)
          if sz > MAX_FILE or total + sz > MAX_TOTAL:
            skipped.append(src)
            continue
          rel = posixpath.relpath(src, path)
          dst = posixpath.join(staging, f"d{{idx}}", rel)
          os.makedirs(posixpath.dirname(dst), exist_ok=True)
          shutil.copy2(src, dst)
          manifest.append({{"src": src, "snap": dst}})
          total += sz
    elif os.path.isfile(path) and not os.path.islink(path):
      sz = os.path.getsize(path)
      if sz > MAX_FILE or total + sz > MAX_TOTAL:
        skipped.append(path)
        continue
      dst = posixpath.join(staging, f"f{{idx}}_{{posixpath.basename(path)}}")
      os.makedirs(posixpath.dirname(dst), exist_ok=True)
      shutil.copy2(path, dst)
      manifest.append({{"src": path, "snap": dst}})
      total += sz
  with open(posixpath.join(staging, "manifest.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f)
  shutil.rmtree(BEST_DIR, ignore_errors=True)
  os.rename(staging, BEST_DIR)
  # Fix manifest paths after rename
  fixed = []
  for item in manifest:
    snap = BEST_DIR + item["snap"][len(staging):]
    fixed.append({{"src": item["src"], "snap": snap}})
  with open(posixpath.join(BEST_DIR, "manifest.json"), "w", encoding="utf-8") as f:
    json.dump(fixed, f)
  return {{"mode": "save", "files": len(fixed), "bytes": total, "skipped": skipped}}


def restore_best() -> dict:
  mpath = posixpath.join(BEST_DIR, "manifest.json")
  if not os.path.isfile(mpath):
    return {{"mode": "restore", "restored": 0, "error": "no snapshot"}}
  with open(mpath, "r", encoding="utf-8") as f:
    manifest = json.load(f)
  restored = 0
  for item in manifest:
    src, snap = item["src"], item["snap"]
    if os.path.isfile(snap):
      os.makedirs(posixpath.dirname(src), exist_ok=True)
      shutil.copy2(snap, src)
      restored += 1
  return {{"mode": "restore", "restored": restored}}


def main() -> None:
  with open(REQ_PATH, "r", encoding="utf-8") as f:
    req = json.load(f)
  res = save_best(req) if MODE == "save" else restore_best()
  print(json.dumps(res))


if __name__ == "__main__":
  main()
'''
