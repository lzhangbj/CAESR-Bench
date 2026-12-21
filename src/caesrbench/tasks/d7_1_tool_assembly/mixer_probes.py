"""Stand-mixer engineering probes, separate from historical fixture releases.

SI units. MuJoCo 3.3.2. Contact-driven mechanisms and joint-only robot control.
Constructed local starts are explicitly not full-episode feasibility evidence.
"""
import math
import xml.etree.ElementTree as E
import mujoco
import numpy as np
from .scene import vec, camera
from .robot import RobotWorld
from .compact import ARM_SCALE,HAND_SCALE

PITCH=.0007

def geom(parent,name,kind,pos,size,**kw):
    attrs=dict(name=name,type=kind,pos=vec(pos),size=vec(size),rgba='.55 .58 .60 1')
    attrs.update({k:str(v) for k,v in kw.items()});return E.SubElement(parent,'geom',**attrs)

def ring(parent,name,outer,inner,halfheight,pos=(0,0,0),segments=32,**kw):
    """Convex sectors leave a real hole; no convex hull closing the bore."""
    for i in range(segments):
        a=2*math.pi*i/segments;r=(outer+inner)/2
        g=geom(parent,name+'_'+str(i),'box',(pos[0]+r*math.cos(a),pos[1]+r*math.sin(a),pos[2]),((outer-inner)/2,r*math.tan(math.pi/segments)*1.01,halfheight),euler=vec((0,0,a)),**kw)

def base_xml():
    root=E.Element('mujoco',model='d71-mixer-mechanism-probes-v1')
    E.SubElement(root,'compiler',angle='radian',autolimits='true')
    E.SubElement(root,'option',timestep='.0005',integrator='implicitfast',cone='elliptic',impratio='10',iterations='100',noslip_iterations='5',tolerance='1e-10')
    default=E.SubElement(root,'default');E.SubElement(default,'geom',friction='.7 .003 .0001',condim='4',solref='.002 1',solimp='.95 .99 .0005',density='1500')
    E.SubElement(default,'joint',damping='.001')
    w=E.SubElement(root,'worldbody');geom(w,'table','box',(0,0,-.025),(.65,.55,.025),rgba='.3 .34 .33 1')
    camera(w,'review',(.65,-.8,.65),np.array((0,0,.18)));camera(w,'side',(.4,-.6,.35),np.array((0,0,.17)))
    return root,w

def mixer_envelope(w):
    geom(w,'mixer_base','ellipsoid',(0,.09,.025),(.18,.111,.025),rgba='.72 .70 .60 1')
    geom(w,'mixer_pedestal','box',(.12,.09,.15),(.036,.042,.12),rgba='.72 .70 .60 1')
    geom(w,'mixer_lower_head','box',(-.005,.09,.270),(.155,.052,.010),rgba='.72 .70 .60 1')
    # Bowl and beater are removed before service, a normal preparatory operation.

def object_xml(kind='gear',position=(-.08,-.12,.13),robot=True):
    root,w=base_xml();mixer_envelope(w)
    b=E.SubElement(w,'body',name=kind,pos=vec(position));E.SubElement(b,'freejoint',name=kind+'_free')
    if kind=='gear':
        ring(b,'gear_ring',.020,.005,.006,rgba='.82 .69 .43 1',density='1150')
        ring(b,'gear_hub',.008,.0045,.010,rgba='.45 .5 .55 1',density='7800')
        extent=(.020,.020,.006)
    elif kind=='washer':
        ring(b,'washer_ring',.009,.0045,.001,rgba='.7 .75 .8 1',density='7800')
        extent=(.009,.009,.001)
    elif kind in ('screwdriver','punch','hammer'):
        # Flattened ergonomic grip has a real 18 x 28 mm section, not an oversized handle.
        geom(b,kind+'_handle','box',(0,0,0),(.009,.014,.035),mass='.055',rgba='.08 .10 .11 1')
        if kind=='screwdriver':
            geom(b,'driver_shaft','cylinder',(0,0,-.059),(.003,-.035+.059),mass='.015')
            geom(b,'driver_blade','box',(0,0,-.086),(.0028,.0007,.003),mass='.002')
        elif kind=='punch':
            geom(b,'punch_shaft','cylinder',(0,0,-.052),(.003,.017),mass='.02')
            geom(b,'punch_tip','cylinder',(0,0,-.077),(.00175,.008),mass='.003')
            geom(b,'punch_cap','cylinder',(0,0,.039),(.009,.004),mass='.012')
        else:geom(b,'hammer_head','cylinder',(0,0,-.048),(.013,.024),euler='0 1.57079632679 0',mass='.12')
        extent=(.009,.014,.035)
    else:raise ValueError(kind)
    # Non-colliding bounding box is a grasp-search target, never physical support.
    geom(b,'grasp_target','box',(0,0,0),extent,contype='0',conaffinity='0',mass='0',rgba='0 0 0 0',group='5')
    bottom=position[2]-(.010 if kind=='gear' else .001 if kind=='washer' else .089 if kind=='screwdriver' else .085 if kind=='punch' else .061)
    # Narrow service pedestal leaves room for fingertip edges at small parts.
    if kind in ('gear','washer'):
        geom(w,'service_rest','cylinder',(position[0],position[1],bottom/2),(.0025,bottom/2),rgba='.25 .3 .3 1')
        geom(w,'service_spindle','cylinder',(position[0],position[1],bottom+.012),(.0035,.012),rgba='.4 .45 .5 1')
        # For gear, hub rests on a flat disk; washer supported beneath inner edge.
        for i in range(3):
            ang=2*math.pi*i/3
            geom(w,'rest_pad_'+str(i),'sphere',(position[0]+.006*math.cos(ang),position[1]+.006*math.sin(ang),bottom-.002),(.002,),rgba='.25 .3 .3 1')
    else:
        # Tool grip rests in a shallow holder, leaving the long handle accessible.
        geom(w,'service_rest','cylinder',(position[0],position[1],bottom/2),(.012,bottom/2),rgba='.25 .3 .3 1')
        for axis in [0,1]:
            for sign in [-1,1]:
                p=list(position);p[axis]+=sign*(extent[axis]+.0025);p[2]-=.028
                sz=[.013,.018,.007];sz[axis]=.002
                geom(w,'holder_%d_%d'%(axis,sign),'box',p,sz,rgba='.25 .3 .3 1')
    return E.tostring(root,encoding='unicode')

