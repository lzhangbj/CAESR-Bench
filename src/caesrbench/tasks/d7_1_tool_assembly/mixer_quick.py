"""D7.1 quick-service candidate: replace a preassembled gearbox through a hinged lid.

The cassette is manufactured as one rigid replaceable unit. Only the two robots
have actuators; no grasp attachments, assisted seating or body-pose actions exist.
"""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

import xml.etree.ElementTree as ET
import numpy as np
from .mixer_probes import base_xml,geom,robot_world
from .scene import camera

PROFILE='d71-mixer-quick-service-dev-v1'
CONTROL_DT=.02
PHYSICS_DT=.0005
PHYSICS_REVISION='d71-quick-contact-v2'
REFERENCE_SECONDS=reference_ticks('D7.1')*CONTROL_DT
SEAT=np.array([.08,-.08,.22])
SPARE=np.array([.27,-.15,.22])
RETURN=np.array([.27,.02,.22])
LID_PIVOT=np.array([-.078,-.08,.158])

def fixture_xml():
    root,world=base_xml();root.set('model',PROFILE)
    root.find('option').attrib.update(timestep=str(PHYSICS_DT),noslip_iterations='0',impratio='100',tolerance='1e-8',iterations='60',ccd_tolerance='1e-8')
    root.find('default/geom').set('solref','.002 1')
    def socket(prefix,position,color):
        x,y,z=position;floor=z-.056
        geom(world,prefix+'_floor','box',(x,y,floor-.004),(.035,.040,.004),rgba=color)
        for axis,extent,span in ((0,.029,.042),(1,.034,.035)):
            for sign in (-1,1):
                pos=np.array([x,y,floor+.007]);pos[axis]+=sign*(extent+.003)
                size=np.array([span,span,.007]);size[axis]=.003
                geom(world,f'{prefix}_wall_{axis}_{sign}','box',pos,size,rgba=color)
    socket('receiver',SEAT,'.24 .27 .30 1')
    socket('spare_tray',SPARE,'.12 .4 .2 1')
    socket('return_tray',RETURN,'.45 .15 .1 1')
    for name,position in (('spare',SPARE),('return',RETURN)):
        z=(position[2]-.060)/2
        geom(world,name+'_tray_stand','box',(*position[:2],z),(.025,.03,z),rgba='.4 .42 .45 1')
    for name,position,color in [('old_gearbox',SEAT,'.65 .24 .12 1'),('new_gearbox',SPARE,'.15 .5 .28 1')]:
        b=ET.SubElement(world,'body',name=name,pos=' '.join(map(str,position)));ET.SubElement(b,'freejoint',name=name+'_free')
        geom(b,name+'_case','box',(0,0,-.04),(.025,.03,.015),mass='.09',rgba=color)
        geom(b,name+'_handle','box',(0,0,0),(.009,.014,.025),mass='.035',rgba='.12 .14 .17 1',solref='.002 1',priority='2')
        geom(b,name+'_target','box',(0,0,0),(.009,.014,.025),mass='0',contype='0',conaffinity='0',group='5',rgba='0 0 0 0')
        # Visible orientation stripe is on the surface, has no collision role.
        geom(b,name+'_stripe','box',(0,-.0301,-.04),(.015,.0001,.003),mass='0',contype='0',conaffinity='0',rgba='.95 .9 .3 1')
    lid=ET.SubElement(world,'body',name='service_lid',pos=' '.join(map(str,LID_PIVOT)))
    ET.SubElement(lid,'joint',name='lid_hinge',type='hinge',axis='0 -1 0',range='0 1.70',damping='.03',frictionloss='.015')
    # Light 115 g hood; center of mass follows the restored full cover.
    ET.SubElement(lid,'inertial',mass='.115',pos='.11 0 .052',diaginertia='.00028129 .00021033 .00011381',quat='0 .74354925 0 .66868117')
    geom(lid,'lid_handle','box',(.058,0,.132),(.009,.014,.025),mass='.025',rgba='.12 .14 .17 1',solref='.002 1',priority='2')
    geom(lid,'lid_target','box',(.058,0,.132),(.009,.014,.025),mass='0',contype='0',conaffinity='0',group='5',rgba='0 0 0 0')
    # Compact stationary drive motor and shaft inside the original head.
    geom(world,'drive_motor','cylinder',(-.023,-.104,.186),(.020,.030),quat='.70710678 0 .70710678 0',rgba='.28 .31 .33 1')
    geom(world,'drive_motor_shaft','cylinder',(.030,-.104,.186),(.003,.023),quat='.70710678 0 .70710678 0',rgba='.6 .63 .66 1')
    from .mixer_appliance import install
    install(root,world,lid)
    # Fixed overview and existing wrist cameras use the same declared mounts.
    world.remove(world.find("camera[@name='side']"));camera(world,'side',(.62,-.65,.65),np.array([.08,-.06,.16]))
    return ET.tostring(root,encoding='unicode')

def make_world():
    w=robot_world(fixture_xml=fixture_xml())
    root=ET.fromstring(w.xml)
    # Faster fingertip contact response limits transient self/tray penetration.
    # The three grasp surfaces retain 2 ms response at higher priority, preserving
    # opposed-force grip stability. All time constants are >= 2 physics steps.
    # Mirror parameters in the XML so independent replay uses the same physics.
    for body in root.iter('body'):
        name=body.get('name','')
        if name.startswith(('left_hand_','right_hand_')) and name.endswith('_tip'):
            for g in body.findall('geom'):
                g.set('solref','.001 1');g.set('priority','1')
                i=w.model.geom(g.get('name')).id
                w.model.geom_solref[i]=[.001,1];w.model.geom_priority[i]=1
    w.xml=ET.tostring(root,encoding='unicode')
    return w
