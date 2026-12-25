#!/usr/bin/env python3
"""MEMED MEP Routing Task - Solution Script"""
import sys, os, math
import ifcopenshell

# Floorplate dimensions
FLOOR_LENGTH = 27000.0
FLOOR_WIDTH = 21000.0
STOREY_HEIGHT = 3000.0

# Cabinet layout
CABINET_COUNT = 128
CABINETS_PER_ROW = 8
ROWS = 16
CABINET_WIDTH = FLOOR_LENGTH / CABINETS_PER_ROW
CABINET_DEPTH = FLOOR_WIDTH / ROWS
CABINET_HEIGHT = 2200.0
CABINET_FACING_PATTERN = ['NORTH', 'SOUTH'] * 8

# Column grid
COLUMN_X_POSITIONS = [3000.0, 9000.0, 15000.0, 21000.0]
COLUMN_Y_POSITIONS = [3500.0, 10500.0, 17500.0]
COLUMN_SIZE = 500.0
COLUMN_HEIGHT = STOREY_HEIGHT

# CRAH positions
CRAH_POSITIONS = [
    (3000.0, 3500.0, 'CRAH_Perimeter_FL'),
    (24000.0, 3500.0, 'CRAH_Perimeter_FR'),
    (3000.0, 17500.0, 'CRAH_Perimeter_RL'),
    (24000.0, 17500.0, 'CRAH_Perimeter_RR'),
    (13500.0, 10500.0, 'CRAH_Interior_Center'),
    (6750.0, 10500.0, 'CRAH_Interior_Left'),
    (20250.0, 10500.0, 'CRAH_Interior_Right'),
]

# PDU positions
PDU_POSITIONS = [
    (3000.0, 10500.0, 'PDU_Left', 700.0),
    (24000.0, 10500.0, 'PDU_Right', 700.0),
    (13500.0, 3500.0, 'PDU_Front', 700.0),
    (13500.0, 17500.0, 'PDU_Back', 700.0),
]

# Sprinkler grid
SPRINKLER_X_POSITIONS = [1500.0 + i * 3000.0 for i in range(8)]
SPRINKLER_Y_POSITIONS = [1500.0 + j * 3000.0 for j in range(7)]
SPRINKLER_DEFLECTOR_ELEV = 5000.0
SERVICE_ELEVATION = 2650.0

# Cable tray
CABLE_TRAY_WIDTH = 300.0
CABLE_TRAY_HEIGHT = 100.0
CABLE_TRAY_ELEVATION = 2650.0

# Busway
BUSWAY_WIDTH = 300.0
BUSWAY_HEIGHT = 150.0
BUSWAY_ELEVATION = 2650.0
BUSWAY_Y_OFFSET = 300.0

# Chilled water
CHW_PIPE_DIAMETER = 219.0
CHW_PIPE_INSULATION = 25.4
CHW_PIPE_ELEVATION = 2650.0

# Row Y centers
ROW_Y_CENTERS = [(j + 0.5) * FLOOR_WIDTH / ROWS for j in range(ROWS)]

# Profile creation
def create_rectangle_profile(model, name, x_dim, y_dim):
    profile = model.create_entity(
        'IfcRectangleProfileDef',
        ProfileType='AREA',
        ProfileName=name,
        XDim=x_dim,
        YDim=y_dim,
    )
    return profile

# Pset relationship
def add_pset_relationship(model, element, pset_name):
    pset = model.create_entity(
        'IfcPropertySet',
        GlobalId='PSET_DCM_' + pset_name.upper().replace(' ', '') + '_001',
        Name=pset_name,
        Description='DCM property set for ' + pset_name,
    )
    rel = model.create_entity(
        'IfcRelDefinesByProperties',
        GlobalId='REL_DCM_' + pset_name.upper().replace(' ', '') + '_001',
        Name=pset_name + ' Properties',
        RelatedObjects=[element],
        RelatingPropertyDefinition=pset,
    )
    model.add(pset)
    model.add(rel)
    return pset

