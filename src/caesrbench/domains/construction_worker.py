"""D3 native capture worker; run ONLY in an offline isolated worker for submissions.

Local execution is for trusted maintainer references. Autoexec disabling and
these feature checks are not a sandbox. No private references belong here.
"""
import argparse
import ast
import json
import math
from pathlib import Path
import sys
import time

SAFE_FUNCTIONS = {'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'atan2', 'sqrt', 'abs', 'min', 'max', 'floor', 'ceil', 'exp', 'log', 'pow'}
SAFE_MODIFIERS = {'ARMATURE', 'SUBSURF', 'SOLIDIFY', 'BEVEL', 'MIRROR', 'ARRAY', 'SIMPLE_DEFORM',
                  'SMOOTH', 'CORRECTIVE_SMOOTH', 'LAPLACIANSMOOTH', 'TRIANGULATE', 'WEIGHTED_NORMAL',
                  'NORMAL_EDIT', 'DISPLACE', 'DECIMATE', 'WELD', 'EDGE_SPLIT', 'CURVE', 'LATTICE', 'UV_WARP', 'UV_PROJECT',
                  'CAST','HOOK','SHRINKWRAP'}
SAFE_CONSTRAINTS = {'COPY_LOCATION', 'COPY_ROTATION', 'COPY_SCALE', 'COPY_TRANSFORMS', 'LIMIT_LOCATION',
                    'LIMIT_ROTATION', 'LIMIT_SCALE', 'CHILD_OF', 'DAMPED_TRACK', 'TRACK_TO', 'LOCKED_TRACK',
                    'IK', 'SPLINE_IK', 'STRETCH_TO', 'TRANSFORM', 'MAINTAIN_VOLUME','ACTION','ARMATURE'}


def validate_expression(expression, variables):
    if type(expression) is not str or len(expression) > 4096: raise ValueError('Driver expression bound')
    tree = ast.parse(expression, mode='eval')
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Load, ast.Constant,
               ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.USub, ast.UAdd,
               ast.IfExp, ast.Compare, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq,
               ast.BoolOp, ast.And, ast.Or)
    for node in ast.walk(tree):
        if not isinstance(node, allowed): raise ValueError('Unsupported driver expression operation')
        if isinstance(node, ast.Name) and node.id not in set(variables) | SAFE_FUNCTIONS | {'pi', 'frame'}:
            raise ValueError('Unknown driver expression name')
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id not in SAFE_FUNCTIONS or node.keywords):
            raise ValueError('Unsupported driver call')
        if isinstance(node, ast.Constant) and (type(node.value) not in (int, float) or not math.isfinite(node.value)):
            raise ValueError('Invalid driver constant')
    return expression


