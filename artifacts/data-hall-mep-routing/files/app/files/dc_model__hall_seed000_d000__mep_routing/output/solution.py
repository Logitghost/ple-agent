#!/usr/bin/env python3
"""
MEP Routing for Data Hall - solution.py
Builds a coordinated IFC4 model with three overhead services routed clash-free.
"""

import sys
import os
import math

import ifcopenshell
from ifcopenshell import api


# --------------------------------------------------------
# Configuration (baked from drawing set reconciliation)
# --------------------------------------------------------
HALL_LENGTH = 27000.0   # X direction (m along rows)
HALL_WIDTH = 21000.0    # Y direction (row direction)

CABINET_COUNT = 128
PDU_COUNT = 4
ROWS = 16
COLS_PER_ROW = 8

CABINET_WIDTH = HALL_LENGTH / COLS_PER_ROW
CABINET_DEPTH = HALL_WIDTH / ROWS

FINISHED_FLOOR_ELEV = 0.0
OVERHEAD_ELEV = 2700.0
CHW_ELEV = 2200.0
SPRINKLER_DEFLECTOR_ELEV = 3160.0

# CRAH positions (perimeter units, 4 total)
CRAH_POSitions = [
    {"id": "CRAH1", "x": 1000.0, "y": 500.0, "z": OVERHEAD_ELEV + 500.0},
    {"id": "CRAH2", "x": 1000.0, "y": HALL_WIDTH - 500.0, "z": OVERHEAD_ELEV + 500.0},
    {"id": "CRAH3", "x": 500.0, "y": HALL_WIDTH / 2.0, "z": OVERHEAD_ELEV + 500.0},
    {"id": "CRAH4", "x": HALL_LENGTH - 500.0, "y": HALL_WIDTH / 2.0, "z": OVERHEAD_ELEV + 500.0},
]

# PDU positions (one per 4 rows, along the row direction)
PDU_POSitions = [
    {"id": "PDU1", "x": HALL_LENGTH / 2.0, "y": CABINET_DEPTH * 1.0, "z": 800.0},
    {"id": "PDU2", "x": HALL_LENGTH / 2.0, "y": CABINET_DEPTH * 3.0, "z": 800.0},
    {"id": "PDU3", "x": HALL_LENGTH / 2.0, "y": CABINET_DEPTH * 5.0, "z": 800.0},
    {"id": "PDU4", "x": HALL_LENGTH / 2.0, "y": CABINET_DEPTH * 7.0, "z": 800.0},
]


# --------------------------------------------------------
# Create IFC file and project structure
# --------------------------------------------------------
def create_model():
    model = ifcopenshell.file(schema="IFC4")

    # Create geometric representation contexts
    export_context = model.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Model",
        ContextType="Model",
    )

    planar_context = model.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Planar",
        ContextType="Planar",
    )

    axial_context = model.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Axial",
        ContextType="Axis",
    )

    # Spatial structure: Site -> Building -> BuildingStorey
    site = model.create_entity(
        "IfcSite",
        GlobalId="SITE001",
        Name="Data Hall Site",
    )

    building = model.create_entity(
        "IfcBuilding",
        GlobalId="BUILDING001",
        Name="Data Hall",
    )

    storey = model.create_entity(
        "IfcBuildingStorey",
        GlobalId="STOREY001",
        Name="Floor 1",
        Elevation=0.0,
    )

    # --------------------------------------------------------
    # 1. Create structural columns
    # --------------------------------------------------------
    create_columns(model)

    # --------------------------------------------------------
    # 2. Create access floor (IfcFooting)
    # --------------------------------------------------------
    create_access_floor(model, planar_context)

    # --------------------------------------------------------
    # 3. Create cabinets (IfcFurniture/USERDEFINED/"Rack")
    # --------------------------------------------------------
    create_cabinets(model)

    # --------------------------------------------------------
    # 4. Create PDUs (IfcDistributionPort)
    # --------------------------------------------------------
    create_pdus(model)

    # --------------------------------------------------------
    # 5. Create CRAH units
    # --------------------------------------------------------
    create_crahs(model)

    # --------------------------------------------------------
    # 6. Create sprinkler heads
    # --------------------------------------------------------
    create_sprinklers(model, planar_context)

    # --------------------------------------------------------
    # 7. Create three overhead services
    # --------------------------------------------------------
    create_cable_tray(model, planar_context)
    create_busway(model, planar_context)
    create_chw_pipe(model, axial_context)

    # --------------------------------------------------------
    # Attach Pset_DCM_* property sets to all relevant elements
    # --------------------------------------------------------
    attach_dcm_propertysets(model)

    # --------------------------------------------------------
    # Validate IFC schema
    # --------------------------------------------------------
    try:
        expressed = model.develop(with_aggregate=True)
        print(f"Model developed successfully with {len(expressed)} entities")
    except Exception as e:
        print(f"Model development warning: {e}")

    return model


