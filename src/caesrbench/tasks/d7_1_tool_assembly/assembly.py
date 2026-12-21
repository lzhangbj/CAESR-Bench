"""Candidate rigid insert/spacer fixture and private terminal predicates.

This extends the mechanism, not its historical P2 evidence. Full robot servicing
and public visibility remain to be qualified. Initial configuration is private
judge state: agents must observe and remember the colored, arrow-marked spacers.
"""
from dataclasses import dataclass
import xml.etree.ElementTree as ET
import mujoco
import numpy as np
from .scene import build_xml, box, ring, vec, camera, Spec, RUNTIME


@dataclass(frozen=True)
class Configuration:
    swapped: bool = False
    red_reversed: bool = False
    blue_reversed: bool = True

    def placements(self):
        y = .058 if self.swapped else -.058
        return {'spacer_red': (y, self.red_reversed),
                'spacer_blue': (-y, self.blue_reversed)}


def assembly_xml(config=Configuration(), spec=Spec(), *, rod_rack="rear", grip_flanges=False, light_rod=False, guided_pusher=True):
    if rod_rack not in ("rear","axial","side_handle"):raise ValueError(rod_rack)
    root = ET.fromstring(build_xml(spec)); root.set('model', 'd71-insert-spacers-candidate-v1')
    world = root.find('worldbody')
    # Two visible underside ribs form a lift-off saddle around the fulcrum.
    # The lever remains a free body: these are contacts, never a joint or weld.
    world.find("geom[@name='fulcrum_stand']").set('size','.022 .006 .038')
    lever=world.find("body[@name='lever']")
    lever.set('pos','-.10 -.17 .095')
    # Stage the tool on two open rests, so acquisition does not first require
    # disengaging it from the closed latch. Both rests leave the grip accessible.
    box(world,'lever_rest_rear',(-.10,-.208,.045),(.018,.006,.045))
    box(world,'lever_rest_front',(-.10,-.085,.045),(.018,.008,.045))
    for sign in (-1,1):
        box(world,f'lever_rest_side_{sign}',(-.10+sign*.017,-.12,.075),(.003,.02,.026))
    box(world,'lever_rest_backstop',(-.10,-.195,.0435),(.018,.003,.0435))
    for sign in (-1,1):
        ET.SubElement(lever,'geom',name=f'lever_saddle_{sign}',type='capsule',
                      fromto=vec((-.012,sign*.014,-.011,.012,sign*.014,-.011)),
                      size='.006',mass='.005',rgba='.18 .26 .18 1')
    # Keep the physical frame outside the right hand's support insertion path.
    world.find("geom[@name='guide_column_0.14']").set('pos', '.175 .23 .135')
    world.find("geom[@name='guide_bridge']").set('pos', '.146 .055 .28')
    world.find("geom[@name='guide_bridge']").set('size', '.041 .187 .01')
    world.find("body[@name='pushrod']").set('pos','0 .32 .095')
    world.find("body[@name='pushrod']").set('quat','.7071067812 0 0 .7071067812')
    world.find("geom[@name='rod_rest']").set('pos','0 .302 .0435')
    world.find("geom[@name='rod_rest']").set('size','.018 .006 .0435')
    box(world,'rod_rest_front',(0,.405,.0455),(.018,.008,.0455))
    for sign in (-1,1):
        box(world,f'rod_rest_side_{sign}',(sign*.019,.31,.075),(.003,.02,.029))
    world.find("body[@name='pushrod']/geom[@name='pushrod_grip']").set('size','.04 .016 .012')
    box(world,'rod_rest_backstop',(0,.307,.0435),(.018,.003,.0435))
    box(world.find("body[@name='pushrod']"),'pushrod_collar',(-.018,0,0),(.012,.016,.008),'pushrod',mass='.008')
    if light_rod:
        world.find("body[@name='pushrod']/geom[@name='pushrod_shaft']").set('mass','.025')
        world.find("body[@name='pushrod']/geom[@name='pushrod_grip']").set('friction','1.0 .003 .0001')
    if grip_flanges:
        for x in (-.11,-.045):
            box(world.find("body[@name='pushrod']"),f'pushrod_flange_{x}',(x,0,0),(.003,.025,.025),'pushrod',mass='.005')
    if rod_rack == 'axial':
        world.find("body[@name='pushrod']").set('pos','-.12 .32 .095')
        world.find("body[@name='pushrod']").set('quat','.7071067812 .7071067812 0 0')
        world.find("geom[@name='rod_rest']").set('pos','-.215 .32 .0395')
        world.find("geom[@name='rod_rest']").set('size','.004 .018 .0395')
        world.find("geom[@name='rod_rest_front']").set('pos','-.035 .32 .0455')
        world.find("geom[@name='rod_rest_front']").set('size','.008 .018 .0455')
        for sign in (-1,1):
            g=world.find(f"geom[@name='rod_rest_side_{sign}']")
            g.set('pos',vec((-.13,.32+sign*.011,.075)));g.set('size','.02 .003 .038')
        world.find("geom[@name='rod_rest_backstop']").set('pos','-.133 .32 .0395')
        world.find("geom[@name='rod_rest_backstop']").set('size','.003 .018 .0395')
    if rod_rack=='side_handle':
        rod=world.find("body[@name='pushrod']");rod.set('quat','1 0 0 0')
        rod.find("geom[@name='pushrod_grip']").set('pos','-.02 -.07 0')
        rod.find("geom[@name='pushrod_grip']").set('size','.016 .04 .012')
        rod.find("geom[@name='pushrod_collar']").set('pos','-.02 -.018 0')
        rod.find("geom[@name='pushrod_collar']").set('size','.016 .012 .008')
        box(rod,'pushrod_handle_neck',(-.02,-.025,0),(.006,.025,.006),'pushrod',mass='.008')
        world.find("geom[@name='rod_rest']").set('pos','-.02 .302 .0435')
        world.find("geom[@name='rod_rest_front']").set('pos','.085 .32 .0455')
        world.find("geom[@name='rod_rest_front']").set('size','.008 .018 .0455')
        world.find("geom[@name='rod_rest_backstop']").set('pos','-.02 .307 .0435')
        for sign in (-1,1):
            side=world.find(f"geom[@name='rod_rest_side_{sign}']")
            side.set('pos',vec((-.02+sign*.019,.298,.075)));side.set('size','.003 .015 .029')
        box(world,'rod_rest_handle',(-.02,.215,.0415),(.018,.004,.0415))
    # 135 mm support clears the 134 mm pin head while requiring less overtravel
    # from the free lever; retain physical clearance checks for both directions.
    support=world.find("body[@name='support']")
    support.set('pos','.25 .063 .0675')
    support.find('geom').set('size','.018 .045 .0675')
    # A broad, low-friction foot lets the tall support slide without toppling.
    # Priority applies the foot material at floor contact; grip faces stay rough.
    box(support,'support_foot',(0,0,-.0635),(.045,.05,.004),'.3 .3 .3 1',
        mass='.06',friction='.25 .003 .0001',priority='1')
    # Enable the already-declared finite rolling friction for the cylindrical
    # pin, which otherwise retains tiny axial roll in the square bore.
    world.find("body[@name='pin']/geom[@name='pin_shaft']").set('condim','6')
    seat = world.find("geom[@name='plate_seat']")
    seat.set('pos', '0 0 .0035'); seat.set('size', '.04 .078 .0035')
    for sign in (-1,1):
        box(world,f'insert_side_rail_{sign}',(sign*.04,0,.0195),(.005,.078,.0125))
    plate = world.find("body[@name='plate']")
    box(plate, 'plate_core_contact', (0,0,-.015), (.018,.032,.007), 'plate', mass='.04')
    # Bottom .007 and top .033; the plate's central pad contacts the top face.
    for name, pos, color in [('old_core',(0,0,.020),'.15 .3 .48 1'),
                             ('new_core',(-.20,.24,.013),'.95 .8 .15 1')]:
        body = ET.SubElement(world,'body',name=name,pos=vec(pos))
        ET.SubElement(body,'freejoint',name=name+'_free')
        box(body,name+'_solid',(0,0,0),(.022,.042,.013),color,mass='.11')
    for name,(y,reversed_) in config.placements().items():
        body = ET.SubElement(world,'body',name=name,pos=vec((0,y,.027)),
                             quat='0 0 0 1' if reversed_ else '1 0 0 0')
        ET.SubElement(body,'freejoint',name=name+'_free')
        color='.8 .2 .2 1' if name=='spacer_red' else '.2 .65 .8 1'
        box(body,name+'_solid',(0,0,0),(.03,.009,.020),color,mass='.05')
        # Symmetric retaining lips overlap the insert's ends. A straight upward
        # extraction must displace the spacers; either marked heading still fits.
        for sign in (-1,1):
            box(body,name+f'_lip_mount_{sign}',(0,sign*.0125,.011),(.025,.0025,.004),color,mass='.004')
            ET.SubElement(body,'geom',name=name+f'_lip_{sign}',type='capsule',
                          fromto=vec((-.025,sign*.018,.011,.025,sign*.018,.011)),
                          size='.004',rgba=color,mass='.004')
        # Raised visual arrow, below contact tolerance, no collision or mass.
        box(body,name+'_arrow_stem',(-.002,0,.0201),(.010,.0015,.0001),'.08 .08 .08 1',mass='0',contype='0',conaffinity='0',group='2')
        for sign in (-1,1):
            geom=box(body,name+f'_arrow_head_{sign}',(.008,sign*.0025,.0201),(.005,.0012,.0001),'.08 .08 .08 1',mass='0',contype='0',conaffinity='0',group='2')
            geom.set('euler',vec((0,0,-sign*np.pi/4)))
    # A visible outlined storage area; it does not teleport or snap the old insert.
    for sign in (-1,1):
        box(world,f'old_core_tray_x_{sign}',(.18+sign*.065,.32,.006),(.003,.06,.006),'.4 .4 .4 1')
        box(world,f'old_core_tray_y_{sign}',(.18,.32+sign*.06,.006),(.065,.003,.006),'.4 .4 .4 1')
    camera(world,'stereo_right',(.672,-.986,.65),np.array([-.028,-.061,.1]))
    camera(world,'overhead',(0,-.10,1.15),np.array([0,.02,.025]))
    if guided_pusher:
        if rod_rack != "rear" or grip_flanges or light_rod:
            raise ValueError("Free-rod experiments require guided_pusher=False")
        for geom in list(world.findall('geom')):
            if geom.get('name','').startswith('rod_rest'):world.remove(geom)
        rod=world.find("body[@name='pushrod']")
        rod.set('pos','-.26 0 .12');rod.set('quat','1 0 0 0')
        rod.remove(rod.find('freejoint'))
        ET.SubElement(rod,'joint',name='pusher_slide',type='slide',axis='1 0 0',range='0 .13',
                      damping='.2',frictionloss='.5',armature='.005')
        rod.find("geom[@name='pushrod_shaft']").set('size','.004 .14')
        grip=rod.find("geom[@name='pushrod_grip']")
        grip.set('pos','-.055 0 0');grip.set('size','.02 .016 .016')
        rod.remove(rod.find("geom[@name='pushrod_collar']"))
        ring(world,'pusher_guide',-.13,.12,.008)
        box(world,'pusher_guide_stand',(-.13,0,.049),(.012,.022,.049))
    return ET.tostring(root,encoding='unicode')


