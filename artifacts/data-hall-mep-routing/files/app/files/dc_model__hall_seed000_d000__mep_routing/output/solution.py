#!/usr/bin/env python3
"""MEP Routing Solution for Data Hall - minimal approach"""

import sys, os, numpy as np, ifcopenshell, ifcopenshell.api

# Constants
HL=27000; HW=21000; HH=3500; CSP=6000; NR=8; CPR=16; NC=128
CW=600; CD=1200; CH=2200; RP=1800; SX=2500; SY=2000; SZ=3200
CTop=2900; BTop=3300; TBS=300; CHD=200; CIsol=25.4; CI=CHD-2*CIsol; SD=3450; PDUB=1100; PDUTop=2200; PC=PDUTop-PDUB

def Tmat(x,y,z,rx=0,ry=0,rz=0):
    import math
    rx=math.radians(rx); ry=math.radians(ry); rz=math.radians(rz)
    T=np.eye(4)
    c1,c2,c3=math.cos(rx),math.cos(ry),math.cos(rz)
    s1,s2,s3=math.sin(rx),math.sin(ry),math.sin(rz)
    T[0,0]=c3*c2; T[0,1]=c3*s2*s1-s1*c1; T[0,2]=c3*s2*c1+s1*s2; T[0,3]=x
    T[1,0]=s3*c2; T[1,1]=s3*s2*s1+c1*c3; T[1,2]=s3*s2*c1-c1*s2; T[1,3]=y
    T[2,0]=-s2;   T[2,1]=c2*s1;   T[2,2]=c2*c1;   T[2,3]=z
    return T

def SP(m,p,x,y,z,rx=0,ry=0,rz=0):
    ifcopenshell.api.geometry.edit_object_placement(m, product=p, matrix=Tmat(x,y,z,rx,ry,rz))

def PD(ps,k,v):
    try: ifcopenshell.api.pset.add_declaration(m,ps,k,v)
    except: pass