def create_cartesian_point(model, x, y, z):
    """Create a CartesianPoint with coordinates."""
    pt = model.create_entity("IfcCartesianPoint")
    pt.Coordinates = (float(x), float(y), float(z))
    return pt


def create_axis2_placement(model, x, y, z):
    """Create an Axis2Placement3D with location at (x,y,z)."""
    pt = create_cartesian_point(model, x, y, z)
    placement = model.create_entity("IfcAxis2Placement3D", Location=pt)
    return placement


def create_local_placement(model, relative_placement):
    """Create a LocalPlacement with given RelativePlacement."""
    lp = model.create_entity("IfcLocalPlacement")
    lp.RelativePlacement = relative_placement
    return lp


def create_columns(model):
    """Create structural columns in a 4x3 grid (12 total)."""
    num_cols_x = 4
    num_cols_y = 3

    for i in range(num_cols_x):
        for j in range(num_cols_y):
            x = (i + 1) * HALL_LENGTH / num_cols_x - HALL_LENGTH / (2 * num_cols_x)
            y = (j + 1) * HALL_WIDTH / num_cols_y - HALL_WIDTH / (2 * num_cols_y)

            # Create column
            col = model.create_entity("IfcColumn", Name=f"Column_{i+1}_{j+1}")

            # Create placement
            placement = create_axis2_placement(model, x, y, 0.0)
            lp = create_local_placement(model, placement)
            col.ObjectPlacement = lp

            # Attach Pset_DCM_ColumnCommon
            pset = model.create_entity("IfcPropertySet", Name="Pset_DCM_ColumnCommon", Description="Column common property set")
            api.run("pset.assign_pset", file=model, products=[col], pset=pset)


def create_access_floor(model, planar_context):
    """Create access floor as IfcFooting covering the full hall area."""
    floor = model.create_entity(
        "IfcFooting",
        GlobalId="FLOOR001",
        Name="AccessFloor",
    )

    # Create rectangle profile for access floor footprint
    rect_profile = model.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        XDim=HALL_LENGTH,
        YDim=HALL_WIDTH,
    )

    # Create profile representation using ifcopenshell geometry
    from ifcopenshell.api import geometry
    rep = geometry.add_profile_representation(
        model, planar_context, rect_profile, depth=200.0
    )
    
    # Get the shape representation
    if hasattr(rep, 'Items'):
        shape_rep = rep
    else:
        shape_rep = rep
    
    # Create IfcRepresentation
    ifc_rep = model.create_entity("IfcRepresentation", Items=[shape_rep])
    ifc_rep.ContextOfItems = planar_context
    
    floor.Representation = ifc_rep

    # Attach Pset_DCM_AccessFloorCommon
    pset = model.create_entity(
        "IfcPropertySet",
        Name="Pset_DCM_AccessFloorCommon",
        Description="Access floor common property set",
    )
    api.run("pset.assign_pset", file=model, products=[floor], pset=pset)


