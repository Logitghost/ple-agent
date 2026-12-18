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

"""Structured requirements extraction, unit normalization, and validation."""

from __future__ import annotations

import json
import posixpath
import re
from typing import Any

# Unit -> (base_unit, scale_factor, offset) such that base = value * scale + offset
UNIT_CONVERSIONS: dict[str, tuple[str, float, float]] = {
    # Length -> m
    "m": ("m", 1.0, 0.0),
    "meter": ("m", 1.0, 0.0),
    "meters": ("m", 1.0, 0.0),
    "mm": ("m", 1e-3, 0.0),
    "cm": ("m", 1e-2, 0.0),
    "km": ("m", 1e3, 0.0),
    "in": ("m", 0.0254, 0.0),
    "inch": ("m", 0.0254, 0.0),
    "inches": ("m", 0.0254, 0.0),
    "ft": ("m", 0.3048, 0.0),
    "feet": ("m", 0.3048, 0.0),
    # Area -> m^2
    "m2": ("m^2", 1.0, 0.0),
    "m^2": ("m^2", 1.0, 0.0),
    "sqm": ("m^2", 1.0, 0.0),
    "mm2": ("m^2", 1e-6, 0.0),
    "mm^2": ("m^2", 1e-6, 0.0),
    "ft2": ("m^2", 0.09290304, 0.0),
    "ft^2": ("m^2", 0.09290304, 0.0),
    "sf": ("m^2", 0.09290304, 0.0),
    "sqft": ("m^2", 0.09290304, 0.0),
    # Power -> W
    "w": ("W", 1.0, 0.0),
    "kw": ("W", 1e3, 0.0),
    "mw": ("W", 1e6, 0.0),
    "btu/h": ("W", 0.29307107, 0.0),
    "btuh": ("W", 0.29307107, 0.0),
    # Force -> N
    "n": ("N", 1.0, 0.0),
    "kn": ("N", 1e3, 0.0),
    "lbf": ("N", 4.4482216152605, 0.0),
    "lb": ("N", 4.4482216152605, 0.0),
    "kip": ("N", 4448.2216152605, 0.0),
    "kips": ("N", 4448.2216152605, 0.0),
    # Line load / shear -> N/m
    "n/m": ("N/m", 1.0, 0.0),
    "kn/m": ("N/m", 1e3, 0.0),
    "plf": ("N/m", 14.59390293720636, 0.0),
    "klf": ("N/m", 14593.90293720636, 0.0),
    # Pressure / stress -> Pa
    "pa": ("Pa", 1.0, 0.0),
    "kpa": ("Pa", 1e3, 0.0),
    "mpa": ("Pa", 1e6, 0.0),
    "psi": ("Pa", 6894.757293168361, 0.0),
    "psf": ("Pa", 47.88025898033584, 0.0),
    "ksf": ("Pa", 47880.25898033584, 0.0),
    # Energy -> J
    "j": ("J", 1.0, 0.0),
    "kj": ("J", 1e3, 0.0),
    "kwh": ("J", 3.6e6, 0.0),
    # Mass -> kg
    "kg": ("kg", 1.0, 0.0),
    "g": ("kg", 1e-3, 0.0),
    "lb_m": ("kg", 0.45359237, 0.0),
    # Temperature -> K
    "k": ("K", 1.0, 0.0),
    "c": ("K", 1.0, 273.15),
    "degc": ("K", 1.0, 273.15),
    "f": ("K", 5.0 / 9.0, 273.15 - 32.0 * 5.0 / 9.0),
    "degf": ("K", 5.0 / 9.0, 273.15 - 32.0 * 5.0 / 9.0),
    # Time -> s
    "s": ("s", 1.0, 0.0),
    "sec": ("s", 1.0, 0.0),
    "min": ("s", 60.0, 0.0),
    "h": ("s", 3600.0, 0.0),
    "hr": ("s", 3600.0, 0.0),
    # Dimensionless / ratio / percentage
    "%": ("ratio", 0.01, 0.0),
    "percent": ("ratio", 0.01, 0.0),
    "ratio": ("ratio", 1.0, 0.0),
}