# Placement helper
def create_placement(model, x, y, z, rot_z_degrees=0.0):
    import math
    point = model.create_entity(
        'IfcCartesianPoint', Coordinates=[float(x), float(y), float(z)]
    )
    placement = model.create_entity('IfcAxis2Placement3D')
    placement.Location = point
    z_dir = model.create_entity('IfcDirection', DirectionRatios=[0.0, 0.0, 1.0])
    placement.Axis = z_dir
    rot_rad = math.radians(rot_z_degrees)
    ref_x = -math.sin(rot_rad)
    ref_y = math.cos(rot_rad)
    ref_dir = model.create_entity('IfcDirection', DirectionRatios=[float(ref_x), float(ref_y), 0.0])
    placement.RefDirection = ref_dir
    local_placement = model.create_entity(
        'IfcLocalPlacement', RelativePlacement=placement
    )
    return local_placement

# Extruded representation
def create_extruded_representation(model, profile, depth):
    solid = model.create_entity(
        'IfcExtrudedAreaSolid',
        SweptArea=profile,
        Depth=depth,
    )
    rep = model.create_entity(
        'IfcRepresentation',
        Items=[solid],
        RepresentationIdentifier='Body',
        RepresentationType='Model',
    )
    return rep

# Spatial hierarchy
def create_spatial_hierarchy(model):
    project = model.create_entity('IfcProject', GlobalId='PROJECT001', Name='Data Hall Project')
    model.add(project)
    site = model.create_entity('IfcSite', GlobalId='SITE001', Name='Data Hall Site')
    model.add(site)
    rel_aggregates1 = model.create_entity(
        'IfcRelAggregates', GlobalId='AGG_SITE',
        Name='Project aggregates Site', RelatedObjects=[site], RelatingObject=project)
    model.add(rel_aggregates1)
    building = model.create_entity('IfcBuilding', GlobalId='BLDG001', Name='Data Hall Building')
    model.add(building)
    rel_aggregates2 = model.create_entity(
        'IfcRelAggregates', GlobalId='AGG_BUILDING',
        Name='Building aggregates', RelatedObjects=[building], RelatingObject=project)
    model.add(rel_aggregates2)
    storey = model.create_entity(
        'IfcBuildingStorey', GlobalId='STOREY001', Name='Ground Floor', Elevation=0.0)
    model.add(storey)
    rel_aggregates3 = model.create_entity(
        'IfcRelAggregates', GlobalId='AGG_STOREY',
        Name='Storey aggregates', RelatedObjects=[storey], RelatingObject=building)
    model.add(rel_aggregates3)
    return storey

# Racks
def create_racks(model):
    racks = []
    for i in range(CABINETS_PER_ROW):
        for j in range(ROWS):
            cx = i * CABINET_WIDTH
            cy = j * CABINET_DEPTH
            facing = CABINET_FACING_PATTERN[j % 2]
            rot_z = 0.0 if facing == 'NORTH' else 180.0
            rack = model.create_entity(
                'IfcFurniture',
                GlobalId='RACK_' + str(i).zfill(3) + '_' + str(j).zfill(3),
                Name='Rack_' + str(i) + '_' + str(j),
                ObjectType='Rack',
                PredefinedType='USERDEFINED',
            )
            rack_placement = create_placement(model,
                cx + CABINET_WIDTH/2, cy + CABINET_DEPTH/2, CABINET_HEIGHT/2, rot_z)
            rack.ObjectPlacement = rack_placement
            cabinet_profile = create_rectangle_profile(model, 'CabProfile', CABINET_WIDTH, CABINET_DEPTH)
            rep = create_extruded_representation(model, cabinet_profile, CABINET_HEIGHT)
            rack.Representation = rep
            add_pset_relationship(model, rack, 'Rack')
            racks.append(rack)
    return racks

# Columns
def create_columns(model):
    columns = []
    for cx in COLUMN_X_POSITIONS:
        for cy in COLUMN_Y_POSITIONS:
            col = model.create_entity(
                'IfcColumn',
                GlobalId='COL_' + str(cx).replace('.', '_') + '_' + str(cy).replace('.', '_'),
                Name='Column_' + str(cx) + '_' + str(cy),
                ObjectType='Column',
            )
            col_placement = create_placement(model, cx + COLUMN_SIZE/2, cy + COLUMN_SIZE/2, COLUMN_HEIGHT/2)
            col.ObjectPlacement = col_placement
            column_profile = create_rectangle_profile(model, 'ColProfile', COLUMN_SIZE, COLUMN_SIZE)
            col_rep = create_extruded_representation(model, column_profile, COLUMN_HEIGHT)
            col.Representation = col_rep
            add_pset_relationship(model, col, 'Column')
            columns.append(col)
    return columns

