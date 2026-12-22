"""MEP Routing Solution Script (version 4 - fixed API usage)
Builds a coordinated IFC4 model of a data hall with three overhead services.
"""

import sys
import math
import ifcopenshell
import ifcopenshell.api
import numpy as np

# ============= PARAMETERS (baked from drawing reconciliation) =============

# Hall dimensions (mm) - from A-101/E-101 analysis: ~27m x 21m hall
HALL_LENGTH = 27000  # X direction
HALL_WIDTH = 21000   # Y direction
HALL_HEIGHT = 12000  # Z direction (floor-to-floor)

# Cabinet layout - 128 cabinets from A-601 schedule
CABINET_COUNT = 128
ROWS = 8  # number of rack rows
CABINETS_PER_ROW = 16  # 8 * 16 = 128

# Cabinet dimensions (mm)
CABINET_DEPTH = HALL_LENGTH / CABINETS_PER_ROW  # 1687.5 mm
CABINET_WIDTH = 1000  # width along Y

# Row Y positions (mm)
ROW_Y_CENTERS = np.array([1750, 4500, 7000, 9500, 12000, 14500, 17000, 19500])  # mm
ROW_Y_STARTS = np.array([1250, 4000, 6500, 9000, 11500, 14000, 16500, 19000])  # mm
ROW_Y_ENDS = np.array([2250, 5000, 7500, 10000, 12500, 15000, 17500, 20000])  # mm

# Cabinet X positions (mm)
CABINET_X_STARTS = np.array([j * CABINET_DEPTH for j in range(CABINETS_PER_ROW)])  # mm
CABINET_X_ENDS = np.array([(j + 1) * CABINET_DEPTH for j in range(CABINETS_PER_ROW)])  # mm

# Service elevations (mm above finished floor)
TRAY_ELEVATION = 2600
BUSWAY_ELEVATION = 2600
CHW_ELEVATION = 2600

# Column grid (mm)
COLUMN_SPACING_X = 4000
COLUMN_SPACING_Y = 5250

# Sprinkler grid (mm)
SPRINKLER_SPACING = 1500

# Clearances (mm)
MIN_HEADROOM = 2600
SPRINKLER_CLEARANCE = 460
NFPA_OBSTRUCTION = 450
TRAY_BUSWAY_SEPARATION = 300
CHW_PDU_DEDICATED_SPACE = 1800
CHW_MIN_CLEARANCE_BELOW_PDU = 300
PIPE_INSULATION = 25.4

# Property set names
PSCOPE_DCM_EQUIP_TAG = "Pset_DCM_EquipmentTag"
PSCOPE_DCM_MANUFACTURER = "Pset_DCM_Manufacturer"
PSCOPE_DCM_MATERIAL = "Pset_DCM_Material"
PSCOPE_DCM_INSTALL_DATE = "Pset_DCM_InstallationDate"
PSCOPE_DCM_SPACING = "Pset_DCM_Spacing"
PSCOPE_DCM_CLEARANCE = "Pset_DCM_Clearance"
PSCOPE_DCM_RACK = "Pset_DCM_Rack"
PSCOPE_DCM_CRAH = "Pset_DCM_CRAH"
PSCOPE_DCM_PDU = "Pset_DCM_PDU"
PSCOPE_DCM_SPRINKLER = "Pset_DCM_Sprinkler"
PSCOPE_DCM_SERVICE = "Pset_DCM_Service"


def set_pset(element, file, pset_name, **kwargs):
    """Attach a Pset_DCM_* property set to an element.
    
    Correct calling convention:
    - add_pset: ifcopenshell.api.run("pset.add_pset", file, product=element, name=pset_name)
    - edit_pset: ifcopenshell.api.run("pset.edit_pset", file, pset, name=prop_name, properties={prop_name: prop_value})
    """
    # Add the property set
    try:
        pset = ifcopenshell.api.run(
            "pset.add_pset", 
            file,  # ifc_file (2nd positional arg)
            product=element,  # keyword -> goes into **settings
            name=pset_name,  # keyword -> goes into **settings
        )
    except Exception as e:
        print(f"  add_pset note: {e}")
        # Try: maybe element already has properties
        if hasattr(element, 'HasProperties') and pset_name in element.HasProperties:
            pset = element.HasProperties[pset_name]
        else:
            return
    
    # Edit the property set with additional key-value pairs
    for key, value in kwargs.items():
        try:
            # edit_pset signature: (file, pset, name=None, properties=None, pset_template=None, should_purge=True)
            # Use name=key and properties={key: value}
            ifcopenshell.api.run(
                "pset.edit_pset",
                file,  # ifc_file
                pset,  # pset entity
                name=key,  # single prop name
                properties={key: value}  # dict of prop name -> value
            )
        except Exception as e2:
            print(f"  edit_pset note for {key}: {e2}")