class AssemblyWorld:
    def __init__(self, config=Configuration(), spec=Spec()):
        if mujoco.__version__ != RUNTIME: raise RuntimeError(f'Expected MuJoCo {RUNTIME}')
        self.config,self.spec=config,spec
        self.xml=assembly_xml(config,spec);self.model=mujoco.MjModel.from_xml_string(self.xml)
        self.data=mujoco.MjData(self.model);mujoco.mj_forward(self.model,self.data)
        self.ids={name:self.model.body(name).id for name in ('latch','plate','pin','lever','support','pushrod','old_core','new_core','spacer_red','spacer_blue')}
    def pos(self,name):return self.data.xpos[self.ids[name]].copy()
    def gate(self):return float(self.data.joint('latch_slide').qpos[0])


def terminal_predicates(model,data,config):
    """Private instantaneous checks. A runtime must require a continuous stable window.

Constructed judge states are suitable for testing these predicates, but never
count as a robot solution or same-episode recovery witness.
"""
    def near(name,target,tolerance):return np.linalg.norm(data.body(name).xpos-target)<tolerance
    def aligned(name,reversed_=False):
        r=data.body(name).xmat.reshape(3,3)
        return r[2,2]>np.cos(np.deg2rad(5)) and ((-1 if reversed_ else 1)*r[0,0])>np.cos(np.deg2rad(5))
    old_id=model.body('old_core').id
    bounds=[]
    for g in range(model.ngeom):
        if model.geom_bodyid[g]==old_id and model.geom_contype[g]:
            if model.geom_type[g]!=mujoco.mjtGeom.mjGEOM_BOX:raise ValueError('Core storage bounds require box components')
            extent=abs(data.geom_xmat[g].reshape(3,3)) @ model.geom_size[g]
            bounds.append((data.geom_xpos[g]-extent,data.geom_xpos[g]+extent))
    low=np.min([b[0] for b in bounds],axis=0);high=np.max([b[1] for b in bounds],axis=0)
    old_stored=bool(np.all(low[:2]>np.array([.18,.32])-[.062,.057]) and np.all(high[:2]<np.array([.18,.32])+[.062,.057]) and low[2]>-.002 and high[2]<.10)
    # Plain historical boxes permit all half-turn symmetries. A visible raised
    # service grip must face up; yaw half-turn and quaternion sign remain free.
    core_rotation=data.body('new_core').xmat.reshape(3,3)
    core_axes=abs(np.diag(core_rotation))
    keyed=mujoco.mj_name2id(model,mujoco.mjtObj.mjOBJ_GEOM,'new_core_grip')>=0
    core_aligned=bool(np.all(core_axes>np.cos(np.deg2rad(5)))) and (not keyed or core_rotation[2,2]>np.cos(np.deg2rad(5)))
    replacement=near('new_core',np.array([0,0,.020]),.003) and core_aligned and old_stored
    restored=all(near(name,np.array([0,y,.027]),.003) and aligned(name,rev) for name,(y,rev) in config.placements().items())
    closed=near('plate',np.array([0,0,.055]),.003) and aligned('plate') and near('pin',np.array([0,0,.12]),.004) and abs(float(data.joint('latch_slide').qpos[0]))<.001 and data.body('support').xpos[0]>.21
    # Check pin's long axis as well as position; its head makes the sign identifiable.
    closed=closed and data.body('pin').xmat.reshape(3,3)[0,0]>np.cos(np.deg2rad(5))
    moving_names=('old_core','new_core','spacer_red','spacer_blue','plate','pin','lever','support','pushrod')
    settled=bool(np.max(abs(data.qvel))<.02)
    hand_names=[model.body(i).name for i in range(model.nbody) if model.body(i).name.endswith('_hand_palm')]
    withdrawn=bool(hand_names)
    for name in hand_names:
        p=data.body(name).xpos
        withdrawn &= bool(abs(p[0])>.36 or abs(p[1])>.38 or p[2]>.40)
    touching=False
    guided=mujoco.mj_name2id(model,mujoco.mjtObj.mjOBJ_JOINT,'pusher_slide')>=0
    tools=('lever','support') if guided else ('lever','support','pushrod')
    stowed=not guided or abs(float(data.joint('pusher_slide').qpos[0]))<.002
    for name in tools:
        p=data.body(name).xpos
        on_lever_rest=name=='lever' and np.linalg.norm(p[:2]-[-.10,-.17])<.025
        stowed &= bool(abs(p[0])<.60 and abs(p[1])<.45 and 0.<p[2]<.10
                       and (abs(p[0])>.16 or abs(p[1])>.17 or on_lever_rest))
    for contact in data.contact:
        if contact.dist<=0:
            names=[model.body(model.geom_bodyid[g]).name for g in (contact.geom1,contact.geom2)]
            touching |= any('_hand_' in n for n in names) and any(n in moving_names or n=='latch' for n in names)
            if any(n in tools for n in names):
                for g,n in zip((contact.geom1,contact.geom2),names):
                    if n in moving_names and n not in tools or n=='latch':stowed=False
                    if n=='world' and model.geom(g).name not in ('workbench','rod_rest','pin_rest') and not model.geom(g).name.startswith(('lever_rest_','rod_rest_')):stowed=False
    independent=settled and withdrawn and stowed and not touching and not np.any(data.xfrc_applied) and not np.any(data.qfrc_applied) and model.neq==0
    return {name:bool(value) for name,value in dict(replacement=replacement,configuration=replacement and restored,
            closure=replacement and closed,independent_retention=replacement and restored and closed and independent).items()}


class StableTerminal:
    """Require each predicate continuously for half a simulated second.

Call once per physics step; skipped or reversed simulation time is an error,
so a single sampled good state cannot claim an unobserved stable interval.
    """
    def __init__(self, config=Configuration(), window=.5):
        if not np.isfinite(window) or window<=0:raise ValueError('Positive finite stability window required')
        self.config,self.window=config,float(window)
        self.previous_time=None
        self.durations={name:0. for name in ('replacement','configuration','closure','independent_retention')}
        self.previous_ok={name:False for name in self.durations}

    def update(self, model, data):
        now=float(data.time)
        dt=0. if self.previous_time is None else now-self.previous_time
        if dt<0 or dt>model.opt.timestep*1.01:raise ValueError('Terminal checker requires every monotonic physics step')
        self.previous_time=now
        current=terminal_predicates(model,data,self.config)
        for name,ok in current.items():
            self.durations[name]=self.durations[name]+dt if ok and self.previous_ok[name] else 0.
        self.previous_ok=current.copy()
        stable={name:seconds+1e-9>=self.window for name,seconds in self.durations.items()}
        return dict(instantaneous=current,stable=stable,quality_fraction=sum(stable.values())/4,success=all(stable.values()))