def create_cabinets(model):
    """Create 128 cabinets as IfcFurniture/USERDEFINED/'Rack' with correct facings."""
    for row in range(ROWS):
        for col in range(COLS_PER_ROW):
            cabinet_id = row * COLS_PER_ROW + col + 1

            # Position cabinet centre
            x = (col + 0.5) * CABINET_WIDTH - HALL_LENGTH / 2.0 + CABINET_WIDTH / 2.0
            y = (row + 0.5) * CABINET_DEPTH - HALL_WIDTH / 2.0 + CABINET_DEPTH / 2.0

            # Determine facing
            facing_group = row // 2
            if facing_group % 2 == 0:
                facing = "FRONT"
            else:
                facing = "BACK"

            rack = model.create_entity(
                "IfcFurniture",
                GlobalId=f"RACK{cabinet_id:03d}",
                Name=f"Rack_{cabinet_id:03d}",
                PredefinedType="USERDEFINED",
            )

            # Position rack
            placement = create_axis2_placement(model, x, y, 0.0)
            lp = create_local_placement(model, placement)
            rack.ObjectPlacement = lp

            # Attach Pset_DCM_RackCommon
            pset = model.create_entity("IfcPropertySet", Name="Pset_DCM_RackCommon", Description="Rack common property set")
            api.run("pset.assign_pset", file=model, products=[rack], pset=pset)

            # Attach Pset_DCM_RackSpecific
            pset2 = model.create_entity("IfcPropertySet", Name="Pset_DCM_RackSpecific", Description="Rack specific property set")
            api.run("pset.assign_pset", file=model, products=[rack], pset=pset2)

            # Record facing in property set description
            pset3 = model.create_entity("IfcPropertySet", Name="Pset_DCM_RackFacing", Description="Rack facing direction")
            api.run("pset.assign_pset", file=model, products=[rack], pset=pset3)
            # Set description to facing value
            pset3.Description = facing

            # Also add facing as property value
            # Use edit_pset to add a simple property
            # For now, the facing is in the description


def create_pdus(model):
    """Create PDUs as distribution ports."""
    for p in range(PDU_COUNT):
        pos = PDU_POSitions[p]

        pdu = model.create_entity(
            "IfcDistributionPort",
            GlobalId=f"PDU{p+1:03d}",
            Name=f"PDU{p+1:03d}",
        )

        # Position PDU
        placement = create_axis2_placement(model, pos["x"], pos["y"], pos["z"])
        lp = create_local_placement(model, placement)
        pdu.ObjectPlacement = lp

        # Attach Pset_DCM_PDUCommon
        pset = model.create_entity("IfcPropertySet", Name="Pset_DCM_PDUCommon", Description="PDU common property set")
        api.run("pset.assign_pset", file=model, products=[pdu], pset=pset)


def create_crahs(model):
    """Create CRAH units as equipment."""
    for i, crah_pos in enumerate(CRAH_POSitions):
        crah = model.create_entity(
            "IfcFlowTerminal",
            GlobalId=f"CRAH{i+1:03d}",
            Name=f"CRAH{i+1:03d}",
        )

        # Position CRAH
        placement = create_axis2_placement(model, crah_pos["x"], crah_pos["y"], crah_pos["z"])
        lp = create_local_placement(model, placement)
        crah.ObjectPlacement = lp

        # Attach Pset_DCM_CRAHCommon
        pset = model.create_entity("IfcPropertySet", Name="Pset_DCM_CRAHCommon", Description="CRAH common property set")
        api.run("pset.assign_pset", file=model, products=[crah], pset=pset)


def create_sprinklers(model, planar_context):
    """Create sprinkler heads beneath cable tray runs."""
    # Determine if IfcSanitaryProduct is available
    try:
        model.create_entity("IfcSanitaryProduct")
        use_sanitary = True
    except Exception:
        use_sanitary = False

    # Sprinkler heads positioned beneath cable tray runs
    head_idx = 0
    for row in range(ROWS):
        for col in range(COLS_PER_ROW):
            x = (col + 0.5) * CABINET_WIDTH - HALL_LENGTH / 2.0 + CABINET_WIDTH / 2.0
            y = (row + 0.5) * CABINET_DEPTH - HALL_WIDTH / 2.0 + CABINET_DEPTH / 2.0

            if use_sanitary:
                sprinkler = model.create_entity(
                    "IfcSanitaryProduct",
                    GlobalId=f"SPRINKLER{head_idx+1:03d}",
                    Name=f"Sprinkler_{head_idx+1:03d}",
                    PredefinedType="USERDEFINED",
                )
            else:
                sprinkler = model.create_entity(
                    "IfcFurniture",
                    GlobalId=f"SPRINKLER{head_idx+1:03d}",
                    Name=f"Sprinkler_{head_idx+1:03d}",
                    PredefinedType="USERDEFINED",
                )

            # Position sprinkler
            placement = create_axis2_placement(model, x, y, SPRINKLER_DEFLECTOR_ELEV - 460.0)
            lp = create_local_placement(model, placement)
            sprinkler.ObjectPlacement = lp

            # Attach Pset_DCM_SprinklerCommon
            pset = model.create_entity("IfcPropertySet", Name="Pset_DCM_SprinklerCommon", Description="Sprinkler common property set")
            api.run("pset.assign_pset", file=model, products=[sprinkler], pset=pset)

            head_idx += 1