def audit_scene(scene, spec):
    import bpy
    if bpy.app.version_string.split()[0] != spec['render']['blender']:
        raise ValueError('Pinned Blender version mismatch')
    if any(layer.material_override is not None for layer in scene.view_layers):
        raise ValueError('View-layer material override unsupported; assign materials to mapped objects')
    actual_fps=scene.render.fps/scene.render.fps_base
    if not math.isfinite(actual_fps) or abs(actual_fps-spec['timeline']['fps'])>1e-6:
        raise ValueError(f"Scene FPS differs from public contract: actual {actual_fps:g}, required {spec['timeline']['fps']:g}")
    if bpy.data.libraries or bpy.data.cache_files or bpy.data.movieclips or bpy.data.volumes:
        raise ValueError('Pack dependencies; external libraries/caches/video/volumes unsupported')
    if len(scene.objects) > spec['limits']['objects']: raise ValueError('Object count limit')
    if any(obj.type not in {'MESH','ARMATURE','EMPTY','LIGHT','CAMERA','CURVE','SURFACE','FONT','LATTICE'} for obj in scene.objects):
        raise ValueError('Unsupported scene object type')
    graph = dict(objects=[], drivers=[], bones=[])
    blocks = []
    for name in ('objects','materials','worlds','node_groups','scenes','meshes','lights','cameras','shape_keys','curves','armatures','lattices','textures'):
        blocks.extend(getattr(bpy.data, name))
    blocks += [x.node_tree for x in list(bpy.data.materials)+list(bpy.data.worlds)+list(bpy.data.lights) if x.use_nodes]
    for block in blocks:
        data = getattr(block, 'animation_data', None)
        if data:
            if spec['task_id'] in ('D3.1','D3.2') and (data.action or data.drivers or data.nla_tracks):
                raise ValueError('Static scene must freeze animation')
            for fc in data.drivers:
                driver = fc.driver
                for modifier in fc.modifiers:
                    identity=(modifier.type=='GENERATOR' and modifier.mode=='POLYNOMIAL'
                        and modifier.poly_order==1 and list(modifier.coefficients)==[0.,1.]
                        and not modifier.use_additive and not modifier.use_restricted_range)
                    if not identity: raise ValueError('Bake nonidentity driver FCurve modifiers into supported expressions')
                if driver.type != 'SCRIPTED' or not driver.is_simple_expression:
                    raise ValueError('Only Blender simple-expression drivers are supported')
                validate_expression(driver.expression, [v.name for v in driver.variables])
                variables=[]
                for var in driver.variables:
                    if var.type not in {'SINGLE_PROP','TRANSFORMS','ROTATION_DIFF','LOC_DIFF'}: raise ValueError('Driver variable type')
                    targets=[]
                    for target in var.targets:
                        if not isinstance(target.id, bpy.types.Object) or target.id.type in {'CAMERA','LIGHT'}: raise ValueError('Driver target must be geometry/rig object')
                        targets.append(dict(object=target.id.name, path=target.data_path, bone=target.bone_target,
                                            transform_type=target.transform_type, transform_space=target.transform_space))
                    variables.append(dict(name=var.name, type=var.type, targets=targets))
                graph['drivers'].append(dict(owner=block.name, path=fc.data_path, index=fc.array_index,
                    expression=driver.expression, variables=variables, mute=fc.mute, driver_type=driver.type,
                    fcurve_modifiers=[dict(type=m.type,identity=True) for m in fc.modifiers]))
    trees=list(bpy.data.node_groups)+[x.node_tree for x in list(bpy.data.materials)+list(bpy.data.worlds)+list(bpy.data.lights) if x.use_nodes]
    if spec['profile']=='d3.3-observable-exterior-v1-candidate':
        from caesrbench.tasks.d3_construction.contract import ROBOT_EXTERIOR_ASSETS
        limits=ROBOT_EXTERIOR_ASSETS
        if len(bpy.data.images)>limits['images'] or sum(im.size[0]*im.size[1] for im in bpy.data.images)>limits['image_pixels']:
            raise ValueError('Robot exterior image resource limit')
        if sum(len(tree.nodes) for tree in trees)>limits['shader_nodes']:
            raise ValueError('Robot exterior shader resource limit')
    for tree in trees:
        if tree.bl_idname == 'GeometryNodeTree': raise ValueError('Bake geometry nodes before submission; no silent evaluation loss')
        for node in tree.nodes:
            if node.bl_idname == 'ShaderNodeScript': raise ValueError('Scripted shader prohibited')
            if node.type == 'TEX_IES' and node.mode == 'EXTERNAL': raise ValueError('External IES prohibited')
    for obj in scene.objects:
        if obj.rigid_body or obj.rigid_body_constraint: raise ValueError('Bake physics to animation')
        constraints=list(obj.constraints)
        if obj.pose:
            constraints += [c for bone in obj.pose.bones for c in bone.constraints]
            for bone in obj.data.bones:
                graph['bones'].append(dict(object=obj.name, name=bone.name, parent=bone.parent.name if bone.parent else None,
                    rest=[list(r) for r in bone.matrix_local], deform=bone.use_deform,
                    rotation_mode=obj.pose.bones[bone.name].rotation_mode,
                    constraints=[constraint_record(c) for c in obj.pose.bones[bone.name].constraints]))
        for c in constraints:
            if c.type not in SAFE_CONSTRAINTS: raise ValueError('Unsupported constraint: '+c.type)
            for target in [getattr(c,'target',None),getattr(c,'pole_target',None),getattr(c,'space_object',None)]+[t.target for t in getattr(c,'targets',[])]:
                validate_geometry_dependency(target,scene)
            if c.type=='ARMATURE' and len(c.targets)>4096:raise ValueError('Armature constraint target bound')
            if c.type=='ACTION' and c.action is not None and c.action.library:raise ValueError('External constraint action')
        for modifier in obj.modifiers:
            if modifier.type == 'PARTICLE_SYSTEM':
                ps=modifier.particle_system
                if ps.settings.type != 'HAIR' or ps.use_hair_dynamics: raise ValueError('Only static hair grooming is supported')
            elif modifier.type not in SAFE_MODIFIERS: raise ValueError('Unsupported modifier: '+modifier.type)
            for key in ('object','target','auxiliary_target','origin'):
                target=getattr(modifier,key,None)
                if isinstance(target,bpy.types.Object):validate_geometry_dependency(target,scene)
        if obj.parent and obj.parent.type in {'CAMERA','LIGHT'}: raise ValueError('Camera/light-parented geometry')
        graph['objects'].append(dict(name=obj.name, type=obj.type, parent=obj.parent.name if obj.parent else None,
            parent_type=obj.parent_type, parent_bone=obj.parent_bone,
            parent_inverse=[list(r) for r in obj.matrix_parent_inverse],rotation_mode=obj.rotation_mode,
            vertex_groups=[g.name for g in obj.vertex_groups],
            modifiers=[modifier_record(m) for m in obj.modifiers],
            constraints=[constraint_record(c) for c in obj.constraints]))
    if len(graph['bones'])>spec['limits']['bones']: raise ValueError('Bone count limit')
    for image in bpy.data.images:
        if image.type in {'RENDER_RESULT','COMPOSITING'}: continue
        if image.source == 'TILED':
            if len(image.packed_files) != len(image.tiles) or not image.packed_files:
                raise ValueError('Pack every UDIM tile: '+image.name)
        elif image.source not in {'FILE','GENERATED'} or not image.packed_file:
            raise ValueError('Pack static image: '+image.name)
    if any(not font.packed_file and font.filepath!='<builtin>' for font in bpy.data.fonts): raise ValueError('Pack fonts')
    for key in graph: graph[key].sort(key=lambda x: json.dumps(x,sort_keys=True))
    return graph