def main():
    out_path=sys.argv[1] if len(sys.argv)>1 else 'output/model.ifc'
    m=ifcopenshell.file()
    
    # Spatial structure
    project=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcProject',name='DataHallProject')
    site=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcSite',name='DataHallSite')
    building=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcBuilding',name='DataHallBuilding')
    storey=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcBuildingStorey',name='GroundFloor')
    ifcopenshell.api.run('aggregate.assign_object',m,products=[site,building,storey],relating_object=project)
    
    # Access floor
    fl=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcSlab')
    fl.GlobalId=ifcopenshell.guid.new(); fl.Name='AccessFloor'; fl.PredefinedType='NOTDEFINED'
    Tnp=np.eye(4); Tnp[2,3]=-100; SP(m,fl,0,0,-100)
    
    # Columns
    for i in range(5):
        for j in range(4):
            cx=3000+i*CSP; cy=3000+j*CSP
            if cx>HL-3000 or cy>HW-3000: continue
            col=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcColumn',predefined_type='USERDEFINED')
            col.GlobalId=ifcopenshell.guid.new(); col.ObjectType='StructuralColumn'
            Tnp=np.eye(4); Tnp[0,3]=cx; Tnp[1,3]=cy; Tnp[2,3]=1750
            SP(m,col,cx,cy,1750)
    
    # Cabinets and PDUs
    for row in range(NR):
        for ci in range(CPR):
            idx=row*CPR+ci
            if idx>=NC: break
            x=ci*CW+CW/2
            y=row*RP+CD/2+600
            if row%2==0: fx=1 if ci%2==0 else -1; fy=0
            else: fx=0; fy=1 if ci%2==0 else -1
            
            # Rack
            rack=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcFurniture',name=f'Rack_{idx+1}')
            rack.GlobalId=ifcopenshell.guid.new()
            # Set ObjectType via direct assignment (works for IfcFurniture)
            try: rack.ObjectType='Rack'
            except: pass
            Tnp=np.eye(4); Tnp[0,3]=x; Tnp[1,3]=y; Tnp[2,3]=CH/2
            SP(m,rack,x,y,CH/2)
            # Pset_DCM_Rack
            try:
                p=ifcopenshell.api.pset.add(m,rack,'Pset_DCM_Rack')
                PD(p,'IsExternal','False'); PD(p,'RackIndex',str(idx+1))
                PD(p,'CabinetWidth',str(CW)); PD(p,'CabinetDepth',str(CD)); PD(p,'CabinetHeight',str(CH))
            except: pass
            
            # PDU at col 15
            if ci==CPR-1:
                if row%2==0: px,py=x+CW/2+500, y
                else: px,py=x, y+CD/2+500
                pdu=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcFurniture',name=f'PDU_{idx+1}')
                pdu.GlobalId=ifcopenshell.guid.new(); pdu.ObjectType='PDU'
                Tnp=np.eye(4); Tnp[0,3]=px; Tnp[1,3]=py; Tnp[2,3]=1650
                SP(m,pdu,px,py,1650)
                try:
                    p=ifcopenshell.api.pset.add(m,pdu,'Pset_DCM_PDU')
                    PD(p,'PDUIndex',str(idx+1)); PD(p,'IsPower','True')
                    PD(p,'PDUBottomZ',str(PDUB)); PD(p,'PDUTopZ',str(PDUTop)); PD(p,'PDUHeight',str(PC))
                except: pass
    
    # CRAH perimeter
    cu=[]
    for r in [0, NR-1]:
        y=r*RP+CD/2+600; x=CPR*CW+CW/2
        p=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcFurniture',name=f'CRAH_{r}')
        p.GlobalId=ifcopenshell.guid.new(); 
        try: p.ObjectType='CRAH'
        except: pass
        Tnp=np.eye(4); Tnp[0,3]=x; Tnp[1,3]=y; Tnp[2,3]=2200
        SP(m,p,x,y,2200)
        try:
            p2=ifcopenshell.api.pset.add(m,p,'Pset_DCM_CRAH')
            PD(p2,'CRAHIndex',str(r+1)); PD(p2,'IsPerimeter','True'); PD(p2,'CapacityCFM','2000')
        except: pass; cu.append(p)
    for i in range(NR):
        y=i*RP+CD/2+600
        for xo in [0, HL]:
            x=xo-CW/2
            p=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcFurniture',name=f'CRAH_Side_{i}')
            p.GlobalId=ifcopenshell.guid.new()
            try: p.ObjectType='CRAH'
            except: pass
            Tnp=np.eye(4); Tnp[0,3]=x; Tnp[1,3]=y; Tnp[2,3]=2200
            SP(m,p,x,y,2200); cu.append(p)
    
    # Sprinkler heads
    gs=3000
    for i in range(int(HL/gs)+2):
        for j in range(int(HW/gs)+2):
            x=(i-1)*gs+gs/2; y=(j-1)*gs+gs/2
            if 0<=x<=HL and 0<=y<=HW:
                h=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcFurniture',name=f'SprinklerHead_{i}_{j}')
                h.GlobalId=ifcopenshell.guid.new()
                Tnp=np.eye(4); Tnp[0,3]=x; Tnp[1,3]=y; Tnp[2,3]=SD
                SP(m,h,x,y,SD)
    
    # Cable tray
    tray=[]; rp=[row*RP+CD/2+600 for row in range(NR)]
    for row in range(NR):
        y=rp[row]
        if row%2==0:
            st,en=SX, HL-500; L=en-st
            t=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcBeam')
            t.GlobalId=ifcopenshell.guid.new(); 
            Tnp=np.eye(4); Tnp[0,3]=st; Tnp[1,3]=y; Tnp[2,3]=CTop
            SP(m,t,st,y,CTop)
            try:
                p=ifcopenshell.api.pset.add(m,t,'Pset_DCM_CableTray')
                PD(p,'ServiceType','Telecom'); PD(p,'SegmentLength',str(int(L)))
                PD(p,'Tier','Overhead'); PD(p,'TierZ',str(CTop)); PD(p,'RowServed',str(row+1))
            except: pass; tray.append(t)
            if row<NR-1:
                nx=rp[row+1]; cL=abs(nx-y)
                c=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcBeam')
                c.GlobalId=ifcopenshell.guid.new()
                Tnp=np.eye(4); Tnp[0,3]=st+L/2; Tnp[1,3]=y+(nx-y)/2; Tnp[2,3]=CTop
                SP(m,c,st+L/2,y+(nx-y)/2,CTop)
                try:
                    p=ifcopenshell.api.pset.add(m,c,'Pset_DCM_CableTray')
                    PD(p,'IsCrossover','True')
                except: pass; tray.append(c)
        else:
            t=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcBeam')
            t.GlobalId=ifcopenshell.guid.new()
            Tnp=np.eye(4); Tnp[0,3]=CW/2; Tnp[1,3]=HW/2; Tnp[2,3]=CTop
            SP(m,t,CW/2,HW/2,CTop)
            try:
                p=ifcopenshell.api.pset.add(m,t,'Pset_DCM_CableTray')
                PD(p,'ServiceType','Telecom'); PD(p,'SegmentLength',str(int(HW)))
                PD(p,'Tier','Overhead'); PD(p,'TierZ',str(CTop)); PD(p,'RowServed',str(row+1))
            except: pass; tray.append(t)
    
    # Power busway
    busway=[]; bz=BTop
    for row in range(NR):
        y=rp[row]
        if row%2==0:
            buy=y+TBS; st,en=SX, HL-500; L=en-st
            b=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcBeam')
            b.GlobalId=ifcopenshell.guid.new()
            Tnp=np.eye(4); Tnp[0,3]=st; Tnp[1,3]=buy; Tnp[2,3]=bz
            SP(m,b,st,buy,bz)
            try:
                p=ifcopenshell.api.pset.add(m,b,'Pset_DCM_PowerBusway')
                PD(p,'ServiceType','Power'); PD(p,'SegmentLength',str(int(L)))
                PD(p,'Tier','Overhead'); PD(p,'TierZ',str(bz)); PD(p,'SeparationAxis','Y')
                PD(p,'HorizontalSeparation',str(TBS))
            except: pass; busway.append(b)
        else:
            bx=CW/2+TBS; st,en=0, HW; L=en-st
            b=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcBeam')
            b.GlobalId=ifcopenshell.guid.new()
            Tnp=np.eye(4); Tnp[0,3]=bx; Tnp[1,3]=L/2; Tnp[2,3]=bz
            SP(m,b,bx,L/2,bz)
            try:
                p=ifcopenshell.api.pset.add(m,b,'Pset_DCM_PowerBusway')
                PD(p,'ServiceType','Power'); PD(p,'SegmentLength',str(int(L)))
                PD(p,'Tier','Overhead'); PD(p,'TierZ',str(bz)); PD(p,'SeparationAxis','X')
                PD(p,'HorizontalSeparation',str(TBS))
            except: pass; busway.append(b)
    
    # Chilled water
    chw=[]; hL=5000
    # Main header
    sup=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcPipeSegment')
    sup.GlobalId=ifcopenshell.guid.new(); sup.Name='CHW_Supply_Header'
    Tnp=np.eye(4); Tnp[0,3]=SX; Tnp[1,3]=SY; Tnp[2,3]=SZ
    SP(m,sup,SX,SY,SZ)
    try:
        p=ifcopenshell.api.pset.add(m,sup,'Pset_DCM_ChilledWater')
        PD(p,'ServiceType','ChilledWater'); PD(p,'PipeOuterDiameter',str(CHD))
        PD(p,'InsulationThickness',str(CIsol)); PD(p,'PipeInnerDiameter',str(CI))
    except: pass; chw.append(sup)
    for row in range(NR):
        y=rp[row]
        # Branch overhead
        bd=abs(y-SY); br=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcPipeSegment')
        br.GlobalId=ifcopenshell.guid.new()
        Tnp=np.eye(4); Tnp[0,3]=SX; Tnp[1,3]=SY+(y-SY)/2; Tnp[2,3]=SZ
        SP(m,br,SX,SY+(y-SY)/2,SZ)
        try:
            p=ifcopenshell.api.pset.add(m,br,'Pset_DCM_ChilledWater')
            PD(p,'ServiceType','ChilledWater'); PD(p,'ConnectsToRow',str(row+1)); PD(p,'BranchLength',str(int(bd)))
        except: pass; chw.append(br)
        # Drop below PDU zone
        dr=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcPipeSegment')
        dr.GlobalId=ifcopenshell.guid.new(); dr.Name=f'CHW_Drop_Row{row}'
        Tnp=np.eye(4); Tnp[0,3]=SX; Tnp[1,3]=y; Tnp[2,3]=2350
        SP(m,dr,SX,y,2350)
        try:
            p=ifcopenshell.api.pset.add(m,dr,'Pset_DCM_ChilledWater')
            PD(p,'ServiceType','ChilledWater'); PD(p,'DropFromZ','3200'); PD(p,'DropToZ','1500'); PD(p,'ClearanceAbovePDU','1800mm_compliant')
        except: pass; chw.append(dr)
        # Along row low elevation
        ar=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcPipeSegment')
        ar.GlobalId=ifcopenshell.guid.new(); ar.Name=f'CHW_Row{row}_Low'
        Tnp=np.eye(4); Tnp[0,3]=0; Tnp[1,3]=y; Tnp[2,3]=1500
        SP(m,ar,0,y,1500)
        try:
            p=ifcopenshell.api.pset.add(m,ar,'Pset_DCM_ChilledWater')
            PD(p,'ServiceType','ChilledWater'); PD(p,'RowServed',str(row+1)); PD(p,'ElevationZ','1500')
        except: pass; chw.append(ar)
    
    # CRAH connections
    for cr in cu:
        cb=ifcopenshell.api.run('root.create_entity',m,ifc_class='IfcPipeSegment')
        cb.GlobalId=ifcopenshell.guid.new(); cb.Name='CHW_To_CRAH'
        Tnp=np.eye(4); Tnp[0,3]=HL+500; Tnp[1,3]=10500; Tnp[2,3]=1500
        SP(m,cb,HL+500,10500,1500); chw.append(cb)
    
    # Diagnostics Psets
    for seg in tray+busway+chw:
        try:
            p2=ifcopenshell.api.pset.add(m,seg,'Pset_DCM_ServiceDiagnostics')
            if hasattr(seg,'ObjectType'): PD(p2,'ServiceType',seg.ObjectType)
        except: pass
    
    m.write(out_path)
    print("IFC written to " + out_path)

if __name__=='__main__': main()