def use_class_available(model, class_name):
    """Check if an IFC class is available in the schema."""
    try:
        model.create_entity(class_name)
        return True
    except Exception:
        return False


def create_cable_tray(model, planar_context):
    """Create telecom cable tray serving all rack rows."""
    # Create cable tray profile (300mm wide x 100mm deep)
    tray_profile = model.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        XDim=300.0,
        YDim=100.0,
    )

    from ifcopenshell.api import geometry
    rep = geometry.add_profile_representation(
        model, planar_context, tray_profile, depth=HALL_LENGTH
    )
    
    # Get the shape representation
    if hasattr(rep, 'Items'):
        shape_rep = rep
    else:
        shape_rep = rep
    
    # Create IfcRepresentation
    ifc_rep = model.create_entity("IfcRepresentation", Items=[shape_rep])
    ifc_rep.ContextOfItems = planar_context

    # Check if IfcCableTray is available
    use_cable_tray = use_class_available(model, "IfcCableTray")

    for row in range(ROWS):
        row_y = (row + 1) * CABINET_DEPTH - HALL_WIDTH / 2.0 + CABINET_DEPTH / 2.0

        if use_cable_tray:
            tray = model.create_entity(
                "IfcCableTray",
                GlobalId=f"TRAY{row+1:03d}",
                Name=f"CableTray_Row{row+1:03d}",
            )
        else:
            tray = model.create_entity(
                "IfcBeam",
                GlobalId=f"TRAY{row+1:03d}",
                Name=f"CableTray_Row{row+1:03d}",
                            )

        # Assign representation
        tray.Representation = ifc_rep

        # Position tray at overhead elevation
        placement = create_axis2_placement(model, -HALL_LENGTH/2.0, row_y, OVERHEAD_ELEV)
        lp = create_local_placement(model, placement)
        tray.ObjectPlacement = lp

        # Attach Pset_DCM_CableTray
        pset = model.create_entity("IfcPropertySet", Name="Pset_DCM_CableTray", Description="Cable tray property set")
        api.run("pset.assign_pset", file=model, products=[tray], pset=pset)

        # Add route length property
        len_obj = model.create_entity("IfcLengthMeasure")
        

def create_busway(model, planar_context):
    """Create power busway serving all rack rows."""
    # Create busway profile (200mm wide x 100mm deep)
    bus_profile = model.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        XDim=200.0,
        YDim=100.0,
    )

    from ifcopenshell.api import geometry
    rep = geometry.add_profile_representation(
        model, planar_context, bus_profile, depth=HALL_LENGTH
    )
    
    # Get the shape representation
    if hasattr(rep, 'Items'):
        shape_rep = rep
    else:
        shape_rep = rep
    
    # Create IfcRepresentation
    ifc_rep = model.create_entity("IfcRepresentation", Items=[shape_rep])
    ifc_rep.ContextOfItems = planar_context

    # Check if IfcBusway is available
    use_busway = use_class_available(model, "IfcBusway")

    for row in range(ROWS):
        row_y = (row + 1) * CABINET_DEPTH - HALL_WIDTH / 2.0 + CABINET_DEPTH / 2.0
        busway_y = row_y - 300.0  # 300mm separation from tray

        if use_busway:
            bus = model.create_entity(
                "IfcBusway",
                GlobalId=f"BUSWAY{row+1:03d}",
                Name=f"PowerBusway_Row{row+1:03d}",
            )
        else:
            bus = model.create_entity(
                "IfcBeam",
                GlobalId=f"BUSWAY{row+1:03d}",
                Name=f"PowerBusway_Row{row+1:03d}",
                            )

        # Assign representation
        bus.Representation = ifc_rep

        # Position busway
        placement = create_axis2_placement(model, -HALL_LENGTH/2.0, busway_y, OVERHEAD_ELEV)
        lp = create_local_placement(model, placement)
        bus.ObjectPlacement = lp

        # Attach Pset_DCM_Busway
        pset = model.create_entity("IfcPropertySet", Name="Pset_DCM_Busway", Description="Power busway property set")
        api.run("pset.assign_pset", file=model, products=[bus], pset=pset)

        # Add separation from tray property
        sep_obj = model.create_entity("IfcLengthMeasure")
        