def validate_geometry_dependency(target,scene):
    if target is not None and (target.type in {'CAMERA','LIGHT'} or target.name not in scene.objects or target.library):
        raise ValueError('Rig dependency must be a local scene geometry/rig object')


def plain_setting(value):
    if type(value) in (str,int,float,bool) or value is None:return value
    if hasattr(value,'name'):return value.name
    try:return [plain_setting(x) for x in value]
    except TypeError:raise ValueError('Unsupported rig setting value')


def settings_record(block, keys):
    result={}
    for key in keys:
        if not hasattr(block,key): continue
        value=getattr(block,key)
        result[key]=plain_setting(value)
    return result


def modifier_record(modifier):
    return settings_record(modifier,('name','type','object','show_render','show_viewport','vertex_group',
        'invert_vertex_group','use_vertex_groups','use_bone_envelopes','use_deform_preserve_volume',
        'use_multi_modifier','levels','render_levels','subdivision_type','thickness','offset',
        'width','segments','limit_method','angle_limit','deform_method','deform_axis','angle',
        'factor','origin','limits','use_axis','use_clip','use_mirror_merge','merge_threshold',
        'cast_type','radius','size','use_radius_as_size','use_transform','use_x','use_y','use_z',
        'subtarget','strength','center','falloff_type','falloff_radius','use_falloff_uniform','matrix_inverse','vertex_indices',
        'target','auxiliary_target','cull_face','project_limit','subsurf_levels','use_invert_cull',
        'use_negative_direction','use_positive_direction','use_project_x','use_project_y','use_project_z','wrap_method','wrap_mode'))