def robot_world(kind='gear',fixture_xml=None,left_base=(-.32,-.22,0),right_base=(.38,.25,0),**kwargs):
    w=RobotWorld(fixture_xml=fixture_xml or object_xml(kind,**kwargs),left_base=left_base,right_base=right_base,arm_scale=ARM_SCALE,hand_scale=HAND_SCALE)
    # Same explicit development gains as the existing service profile.
    for i in range(w.model.nu):
        if '_hand_' in w.model.actuator(i).name:
            w.model.actuator_gainprm[i,0]*=12
            w.model.actuator_biasprm[i,1]*=12
            w.model.actuator_biasprm[i,2]*=math.sqrt(12)
            w.model.actuator_forcerange[i]*=6
    # Serialize actual gains, so the witness can be independently replayed.
    root=E.fromstring(w.xml)
    for a in root.find('actuator'):
        if '_hand_' in a.get('name',''):
            a.set('kp',str(float(a.get('kp'))*12));a.set('kv',str(float(a.get('kv'))*math.sqrt(12)));a.set('forcerange',vec(np.fromstring(a.get('forcerange'),sep=' ')*6))
    w.xml=E.tostring(root,encoding='unicode')
    return w


def screw_xml(offset=0.,seated=True):
    root,w=base_xml();mixer_envelope(w)
    # Captive M4 x 0.7 fastener: helical equality is the thread kinematics.
    # Explicit friction is a declared low-preload service-fastener assumption.
    b=E.SubElement(w,'body',name='screw',pos='-.08 .04 .292')
    E.SubElement(b,'joint',name='screw_turn',type='hinge',axis='0 0 1',limited='false',frictionloss='.012',damping='.001')
    E.SubElement(b,'joint',name='screw_rise',type='slide',axis='0 0 1',range='0 .0035',damping='.1')
    geom(b,'screw_shank','cylinder',(0,0,-.010),(.002,.007),mass='.004',contype='0',conaffinity='0')
    # Slotted head is an actual open slot made from convex segments.
    for sign in [-1,1]:geom(b,'screw_head_'+str(sign),'box',(0,sign*.0023,0),(.004,.0015,.0017),mass='.002')
    eq=E.SubElement(root,'equality');E.SubElement(eq,'joint',name='thread_pitch',joint1='screw_rise',joint2='screw_turn',polycoef=f'0 {PITCH/(2*math.pi)} 0 0 0',solref='-100000000 -20000',solimp='.999999 .999999 .0001')
    tool=E.SubElement(w,'body',name='driver',pos=vec((-.08+offset,.04,.292+(.0002 if seated else .007))))
    E.SubElement(tool,'joint',name='driver_turn',type='hinge',axis='0 0 1',limited='false',damping='.001')
    E.SubElement(tool,'joint',name='driver_z',type='slide',axis='0 0 1',range='-.002 .012',damping='.1')
    geom(tool,'blade','box',(0,0,0),(.0028,.00065,.0015),mass='.003')
    geom(tool,'shaft','cylinder',(0,0,.022),(.003,.020),mass='.015')
    geom(tool,'handle','cylinder',(0,0,.065),(.012,.025),mass='.065',rgba='.06 .09 .10 1')
    act=E.SubElement(root,'actuator');E.SubElement(act,'position',name='turn_motor',joint='driver_turn',kp='1.5',kv='.08',forcerange='-.12 .12')
    E.SubElement(act,'motor',name='axial_load',joint='driver_z',gear='1',forcerange='-2 2')
    return E.tostring(root,encoding='unicode')