# CRAHs
def create_crahs(model):
    crahs = []
    for (crx, cry, name) in CRAH_POSITIONS:
        crah = model.create_entity(
            'IfcAirTerminal',
            GlobalId='CR_' + name,
            Name=name,
            ObjectType='CRAH',
        )
        crah_placement = create_placement(model, crx, cry, CABINET_HEIGHT + 500)
        crah.ObjectPlacement = crah_placement
        add_pset_relationship(model, crah, 'CRAH')
        crahs.append(crah)
    return crahs

# PDUs
def create_pdus(model):
    pdus = []
    for (pdx, pdy, pname, pelev) in PDU_POSITIONS:
        pdu = model.create_entity(
            'IfcElement',
            GlobalId='PDU_' + pname,
            Name=pname,
            ObjectType='PDU',
        )
        pdu_placement = create_placement(model, pdx, pdy, pelev/2)
        pdu.ObjectPlacement = pdu_placement
        pdu_profile = create_rectangle_profile(model, 'PDUProfile', 1000, 600)
        pdu_rep = create_extruded_representation(model, pdu_profile, pelev)
        pdu.Representation = pdu_rep
        add_pset_relationship(model, pdu, 'PDU')
        pdus.append(pdu)
    return pdus

# Sprinklers
def create_sprinklers(model):
    sprinklers = []
    for sx in SPRINKLER_X_POSITIONS:
        for sy in SPRINKLER_Y_POSITIONS:
            sh = model.create_entity(
                'IfcElement',
                GlobalId='SH_' + str(sx).replace('.', '_') + '_' + str(sy).replace('.', '_'),
                Name='Sprinkle_' + str(sx).replace('.', '_') + '_' + str(sy).replace('.', '_'),
                ObjectType='Sprinkler',
            )
            sh_placement = create_placement(model, sx, sy, SPRINKLER_DEFLECTOR_ELEV)
            sh.ObjectPlacement = sh_placement
            head_profile = create_rectangle_profile(model, 'HeadProfile', 200, 200)
            head_rep = create_extruded_representation(model, head_profile, 50)
            sh.Representation = head_rep
            add_pset_relationship(model, sh, 'Sprinkler')
            sprinklers.append(sh)
    return sprinklers

# Cable tray
def create_cable_tray(model):
    tray_profile = create_rectangle_profile(model, 'CableTrayProfile', CABLE_TRAY_WIDTH, CABLE_TRAY_HEIGHT)
    tray_segments = []
    for row_idx in range(ROWS):
        y = ROW_Y_CENTERS[row_idx]
        if row_idx % 2 == 0:
            tray_segments.append({
                'start_x': 0.0,
                'end_x': FLOOR_LENGTH,
                'y': y,
                'z': SERVICE_ELEVATION,
                'direction': '+X',
                'row_idx': row_idx,
            })
            if row_idx < ROWS - 1:
                tray_segments.append({
                    'start_x': FLOOR_LENGTH,
                    'end_x': FLOOR_LENGTH,
                    'y': ROW_Y_CENTERS[row_idx + 1],
                    'z': SERVICE_ELEVATION,
                    'direction': '-Y',
                    'row_idx': row_idx,
                    'is_connect': True,
                })
        else:
            tray_segments.append({
                'start_x': FLOOR_LENGTH,
                'end_x': 0.0,
                'y': y,
                'z': SERVICE_ELEVATION,
                'direction': '-X',
                'row_idx': row_idx,
            })
            if row_idx < ROWS - 1:
                tray_segments.append({
                    'start_x': 0.0,
                    'end_x': 0.0,
                    'y': ROW_Y_CENTERS[row_idx + 1],
                    'z': SERVICE_ELEVATION,
                    'direction': '+Y',
                    'row_idx': row_idx,
                    'is_connect': True,
                })
    tray_elements = []
    for seg in tray_segments:
        tray = model.create_entity(
            'IfcElement',
            GlobalId='TRAY_' + str(seg['row_idx']).zfill(2),
            Name='CableTray_R' + str(seg['row_idx']),
            ObjectType='CableTray',
        )
        segment_length = abs(seg['end_x'] - seg['start_x'])
        mid_x = (seg['start_x'] + seg['end_x']) / 2
        tray_placement = create_placement(model, mid_x, seg['y'], seg['z'])
        tray.ObjectPlacement = tray_placement
        solid = model.create_entity(
            'IfcExtrudedAreaSolid',
            SweptArea=tray_profile,
            Depth=segment_length,
        )
        rep = model.create_entity(
            'IfcRepresentation',
            Items=[solid],
            RepresentationIdentifier='Body',
            RepresentationType='Model',
        )
        add_pset_relationship(model, tray, 'CableTray')
        tray.Representation = rep
        tray_elements.append(tray)
    return tray_elements