def constraint_record(constraint):
    result=settings_record(constraint,('name','type','target','subtarget','influence','mute',
        'owner_space','target_space','use_x','use_y','use_z','invert_x','invert_y','invert_z',
        'use_offset','mix_mode','chain_count','use_tail','use_stretch','pole_target','pole_subtarget',
        'pole_angle','head_tail','track_axis','up_axis','rest_length','bulge',
        'space_object','space_subtarget','action','action_slot_handle','last_slot_identifier',
        'transform_channel','use_bone_object_action','frame_start','frame_end','min','max','eval_time','use_eval_time',
        'use_deform_preserve_volume','use_bone_envelopes','use_current_location'))
    if constraint.type=='ARMATURE':
        result['targets']=[settings_record(t,('target','subtarget','weight')) for t in constraint.targets]
    return result


def configure_geometry_evaluation(scene):
    """Use published render modifier settings for numeric capture and rendering.

    The viewport dependency graph otherwise omits render-only modifiers or uses
    lower subdivision levels. Query files are reopened before this normalization.
    """
    import bpy
    for obj in scene.objects:
        for modifier in obj.modifiers:
            values={'show_viewport':modifier.show_render}
            if modifier.type=='SUBSURF':values['levels']=modifier.render_levels
            paths={modifier.path_from_id(key) for key in values}
            if obj.animation_data:
                for fc in obj.animation_data.drivers:
                    if fc.data_path in paths:fc.mute=True
            for key,value in values.items():setattr(modifier,key,value)
        obj.update_tag()
    bpy.context.view_layer.update()


def set_controls(mapping, values):
    import bpy
    for name, value in values.items():
        target=mapping['controls'][name]
        obj=bpy.data.objects.get(target['object'])
        if obj is None: raise ValueError('Control object missing: '+name)
        path=target['data_path']
        if target['index'] is None:
            key=json.loads(path[1:-1])
            if key not in obj or type(obj[key]) not in (int,float): raise ValueError('Control custom property missing/non-numeric')
            obj[key]=float(value)
        else:
            channel=obj.path_resolve(path)
            channel[target['index']]=value
        obj.update_tag()
    bpy.context.view_layer.update()


def export_surfaces(scene, mapping, spec, folder):
    import bpy
    import numpy as np
    graph=bpy.context.evaluated_depsgraph_get()
    folder.mkdir()
    collected={key:[] for key in mapping['components']}
    selectors={}
    for region, values in mapping['components'].items():
        for value in values: selectors.setdefault(value['object'],[]).append((region,value['polygons']))
    counts=dict(vertices=0,triangles=0)
    seen=set(); unmapped=set()
    for instance in graph.object_instances:
        obj=instance.object
        if obj.type not in {'MESH','CURVE','SURFACE','FONT'} or obj.hide_render or not instance.show_self: continue
        name=obj.original.name
        if name not in selectors:
            unmapped.add(name); continue
        mesh=obj.to_mesh(preserve_all_data_layers=False,depsgraph=graph)
        try:
            mesh.calc_loop_triangles()
            vertices=np.empty(len(mesh.vertices)*3,np.float64);mesh.vertices.foreach_get('co',vertices)
            vertices=vertices.reshape(-1,3)
            matrix=np.array(instance.matrix_world)
            vertices=vertices@matrix[:3,:3].T+matrix[:3,3]
            triangles=np.array([tuple(t.vertices) for t in mesh.loop_triangles],dtype=np.int32).reshape(-1,3)
            poly=np.array([t.polygon_index for t in mesh.loop_triangles],dtype=np.int64)
            counts['vertices']+=len(vertices);counts['triangles']+=len(triangles)
            if any(counts[k]>spec['limits'][k] for k in counts): raise ValueError('Evaluated geometry budget')
            if not np.isfinite(vertices).all() or np.max(np.abs(vertices),initial=0)>spec['limits']['coordinate']:
                raise ValueError('Invalid evaluated coordinates')
            covered=np.zeros(len(mesh.polygons),bool)
            for region,indices in selectors[name]:
                if indices is None: selected=np.ones(len(mesh.polygons),bool)
                else:
                    if max(indices)>=len(mesh.polygons): raise ValueError('Polygon selector out of range')
                    selected=np.zeros(len(mesh.polygons),bool);selected[indices]=True
                if np.any(covered & selected): raise ValueError('Overlapping region selectors')
                covered |= selected
                faces=triangles[selected[poly]]
                if len(faces):
                    if spec['task_id'] in ('D3.1','D3.2','D3.3'):
                        used,inverse=np.unique(faces,return_inverse=True)
                        collected[region].append((vertices[used],inverse.reshape(-1,3).astype(np.int32)))
                    else:collected[region].append((vertices,faces))
                    seen.add(region)
            if not covered.all(): raise ValueError('Unlabeled evaluated polygons: '+name)
        finally: obj.to_mesh_clear()
    if unmapped: raise ValueError('Unmapped visible geometry: '+', '.join(sorted(unmapped)[:10]))
    if seen!=set(collected): raise ValueError('Empty/missing geometric region: '+', '.join(sorted(set(collected)-seen)))
    records={}
    for region,parts in collected.items():
        offset=0;vv=[];ff=[]
        for vertices,faces in parts: vv.append(vertices);ff.append(faces+offset);offset+=len(vertices)
        target=folder/(region+'.npz')
        np.savez_compressed(target,vertices=np.concatenate(vv),triangles=np.concatenate(ff))
        records[region]=dict(file=target.name,vertices=offset,triangles=sum(len(f) for f in ff))
    if spec['profile']=='d3.3-observable-exterior-v1-candidate':
        for key in ('vertices','triangles'):
            if sum(row[key] for row in records.values())>spec['limits'][key]:
                raise ValueError('Captured geometry budget; shared region vertices count per region')
    return records,counts


