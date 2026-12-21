"""Compact custom simulation robot; not a manufacturer-qualified Panda/Allegro.

Lengths scale by s, mass by s**3 and inertia by s**5 at constant density.
Rotational effort and servo gains scale by s**4 (gravity torque similarity).
Joint angles, angular slew, contact time constants and task tolerances stay fixed.
Historical full-size robot builders and evidence remain unchanged.
"""
import xml.etree.ElementTree as ET
import numpy as np
from .assembly import assembly_xml, Configuration
from .robot import RobotWorld

ARM_SCALE=.75
HAND_SCALE=.65
LEFT_BASE=(-.38,-.22,0.)
RIGHT_BASE=(.38,.25,0.)


def scale_robot_asset(root, scale):
    if not 0 < scale <= 1:raise ValueError('Expected scale in (0, 1]')
    def multiply(e,key,factor):
        if key in e.attrib:
            e.set(key,' '.join(format(float(v)*factor,'.12g') for v in e.get(key).split()))
    for e in root.iter():
        for key in ('pos','fromto'):multiply(e,key,scale)
        if e.tag in ('geom','site'):multiply(e,'size',scale)
        if e.tag=='mesh':
            if 'scale' not in e.attrib:e.set('scale','1 1 1')
            multiply(e,'scale',scale)
        for key in ('mass',):multiply(e,key,scale**3)
        for key in ('diaginertia','fullinertia','armature'):multiply(e,key,scale**5)
        for key in ('damping','stiffness','forcerange','kp','kv','gainprm','biasprm'):multiply(e,key,scale**4)
        for key in ('margin','gap'):multiply(e,key,scale)
        if e.tag=='joint' and e.get('type')=='slide':multiply(e,'range',scale)
    return root


def compact_world(config=Configuration()):
    return RobotWorld(fixture_xml=assembly_xml(config),right_base=RIGHT_BASE,left_base=LEFT_BASE,
                      arm_scale=ARM_SCALE,hand_scale=HAND_SCALE)