# Busway
def create_busway(model):
    busway_profile = create_rectangle_profile(model, 'BuswayProfile', BUSWAY_WIDTH, BUSWAY_HEIGHT)
    bus_segments = []
    for row_idx in range(ROWS):
        y = ROW_Y_CENTERS[row_idx] + BUSWAY_Y_OFFSET
        if row_idx % 2 == 0:
            bus_segments.append({
                'start_x': 0.0,
                'end_x': FLOOR_LENGTH,
                'y': y,
                'z': SERVICE_ELEVATION,
                'direction': '+X',
                'row_idx': row_idx,
            })
            if row_idx < ROWS - 1:
                bus_segments.append({
                    'start_x': FLOOR_LENGTH,
                    'end_x': FLOOR_LENGTH,
                    'y': ROW_Y_CENTERS[row_idx + 1] + BUSWAY_Y_OFFSET,
                    'z': SERVICE_ELEVATION,
                    'direction': '-Y',
                    'row_idx': row_idx,
                    'is_connect': True,
                })
        else:
            bus_segments.append({
                'start_x': FLOOR_LENGTH,
                'end_x': 0.0,
                'y': y,
                'z': SERVICE_ELEVATION,
                'direction': '-X',
                'row_idx': row_idx,
            })
            if row_idx < ROWS - 1:
                bus_segments.append({
                    'start_x': 0.0,
                    'end_x': 0.0,
                    'y': ROW_Y_CENTERS[row_idx + 1] + BUSWAY_Y_OFFSET,
                    'z': SERVICE_ELEVATION,
                    'direction': '+Y',
                    'row_idx': row_idx,
                    'is_connect': True,
                })
    bus_elements = []
    for seg in bus_segments:
        bus = model.create_entity(
            'IfcElement',
            GlobalId='BUS_' + str(seg['row_idx']).zfill(2),
            Name='Busway_R' + str(seg['row_idx']),
            ObjectType='Busway',
        )
        segment_length = abs(seg['end_x'] - seg['start_x'])
        mid_x = (seg['start_x'] + seg['end_x']) / 2
        bus_placement = create_placement(model, mid_x, seg['y'], seg['z'])
        bus.ObjectPlacement = bus_placement
        solid = model.create_entity(
            'IfcExtrudedAreaSolid',
            SweptArea=busway_profile,
            Depth=segment_length,
        )
        rep = model.create_entity(
            'IfcRepresentation',
            Items=[solid],
            RepresentationIdentifier='Body',
            RepresentationType='Model',
        )
        add_pset_relationship(model, bus, 'Busway')
        bus.Representation = rep
        bus_elements.append(bus)
    return bus_elements