def configure_render(scene, spec):
    import bpy
    from mathutils import Vector
    settings=spec['render']
    scene.render.engine='CYCLES';scene.cycles.device='GPU' if settings['device']=='CUDA' else 'CPU'
    if settings['device']=='CUDA':
        from caesrbench.domains.mesh_renderer import configure_cuda_devices
        configure_cuda_devices(1)
    scene.cycles.samples=settings['samples'];scene.cycles.seed=settings['seed']
    scene.cycles.use_animated_seed=False;scene.cycles.use_denoising=False;scene.cycles.use_adaptive_sampling=False
    scene.cycles.shading_system=False
    scene.render.use_border=False;scene.render.use_crop_to_border=False
    if any(layer.material_override is not None for layer in scene.view_layers):
        raise ValueError('View-layer material override unsupported; assign materials to mapped objects')
    scene.render.use_motion_blur=False;scene.render.use_compositing=False;scene.render.use_sequencer=False
    scene.render.use_stamp=False;scene.render.use_freestyle=False
    scene.render.threads_mode='FIXED';scene.render.threads=settings['cpu_threads']
    scene.render.resolution_percentage=100;scene.render.pixel_aspect_x=scene.render.pixel_aspect_y=1
    scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGB'
    scene.render.image_settings.color_depth='8';scene.render.film_transparent=False
    scene.view_settings.view_transform=settings['view_transform'];scene.view_settings.look='None'
    scene.view_settings.exposure=0;scene.view_settings.gamma=1
    scene.view_settings.use_curve_mapping=False
    if hasattr(scene.view_settings,'use_white_balance'): scene.view_settings.use_white_balance=False
    for obj in list(scene.objects):
        if obj.type=='LIGHT': bpy.data.objects.remove(obj,do_unlink=True)
    world=bpy.data.worlds.new('_caesrbench_fixed_world');world.use_nodes=True
    world.node_tree.nodes.clear()
    background=world.node_tree.nodes.new('ShaderNodeBackground')
    background.inputs['Color'].default_value=(*spec['lighting']['world'],1)
    background.inputs['Strength'].default_value=1.
    sink=world.node_tree.nodes.new('ShaderNodeOutputWorld');world.node_tree.links.new(background.outputs[0],sink.inputs['Surface'])
    scene.world=world
    for index,light in enumerate(spec['lighting']['areas']):
        data=bpy.data.lights.new('_caesrbench_light_'+str(index),'AREA')
        data.energy=light['energy'];data.size=light['size'];data.color=light['color']
        obj=bpy.data.objects.new(data.name,data);scene.collection.objects.link(obj)
        obj.location=light['position'];obj.rotation_euler=(Vector(light['target'])-obj.location).to_track_quat('-Z','Y').to_euler()
    # The camera is always benchmark-owned; source cameras never select the view.