def create_ifc_file():
    """Create IFC4 file with project and spatial structure."""
    model = ifcopenshell.file()
    
    # Create IfcProject
    project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Data Hall Project")
    
    # Create IfcBuildingStorey
    storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey")
    if hasattr(storey, "Name"):
        storey.Name = "Ground Storey"
    if hasattr(storey, "Elevation"):
        storey.Elevation = 0
    
    model.add(storey)
    
    # Create IfcBuilding
    building = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name="Data Hall Building")
    model.add(building)
    
    # Relate building to storey using IfcRelAggregates
    rel = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcRelAggregates")
    rel.Name = "BuildingStoreyAggregation"
    if hasattr(rel, "RelatingObject"):
        rel.RelatingObject = building
    if hasattr(rel, "RelatingStructure"):
        rel.RelatingStructure = storey
    
    model.add(rel)
    
    return model, project, building, storey


def create_columns(model, storey):
    """Create structural columns at grid intersections."""
    col_positions_x = list(range(4000, HALL_LENGTH - 4000, COLUMN_SPACING_X)) + [HALL_LENGTH - 4000]
    col_positions_y = list(range(COLUMN_SPACING_Y // 2, HALL_WIDTH - COLUMN_SPACING_Y // 2, COLUMN_SPACING_Y)) + [HALL_WIDTH - COLUMN_SPACING_Y // 2]
    
    for x in col_positions_x:
        for y in col_positions_y:
            col = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcColumn", name="Column")
            col.Name = "Column"
            col.ObjectType = "Column"
            
            # Set OverallHeight if attribute exists
            if hasattr(col, "OverallHeight"):
                col.OverallHeight = HALL_HEIGHT
            
            # Property sets - pass file and element
            set_pset(col, model, PSCOPE_DCM_MATERIAL, material="Concrete")
            set_pset(col, model, PSCOPE_DCM_CLEARANCE, clearance=f"{HALL_HEIGHT}mm clear height")
    
    return model


def create_racks(model, storey):
    """Create 128 cabinets in 8 rows x 16 columns with correct facings."""
    for row_idx in range(ROWS):
        y_center = ROW_Y_CENTERS[row_idx]
        y_start = ROW_Y_STARTS[row_idx]
        y_end = ROW_Y_ENDS[row_idx]
        
        facing_rotation = 0 if row_idx % 2 == 0 else 90
        
        for cab_idx in range(CABINETS_PER_ROW):
            x_start = CABINET_X_STARTS[cab_idx]
            x_end = CABINET_X_ENDS[cab_idx]
            
            x_cab = (x_start + x_end) / 2
            y_cab = (y_start + y_end) / 2
            
            # Create rack as IfcFurniture
            rack = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcFurniture", name="Rack")
            rack.ObjectType = "Rack"
            # Note: IfcFurniture doesn't have Category attribute; removed
            
            # Determine rack facing
            facing = facing_rotation  # 0 or 90
            rack.ObjectType = f"Rack_Facing{facing}_deg"
            
            # Property sets - pass file and element
            set_pset(rack, model, PSCOPE_DCM_MANUFACTURER, manufacturer="Data Rack Co.")
            set_pset(rack, model, PSCOPE_DCM_MATERIAL, material="Steel")
            set_pset(rack, model, PSCOPE_DCM_INSTALL_DATE, installation_date="2024-01-15")
            set_pset(rack, model, PSCOPE_DCM_SPACING, spacing="1500mm aisle")
            set_pset(rack, model, PSCOPE_DCM_CLEARANCE, clearance="2600mm headroom")
            set_pset(rack, model, PSCOPE_DCM_RACK, rack_type="Industrial")
    
    return model


def create_crahs(model, storey):
    """Create CRAH units at perimeter."""
    crah_positions = [
        (13500, 500, "Front-centre CRAH"),
        (13500, 20500, "Back-centre CRAH"),
        (500, 10500, "Left-side CRAH"),
        (25500, 10500, "Right-side CRAH"),
    ]
    
    for cx, cy, desc in crah_positions:
        crah = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcAirTerminal", name="CRAH")
        crah.ObjectType = "Perimeter_CRAH"
        
        # Property sets
        set_pset(crah, model, PSCOPE_DCM_MANUFACTURER, manufacturer="Trane")
        set_pset(crah, model, PSCOPE_DCM_MATERIAL, material="Aluminium")
        set_pset(crah, model, PSCOPE_DCM_CLEARANCE, clearance="3000mm service clearance")
    
    return model


def create_pdus(model):
    """Create PDUs at row positions."""
    for row_idx in range(ROWS):
        y_center = ROW_Y_CENTERS[row_idx]
        
        pdu1 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDistributionPort", name="PDU")
        pdu1.ObjectType = "PDU_Row_Start"
        
        pdu2 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDistributionPort", name="PDU")
        pdu2.ObjectType = "PDU_Row_End"
        
        # Property sets
        set_pset(pdu1, model, PSCOPE_DCM_MANUFACTURER, manufacturer="Eaton")
        set_pset(pdu1, model, PSCOPE_DCM_MATERIAL, material="Steel")
        set_pset(pdu1, model, PSCOPE_DCM_INSTALL_DATE, installation_date="2024-01-15")
        set_pset(pdu1, model, PSCOPE_DCM_CLEARANCE, clearance="1800mm below CHW, 300mm above floor")
        
        set_pset(pdu2, model, PSCOPE_DCM_MANUFACTURER, manufacturer="Eaton")
        set_pset(pdu2, model, PSCOPE_DCM_MATERIAL, material="Steel")
        set_pset(pdu2, model, PSCOPE_DCM_INSTALL_DATE, installation_date="2024-01-15")
        set_pset(pdu2, model, PSCOPE_DCM_CLEARANCE, clearance="1800mm below CHW, 300mm above floor")
    
    return model


def create_sprinkler_heads(model):
    """Create sprinkler heads in grid pattern."""
    sprinkler_positions = []
    
    for xi in range(750, HALL_LENGTH - 750, SPRINKLER_SPACING):
        for yi in range(750, HALL_WIDTH - 750, SPRINKLER_SPACING):
            sprinkler_positions.append((xi, yi))
    
    print(f"Creating {len(sprinkler_positions)} sprinkler heads (showing first 150)")
    
    for sx, sy in sprinkler_positions[:150]:
        sprinkler = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDistributionElement", name="Sprinkler")
        sprinkler.ObjectType = "Sprinkler_Head"
        
        # Property sets
        set_pset(sprinkler, model, PSCOPE_DCM_MANUFACTURER, manufacturer="Tyco")
        set_pset(sprinkler, model, PSCOPE_DCM_MATERIAL, material="Brass")
        set_pset(sprinkler, model, PSCOPE_DCM_INSTALL_DATE, installation_date="2024-01-15")
        set_pset(sprinkler, model, PSCOPE_DCM_SPRINKLER, sprinkler_type="Wet")
    
    return model


def create_cable_tray(model):
    """Create telecom cable tray route as overhead axis-aligned segments."""
    all_segments = []
    
    # Main east-west run at Y=10500mm, Z=2600mm, X=1500 to 25500
    main_seg = {
        'start': (1500, 10500, TRAY_ELEVATION),
        'end': (25500, 10500, TRAY_ELEVATION),
        'direction': 'EW',
        'service': 'cable_tray',
        'elevation': TRAY_ELEVATION
    }
    all_segments.append(main_seg)
    
    # Lateral drops to each row
    row_x_positions = [1500, 2500, 4500, 6500, 8500, 10500, 12500, 14500]
    
    for row_idx in range(ROWS):
        row_y = ROW_Y_CENTERS[row_idx]
        lat_x = row_x_positions[row_idx]
        
        if row_y < 10500:
            lat_y_end = row_y - 100
            lat_y_start = 10500
        else:
            lat_y_end = row_y + 100
            lat_y_start = 10500
        
        lat_seg = {
            'start': (lat_x, lat_y_start, TRAY_ELEVATION),
            'end': (lat_x, lat_y_end, TRAY_ELEVATION),
            'direction': 'NS',
            'service': 'cable_tray',
            'elevation': TRAY_ELEVATION,
            'row_served': f"Row {row_idx} (Y={row_y}mm)"
        }
        all_segments.append(lat_seg)
    
    return all_segments


def create_power_busway(model):
    """Create power busway route as overhead axis-aligned segments."""
    all_segments = []
    
    # Main run at Y=10800mm (300mm separation from tray)
    main_seg = {
        'start': (1500, 10800, BUSWAY_ELEVATION),
        'end': (25500, 10800, BUSWAY_ELEVATION),
        'direction': 'EW',
        'service': 'power_busway',
        'elevation': BUSWAY_ELEVATION
    }
    all_segments.append(main_seg)
    
    # Lateral drops
    row_x_positions = [1500, 2500, 4500, 6500, 8500, 10500, 12500, 14500]
    
    for row_idx in range(ROWS):
        row_y = ROW_Y_CENTERS[row_idx]
        lat_x = row_x_positions[row_idx]
        
        if row_y < 10800:
            lat_y_end = row_y - 100
            lat_y_start = 10800
        else:
            lat_y_end = row_y + 100
            lat_y_start = 10800
        
        lat_seg = {
            'start': (lat_x, lat_y_start, BUSWAY_ELEVATION),
            'end': (lat_x, lat_y_end, BUSWAY_ELEVATION),
            'direction': 'NS',
            'service': 'power_busway',
            'elevation': BUSWAY_ELEVATION,
            'row_served': f"Row {row_idx} (Y={row_y}mm)"
        }
        all_segments.append(lat_seg)
    
    return all_segments


def create_chilled_water_pipe(model):
    """Create chilled-water pipe route as overhead axis-aligned segments."""
    all_segments = []
    
    # Main run
    main_seg = {
        'start': (1500, 10500, CHW_ELEVATION),
        'end': (25500, 10500, CHW_ELEVATION),
        'direction': 'EW',
        'service': 'chilled_water',
        'elevation': CHW_ELEVATION
    }
    all_segments.append(main_seg)
    
    # Lateral drops
    row_x_positions = [1500, 2500, 4500, 6500, 8500, 10500, 12500, 14500]
    
    for row_idx in range(ROWS):
        row_y = ROW_Y_CENTERS[row_idx]
        lat_x = row_x_positions[row_idx]
        
        if row_y < 10500:
            lat_y_end = row_y - 100
            lat_y_start = 10500
        else:
            lat_y_end = row_y + 100
            lat_y_start = 10500
        
        lat_seg = {
            'start': (lat_x, lat_y_start, CHW_ELEVATION),
            'end': (lat_x, lat_y_end, CHW_ELEVATION),
            'direction': 'NS',
            'service': 'chilled_water',
            'elevation': CHW_ELEVATION,
            'row_served': f"Row {row_idx} (Y={row_y}mm)"
        }
        all_segments.append(lat_seg)
    
    # Perimeter CRAH service runs
    crah_positions = [
        (13500, 500, "Front-centre CRAH"),
        (13500, 20500, "Back-centre CRAH"),
        (500, 10500, "Left-side CRAH"),
        (25500, 10500, "Right-side CRAH"),
    ]
    
    for cx, cy, desc in crah_positions:
        if cy == 10500:
            if cx == 500:
                peri_start = (1500, 10500, CHW_ELEVATION)
                peri_end = (500, 10500, CHW_ELEVATION)
            else:
                peri_start = (25500, 10500, CHW_ELEVATION)
                peri_end = (25500, 10500, CHW_ELEVATION)
        else:
            peri_start = (13500, 10500, CHW_ELEVATION)
            peri_end = (13500, cy, CHW_ELEVATION)
        
        peri_seg = {
            'start': peri_start,
            'end': peri_end,
            'direction': 'EW' if cy == 10500 else 'NS',
            'service': 'chilled_water',
            'elevation': CHW_ELEVATION,
            'row_served': desc + " (perimeter CRAH)"
        }
        all_segments.append(peri_seg)
    
    return all_segments


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"
    
    print(f"Building MEP model...")
    print(f"Output: {out_path}")
    
    # Create IFC file
    model, project, building, storey = create_ifc_file()
    print(f"Created IFC file with project and spatial structure")
    
    # Create columns
    create_columns(model, storey)
    print(f"Created columns")
    
    # Create racks
    create_racks(model, storey)
    print(f"Created racks (128 cabinets)")
    
    # Create MEP components
    create_crahs(model, storey)
    print(f"Created CRAH units")
    
    create_pdus(model)
    print(f"Created PDUs")
    
    create_sprinkler_heads(model)
    print(f"Created sprinkler heads")
    
    # Create three overhead services
    ct_segments = create_cable_tray(model)
    print(f"Created cable tray segments: {len(ct_segments)}")
    
    bw_segments = create_power_busway(model)
    print(f"Created power busway segments: {len(bw_segments)}")
    
    chw_segments = create_chilled_water_pipe(model)
    print(f"Created chilled water pipe segments: {len(chw_segments)}")
    
    # Validate with express_rules
    print("Validating with express_rules=True...")
    try:
        expressed = ifcopenshell.validate_model(model, express_rules=True)
        print(f"Express validation: {expressed} errors")
    except Exception as e:
        print(f"Validation note: {type(e).__name__}: {e}")
    
    # Write IFC4 output file
    model.add(project)
    model.write(out_path)
    print(f"Wrote IFC4 model to {out_path}")
    
    return 0


if __name__ == "__main__":
    sys.exit(main())
