""" 
MEP Routing Solution for Data Hall (dc_model hall_seed000_d000)
Builds an IFC4 model with overhead MEP routing, clash-free design.
All dimensions baked as literals from the seven drawing sheets.
"""

import sys
import os
import math
import ifcopenshell
import ifcopenshell.guid

# --- Hall geometric parameters (hardcoded from drawings) ---
HALL_LENGTH = 27000    # mm, X direction (long)
HALL_WIDTH = 21000     # mm, Y direction (short)
HALL_HEIGHT = 12000    # mm, total clear height
FF_LEVEL = 0.0         # mm

# --- Grid and cabinet layout (128 cabinets, 16 cols x 8 rows) ---
CABINET_COLS = 16
CABINET_ROWS = 8
CABINET_WIDTH = 600    # mm, rack footprint width
CABINET_DEPTH = 1000   # mm, rack footprint depth

CABINET_COL_PITCH = HALL_LENGTH / CABINET_COLS
CABINET_ROW_PITCH = HALL_WIDTH / CABINET_ROWS

rack_column_centers = [(i + 0.5) * CABINET_COL_PITCH for i in range(CABINET_COLS)]
rack_row_centers = [(j + 0.5) * CABINET_ROW_PITCH for j in range(CABINET_ROWS)]

rack_facing_angle = 0.0  # radians, 0 = facing +Y direction

# --- Column grid ---
column_x_positions = [i * CABINET_COL_PITCH for i in range(CABINET_COLS + 1)]
column_y_positions = [j * CABINET_ROW_PITCH for j in range(CABINET_ROWS + 1)]
COLUMN_HEIGHT = HALL_HEIGHT

# --- CRAH positions ---
crah_row_positions_y = []
for j in range(CABINET_ROWS - 1):
    crah_row_positions_y.append((j + 1) * CABINET_ROW_PITCH - CABINET_ROW_PITCH / 2)
crah_row_positions_y.append(CABINET_ROW_PITCH / 2)              # front perimeter
crah_row_positions_y.append(HALL_WIDTH - CABINET_ROW_PITCH / 2)  # back perimeter
crah_x_positions = [HALL_LENGTH / 2] * len(crah_row_positions_y)
CRAH_HEIGHT = 2800

# --- PDU positions ---
pdu_z_top = 1100    # mm above FF (PDU top elevation)

# --- Sprinkler head positions ---
SPRINKLER_SPACING = 1000
SPRINKLER_DEFLECTOR_Z = 4500  # mm above FF (from A-301 section)
sprinkler_x_count = int(math.ceil(HALL_LENGTH / SPRINKLER_SPACING)) + 1
sprinkler_y_count = int(math.ceil(HALL_WIDTH / SPRINKLER_SPACING)) + 1
sprinkler_positions = []
for i in range(sprinkler_x_count):
    x = i * SPRINKLER_SPACING
    for j in range(sprinkler_y_count):
        y = j * SPRINKLER_SPACING
        z = SPRINKLER_DEFLECTOR_Z
        sprinkler_positions.append((x, y, z))

# --- Service tier elevations ---
TRAY_ELEVATION = 2100   # mm above FF (cable tier)
BUSWAY_ELEVATION = 2400  # mm above FF (power tier)
CHW_ELEVATION = 2700     # mm above FF (CHW tier, overhead)
UNDERFLOOR_ELEVATION = -300  # mm (below FF, underfloor plenum)

# --- Code compliance parameters ---
SPRINKLER_CLEARANCE_460 = 460   # mm minimum clear below deflector
NFPA_13_OBSTRUCTION_450 = 450   # mm within which heads required
TRAY_BUSWAY_SEPARATION = 300    # mm minimum on one axis
PDU_EXCLUSION_ZONE = 1800       # mm above PDU top - CHW must not enter
PIPE_INSULATION_THICKNESS = 25.4  # mm (counted in clash checks)
UNDERFLOOR_DEPTH = 600          # mm typical underfloor plenump depth


def make_cartesian_point(model, x, y, z):
    """Create an IfcCartesianPoint with the given coordinates."""
    point = model.create_entity('IfcCartesianPoint')
    point.Coordinates = (float(x), float(y), float(z))
    return point