def controlled_compact_world(config=Configuration(), *, gain=1., effort=1., impratio=None, noslip_iterations=None, timestep=None, contact_time=None, layout='legacy'):
    """Explicit bounded actuator candidate, independent of geometric similarity.

    Factors other than one are development parameters, not measured hardware
    specifications. Preserve the original compact factory for historical runs.
    """
    import mujoco
    if not all(np.isfinite(x) and x > 0 for x in (gain, effort)):
        raise ValueError('Positive finite controller factors required')
    world = compact_world(config)
    root = ET.fromstring(world.xml)
    if layout not in ('legacy','service'):raise ValueError('Unknown fixture layout')
    if layout=='service':
        root.find("worldbody/body[@name='left_arm_link0']").set('pos','-.32 -.22 0')
        for geom in root.findall('worldbody/geom'):
            name=geom.get('name','')
            if name.startswith('lever_rest_side_'):
                pos=list(map(float,geom.get('pos').split()));pos[0]=-.10+np.sign(pos[0]+.10)*.022;geom.set('pos',' '.join(map(str,pos)))
            elif name.startswith('insert_side_rail_'):
                pos=list(map(float,geom.get('pos').split()));pos[0]=np.sign(pos[0])*.044;geom.set('pos',' '.join(map(str,pos)))
            elif name=='fulcrum':
                geom.set('size','.007 .022');geom.set('pos','.117 -.17 .113')
            elif name=='fulcrum_stand':
                geom.set('pos','.117 -.17 .053');geom.set('size','.006 .006 .053')
            elif name=='pin_rest':
                geom.set('pos','.28 -.12 .05');geom.set('size','.025 .025 .05')
        # Guide runs inside the latch instead of across the robot workspace.
        worldbody=root.find('worldbody')
        for geom in list(worldbody.findall('geom')):
            if geom.get('name','').startswith('guide_column_') or geom.get('name')=='guide_bridge':worldbody.remove(geom)
        ET.SubElement(worldbody,'geom',name='latch_guide_rail',type='box',pos='.117 .022 .09',size='.004 .004 .09',rgba='.3 .4 .5 1')
        latch=worldbody.find("body[@name='latch']")
        face=latch.find("geom[@name='blocking_face']")
        face.set('pos','0 -.009 0');face.set('size','.006 .026 .04')
        ET.SubElement(latch,'geom',name='latch_guide_rear',type='box',pos='0 .031 0',size='.006 .004 .04',rgba='.3 .4 .5 1',mass='0')
        for sign in (-1,1):
            ET.SubElement(latch,'geom',name=f'latch_guide_web_{sign}',type='box',pos=f'{sign*.0055} .022 0',size='.0005 .005 .04',rgba='.3 .4 .5 1',mass='0')
        support=worldbody.find("body[@name='support']")
        support.set('pos','.25 .115 .0675')
        support.find("geom[@name='support_block']").set('size','.018 .025 .0675')
        support.find("geom[@name='support_foot']").set('size','.045 .060 .004')
        support.find("geom[@name='support_foot']").set('pos','0 -.015 -.0635')
        ET.SubElement(support,'geom',name='support_tongue',type='box',pos='0 -.036 .0635',size='.018 .050 .004',mass='.025',rgba='.3 .3 .3 1')
        ET.SubElement(root.find('worldbody'),'geom',name='pin_storage_head_pad',type='box',pos='.426 -.12 .045',size='.014 .018 .045',rgba='.25 .29 .34 1')
        for name in ('spacer_red','spacer_blue'):
            root.find(f"worldbody/body[@name='{name}']/geom[@name='{name}_solid']").set('size','.024 .009 .020')
            body=root.find(f"worldbody/body[@name='{name}']")
            color=body.find('geom').get('rgba')
            ET.SubElement(body,'geom',name=name+'_grip_neck',type='box',pos='-.032 0 .013',size='.008 .006 .006',rgba=color,mass='.004')
            ET.SubElement(body,'geom',name=name+'_grip',type='box',pos='-.05 0 .028',size='.012 .009 .020',rgba=color,mass='.01',friction='.8 .006 .0001')
        # Shallow V cradle supports the flange during one-bearing insertion.
        # The 12 mm half-width clears the offset pull-tab neck, and the
        # cradle starts beyond the latch travel envelope.
        for sign in (-1,1):
            section=[(0.,.096),(.012*sign,.096),(.012*sign,.1102),(0.,.0982)]
            for part,ends in [('ramp',((.130,-.004),(.150,0.))),('rail',((.150,0.),(.240,0.)))]:
                vertices=[(x,y,z+dz) for x,dz in ends for y,z in section]
                mesh=f'pin_entry_cradle_{sign}_{part}'
                ET.SubElement(root.find('asset'),'mesh',name=mesh,vertex=' '.join(str(v) for p in vertices for v in p))
                ET.SubElement(worldbody,'geom',name=mesh,type='mesh',mesh=mesh,rgba='.3 .4 .5 1',friction='.25 .003 .0001')
        pin=root.find("worldbody/body[@name='pin']")
        shaft=pin.find("geom[@name='pin_shaft']")
        shaft.set('type','box');shaft.set('pos','.003 0 0');shaft.set('size','.087 .0065 .0065');shaft.set('mass','.097')
        for key in ('quat','euler','axisangle','fromto'):shaft.attrib.pop(key,None)
        vertices=[(x,y*h,z*h) for x,h in ((-.09,.0035),(-.084,.0065)) for y in (-1,1) for z in (-1,1)]
        ET.SubElement(root.find('asset'),'mesh',name='pin_lead_mesh',vertex=' '.join(str(v) for p in vertices for v in p))
        ET.SubElement(pin,'geom',name='pin_lead',type='mesh',mesh='pin_lead_mesh',mass='.003',rgba=shaft.get('rgba'))
        head=pin.find("geom[@name='pin_head']");head.set('mass','.018')
        # Circular flange keeps the locking clearance invariant under shaft roll.
        head.set('type','cylinder');head.set('size','.014 .006');head.set('euler','0 1.5707963267948966 0')
        ET.SubElement(pin,'geom',name='pin_pull_neck',type='box',pos='.087 -.025 .005',size='.009 .011 .005',mass='.002',rgba=head.get('rgba'))
        ET.SubElement(pin,'geom',name='pin_pull_tab',type='box',pos='.080 -.045 -.005',size='.010 .009 .020',mass='.005',rgba='.12 .14 .16 1',friction='.8 .005 .0001')
        rod=root.find("worldbody/body[@name='pushrod']")
        shaft=rod.find("geom[@name='pushrod_shaft']")
        shaft.set('pos','-.002 0 0');shaft.set('size','.004 .138');shaft.set('mass','.069')
        ET.SubElement(rod,'geom',name='pushrod_tip',type='sphere',pos='.136 0 0',size='.004',mass='.001',rgba=shaft.get('rgba'))
        for name in ('old_core','new_core'):
            core=root.find(f"worldbody/body[@name='{name}']")
            solid=core.find(f"geom[@name='{name}_solid']")
            solid.set('pos','0 0 -.007');solid.set('size','.022 .042 .006');solid.set('mass','.09')
            ET.SubElement(core,'geom',name=name+'_grip',type='box',pos='0 0 .013',size='.018 .009 .014',mass='.02',rgba=solid.get('rgba'))
        lever=root.find("worldbody/body[@name='lever']")
        lever.find("geom[@name='lever_grip']").set('friction','.8 .005 .0001')
        lever.remove(lever.find("geom[@name='lever_saddle_1']"))
        bar=lever.find("geom[@name='lever_bar']");bar.set('mass','.10')
        ET.SubElement(lever,'geom',name='lever_transport_grip',type='box',pos='0 0 .012',size='.016 .035 .017',mass='.02',rgba=bar.get('rgba'))
        plate=root.find("worldbody/body[@name='plate']")
        plate.remove(plate.find("geom[@name='plate_core_contact']"))
        plate.find("geom[@name='plate_deck']").set('mass','.29')
        ET.SubElement(plate,'geom',name='plate_grip',type='box',pos='0 0 .100',size='.012 .022 .014',rgba='.55 .58 .62 1',mass='.02')
    if timestep is not None:
        if not np.isfinite(timestep) or timestep<=0:raise ValueError('Positive timestep required')
        root.find('option').set('timestep',str(timestep))
    if contact_time is not None:
        step=float(root.find('option').get('timestep'))
        if not np.isfinite(contact_time) or contact_time<2*step:raise ValueError('Contact time must be at least two physics steps')
        root.find('default/geom').set('solref',f'{contact_time} 1')
    if impratio is not None:
        if not np.isfinite(impratio) or impratio<=0:raise ValueError('Positive impratio required')
        root.find('option').set('impratio',str(impratio))
    if noslip_iterations is not None:
        if type(noslip_iterations) is not int or noslip_iterations<0:raise ValueError('Nonnegative noslip_iterations required')
        root.find('option').set('noslip_iterations',str(noslip_iterations))
    for actuator in root.find('actuator'):
        if '_hand_' in actuator.get('name', ''):
            actuator.set('kp', str(float(actuator.get('kp'))*gain))
            actuator.set('kv', str(float(actuator.get('kv'))*np.sqrt(gain)))
            actuator.set('forcerange', ' '.join(str(float(x)*effort) for x in actuator.get('forcerange').split()))
    qpos, ctrl = world.data.qpos.copy(), world.data.ctrl.copy()
    world.xml = ET.tostring(root, encoding='unicode')
    world.model = mujoco.MjModel.from_xml_string(world.xml)
    world.data = mujoco.MjData(world.model)
    world.data.qpos[:] = qpos
    if layout=='service':
        adr=world.model.jnt_qposadr[world.model.body_jntadr[world.model.body('support').id]]
        world.data.qpos[adr+1]=.115
    world.data.ctrl[:] = ctrl
    mujoco.mj_forward(world.model, world.data)
    return world


def service_world(config=Configuration(), *, timestep=.001):
    """Current explicit development profile; full-task qualification is separate."""
    return controlled_compact_world(config, gain=12., effort=6., impratio=10.,
        noslip_iterations=10, timestep=timestep, contact_time=.002, layout='service')