def audit_native(scene, mapping, spec):
    audit=audit_scene(scene,spec)
    from caesrbench.tasks.d3_construction.horse_contract import is_horse
    if is_horse(spec):
        from caesrbench.domains.construction_horse import audit as horse_audit
        audit['horse']=horse_audit(mapping,spec)
    from caesrbench.tasks.d3_construction.dress import is_dress
    if is_dress(spec):
        from caesrbench.domains.construction_dress import audit as dress_audit
        audit['dress_print']=dress_audit(mapping,spec)
    return audit


def prepare_query(scene, mapping, spec, query):
    import bpy
    frame=spec['timeline']['origin_frame']+query['time']*spec['timeline']['fps']
    scene.frame_set(math.floor(frame),subframe=frame-math.floor(frame))
    # Native action state is restored for every query. Explicit control
    # overrides never leak into subsequent queries.
    if query['controls']:
        set_controls(mapping,query['controls'])
    configure_geometry_evaluation(scene)
    from caesrbench.tasks.d3_construction.horse_images import is_image_horse
    if is_image_horse(spec):
        import numpy as np
        from caesrbench.domains.construction_horse import objects
        if any(not np.allclose(np.array(obj.matrix_world),np.eye(4),atol=1e-7)
               for obj in objects(mapping).values()):
            raise ValueError('Image horse mesh transforms must remain applied at every sample')
    if is_image_horse(spec) and query['id']=='rest':
        for obj in scene.objects:
            if obj.type=='ARMATURE':obj.data.pose_position='REST'
        bpy.context.view_layer.update()


def inspect_job_package(package, job, output, *, trusted_context=None):
    """Explicit launch context only; a job marker cannot grant a larger cap."""
    from caesrbench.domains.construction_artifact import inspect_package
    mode = job.get('submission_mode')
    if mode is None:
        if trusted_context is not None:
            raise ValueError('Separate context cannot silently change a legacy job')
        return inspect_package(package, job['contract'])
    from caesrbench.harbor.d3_capture_job import MODE, inspect_capture_package
    if mode != MODE or trusted_context is None:
        raise ValueError('Separate capture requires explicit trusted launch context')
    receipt, mapping, _ = inspect_capture_package(package, job, output,
        context_path=trusted_context[0], context_sha256=trusted_context[1])
    return receipt, mapping


