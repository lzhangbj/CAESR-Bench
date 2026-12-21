"""Render-dependency-graph surface sampling without expanding repeated meshes.

Runs only in the isolated native inspection worker. No reference data, estimated
camera pose or image enters sampling. Volumes without a surface shader are not
geometric surfaces. The numeric output is independently checked by the judge.
"""
import numpy as np


def sample_instances(graph, *, maximum=500000, seed=5318):
    meshes, cache, instances, transforms, masses = [], {}, [], [], []
    area_cache = {}
    for instance in graph.object_instances:
        obj = instance.object
        if obj.type not in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'} or not instance.show_self or obj.hide_render:
            continue
        key = obj.as_pointer()
        if key not in cache:
            mesh = obj.to_mesh()
            try:
                mesh.calc_loop_triangles()
                vertices = np.empty(len(mesh.vertices)*3, np.float64)
                mesh.vertices.foreach_get('co', vertices)
                faces = np.empty(len(mesh.loop_triangles)*3, np.int32)
                mesh.loop_triangles.foreach_get('vertices', faces)
                material_ids = np.empty(len(mesh.loop_triangles), np.int32)
                mesh.loop_triangles.foreach_get('material_index', material_ids)
                eligible = []
                for material in mesh.materials:
                    if material is None or not material.use_nodes:
                        eligible.append(True)
                    else:
                        outputs = [n for n in material.node_tree.nodes
                                   if n.type == 'OUTPUT_MATERIAL' and n.is_active_output]
                        eligible.append(any(n.inputs['Surface'].is_linked for n in outputs))
                triangles = vertices.reshape(-1, 3)[faces.reshape(-1, 3)]
                if eligible:
                    keep = np.array([eligible[i] if i < len(eligible) else True for i in material_ids])
                    triangles = triangles[keep]
                cross = np.cross(triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0])
                local_area = np.linalg.norm(cross, axis=1)
                valid = np.isfinite(local_area) & (local_area > 0)
                if not np.isfinite(triangles).all():
                    raise ValueError('Nonfinite native surface geometry')
                cache[key] = len(meshes)
                meshes.append((triangles[valid], cross[valid], local_area[valid]))
            finally:
                obj.to_mesh_clear()
        index = cache[key]
        triangles, cross, local_area = meshes[index]
        if not len(triangles):
            continue
        matrix = np.asarray(instance.matrix_world, float)
        if not np.isfinite(matrix).all():
            raise ValueError('Nonfinite native instance transform')
        linear = matrix[:3, :3]
        gram = linear.T @ linear
        magnitude = float(np.trace(gram)/3)
        if magnitude <= 0:
            continue
        # Rotation has no effect on area. Cache anisotropic shape factors to
        # avoid processing every repeated leaf's triangles on every instance.
        shape = gram/magnitude
        uniform = np.allclose(shape, np.eye(3), rtol=0, atol=1e-5)
        area_key = (index, () if uniform else tuple(np.round(shape, 8).ravel()))
        if area_key not in area_cache:
            if uniform:
                areas = local_area
            else:
                values, vectors = np.linalg.eigh(shape)
                square_root = (vectors*np.sqrt(np.maximum(values, 0))) @ vectors.T
                a = (triangles[:, 1]-triangles[:, 0]) @ square_root
                b = (triangles[:, 2]-triangles[:, 0]) @ square_root
                areas = np.linalg.norm(np.cross(a, b), axis=1)
            area_cache[area_key] = areas
        mass = float(area_cache[area_key].sum()*magnitude)
        if not np.isfinite(mass):
            raise ValueError('Nonfinite native surface area')
        if mass <= 0:
            continue
        instances.append(area_key)
        transforms.append(matrix[:3].copy())
        masses.append(mass)
    if not instances:
        raise ValueError('No rendered surface geometry')
    transforms = np.asarray(transforms)
    masses = np.asarray(masses)
    rng = np.random.default_rng(seed)
    selected = rng.choice(len(instances), maximum, replace=True, p=masses/masses.sum())
    # Group by mesh/shape, not instance: repeated instances share one triangle
    # distribution, but every sampled point receives its own world transform.
    groups = {}
    for output_index, instance_index in enumerate(selected):
        groups.setdefault(instances[instance_index], []).append(output_index)
    points = np.empty((maximum, 3), np.float64)
    normals = np.empty((maximum, 3), np.float64)
    for key, output_ids in groups.items():
        output_ids = np.asarray(output_ids)
        area = area_cache[key]
        triangle_ids = rng.choice(len(area), len(output_ids), p=area/area.sum())
        triangles = meshes[key[0]][0][triangle_ids]
        u, v = np.sqrt(rng.random(len(output_ids))), rng.random(len(output_ids))
        local = (1-u)[:, None]*triangles[:, 0] + (u*(1-v))[:, None]*triangles[:, 1] + (u*v)[:, None]*triangles[:, 2]
        matrices = transforms[selected[output_ids]]
        points[output_ids] = np.einsum('nij,nj->ni', matrices[:, :, :3], local) + matrices[:, :, 3]
        a = np.einsum('nij,nj->ni', matrices[:, :, :3], triangles[:, 1]-triangles[:, 0])
        b = np.einsum('nij,nj->ni', matrices[:, :, :3], triangles[:, 2]-triangles[:, 0])
        normal = np.cross(a, b)
        normals[output_ids] = normal/np.linalg.norm(normal, axis=1)[:, None]
    if not np.isfinite(points).all() or not np.isfinite(normals).all():
        raise ValueError('Nonfinite rendered surface samples')
    return dict(points=points, normals=normals.astype(np.float32)), dict(
        graph_mode=graph.mode, instances=len(instances), unique_meshes=len(meshes),
        expanded_meshes=False, points=maximum, seed=seed,
        surface_area=float(masses.sum()/2), area_shape_cache_precision=1e-8, uniform_area_relative_tolerance=1e-5)


def render_surface_samples(scene, *, maximum=500000):
    """Use Blender's RENDER graph, including render-mode Geometry Nodes/LODs."""
    import bpy
    result = {}

    class InspectionEngine(bpy.types.RenderEngine):
        bl_idname = 'CAESRBENCH_SURFACE_INSPECTION'
        bl_label = 'CaesrBench numeric surface inspection'
        bl_use_preview = False

        def render(self, graph):
            if graph.view_layer.name == 'main_scene' and not result:
                try:
                    result['samples'], result['diagnostics'] = sample_instances(graph, maximum=maximum)
                except Exception as error:
                    result['error'] = error
            render_result = self.begin_result(0, 0, 1, 1)
            render_result.layers[0].passes['Combined'].rect = [[0, 0, 0, 1]]
            self.end_result(render_result)

    original = (scene.render.engine, scene.render.resolution_x, scene.render.resolution_y,
                scene.render.resolution_percentage, scene.render.use_compositing, scene.camera)
    bpy.utils.register_class(InspectionEngine)
    try:
        scene.render.engine = InspectionEngine.bl_idname
        scene.render.resolution_x = scene.render.resolution_y = 1
        scene.render.resolution_percentage = 100
        scene.render.use_compositing = False
        scene.camera = scene.cycles.dicing_camera or scene.camera
        bpy.ops.render.render()
        if 'error' in result:
            raise result['error']
        if 'samples' not in result:
            raise ValueError('No main_scene render dependency graph was inspected')
        return result['samples'], result['diagnostics']
    finally:
        (scene.render.engine, scene.render.resolution_x, scene.render.resolution_y,
         scene.render.resolution_percentage, scene.render.use_compositing, scene.camera) = original
        bpy.utils.unregister_class(InspectionEngine)
