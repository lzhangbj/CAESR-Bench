"""Official Fetch URDF adaptation and bounded joint/traction mechanism probe.

Private maintainer code, not a task SDK. SI units. No mocap/weld grasp.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco
import numpy as np

ARM = ["shoulder_pan_joint", "shoulder_lift_joint", "upperarm_roll_joint", "elbow_flex_joint",
       "forearm_roll_joint", "wrist_flex_joint", "wrist_roll_joint"]
FINGERS = ["r_gripper_finger_joint", "l_gripper_finger_joint"]
WHEELS = ["l_wheel_joint", "r_wheel_joint"]
RADIUS = 0.0603
HALF_TRACK = 0.18738
DT = 0.001


def make_scene(source: Path, out: Path, cart=True, robots=1, timestep=DT) -> Path:
    src = ET.parse(source / "import.xml").getroot()
    root = ET.Element("mujoco", model="d74_fetch_mechanism_probe")
    ET.SubElement(root, "compiler", angle="radian", meshdir=str(((source / "meshes") if (source / "meshes").is_dir() else source).resolve()), fusestatic="false")
    ET.SubElement(root, "option", timestep=str(timestep), integrator="implicitfast", iterations="100", cone="elliptic", impratio="10", gravity="0 0 -9.81")
    visual = ET.SubElement(root, "visual")
    ET.SubElement(visual, "global", offwidth="960", offheight="720")
    ET.SubElement(visual, "headlight", ambient="0.3 0.3 0.3", diffuse="0.6 0.6 0.6", specular="0.1 0.1 0.1")
    default = ET.SubElement(root, "default")
    ET.SubElement(default, "geom", friction="0.8 0.005 0.0001", solref="0.01 1", solimp="0.95 0.99 0.001", condim="3")
    root.append(copy.deepcopy(src.find("asset")))
    world = ET.SubElement(root, "worldbody")
    ET.SubElement(world, "light", pos="0 -1 3", dir="0 0 -1", diffuse="0.8 0.8 0.8")
    ET.SubElement(world, "geom", name="floor", type="plane", size="5 5 0.1", rgba="0.35 0.39 0.42 1", contype="4", conaffinity="0")
    # Fixed height is supported by the public planar assumption, not ground penalty forces.
    # The equivalent wheel model supplies bounded tangential forces below.
    contact = ET.SubElement(root, "contact")
    actuators = ET.SubElement(root, "actuator")
    exclusions = []
    for index in range(robots):
        prefix = f"r{index}/"
        robot = copy.deepcopy(src.find("worldbody/body"))
        for element in robot.iter():
            if "name" in element.attrib:
                element.set("name", prefix + element.get("name"))
        robot.set("pos", f"0 {index * 1.5} 0.005")
        for name, kind, axis in [("base_x", "slide", "1 0 0"), ("base_y", "slide", "0 1 0"), ("base_yaw", "hinge", "0 0 1")]:
            ET.SubElement(robot, "joint", name=prefix+name, type=kind, axis=axis, damping="0")
        for body in robot.iter("body"):
            name = body.get("name").removeprefix(prefix)
            for geom in body.findall("geom"):
                geom.set("contype", "1"); geom.set("conaffinity", "3")
                geom.set("rgba", "0.68 0.72 0.76 1")
                if "wheel" in name: geom.set("rgba", "0.08 0.09 0.1 1")
                if "finger" in name:
                    # Smooth contact proxy matches official mesh AABB; mesh retained for visual.
                    vgeom=copy.deepcopy(geom);vgeom.set("name",geom.get("name")+"_visual")
                    vgeom.set("contype","0");vgeom.set("conaffinity","0");body.append(vgeom)
                    geom.attrib.pop("mesh",None);geom.attrib.pop("quat",None)
                    # The supplier finger AABBs overlap by 0.6 mm at zero aperture.
                    # Inset each inner proxy face by 0.4 mm to avoid artificial box-box interpenetration.
                    geom.set("type","box");geom.set("size","0.03 0.00695 0.01315")
                    geom.set("pos",f"0.001 {-0.008775 if name.startswith('r_') else 0.008775} 0")
                    geom.set("rgba","0 0 0 0");geom.set("friction","0.8 0.005 0.0001")
                    geom.set("solref","0.004 1")
                    body.find("inertial").set("pos",geom.get("pos"))
            if name in ("bellows_link", "bellows_link2"):
                # Flexible overlapping protective covers are visual only, no rigid barriers.
                for geom in body.findall("geom"):
                    geom.set("contype", "0"); geom.set("conaffinity", "0")
                for joint in list(body.findall("joint")):body.remove(joint)
            if name == "head_camera_rgb_optical_frame":
                ET.SubElement(body, "camera", name=prefix+"head_rgb", quat="0 1 0 0", fovy="60")
            if name == "gripper_link":
                ET.SubElement(body, "site", name=prefix+"grip", size="0.005", rgba="0 0 0 0")
                ET.SubElement(body, "camera", name=prefix+"wrist_rgb", pos="-0.12 -0.09 0.1", xyaxes="0.6 -0.8 0 0.444 0.333 0.833", fovy="65")
        # Explicit overlapping telescopic/connected covers, no blanket robot collision mask.
        for a,b,reason in [("torso_lift_link", "torso_fixed_link", "telescoping lift housings overlap"),
                            ("torso_lift_link", "shoulder_pan_link", "shoulder bearing intersects lift housing")]:
            ET.SubElement(contact, "exclude", body1=prefix+a, body2=prefix+b)
            exclusions.append(dict(body1=prefix+a, body2=prefix+b, reason=reason))
        world.append(robot)
        for joint in robot.iter("joint"):
            name = joint.get("name").removeprefix(prefix)
            if name.startswith("base_"):continue
            # Effort ranges imported from the official URDF; no added gravity actuator.
            effort = joint.get("actuatorfrcrange")
            if name in FINGERS:
                # Implicit velocity servo avoids explicit stiff derivative chatter.
                ET.SubElement(actuators, "general", name=prefix+name, joint=prefix+name,
                              ctrlrange="-0.04 0.04", ctrllimited="true", forcerange=effort,
                              forcelimited="true", gainprm="800", biastype="affine", biasprm="0 0 -800")
            else:
                ET.SubElement(actuators, "motor", name=prefix+name, joint=prefix+name,
                              ctrlrange=effort, ctrllimited="true")
            joint.set("armature", "0.005" if name in ARM else "0.001")
            if name in FINGERS:joint.set("damping", "100")
            if name in WHEELS:joint.set("damping", "0.01")
        if cart:
            box = ET.SubElement(world, "body", name=prefix+"cart", pos=f"1.2 {index * 1.5} 0")
            ET.SubElement(box, "inertial", pos="0 0 0.25", mass="5", diaginertia="0.18 0.18 0.15")
            for name,kind,axis in [("cart_x","slide","1 0 0"),("cart_y","slide","0 1 0"),("cart_yaw","hinge","0 0 1")]:
                ET.SubElement(box,"joint",name=prefix+name,type=kind,axis=axis,damping="0")
            attrs=dict(contype="2",conaffinity="3",rgba="0.72 0.38 0.12 1")
            ET.SubElement(box,"geom",name=prefix+"cart_box",type="box",pos="0 0 0.25",size="0.18 0.2 0.25",**attrs)
            ET.SubElement(box,"geom",name=prefix+"cart_upright",type="box",pos="-0.13 0 0.65",size="0.025 0.08 0.15",**attrs)
            ET.SubElement(box,"geom",name=prefix+"handle",type="box",pos="-0.28 0 0.85",size="0.015 0.012 0.06",**attrs)
            for z in [0.79,0.91]:
                ET.SubElement(box,"geom",type="capsule",fromto=f"-0.28 0 {z} -0.13 0 {z}",size="0.01",**attrs)
    path=out / "scene.xml"
    ET.indent(root);ET.ElementTree(root).write(path)
    (out/"adaptation.json").write_text(json.dumps(dict(
        exclusions=exclusions, parent_filter="MuJoCo default immediate parent/welded-body filtering retained",
        visual_only_covers=["bellows_link", "bellows_link2"],
        base="x/y/yaw only; bounded differential wheel traction, no kinematic pose updates",
        cart="5 kg planar fixture with measured-force handle; equivalent floor dry friction coefficient 0.12",
        visuals="Official collision meshes, not final render assets",
        finger_contact="Official STL AABB contact proxies, inner face inset 0.4 mm to remove overlapping enclosing boxes at zero aperture; mesh retained as visual, estimated COM at original box center", control="URDF effort caps; targets slew at 80% velocity limits; arm PD and bounded gravity feedforward, implicit finger velocity servo",
        camera="Official head RGB mount; task-added wrist RGB; no depth output",
    ),indent=2)+"\n")
    return path


class Probe:
    def __init__(self, scene: Path, source: Path):
        self.m=mujoco.MjModel.from_xml_path(str(scene));self.d=mujoco.MjData(self.m)
        self.robot_count=sum(1 for j in range(self.m.njnt) if self.m.joint(j).name.endswith('/base_yaw'))
        self.limits={}
        for j in ET.parse(source/'fetch.urdf').getroot().findall('joint'):
            limit=j.find('limit')
            if limit is not None:self.limits[j.get('name')]=float(limit.get('velocity'))
        self.targets={};self.filtered={};self.commands={i:(0.,0.) for i in range(self.robot_count)}
        for i in range(self.robot_count):
            p=f'r{i}/'
            initial=dict(torso_lift_joint=.12,head_pan_joint=0,head_tilt_joint=.35,
                         shoulder_pan_joint=0,shoulder_lift_joint=1.12516827474,upperarm_roll_joint=0,
                         elbow_flex_joint=-2.04943021299,forearm_roll_joint=0,wrist_flex_joint=.92426189557,wrist_roll_joint=0,
                         r_gripper_finger_joint=.04,l_gripper_finger_joint=.04)
            for name,val in initial.items():
                j=self.m.joint(p+name);self.d.qpos[j.qposadr[0]]=val
                self.targets[p+name]=val;self.filtered[p+name]=val
        mujoco.mj_forward(self.m,self.d)
        self.initial_qpos=self.d.qpos.copy()
        self.max_penetration=0.;self.max_effort_ratio=0.;self.max_speed_ratio=0.
        self.planar_devices=[]
        for j in range(self.m.njnt):
            name=self.m.joint(j).name
            if name.endswith('/cart_x'):
                prefix=name.removesuffix('cart_x')
                self.planar_devices.append((prefix,float(self.m.body_mass[self.m.body(prefix+'cart').id])))
        self.nonadjacent_contacts=set()
        self.speed_peaks={}
        self.base_mass={i:float(self.m.body_subtreemass[self.m.body(f'r{i}/base_link').id]) for i in range(self.robot_count)}
        # Cache immutable model lookups; force equations and integration order stay identical.
        self._joints={self.m.joint(j).name:self.m.joint(j) for j in range(self.m.njnt)}
        self._actuators={self.m.actuator(j).name:self.m.actuator(j) for j in range(self.m.nu)}
        self._bodies={self.m.body(j).name:self.m.body(j) for j in range(self.m.nbody)}
        self._geom_body_names=[self.m.body(self.m.geom_bodyid[g]).name for g in range(self.m.ngeom)]
        self._control_parameters={}
        for name in self.targets:
            local=name.split('/')[1]
            if local in FINGERS:kp,kd=1800.,12.
            elif local=='torso_lift_joint':kp,kd=3000.,150.
            elif local in ('head_pan_joint','head_tilt_joint'):kp,kd=8.,1.
            elif local=='wrist_roll_joint':kp,kd=500.,8.
            else:kp,kd=500.,35.
            j=self._joints[name];a=self._actuators[name].id
            self._control_parameters[name]=(local,j.qposadr[0],j.dofadr[0],self.limits[local]*.8,kp,kd,a,*self.m.actuator_ctrlrange[a],self.m.jnt_actfrcrange[j.id,1])

        # Independent joint servos share one vector operation. Keep dictionaries
        # as the checkpoint/control interface, and preserve the scalar arithmetic order.
        self._control_names=tuple(self.targets)
        parameters=[self._control_parameters[name] for name in self._control_names]
        self._control_arrays=tuple(
            np.array([row[column] for row in parameters],dtype=int if column in (1,2,6) else float)
            for column in range(1,10)
        )+(np.array([self.limits[row[0]] for row in parameters]),
           np.array([row[0] in FINGERS for row in parameters]))
        self._peak_ratios=np.zeros(len(parameters))
        self._device_drag=[(self._joints[prefix+name].dofadr[0],limit)
            for prefix,mass in self.planar_devices
            for name,limit in [('cart_x',mass*9.81*.12),('cart_y',mass*9.81*.12),('cart_yaw',.14*mass)]]


    def set_targets(self, robot: int, values: dict):
        for name,val in values.items():
            j=self.m.joint(f'r{robot}/'+name)
            if self.m.jnt_limited[j.id]:val=float(np.clip(val,*self.m.jnt_range[j.id]))
            self.targets[f'r{robot}/'+name]=float(val)

    def step(self):
        m,d=self.m,self.d
        for name in ('qpos','qvel','qacc'):
            if not np.isfinite(getattr(d,name)).all():raise RuntimeError('nonfinite '+name)
        if not np.isfinite(d.time):raise RuntimeError('nonfinite simulation time')
        before=float(d.time)
        warnings=d.warning.number.copy()
        d.qfrc_applied[:]=0
        names=self._control_names
        q,v,rate,kp,kd,act,lo,hi,effort,limit,fingers=self._control_arrays
        previous=np.fromiter((self.filtered[name] for name in names),float,count=len(names))
        target=np.fromiter((self.targets[name] for name in names),float,count=len(names))
        filtered=previous+np.maximum(-rate*m.opt.timestep,np.minimum(rate*m.opt.timestep,target-previous))
        self.filtered.update(zip(names,filtered.tolist()))
        u=kp*(filtered-d.qpos[q])-kd*d.qvel[v]+d.qfrc_bias[v]
        u[fingers]=8*(filtered[fingers]-d.qpos[q[fingers]])
        d.ctrl[act]=np.maximum(lo,np.minimum(hi,u))
        self.max_effort_ratio=max(self.max_effort_ratio,float(np.max(np.abs(d.actuator_force[act])/effort)))
        speeds=np.abs(d.qvel[v])/limit
        self.max_speed_ratio=max(self.max_speed_ratio,float(np.max(speeds)))
        for ix in np.flatnonzero(speeds>self._peak_ratios):
            self._peak_ratios[ix]=speeds[ix]
            self.speed_peaks[names[ix]]=dict(ratio=float(speeds[ix]),time=float(d.time),speed=float(d.qvel[v[ix]]))
        for i in range(self.robot_count):
            p=f'r{i}/';yaw=d.qpos[self._joints[p+'base_yaw'].qposadr[0]]
            forward=np.array([np.cos(yaw),np.sin(yaw),0.]);side=np.array([-np.sin(yaw),np.cos(yaw),0.])
            linear=np.array([d.qvel[self._joints[p+'base_x'].dofadr[0]],d.qvel[self._joints[p+'base_y'].dofadr[0]],0.])
            omega=d.qvel[self._joints[p+'base_yaw'].dofadr[0]]
            v,w=self.commands[i];v=float(max(-.35,min(.35,v)));w=float(max(-.7,min(.7,w)))
            for wheel,sign in [('l_wheel_joint',1),('r_wheel_joint',-1)]:
                j=self._joints[p+wheel];adr=j.dofadr[0];a=self._actuators[p+wheel].id
                requested=(v-sign*HALF_TRACK*w)/RADIUS
                d.ctrl[a]=max(m.actuator_ctrlrange[a,0],min(m.actuator_ctrlrange[a,1],2.0*(requested-d.qvel[adr])))
                point=d.xpos[self._bodies[p+wheel.replace('_joint','_link')].id].copy()
                ground_speed=np.dot(linear,forward)-sign*HALF_TRACK*omega
                fx=600.*(RADIUS*d.qvel[adr]-ground_speed)
                fy=-600.*np.dot(linear,side)
                force=fx*forward+fy*side
                cap=.7*self.base_mass[i]*9.81/2
                force*=min(1.,cap/max(np.linalg.norm(force),1e-9))
                d.qfrc_applied[adr]-=np.dot(force,forward)*RADIUS
                mujoco.mj_applyFT(m,d,force,np.zeros(3),point,self._bodies[p+'base_link'].id,d.qfrc_applied)
        # All planar devices, including the multi-room graybox's T*/B* bodies.
        for adr,limit in self._device_drag:
            # Retain dynamic frictionloss checks for maintainer mechanism fixtures.
            if m.dof_frictionloss[adr] == 0:
                d.qfrc_applied[adr]-=limit*np.tanh(d.qvel[adr]/.005)
        mujoco.mj_step(m,d)
        for c in d.contact:
            self.max_penetration=max(self.max_penetration,-float(c.dist))
            b1=self._geom_body_names[c.geom1];b2=self._geom_body_names[c.geom2]
            if '/cart' not in b1+b2 and b1 and b2:self.nonadjacent_contacts.add(tuple(sorted((b1,b2))))
        for name in ('qpos','qvel','qacc'):
            if not np.isfinite(getattr(d,name)).all():raise RuntimeError('nonfinite '+name)
        if not np.isfinite(d.time) or abs(float(d.time)-before-m.opt.timestep)>1e-9:
            raise RuntimeError('Invalid simulation time increment; possible internal reset')
        for warning in (mujoco.mjtWarning.mjWARN_BADQPOS,mujoco.mjtWarning.mjWARN_BADQVEL,mujoco.mjtWarning.mjWARN_BADQACC,mujoco.mjtWarning.mjWARN_BADCTRL):
            if d.warning.number[int(warning)]>warnings[int(warning)]:raise RuntimeError('MuJoCo numerical warning '+str(warning))

    def grip(self,robot=0):
        return self.d.site_xpos[self.m.site(f'r{robot}/grip').id].copy()

    def ik(self,target,robot=0,orientation=None):
        """Private maintainer numerical IK; offline targets only, never edits live state."""
        m=self.m;scratch=mujoco.MjData(m);scratch.qpos[:]=self.d.qpos
        names=[f'r{robot}/'+x for x in ARM]
        qa=np.array([m.joint(n).qposadr[0] for n in names]);da=np.array([m.joint(n).dofadr[0] for n in names])
        sid=m.site(f'r{robot}/grip').id
        if orientation is None:orientation=np.eye(3)
        for _ in range(250):
            mujoco.mj_forward(m,scratch)
            rot=scratch.site_xmat[sid].reshape(3,3)
            er=.5*sum((np.cross(rot[:,k],orientation[:,k]) for k in range(3)),start=np.zeros(3))
            err=np.r_[np.array(target)-scratch.site_xpos[sid],er*.4]
            if np.linalg.norm(err)<1e-5:break
            jp=np.zeros((3,m.nv));jr=np.zeros((3,m.nv));mujoco.mj_jacSite(m,scratch,jp,jr,sid)
            J=np.vstack((jp[:,da],.4*jr[:,da]));delta=J.T@np.linalg.solve(J@J.T+np.eye(6)*1e-4,err)
            scratch.qpos[qa]+=np.clip(delta,-.06,.06)
            for n,q in zip(names,qa):
                j=m.joint(n)
                if m.jnt_limited[j.id]:scratch.qpos[q]=np.clip(scratch.qpos[q],*m.jnt_range[j.id])
        return {n.split('/')[1]:float(scratch.qpos[q]) for n,q in zip(names,qa)}