VALID_LIMIT_TYPES = frozenset({"min", "max", "eq", "range"})


def default_requirements(reason: str = "") -> dict[str, Any]:
  """Returns an empty valid requirements register dictionary."""
  unknowns = [reason] if reason else []
  return {
      "deliverables": [],
      "hard_constraints": [],
      "objective": {"description": "", "direction": "max"},
      "discipline_groups": [],
      "assumptions": [],
      "unknowns": unknowns,
  }


def extract_json_object(raw: str) -> dict[str, Any]:
  """Parses a JSON object from `raw`, stripping markdown code fences if any.

  Args:
    raw: Model response text expected to contain a JSON object.

  Returns:
    Parsed JSON dictionary.

  Raises:
    ValueError: If `raw` does not contain a valid JSON object.
  """
  text = (raw or "").strip()
  if text.startswith("```"):
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
  try:
    data = json.loads(text)
  except ValueError:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
      raise ValueError("no JSON object found in response") from None
    data = json.loads(text[start : end + 1])
  if not isinstance(data, dict):
    raise ValueError(f"expected JSON object, got {type(data).__name__}")
  return data


def _to_float(val: Any) -> float | None:
  """Converts numeric values (int/float/numeric string) to float if finite."""
  if isinstance(val, bool) or val is None:
    return None
  if isinstance(val, (int, float)):
    return float(val)
  if isinstance(val, str):
    cleaned = val.strip().replace(",", "")
    try:
      return float(cleaned)
    except ValueError:
      return None
  return None


def normalize_unit(value: Any, unit: str) -> tuple[Any, str]:
  """Normalizes `value` from `unit` to a canonical base unit when known.

  Preserves the original unit string separately; returns `(value, unit)`
  unchanged when `unit` is unknown or `value` is non-numeric.

  Args:
    value: Numeric value or `[min, max]` range pair.
    unit: Original unit string.

  Returns:
    Tuple `(normalized_value, normalized_unit)`.
  """
  raw_unit = (unit or "").strip()
  key = raw_unit.lower().replace("°", "deg").replace(" ", "")
  spec = UNIT_CONVERSIONS.get(key)
  if not spec:
    return value, raw_unit
  base_unit, scale, offset = spec
  if isinstance(value, (list, tuple)) and len(value) == 2:
    lo, hi = _to_float(value[0]), _to_float(value[1])
    if lo is not None and hi is not None:
      return [round(lo * scale + offset, 9), round(hi * scale + offset, 9)], base_unit
    return value, raw_unit
  num = _to_float(value)
  if num is None:
    return value, raw_unit
  return round(num * scale + offset, 9), base_unit


def is_safe_path(path: str) -> bool:
  """Returns True if `path` is non-empty and free of `..` traversal/NUL."""
  if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
    return False
  parts = path.split("/")
  return ".." not in parts


def resolve_deliverable_path(path: str, workdir: str) -> str:
  """Resolves `path` against `workdir` while preserving exact case/spelling."""
  p = path.strip()
  if p.startswith("/"):
    return posixpath.normpath(p)
  return posixpath.normpath(posixpath.join(workdir or "/", p))


def _str_list(val: Any) -> list[str]:
  """Coerces a list-like field to a list of non-empty strings."""
  if not isinstance(val, list):
    return []
  return [str(x).strip() for x in val if x is not None and str(x).strip()]


def _stricter_value(
    limit_type: str, a: float, b: float
) -> float:
  """Chooses the stricter numerical limit between `a` and `b`."""
  if limit_type == "min":
    return max(a, b)
  if limit_type == "max":
    return min(a, b)
  return a