def pin_xml(offset=0.,hammer=True,friction=3.):
    root,w=base_xml()
    # Removed gearbox cartridge on an ordinary bored support; punch axis vertical.
    geom(w,'support','box',(0,0,.045),(.04,.04,.045),rgba='.25 .28 .3 1')
    # Pin guide is a prismatic idealization of a 4 mm press-fit bore.
    b=E.SubElement(w,'body',name='pin',pos='0 0 .13')
    E.SubElement(b,'joint',name='pin_travel',type='slide',axis='0 0 -1',range='0 .028',frictionloss=str(friction),damping='.08',solreffriction='.001 1',solimpfriction='.999 .999 .0001')
    geom(b,'retaining_pin','cylinder',(0,0,0),(.002,.012),mass='.008')
    # Actual annular support geometry has a through-hole; no pin/support overlap.
    ring(w,'cartridge',.019,.0023,.014,pos=(0,0,.128),density='7800')
    tool=E.SubElement(w,'body',name='punch',pos=vec((offset,0,.144)))
    E.SubElement(tool,'joint',name='punch_travel',type='slide',axis='0 0 -1',range='-.001 .04',damping='.08')
    geom(tool,'punch_point','cylinder',(0,0,.020),(.00175,.020),mass='.005')
    geom(tool,'punch_handle','cylinder',(0,0,.059),(.006,.019),mass='.035')
    geom(tool,'punch_strike_cap','cylinder',(0,0,.082),(.009,.004),mass='.015')
    if hammer:
        h=E.SubElement(w,'body',name='hammer',pos='0 0 .259')
        E.SubElement(h,'joint',name='hammer_stroke',type='slide',axis='0 0 -1',range='-.01 .07',damping='.05')
        geom(h,'hammer_face','cylinder',(0,0,0),(.012,.012),mass='.12')
        a=E.SubElement(root,'actuator');E.SubElement(a,'position',name='hammer_drive',joint='hammer_stroke',kp='150',kv='4',forcerange='-6 6')
    return E.tostring(root,encoding='unicode')


def robot_screw_xml():
    root=E.fromstring(screw_xml());w=root.find('worldbody')
    w.remove(w.find("body[@name='driver']"));root.remove(root.find('actuator'))
    donor=E.fromstring(object_xml('screwdriver',position=(-.08,.04,.379)))
    w.append(donor.find("worldbody/body[@name='screwdriver']"))
    return E.tostring(root,encoding='unicode')


def robot_pin_xml(guided=False):
    root=E.fromstring(pin_xml(hammer=False));w=root.find('worldbody');w.remove(w.find("body[@name='punch']"))
    donor=E.fromstring(object_xml('punch',position=(0,0,.253)))
    punch=donor.find("worldbody/body[@name='punch']")
    punch.find("geom[@name='punch_tip']").set('pos','0 0 -.089');punch.find("geom[@name='punch_tip']").set('size','.00175 .020')
    punch.find("geom[@name='punch_handle']").set('pos','-.085 0 0')
    punch.find("geom[@name='punch_handle']").set('quat','.707106781187 0 .707106781187 0')
    punch.find("geom[@name='grasp_target']").set('pos','-.085 0 0')
    punch.find("geom[@name='grasp_target']").set('quat','.707106781187 0 .707106781187 0')
    geom(punch,'punch_holder_bridge','cylinder',(-.035,0,0),(.004,.035),euler='0 1.57079632679 0',mass='.025')
    geom(punch,'punch_middle_shaft','cylinder',(0,0,0),(.006,.035),mass='.030')
    punch.find("geom[@name='punch_cap']").set('pos','0 0 .075')
    geom(punch,'punch_upper_neck','cylinder',(0,0,.053),(.004,.018),mass='.012')
    punch.find("geom[@name='grasp_target']").set('name','punch_target');w.append(punch)
    donor=E.fromstring(object_xml('hammer',position=(.105,0,.40)));hammer=donor.find("worldbody/body[@name='hammer']")
    hammer.find("geom[@name='hammer_head']").set('pos','0 0 -.105')
    geom(hammer,'hammer_neck','cylinder',(0,0,-.065),(.006,.03),mass='.02')
    hammer.set('quat','.707106781187 0 .707106781187 0');hammer.find("geom[@name='grasp_target']").set('name','hammer_target');w.append(hammer)
    if guided:
        punch.set('pos','0 0 .273')
        punch.find("geom[@name='punch_tip']").set('pos','0 0 -.099')
        punch.find("geom[@name='punch_tip']").set('size','.00175 .030')
        ring(w,'removable_punch_guide',.008,.0023,.014,pos=(0,0,.158),friction='.15 .001 .0001')
        # Guide is fixed to the bench support for this local candidate only.
    return E.tostring(root,encoding='unicode')
