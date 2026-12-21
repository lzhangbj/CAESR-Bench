"""Published development contract; no episode truth or controller trajectories."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

import mujoco as mj
from .g1_candidate import load_g1
from .candidate import place
from .assets import REVISION, resolve

REFERENCE_TICKS=reference_ticks('D7.2')  # Private agreed efficiency scale, including the final hold.
ACTIVE_STAGE_SECONDS=6000


def instrument_calibration(model, data):
    """Static robot-local calibration; never export episode poses or readings."""
    from .session import candidate_patches
    imu = {}
    for field, name in [('imu_gyro_rad_s', 'imu_ang_vel'), ('imu_specific_force_m_s2', 'imu_lin_acc')]:
        sid = model.sensor(name).id
        site = int(model.sensor_objid[sid])
        imu[field] = dict(mount_body=model.body(int(model.site_bodyid[site])).name,
            pos_in_mount_m=model.site_pos[site].tolist(),
            quat_in_mount_wxyz=model.site_quat[site].tolist(),
            component_clip_abs=float(model.sensor_cutoff[sid]))
    return dict(imu=imu,
        imu_semantics='Readings in the mounted sensor frame. Gyro is angular velocity; accelerometer is specific force at the offset site, including motion acceleration, not gravity or attitude. Each component is clipped at the published absolute limit; no added noise.',
        tactile=[dict(name=p.name, mount_body=p.body_name, lower_in_body_m=list(p.lower),
                      upper_in_body_m=list(p.upper))
                 for p in candidate_patches(model, data, hand_surface='palm')],
        tactile_semantics='Ordered left sole, left palm, right sole, right palm. Inclusive body-local contact-point boxes. Sum forces acting on the patch body from all contacts in its box, including robot self-contact, expressed in that body frame. This is not world-vertical ground load. Contact is true if any included contact force norm exceeds 1e-6 N. Finger links have no separate tactile sensor.')


from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    from .room_layout import ROOM_BOXES
    m,s,q=load_g1();d=mj.MjData(m);place(m,d,s,q,'standing')
    return dict(schema_version='d72-scene-dev-v5',task_id='D7.2',
        mechanics=dict(backend='MuJoCo 3.3.2',asset_revision=REVISION,mass_kg=float(m.body_mass.sum()),
            joint_order=list(s.names),position_kp=s.parameters.kp.tolist(),velocity_kd=s.parameters.kd.tolist(),
            effort_limits_Nm=s.parameters.effort.tolist(),target_slew_rad_s=s.parameters.slew.tolist(),
            joint_damping=m.dof_damping[s.vadr].tolist(),joint_frictionloss=m.dof_frictionloss[s.vadr].tolist(),
            joint_armature_kg_m2=m.dof_armature[s.vadr].tolist(),
            ground_friction=[.6,.005,.0001],contact_solref=[.003,1.],contact_solimp=[.9,.95,.001,.5,2.],ground_contact='Visual mesh convex hulls against flat plane; native simplified self-collision geometry',
            assistance=False),
        initial_state='Fixed passively settled prone fixture; infer current state using declared sensors only',
        floor=dict(small_grid_m=.25,major_grid_m=1.,arrow_period_m=2.,direction_requirement=False),
        environment=dict(kind='Robot and flat ground only; no walls or fixed supports',
            room_boxes=[dict(name=name,center_m=pos,full_size_m=size)
                        for name,pos,size,_ in ROOM_BOXES],
            visual_profile='d72-flat-fast32-v2'),
        observations='Head RGB and ideal joint/IMU/sole/palm instruments; configured task feedback, no root pose or private measurements.',
        instrument_calibration=instrument_calibration(m,d),
        standing=dict(window_s=2.,reference_height_m=float(d.qpos[2]),height_fraction=.85,max_tilt_deg=15.,min_each_sole_fraction_mg=.1,
            min_total_sole_fraction_mg=.8,nonfoot_clearance_m=.005,nonsole_force_strict_max_N=1.,
            nonsole_force_scope='All ground contacts except contacts inside sole patches',
            max_root_speed_m_s=.05,max_root_angular_speed_rad_s=.1,max_joint_speed_rad_s=.2),
        allowed_ground_contact_bodies=['left_ankle_roll_link','right_ankle_roll_link'],
        subgoals=[dict(name='body_raised',height_fraction=.35,max_tilt_deg=60.,min_ground_load_fraction_mg=.5,window_s=.5,
                      description='Raise the body with floor support; hands and knees are allowed.'),
                  dict(name='higher_posture',height_fraction=.60,max_tilt_deg=30.,min_ground_load_fraction_mg=.5,window_s=.5,
                      description='Reach a higher upright posture with floor support; hands and knees are allowed.'),
                  dict(name='independent_standing',window_s=.5,description='Meet all standing geometry, clearance and bilateral support conditions.'),
                  dict(name='stable_standing',window_s=2.,description='Meet all standing conditions and root/all-joint speed tolerances continuously.')],
        checkpoint_history='Each milestone is retained permanently after its first completed window. Falls never remove earned milestones; repeating one earns nothing extra.',
        terminal_conditions=['Full stable standing automatically ends the episode at a complete action boundary; active deadline or optional early finish also ends it.', 'Falls may be recovered from; numerical/infrastructure faults invalidate the run.'],
        scoring=dict(objective='Complete all milestones and minimize cumulative executed control actions. Additional efficiency reward requires full success. Recovery, waits and holds count; batching does not reduce the action count.',
                     disclosure='No numerical scores, weights, formula or efficiency reference are disclosed.'))


def public_robot_model():
    from caesrbench.tasks.c3_common.public_model import export_model
    m,s,q=load_g1()
    out=export_model(m,[m.body(i).name for i in range(1,m.nbody)],('ground',))
    root=out['bodies']['pelvis'];root.pop('pos_in_parent_m');root.pop('quat_in_parent_wxyz')
    root['root_pose']='Infer from declared observations; no global current or initial pose supplied'
    for name,body in out['bodies'].items():
        bid=m.body(name).id
        body['principal_inertia_kg_m2']=m.body_inertia[bid].tolist()
        body['inertial_quat_in_body_wxyz']=m.body_iquat[bid].tolist()
        for geom in body['geoms']:
            g=m.geom(geom['name']).id
            if geom['type']=='mesh':geom['mesh']=m.mesh(int(m.geom_dataid[g])).name
            ground=m.geom('ground').id
            geom['contact_filter']=dict(contype=int(m.geom_contype[g]),conaffinity=int(m.geom_conaffinity[g]),
                ground_eligible=bool((m.geom_contype[g]&m.geom_conaffinity[ground]) or (m.geom_conaffinity[g]&m.geom_contype[ground])))
            geom['rendered']=bool(m.geom_type[g]==mj.mjtGeom.mjGEOM_MESH and m.geom_group[g]==2)
    out['meshes']={m.mesh(i).name:dict(vertices_m=m.mesh_vert[m.mesh_vertadr[i]:m.mesh_vertadr[i]+m.mesh_vertnum[i]].tolist(),
        triangles=m.mesh_face[m.mesh_faceadr[i]:m.mesh_faceadr[i]+m.mesh_facenum[i]].tolist()) for i in range(m.nmesh)}
    out['source']=dict(revision=REVISION,license=(resolve()/'LICENSE').read_text(),modifications='Task ground contact, self-contact stiffness, ideal sensors and head camera; compiled mesh representation')
    out['note']='Robot-local compiled geometry and inertial parameters, no episode poses or controller. collides means some collision is enabled, not necessarily with the floor: use contact_filter.ground_eligible for floor contact. Ground uses mesh convex hulls; simplified geoms are for self-collision. Bit masks describe pair eligibility, still subject to native body/parent/exclusion filtering.'
    return out
