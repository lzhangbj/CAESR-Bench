"""Declared own-body sensor channels. No external pose or contact identity leaves here."""
import math
import xml.etree.ElementTree as ET
import mujoco as mj
import numpy as np

SIDES=('left','right')
TOUCH_LINKS=('wrist_yaw_link','hand_thumb_0_link','hand_thumb_1_link','hand_thumb_2_link',
             'hand_index_0_link','hand_index_1_link','hand_middle_0_link','hand_middle_1_link')


def augment_xml(root):
    world=root.find('worldbody');sensors=root.find('sensor')
    angle=math.radians(55)
    for side in SIDES:
        head=world.find(f".//camera[@name='head_{side}']")
        head.set('xyaxes',f'0 -1 0 {math.sin(angle)} 0 {math.cos(angle)}');head.set('fovy','80')
        wrist=world.find(f".//body[@name='{side}_wrist_yaw_link']")
        ET.SubElement(wrist,'site',name=side+'_wrist_ft',pos='0 0 0',size='.002',rgba='0 0 0 0',group='3')
        ET.SubElement(sensors,'force',name=side+'_wrist_force',site=side+'_wrist_ft')
        ET.SubElement(sensors,'torque',name=side+'_wrist_torque',site=side+'_wrist_ft')
        ET.SubElement(wrist,'camera',name='wrist_'+side,pos='.025 0 .065',xyaxes='0 -1 0 .707106781187 0 .707106781187',fovy='85')


class Instruments:
    def __init__(self,world):
        self.w=world;m=world.model
        self.touch_bodies=[m.body(side+'_'+link).id for side in SIDES for link in TOUCH_LINKS]
        self.touch_index={b:i for i,b in enumerate(self.touch_bodies)}
        self.foot_bodies=[m.body(s+'_ankle_roll_link').id for s in SIDES]
        self.foot_index={b:i for i,b in enumerate(self.foot_bodies)}

    def read(self):
        w=self.w;m,d=w.model,w.data;touch=np.zeros(16);pressure=np.zeros(2)
        for i,c in enumerate(d.contact):
            if c.dist>0:continue
            f=np.zeros(6);mj.mj_contactForce(m,d,i,f)
            for g in c.geom:
                b=int(m.geom_bodyid[g])
                if b in self.touch_index:touch[self.touch_index[b]]+=max(0.,f[0])
                if b in self.foot_index:pressure[self.foot_index[b]]+=max(0.,f[0])
        ft=[]
        for side in SIDES:
            ft.extend(d.sensor(side+'_wrist_force').data.tolist());ft.extend(d.sensor(side+'_wrist_torque').data.tolist())
        return dict(joint_position_rad=d.qpos[w.qadr].tolist(),joint_velocity_rad_s=d.qvel[w.vadr].tolist(),
                    pelvis_orientation_wxyz=d.qpos[3:7].tolist(),
                    pelvis_gyro_rad_s=d.sensor('imu-pelvis-angular-velocity').data.tolist(),
                    pelvis_accelerometer_m_s2=d.sensor('imu-pelvis-linear-acceleration').data.tolist(),
                    foot_normal_force_N=pressure.tolist(),wrist_wrench=ft,hand_touch_normal_force_N=touch.tolist(),
                    servo_target_rad=w.target.tolist(),joint_effort_Nm=d.qfrc_actuator[w.vadr].tolist())
