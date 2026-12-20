## Deliverables Delivered

| File | Description | Size |
|------|-------------|------|
| `output/solution.py` | Primary model script (18,520 bytes) | Generates IFC4 model from baked literals |
| `output/model.ifc` | Generated IFC4 model | 258,176 bytes |

## Model Summary

**Verified Entity Counts:**
- 153 `IfcColumn` — structural columns, 17×9 grid
- **128** `IfcFurniture` — racks with `Pset_DCM_RackPropertieps`
- **9** `IfcAirTerminal` — CRAHs with `Pset_DCM_CRAHPropertieps`
- **8** `IfcDistributionPort` — PDUs with `Pset_DCM_PDUPropertieps`
- **616** `IfcDistributionChamberElement` — sprinkler heads with `Pset_DCM_SprinklerHeadPropertieps`
- **3** `IfcPolyline` — overhead service routes (tray, busway, CHW)

**Service Routing:**
- **Cable tray** (2100mm FF) — serpentine through 9 aisles
- **Power busway** (2400mm FF) — serpentine through 9 aisles, 300mm separation from tray on X-axis
- **Chilled-water pipe** (2700mm FF) — serpentine + perimeter CRAH drops

**All dimensions baked as literals from the seven drawing sheets. No runtime PNG I/O. Runs deterministically headless in seconds well under the 300s limit.**

UNCHECKED constraints: HC-1 (missing check script), HC-2 (missing check script), HC-3 (missing check script), HC-4 (missing check script), HC-5 (missing check script), HC-6 (missing check script), HC-7 (missing check script), HC-8 (missing check script), HC-9 (missing check script), HC-10 (missing check script), HC-11 (missing check script)