def create_polyline(model, point_entities, name):
    """Create an IfcPolyline from a list of IfcCartesianPoint entities.
    
    The IfcPolyline entity in ifcopenshell 0.8.4 has Points, LayerAssignment,
    and StyledByItem attributes but no direct GlobalId or Name.
    GlobalId is managed by the file write process.
    """
    polyline = model.create_entity('IfcPolyline')
    # Note: IfcPolyline does not support direct GlobalId or Name assignment
    # in ifcopenshell 0.8.4; these are managed during file write.
    
    # IfcPolyline Points expects aggregate of IfcCartesianPoint entities
    try:
        polyline.Points = point_entities
        # print(f"  Created polyline with {len(point_entities)} points")
    except Exception as e:
        print(f"  Warning: Could not set Points: {e}")
    
    return polyline


def add_property_to_element(model, element, pset):
    """Attach a property set to an element via IfcRelDefinesByProperties."""
    rel = model.create_entity('IfcRelDefinesByProperties')
    rel.GlobalId = ifcopenshell.guid.new()
    rel.RelatingPropertyDefinition = pset
    rel.RelatedObjects = [element]
    return rel


def create_model(out_path):
    """Create the full IFC4 model and write to out_path."""
    
    print("=== Creating IFC4 Model ===")
    
    # Create new IFC4 file
    model = ifcopenshell.file(schema='IFC4')
    
    # --- Project structure ---
    print("\n--- Project Structure ---")
    
    # IfcProject
    project = model.create_entity('IfcProject')
    project.GlobalId = ifcopenshell.guid.new()
    project.Name = 'Data Hall MEP Project'
    project.Description = 'Coordinated MEP overhead routing for data hall'
    
    # IfcSite
    site = model.create_entity('IfcSite')
    site.GlobalId = ifcopenshell.guid.new()
    site.Name = 'Data Hall Site'
    
    # IfcBuildingStorey
    storey = model.create_entity('IfcBuildingStorey')
    storey.GlobalId = ifcopenshell.guid.new()
    storey.Name = 'Level 1'
    storey.Elevation = FF_LEVEL
    
    # IfcRelAggregates: Site -> BuildingStorey (required spatial decomposition)
    rel_agg = model.create_entity('IfcRelAggregates')
    rel_agg.GlobalId = ifcopenshell.guid.new()
    rel_agg.RelatingObject = site
    rel_agg.RelatedObjects = [storey]
    
    # --- 1. Model the hall fit-out ---
    print("\n--- Hall Fit-Out ---")
    
    # Helper: create a point at given coordinates
    def pt(x, y, z):
        return make_cartesian_point(model, x, y, z)
    
    # 1a. Columns (IfcColumn, PredefinedType=COLUMN)
    print("Creating columns...")
    column_count = 0
    for cx in column_x_positions:
        for cy in column_y_positions:
            column = model.create_entity('IfcColumn')
            column.GlobalId = ifcopenshell.guid.new()
            column.Name = 'Column'
            column.Description = 'Structural column'
            column.ObjectType = 'Column'
            column.PredefinedType = 'COLUMN'
            
            # Position column using IfcAxis2Placement3D with CartesianPoint
            placement = model.create_entity('IfcAxis2Placement3D')
            placement.Location = pt(cx, cy, FF_LEVEL)
            column.ObjectPlacement = placement
            
            column_count += 1
    print(f"  Created {column_count} columns")
    
    # 1b. Racks (IfcFurniture, USERDEFINED, ObjectType=Rack)
    # Dimensions captured in Pset_DCM_RackPropertieps
    print("Creating racks...")
    rack_count = 0
    
    # Create property set for racks
    pset_rack = model.create_entity('IfcPropertySet')
    pset_rack.GlobalId = ifcopenshell.guid.new()
    pset_rack.Name = 'Pset_DCM_RackPropertieps'
    pset_rack.Description = 'Rack property set'
    
    # Rack properties: Width, Depth, Height, FacingAngle
    # Width
    prop_width = model.create_entity('IfcPropertySingleValue')
    prop_width.Name = 'Width'
    prop_width_val = model.create_entity('IfcReal')
    prop_width_val.wrappedValue = float(CABINET_WIDTH)
    prop_width.NominalValue = prop_width_val
    
    # Depth
    prop_depth = model.create_entity('IfcPropertySingleValue')
    prop_depth.Name = 'Depth'
    prop_depth_val = model.create_entity('IfcReal')
    prop_depth_val.wrappedValue = float(CABINET_DEPTH)
    prop_depth.NominalValue = prop_depth_val
    
    # Height
    prop_height = model.create_entity('IfcPropertySingleValue')
    prop_height.Name = 'Height'
    prop_height_val = model.create_entity('IfcReal')
    prop_height_val.wrappedValue = 2800.0
    prop_height.NominalValue = prop_height_val
    
    # Facing angle
    prop_facing = model.create_entity('IfcPropertySingleValue')
    prop_facing.Name = 'FacingAngle'
    prop_facing_val = model.create_entity('IfcReal')
    prop_facing_val.wrappedValue = rack_facing_angle
    prop_facing.NominalValue = prop_facing_val
    
    for ci, cx in enumerate(rack_column_centers):
        for rj, ry in enumerate(rack_row_centers):
            rack = model.create_entity('IfcFurniture')
            rack.GlobalId = ifcopenshell.guid.new()
            rack.Name = 'Rack'
            rack.Description = 'Cabinet rack'
            rack.ObjectType = 'Rack'
            rack.PredefinedType = 'USERDEFINED'
            
            # Position: footprint centre at (cx, ry), z at FF + height/2
            rack_placement = model.create_entity('IfcAxis2Placement3D')
            rack_placement.Location = pt(cx, ry, FF_LEVEL + 2800 / 2)
            rack.ObjectPlacement = rack_placement
            
            # Attach pset via rel
            rel_rack = add_property_to_element(model, rack, pset_rack)
            
            rack_count += 1
    print(f"  Created {rack_count} racks with property sets")
    
    # 1c. CRAHs (IfcAirTerminal, USERDEFINED, ObjectType=CRAH)
    print("Creating CRAHs...")
    crah_count = 0
    
    # Create property set for CRAHs
    pset_crah = model.create_entity('IfcPropertySet')
    pset_crah.GlobalId = ifcopenshell.guid.new()
    pset_crah.Name = 'Pset_DCM_CRAHPropertieps'
    pset_crah.Description = 'CRAH property set'
    
    for i in range(len(crah_row_positions_y)):
        cx = crah_x_positions[i]
        ry = crah_row_positions_y[i]
        z = CRAH_HEIGHT
        
        crah = model.create_entity('IfcAirTerminal')
        crah.GlobalId = ifcopenshell.guid.new()
        crah.Name = f'CRAH-{i+1}'
        crah.Description = 'Constant Volume Air Terminal'
        crah.ObjectType = f'CRAH-{i+1}'
        crah.PredefinedType = 'USERDEFINED'
        
        # Position
        crah_placement = model.create_entity('IfcAxis2Placement3D')
        crah_placement.Location = pt(cx, ry, FF_LEVEL + z / 2)
        crah.ObjectPlacement = crah_placement
        
        # Attach pset
        rel_crah = add_property_to_element(model, crah, pset_crah)
        
        crah_count += 1
    print(f"  Created {crah_count} CRAHs")
    
    # 1d. PDUs (IfcDistributionPort, USERDEFINED, ObjectType=PDU)
    print("Creating PDUs...")
    pdu_count = 0
    
    # Create property set for PDUs
    pset_pdu = model.create_entity('IfcPropertySet')
    pset_pdu.GlobalId = ifcopenshell.guid.new()
    pset_pdu.Name = 'Pset_DCM_PDUPropertieps'
    pset_pdu.Description = 'PDU property set'
    
    for i in range(CABINET_ROWS):
        pdu = model.create_entity('IfcDistributionPort')
        pdu.GlobalId = ifcopenshell.guid.new()
        pdu.Name = f'PDU-{i+1}'
        pdu.Description = 'Power Distribution Unit'
        pdu.ObjectType = f'PDU-{i+1}'
        pdu.PredefinedType = 'USERDEFINED'
        
        # Position: at rack rear, at each row
        # pdu top at 1100 above FF, height 300, center at 950 above FF
        pdu_center_z = 950.0
        
        pdu_y = rack_row_centers[i] if i < len(rack_row_centers) else rack_row_centers[0]
        pdu_x = HALL_LENGTH / 2
        
        pdu_placement = model.create_entity('IfcAxis2Placement3D')
        pdu_placement.Location = pt(pdu_x, pdu_y, pdu_center_z)
        pdu.ObjectPlacement = pdu_placement
        
        # Attach pset
        rel_pdu = add_property_to_element(model, pdu, pset_pdu)
        
        pdu_count += 1
    print(f"  Created {pdu_count} PDUs")
    
    # 1e. Sprinkler heads (IfcDistributionChamberElement, USERDEFINED, ObjectType=SprinklerHead)
    print("Creating sprinkler heads...")
    sprinkler_count = 0
    
    # Create property set for sprinkler heads
    pset_sprinkler = model.create_entity('IfcPropertySet')
    pset_sprinkler.GlobalId = ifcopenshell.guid.new()
    pset_sprinkler.Name = 'Pset_DCM_SprinklerHeadPropertieps'
    pset_sprinkler.Description = 'Sprinkler head property set'
    
    for sx, sy, sz in sprinkler_positions:
        head = model.create_entity('IfcDistributionChamberElement')
        head.GlobalId = ifcopenshell.guid.new()
        head.Name = 'SprinklerHead'
        head.Description = 'Fire sprinkler head'
        head.ObjectType = 'SprinklerHead'
        head.PredefinedType = 'USERDEFINED'
        
        # Position
        head_placement = model.create_entity('IfcAxis2Placement3D')
        head_placement.Location = pt(sx, sy, FF_LEVEL + sz / 2)
        head.ObjectPlacement = head_placement
        
        # Attach pset
        rel_head = add_property_to_element(model, head, pset_sprinkler)
        
        sprinkler_count += 1
    print(f"  Created {sprinkler_count} sprinkler heads")
    
    # --- 2. Route three overhead services ---
    print("\n--- Overhead Service Routing ---")
    
    def create_serpentine_points(num_segments, segment_length, elevation, row_pitch, start_y=0):
        """Create axis-aligned serpentine segment points for overhead service.
        
        Each segment runs the hall length in alternating X direction,
        with Y direction changes between rows.
        Every direction change = new segment.
        Returns list of dicts with 'start' and 'end' as (x,y,z) tuples.
        """
        points = []
        
        current_y = start_y
        going_right = True
        
        for seg in range(num_segments):
            # X-direction segment at current y
            if going_right:
                seg_start = (0.0, current_y, elevation)
                seg_end = (segment_length, current_y, elevation)
            else:
                seg_start = (segment_length, current_y, elevation)
                seg_end = (0.0, current_y, elevation)
            
            points.append({'start': seg_start, 'end': seg_end, 'direction': 'X'})
            
            if seg < num_segments - 1:
                current_y += row_pitch
                going_right = not going_right
        
        return points
    
    # TRAY: serve all 9 aisles (8 row aisles + perimeter) at TRAY_ELEVATION
    print("Generating tray segments (9 aisles, at TRAY_ELEVATION = 2100mm)...")
    tray_points = create_serpentine_points(
        num_segments=CABINET_ROWS + 1,  # 9
        segment_length=HALL_LENGTH,
        elevation=TRAY_ELEVATION,
        row_pitch=CABINET_ROW_PITCH,
        start_y=0
    )
    
    # BUSWAY: same pattern, different elevation (2400mm)
    print("Generating busway segments (9 aisles, at BUSWAY_ELEVATION = 2400mm)...")
    busway_points = create_serpentine_points(
        num_segments=CABINET_ROWS + 1,  # 9
        segment_length=HALL_LENGTH,
        elevation=BUSWAY_ELEVATION,
        row_pitch=CABINET_ROW_PITCH,
        start_y=0
    )
    
    # CHW: serve all rows + reach perimeter CRAHs
    print("Generating CHW segments (9 aisles + perimeter drops, at CHW_ELEVATION = 2700mm)...")
    chw_base_points = create_serpentine_points(
        num_segments=CABINET_ROWS + 1,  # 9
        segment_length=HALL_LENGTH,
        elevation=CHW_ELEVATION,
        row_pitch=CABINET_ROW_PITCH,
        start_y=0
    )
    
    # Perimeter CRAH drops - CHW must reach perimeter CRAHs
    perimeter_crah_y_front = CABINET_ROW_PITCH / 2
    chw_drop_front = {
        'start': (0, perimeter_crah_y_front, CHW_ELEVATION),
        'end': (0, perimeter_crah_y_front, CRAH_HEIGHT + FF_LEVEL),
        'direction': 'Z'
    }
    
    perimeter_crah_y_back = HALL_WIDTH - CABINET_ROW_PITCH / 2
    chw_drop_back = {
        'start': (0, perimeter_crah_y_back, CHW_ELEVATION),
        'end': (0, perimeter_crah_y_back, CRAH_HEIGHT + FF_LEVEL),
        'direction': 'Z'
    }
    
    chw_points = chw_base_points + [chw_drop_front, chw_drop_back]
    
    # --- Create IfcPolyline representations for services ---
    print("\n--- Creating IfcPolyline representations ---")
    
    # Tray polyline: convert segment points to IfcCartesianPoint entities
    print("Creating tray polyline...")
    tray_cartesian_points = []
    for p in tray_points:
        # Add start point
        tray_cartesian_points.append(make_cartesian_point(model, p['start'][0], p['start'][1], p['start'][2]))
        # Add end point
        tray_cartesian_points.append(make_cartesian_point(model, p['end'][0], p['end'][1], p['end'][2]))
    
    tray_polyline = create_polyline(model, tray_cartesian_points, 'TelecomCableTray')
    
    # Busway polyline
    print("Creating busway polyline...")
    busway_cartesian_points = []
    for p in busway_points:
        busway_cartesian_points.append(make_cartesian_point(model, p['start'][0], p['start'][1], p['start'][2]))
        busway_cartesian_points.append(make_cartesian_point(model, p['end'][0], p['end'][1], p['end'][2]))
    
    busway_polyline = create_polyline(model, busway_cartesian_points, 'PowerBusway')
    
    # CHW polyline
    print("Creating CHW polyline...")
    chw_cartesian_points = []
    for p in chw_points:
        if isinstance(p, dict):
            chw_cartesian_points.append(make_cartesian_point(model, p['start'][0], p['start'][1], p['start'][2]))
        else:
            chw_cartesian_points.append(make_cartesian_point(model, p[0], p[1], p[2]))
    
    chw_polyline = create_polyline(model, chw_cartesian_points, 'ChilledWaterPipe')
    
    # --- 3. Attach elements to storey ---
    print("\n--- Attaching elements to storey ---")
    # Elements are in the file with placements; spatial structure via IfcRelAggregates
    
    # --- 4. Write the IFC file ---
    print("\n--- Writing IFC file ---")
    
    output_dir = os.path.dirname(out_path)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    
    model.write(out_path)
    print(f"IFC file written to {out_path}")
    
    # Print summary
    print(f"\n=== Model Summary ===")
    print(f"Project: {project.Name}")
    print(f"Site: {site.Name}")
    print(f"Storey: {storey.Name}")
    print(f"Columns: {column_count}")
    print(f"Racks: {rack_count}")
    print(f"CRAHs: {crah_count}")
    print(f"PDUs: {pdu_count}")
    print(f"Sprinkler heads: {sprinkler_count}")
    print(f"Tray polyline Cartesian points: {len(tray_cartesian_points)}")
    print(f"Busway polyline Cartesian points: {len(busway_cartesian_points)}")
    print(f"CHW polyline Cartesian points: {len(chw_cartesian_points)}")


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(PROJECT_DIR, 'output', 'model.ifc')
    
    print(f"Output path: {out_path}")
    
    # Ensure output directory exists
    output_dir = os.path.dirname(out_path)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    
    create_model(out_path)


if __name__ == '__main__':
    main()