def normalize_requirements(
    raw: dict[str, Any], workdir: str = "/"
) -> dict[str, Any]:
  """Validates and normalizes a raw `requirements.json` dictionary.

  Ensures required keys exist, preserves original deliverable spelling/case,
  normalizes known units while preserving original `unit`, and resolves
  duplicate constraint IDs conservatively (stricter reading + logged unknown).

  Args:
    raw: Parsed JSON dictionary from the extractor model.
    workdir: Task container working directory for resolving relative paths.

  Returns:
    Normalized requirements register dictionary.
  """
  out = default_requirements()
  out["assumptions"] = _str_list(raw.get("assumptions"))
  out["unknowns"] = _str_list(raw.get("unknowns"))
  out["discipline_groups"] = _str_list(raw.get("discipline_groups"))

  # Deliverables: preserve exact spelling/case; reject traversal; deduplicate.
  seen_paths: set[str] = set()
  for item in raw.get("deliverables") or []:
    if not isinstance(item, dict):
      continue
    path = str(item.get("path") or "").strip()
    if not path:
      continue
    if not is_safe_path(path):
      out["unknowns"].append(f"Rejected unsafe deliverable path: {path!r}")
      continue
    resolved = resolve_deliverable_path(path, workdir)
    if resolved in seen_paths:
      continue
    seen_paths.add(resolved)
    fmt = str(item.get("format") or "").strip().lower().lstrip(".")
    if not fmt and "." in posixpath.basename(resolved):
      fmt = posixpath.basename(resolved).rsplit(".", 1)[-1].lower()
    out["deliverables"].append({
        "path": path,
        "resolved_path": resolved,
        "format": fmt or "unknown",
        "required": bool(item.get("required", True)),
    })

  # Objective
  obj = raw.get("objective")
  if isinstance(obj, dict):
    direction = str(obj.get("direction") or "max").strip().lower()
    if direction not in ("min", "max"):
      direction = "max"
    out["objective"] = {
        "description": str(obj.get("description") or "").strip(),
        "direction": direction,
    }

  # Hard constraints: preserve original unit, add normalized unit/value, keep stricter on duplicate ID.
  by_id: dict[str, dict[str, Any]] = {}
  order: list[str] = []
  for idx, hc in enumerate(raw.get("hard_constraints") or [], 1):
    if not isinstance(hc, dict):
      continue
    cid = str(hc.get("id") or f"HC-{idx}").strip()
    desc = str(hc.get("description") or "").strip()
    limit_type = str(hc.get("limit_type") or "eq").strip().lower()
    if limit_type not in VALID_LIMIT_TYPES:
      out["unknowns"].append(
          f"Constraint {cid} had unknown limit_type {limit_type!r}; treated as 'eq'."
      )
      limit_type = "eq"
    unit = str(hc.get("unit") or "").strip()
    value = hc.get("value")
    norm_value, norm_unit = normalize_unit(value, unit)
    source = str(hc.get("source") or "").strip()
    discipline = str(hc.get("discipline") or "").strip()
    entry = {
        "id": cid,
        "description": desc,
        "value": value,
        "unit": unit,
        "norm_value": norm_value,
        "norm_unit": norm_unit,
        "limit_type": limit_type,
        "source": source,
        **({"discipline": discipline} if discipline else {}),
    }
    if cid in by_id:
      prev = by_id[cid]
      out["unknowns"].append(
          f"Duplicate constraint id {cid!r}: kept stricter/task-preferred reading."
      )
      prev_is_task = "task" in prev.get("source", "").lower()
      curr_is_task = "task" in source.lower()
      if curr_is_task and not prev_is_task:
        by_id[cid] = entry
      elif prev_is_task and not curr_is_task:
        pass
      elif (
          prev["limit_type"] == limit_type
          and prev["norm_unit"] == norm_unit
          and isinstance(prev["norm_value"], (int, float))
          and isinstance(norm_value, (int, float))
      ):
        stricter = _stricter_value(limit_type, prev["norm_value"], norm_value)
        if stricter == norm_value:
          by_id[cid] = entry
    else:
      by_id[cid] = entry
      order.append(cid)

  out["hard_constraints"] = [by_id[cid] for cid in order]
  return out