def main(*, trusted_context=None):
    import bpy
    from caesrbench.tasks.d3_construction.contract import read_json,validate_contract,validate_queries
    from caesrbench.domains.construction_artifact import inspect_package,digest
    args=sys.argv[sys.argv.index('--')+1:]
    parser=argparse.ArgumentParser();parser.add_argument('--package',required=True);parser.add_argument('--job',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args(args)
    job=read_json(args.job);spec=validate_contract(job['contract']);queries=validate_queries(job['queries'],spec)
    from caesrbench.tasks.d3_construction.contract import identifier
    from caesrbench.domains.construction_camera import validate_camera
    camera_ids=set()
    if type(job.get('cameras',[])) is not list or len(job.get('cameras',[]))>64:raise ValueError('Camera count')
    for camera in job.get('cameras',[]):
        identifier(camera['id'])
        if camera['id'] in camera_ids:raise ValueError('Duplicate camera')
        camera_ids.add(camera['id'])
        validate_camera(camera,spec['render']['resolution'])
    from caesrbench.tasks.d3_construction.evaluation_schedule import capture_views, digest as schedule_digest
    planned_views=capture_views(job)
    receipt,mapping=inspect_job_package(args.package,job,args.output,trusted_context=trusted_context)
    output=Path(args.output);output.mkdir(parents=True,exist_ok=False)
    start=time.monotonic()
    bpy.ops.wm.open_mainfile(filepath=str((Path(args.package)/'scene.blend').resolve()),load_ui=False,use_scripts=False)
    scene=bpy.context.scene
    audit=audit_native(scene,mapping,spec)
    from caesrbench.tasks.d3_construction.horse_contract import is_horse
    from caesrbench.tasks.d3_construction.dress import is_dress
    (output/'rig.json').write_text(json.dumps(audit,allow_nan=False,indent=2)+'\n')
    records=[]
    for query in queries:
        bpy.ops.wm.open_mainfile(filepath=str((Path(args.package)/'scene.blend').resolve()),load_ui=False,use_scripts=False)
        scene=bpy.context.scene
        prepare_query(scene,mapping,spec,query)
        if is_horse(spec) and query['id']=='rest':
            from caesrbench.tasks.d3_construction.horse_images import is_image_horse
            if is_image_horse(spec):
                for obj in scene.objects:
                    if obj.type=='ARMATURE':obj.data.pose_position='REST'
                bpy.context.view_layer.update()
            from caesrbench.domains.construction_horse import export_rest
            records_for_query,counts=export_rest(mapping,output/query['id'])
        else:
            records_for_query,counts=export_surfaces(scene,mapping,spec,output/query['id'])
        if is_dress(spec):
            from caesrbench.domains.construction_dress import print_signature
            (output/query['id']/'dress_print.json').write_text(json.dumps({'signature':print_signature(mapping)},allow_nan=False)+'\n')
        if is_horse(spec) and query['id']!='rest':
            from caesrbench.domains.construction_horse import ablation
            (output/query['id']/'skinning.json').write_text(json.dumps(ablation(mapping,area_weighted=spec.get('image_horse',{}).get('scoring_revision')=='d3-horse-images-policy-v3'),allow_nan=False))
        renders=[]
        if planned_views[query['id']]:
            configure_render(scene,spec)
            from caesrbench.domains.construction_camera import set_camera
            camera_map={c['id']:c for c in job.get('cameras',[])}
            for camera_id in planned_views[query['id']]:
                camera=camera_map[camera_id]
                set_camera(scene,camera)
                from caesrbench.tasks.d3_construction.horse_images import is_image_horse
                semantic=is_image_horse(spec) and camera['id'].endswith('_parts')
                if semantic:
                    from caesrbench.domains.construction_horse import semantic_materials
                    restore_materials=semantic_materials(mapping)
                path=output/query['id']/(camera['id']+'.png')
                scene.render.filepath=str(path.resolve());bpy.ops.render.render(write_still=True)
                if semantic:restore_materials()
                renders.append(dict(camera=camera['id'],file=path.name,sha256=digest(path)))
        records.append(dict(query=query,regions=records_for_query,counts=counts,renders=renders))
    # Hash every numeric/render artifact for transfer integrity.
    files={p.relative_to(output).as_posix():digest(p) for p in output.rglob('*') if p.is_file()}
    result=dict(version='d3-native-samples-v2',task_id=spec['task_id'],package=receipt,
        contract_sha256=__import__('hashlib').sha256(json.dumps(spec,sort_keys=True,allow_nan=False).encode()).hexdigest(),
        blender=bpy.app.version_string,render_policy=spec['render'],queries=records,
        files=files,seconds=time.monotonic()-start,benchmark_eligible=False)
    if job.get('evaluation_schedule') is not None:
        result['evaluation_schedule_sha256']=schedule_digest(job['evaluation_schedule'])
    (output/'capture.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if trusted_context is not None:
        from caesrbench.harbor.d3_capture_job import write_capture_sidecar
        write_capture_sidecar(args.package,job,output,receipt,
            context_path=trusted_context[0],context_sha256=trusted_context[1])


if __name__=='__main__':
    # Blender may ignore PYTHONPATH unless --python-use-system-env is enabled.
    # Resolve only this installed, trusted package root, never submission paths.
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    main()