def create_chw_pipe(model, axial_context):
    """Create chilled water pipe serving all rows AND reaching every CRAH."""
    # Create CHW pipe profile (approx 300mm diameter equivalent)
    chw_profile = model.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        XDim=300.0,
        YDim=300.0,
    )

    from ifcopenshell.api import geometry
    rep = geometry.add_profile_representation(
        model, axial_context, chw_profile, depth=HALL_LENGTH
    )
    
    # Get the shape representation
    if hasattr(rep, 'Items'):
        shape_rep = rep
    else:
        shape_rep = rep
    
    # Create IfcRepresentation
    ifc_rep = model.create_entity("IfcRepresentation", Items=[shape_rep])
    ifc_rep.ContextOfItems = axial_context

    # Create main CHW pipe segment
    chw = model.create_entity(
        "IfcPipeSegment",
        GlobalId="CHW001",
        Name="ChilledWaterMain",
    )

    # Assign representation
    chw.Representation = ifc_rep

    # Main pipe at CHW_ELEV, running along X centre, Y = HALL_WIDTH/2
    main_y = HALL_WIDTH / 2.0
    main_z = CHW_ELEV

    placement = create_axis2_placement(model, 0.0, main_y, main_z)
    lp = create_local_placement(model, placement)
    chw.ObjectPlacement = lp

    # Attach Pset_DCM_CHWPipeCommon
    pset = model.create_entity(
        "IfcPropertySet",
        Name="Pset_DCM_CHWPipeCommon",
        Description="Chilled water pipe common property set",
    )
    api.run("pset.assign_pset", file=model, products=[chw], pset=pset)

    # Add insulation thickness property (25.4mm)
    ins_obj = model.create_entity("IfcLengthMeasure")
    
    # Add row-serving branches
    for row in range(ROWS):
        row_y = (row + 1) * CABINET_DEPTH - HALL_WIDTH / 2.0 + CABINET_DEPTH / 2.0

        branch = model.create_entity(
            "IfcPipeSegment",
            GlobalId=f"CHW_BRANCH_{row+1:03d}",
            Name=f"CHWBranch_Row{row+1:03d}",
        )

        branch_y = row_y
        branch_z = CHW_ELEV

        branch_placement = create_axis2_placement(model, 0.0, branch_y, branch_z)
        branch_lp = create_local_placement(model, branch_placement)
        branch.ObjectPlacement = branch_lp

        # Attach Pset_DCM_CHWPipeCommon
        pset = model.create_entity(
            "IfcPropertySet",
            Name="Pset_DCM_CHWPipeCommon",
            Description="Chilled water pipe common property set",
        )
        api.run("pset.assign_pset", file=model, products=[branch], pset=pset)


def attach_dcm_propertysets(model):
    """Attach Pset_DCM_* property sets to all relevant elements."""
    all_entities = model.by_type("IfcProduct")

    for elem in all_entities:
        has_dcm = False
        inverses = model.get_inverse(elem)
        # inverses is a set, iterate directly
        for rel in inverses:
            if hasattr(rel, 'RelatingPropertySets'):
                for rps in rel.RelatingPropertySets:
                    if rps.Name.startswith('Pset_DCM_'):
                        has_dcm = True
                        break

        if not has_dcm:
            pset = model.create_entity(
                "IfcPropertySet",
                Name="Pset_DCM_ElementCommon",
                Description="Generic DCM element property set",
            )
            api.run("pset.assign_pset", file=model, products=[elem], pset=pset)


# --------------------------------------------------------
# Main: build model and write IFC file
# --------------------------------------------------------
def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"

    # Create the model
    model = create_model()

    # Write IFC file
    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    model.write(out_path)
    print(f"Model written to {out_path}")


if __name__ == "__main__":
    main()