# CHW water
def create_chilled_water(model, crah_positions):
    chw_profile = create_rectangle_profile(model, 'CHWProfile',
        CHW_PIPE_DIAMETER + CHW_PIPE_INSULATION,
        CHW_PIPE_DIAMETER + CHW_PIPE_INSULATION)
    chw_segments = []
    for row_idx in range(ROWS):
        y = ROW_Y_CENTERS[row_idx]
        if row_idx % 2 == 0:
            chw_segments.append({
                'start_x': 0.0,
                'end_x': FLOOR_LENGTH,
                'y': y,
                'z': SERVICE_ELEVATION,
                'direction': '+X',
                'row_idx': row_idx,
                'is_serving': True,
            })
            if row_idx < ROWS - 1:
                chw_segments.append({
                    'start_x': FLOOR_LENGTH,
                    'end_x': FLOOR_LENGTH,
                    'y': ROW_Y_CENTERS[row_idx + 1],
                    'z': SERVICE_ELEVATION,
                    'direction': '-Y',
                    'row_idx': row_idx,
                    'is_serving': False,
                })
        else:
            chw_segments.append({
                'start_x': FLOOR_LENGTH,
                'end_x': 0.0,
                'y': y,
                'z': SERVICE_ELEVATION,
                'direction': '-X',
                'row_idx': row_idx,
                'is_serving': True,
            })
            if row_idx < ROWS - 1:
                chw_segments.append({
                    'start_x': 0.0,
                    'end_x': 0.0,
                    'y': ROW_Y_CENTERS[row_idx + 1],
                    'z': SERVICE_ELEVATION,
                    'direction': '+Y',
                    'row_idx': row_idx,
                    'is_serving': False,
                })
    for (crx, cry, cname) in crah_positions:
        nearest_row_idx = min(range(ROWS), key=lambda i: abs(ROW_Y_CENTERS[i] - cry))
        y = ROW_Y_CENTERS[nearest_row_idx]
        if crx < FLOOR_LENGTH / 2:
            connect_x = 0.0
            connect_dir = '+X'
        else:
            connect_x = FLOOR_LENGTH
            connect_dir = '-X'
        chw_segments.append({
            'start_x': connect_x,
            'end_x': crx,
            'y': cry,
            'z': SERVICE_ELEVATION,
            'direction': connect_dir,
            'row_idx': -1,
            'is_serving': False,
            'crah_name': cname,
            'crah_x': crx,
            'crah_y': cry,
        })
    chw_elements = []
    for seg in chw_segments:
        if seg.get('is_serving'):
            chw_name = 'CHW_row' + str(seg['row_idx'])
        else:
            chw_name = seg.get('crah_name', 'drop')
        chw_global_id = 'CHW_' + chw_name
        chw = model.create_entity(
            'IfcElement',
            GlobalId=chw_global_id,
            Name='CHW_' + chw_name,
            ObjectType='CHWPipe',
        )
        segment_length = abs(seg['end_x'] - seg['start_x'])
        mid_x = (seg['start_x'] + seg['end_x']) / 2
        chw_placement = create_placement(model, mid_x, seg['y'], seg['z'])
        chw.ObjectPlacement = chw_placement
        solid = model.create_entity(
            'IfcExtrudedAreaSolid',
            SweptArea=chw_profile,
            Depth=max(segment_length, 500),
        )
        rep = model.create_entity(
            'IfcRepresentation',
            Items=[solid],
            RepresentationIdentifier='Body',
            RepresentationType='Model',
        )
        add_pset_relationship(model, chw, 'CHWPipe')
        chw.Representation = rep
        chw_elements.append(chw)
    return chw_elements

# Main
def main():
    output_path = sys.argv[1] if len(sys.argv) > 1 else 'output/model.ifc'
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    model = ifcopenshell.file(schema='IFC4')
    storey = create_spatial_hierarchy(model)
    racks = create_racks(model)
    columns = create_columns(model)
    crahs = create_crahs(model)
    pdus = create_pdus(model)
    sprinklers = create_sprinklers(model)
    cable_tray_elements = create_cable_tray(model)
    busway_elements = create_busway(model)
    chw_elements = create_chilled_water(model, CRAH_POSITIONS)
    model.write(output_path)
    print('IFC model written to: ' + output_path)
    model2 = ifcopenshell.open(output_path)
    element_count = len(model2.by_type('IfcElement'))
    project_count = len(model2.by_type('IfcProject'))
    storey_count = len(model2.by_type('IfcBuildingStorey'))
    furniture_count = len(model2.by_type('IfcFurniture'))
    column_count = len(model2.by_type('IfcColumn'))
    airterminal_count = len(model2.by_type('IfcAirTerminal'))
    property_set_count = len(model2.by_type('IfcPropertySet'))
    rel_defines_count = len(model2.by_type('IfcRelDefinesByProperties'))
    print('Verification: opened model')
    print('  IfcElement count: ' + str(element_count))
    print('  IfcProject: ' + str(project_count))
    print('  IfcBuildingStorey: ' + str(storey_count))
    print('  IfcFurniture (racks): ' + str(furniture_count))
    print('  IfcColumn: ' + str(column_count))
    print('  IfcAirTerminal (CRAHs): ' + str(airterminal_count))
    print('  IfcPropertySet: ' + str(property_set_count))
    print('  IfcRelDefinesByProperties: ' + str(rel_defines_count))
    print('Model IFC4 schema: file opens successfully')

# Entry point
if __name__ == '__main__':
    main()
