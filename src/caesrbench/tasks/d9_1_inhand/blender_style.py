"""Accepted original-hand materials; mounting adapter imported from physics."""

def style(bpy, scene, bodies, cams):
    import math
    import bmesh
    from mathutils import Vector

    for obj in list(bpy.data.objects):
        if obj.type == "LIGHT":
            bpy.data.objects.remove(obj, do_unlink=True)
    # Fixed studio sources; online sample count and physics are unchanged.
    for name, pos, energy, size in [
        ("key", (-0.22, -0.42, 0.80), 38, 0.38),
        ("rim", (0.25, 0.32, 0.60), 32, 0.30),
        ("fill", (-0.40, 0.10, 0.50), 7, 0.50),
    ]:
        light = bpy.data.lights.new("d91_" + name, "AREA")
        light.energy = energy
        light.shape = "DISK"
        light.size = size
        light.use_shadow = name == "key"
        light.shadow_filter_radius = 2.0
        ob = bpy.data.objects.new("d91_" + name, light)
        scene.collection.objects.link(ob)
        ob.location = pos
        ob.rotation_euler = (
            (Vector((-0.025, 0, 0.28)) - ob.location)
            .to_track_quat("-Z", "Y")
            .to_euler()
        )
    scene.eevee.shadow_ray_count = 2
    scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = (0.30, 0.32, 0.35, 1)
    bg.inputs["Strength"].default_value = 0.22
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = -1.15
    for cam in [o for o in bpy.data.objects if o.type == "CAMERA"]:
        cam.data.clip_start = 0.001
        cam.data.clip_end = 10

    def material(name, color, metallic, roughness, texture=False):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        bs = mat.node_tree.nodes["Principled BSDF"]
        bs.inputs["Base Color"].default_value = (*color, 1)
        bs.inputs["Metallic"].default_value = metallic
        bs.inputs["Roughness"].default_value = roughness
        if texture:
            nodes = mat.node_tree.nodes
            links = mat.node_tree.links
            coord = nodes.new("ShaderNodeTexCoord")
            noise = nodes.new("ShaderNodeTexNoise")
            noise.inputs["Scale"].default_value = 6000
            noise.inputs["Detail"].default_value = 1
            links.new(coord.outputs["Object"], noise.inputs["Vector"])
            ramp = nodes.new("ShaderNodeMapRange")
            ramp.inputs["To Min"].default_value = roughness - 0.04
            ramp.inputs["To Max"].default_value = roughness + 0.04
            links.new(noise.outputs["Fac"], ramp.inputs["Value"])
            links.new(ramp.outputs["Result"], bs.inputs["Roughness"])
        return mat

    shell = material("Graphite anodized hand frame", (0.018, 0.022, 0.027), 0.48, 0.30)
    alloy = material("Satin aluminum joints", (0.34, 0.37, 0.40), 0.85, 0.23)
    rubber = material(
        "Matte elastomer fingerpads", (0.013, 0.016, 0.019), 0, 0.64, True
    )
    mount = material("Anodized fixture housing", (0.065, 0.08, 0.095), 0.65, 0.32)
    block_mat = material("Rounded polymer core", (0.16, 0.18, 0.20), 0, 0.4)

    def surface(obj, bevel=0):
        # Weld only coincident import vertices so adjacent curved triangles
        # share normals. Preserve the original shape; tiny edge finishing only.
        mesh = obj.data
        bm=bmesh.new();bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm,verts=list(bm.verts),dist=1e-8)
        bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces))
        bm.to_mesh(mesh);bm.free();mesh.update()
        for poly in mesh.polygons:poly.use_smooth=True
        mesh.set_sharp_from_angle(angle=math.radians(35))
        if bevel:
            modifier=obj.modifiers.new('120 micrometre edge finish','BEVEL')
            modifier.width=bevel;modifier.segments=3;modifier.limit_method='ANGLE'
            modifier.angle_limit=math.radians(35)
            bpy.context.view_layer.objects.active=obj
            bpy.ops.object.modifier_apply(modifier=modifier.name)

    pads = {"hand_geom_10", "hand_geom_20", "hand_geom_30", "hand_geom_40"}
    joints = {"hand_geom_2", "hand_geom_12", "hand_geom_22", "hand_geom_32"}
    for obj in list(bpy.data.objects):
        if obj.type != "MESH":
            continue
        if obj.name.startswith("hand_geom_"):
            mat = rubber if obj.name in pads else alloy if obj.name in joints else shell
            obj.data.materials.clear()
            obj.data.materials.append(mat)
            surface(obj, 0 if obj.name in pads else .00012)
        elif obj.name == "stand":
            # Display the actual box collider: no hidden wide collider behind a narrower pedestal.
            obj.hide_render = False
            obj.data.materials.clear()
            obj.data.materials.append(mount)
            for poly in obj.data.polygons:
                poly.use_smooth = False
        elif obj.name == "tray":
            obj.data.materials.clear()
            obj.data.materials.append(
                material("Matte laboratory worktop", (0.30, 0.31, 0.30), 0, 0.72, True)
            )
        elif obj.name == "floor":
            obj.data.materials.clear()
            obj.data.materials.append(
                material("Neutral studio floor", (0.20, 0.22, 0.24), 0, 0.85)
            )
        elif obj.name.startswith("face_"):
            # Make each coating independent; bridge materials can be shared by RGBA.
            for i, mat in enumerate(list(obj.data.materials)):
                mat = mat.copy()
                obj.data.materials[i] = mat
                bs = mat.node_tree.nodes["Principled BSDF"]
                bs.inputs["Roughness"].default_value = 0.4
                bs.inputs["Coat Weight"].default_value = 0.12
        elif obj.name == "block":
            obj.data.materials.clear()
            obj.data.materials.append(block_mat)
            surface(obj)
        if obj.name.startswith("compass_"):
            obj.hide_render = True
    _printed_block(bpy, material)
    _fixture_study(bpy, scene, bodies, material)

    # Four flush fastener heads on the real fixture top, purely visual surface detail.
    fastener = material("Fixture fasteners", (0.22, 0.25, 0.28), 0.85, 0.3)
    slot_mat = material("Fastener slots", (0.012, 0.016, 0.02), 0, 0.6)
    for x in (-0.09, -0.01):
        for y in (-0.066, 0.066):
            bpy.ops.mesh.primitive_cylinder_add(
                vertices=16, radius=0.0027, depth=0.0002, location=(x, y, 0.225)
            )
            ob = bpy.context.object
            ob.name = "fixture_flush_fastener"
            ob.data.materials.append(fastener)
            bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, 0.22511))
            ob = bpy.context.object
            ob.name = "fixture_fastener_slot"
            ob.scale = (0.003, 0.00055, 0.00002)
            ob.data.materials.append(slot_mat)

    # Camera-specific compass inset: all four labels remain visible when the
    # hand occludes world-space letters. Uses fixed camera orientation only.
    if any(x.name.startswith("compass_") for x in bpy.data.objects):
        import math
        from mathutils import Vector

        ink = material("compass_hud_ink", (0.8, 0.95, 0.85), 0, 1)
        bs = ink.node_tree.nodes["Principled BSDF"]
        bs.inputs["Emission Color"].default_value = (0.8, 0.95, 0.85, 1)
        bs.inputs["Emission Strength"].default_value = 0.8
        board = material("compass_hud_board", (0.008, 0.018, 0.025), 0, 1)
        bpy.context.view_layer.update()
        for cam in [x for x in bpy.data.objects if x.type == "CAMERA"]:
            d = 0.1
            hy = d * math.tan(cam.data.angle_y / 2)
            hx = hy * 4 / 3
            cx = -hx * 0.67
            cy = hy * 0.65
            radius = min(hy * 0.19, 0.007)
            bpy.ops.mesh.primitive_plane_add(size=radius * 3.2)
            panel = bpy.context.object
            panel.name = "compass_panel_" + cam.name
            panel.parent = cam
            panel.location = (cx, cy, -d - 0.0001)
            panel.rotation_euler = (0, 0, 0)
            panel.data.materials.append(board)
            # Bridge applies camera transforms after style construction. Derive
            # the known fixed extrinsic here instead of reading an identity matrix.
            from mathutils import Matrix

            eye = {
                "left": (0.14, -0.14, 0.48),
                "right": (0.14, 0.14, 0.48),
                "review": (0.24, -0.3, 0.62),
                "south": (-0.30, 0, 0.55),
            }[cam.name]
            z = (Vector(eye) - Vector((-0.025, 0, 0.28))).normalized()
            x = Vector((0, 0, 1)).cross(z).normalized()
            y = z.cross(x)
            inverse = Matrix((x, y, z))
            for label, direction in [
                ("N", (1, 0, 0)),
                ("S", (-1, 0, 0)),
                ("E", (0, -1, 0)),
                ("W", (0, 1, 0)),
            ]:
                v = inverse @ Vector(direction)
                length = math.hypot(v.x, v.y)
                curve = bpy.data.curves.new("compass_hud_" + label, "FONT")
                curve.body = label
                curve.align_x = "CENTER"
                curve.align_y = "CENTER"
                curve.size = radius * 0.5
                ob = bpy.data.objects.new(
                    "compass_hud_" + cam.name + "_" + label, curve
                )
                scene.collection.objects.link(ob)
                ob.parent = cam
                ob.location = (
                    cx + radius * v.x / length,
                    cy + radius * v.y / length,
                    -d,
                )
                ob.rotation_euler = (0, 0, 0)
                curve.materials.append(ink)


def _printed_block(bpy, material):
    """Keep physical mesh and marking orientation; represent ink on its surface."""
    from mathutils import Vector
    obj=bpy.data.objects['block']
    # Parent-local transform: the physics importer rotates mesh principal axes.
    transform=obj.matrix_basis.copy()
    vertices=[transform @ v.co for v in obj.data.vertices]
    half=[max(abs(v[i]) for v in vertices) for i in range(3)]
    colors=[(.60,.045,.018),(.23,.018,.012),(.028,.36,.12),(.012,.12,.04),(.015,.09,.65),(.008,.025,.19)]
    obj.data.materials.clear()
    for i,color in enumerate(colors):
        mat=material('Polymer printed face '+str(i),color,0,.30)
        bs=mat.node_tree.nodes['Principled BSDF'];bs.inputs['Coat Weight'].default_value=.08
        bs.inputs['Coat Roughness'].default_value=.28
        obj.data.materials.append(mat)
    # Select the outward face by the normal in body coordinates, independent of pose.
    for poly in obj.data.polygons:
        normal=transform.to_3x3() @ poly.normal
        axis=max(range(3),key=lambda i:abs(normal[i]))
        poly.material_index=2*axis+int(normal[axis]<0)
    ink=material('Thin matte white pad print',(.82,.84,.80),0,.48)
    for item in list(bpy.data.objects):
        if item.name.startswith('face_'):item.hide_render=True
        elif item.name.startswith('arrow_'):
            _,axis,side,stroke=item.name.split('_');axis=int(axis);side=int(side)
            item.location[axis]=side*(half[axis]+.000006)
            item.scale[axis]=.000003
            item.data.materials.clear();item.data.materials.append(ink)

def _fixture_study(bpy, scene, bodies, material):
    """Finish the physical fixture and its matching static mounting adapter."""
    from mathutils import Matrix
    import math
    def finish_edges(obj,width):
        obj.data.transform(Matrix.Diagonal((*obj.scale,1)));obj.scale=(1,1,1)
        mod=obj.modifiers.new('Manufacturing radius','BEVEL');mod.width=width;mod.segments=3
        mod=obj.modifiers.new('Flat panel normals','WEIGHTED_NORMAL');mod.keep_sharp=True
        bpy.context.view_layer.objects.active=obj
        for mod in list(obj.modifiers):bpy.ops.object.modifier_apply(modifier=mod.name)
    stand=bpy.data.objects['stand']
    stand.data.materials.clear()
    stand.data.materials.append(material('Powder coated fixture enclosure',(.055,.067,.075),.15,.34))
    finish_edges(stand,.001)
    tray=bpy.data.objects['tray'];tray.data.materials.clear()
    top=material('Light grey laboratory laminate',(.36,.39,.38),0,.48,True)
    edge=material('Graphite protective edging',(.095,.115,.12),0,.54)
    tray.data.materials.append(top);tray.data.materials.append(edge)
    for face in tray.data.polygons:face.material_index=0 if face.normal.z>.5 else 1
    finish_edges(tray,.0012)
    # One rigid mounting adapter rather than a decorative service panel.
    adapter=bpy.data.objects['palm_mount']
    adapter.data.materials.clear()
    adapter.data.materials.append(material('Bead blasted mounting aluminium',(.24,.27,.29),.8,.30))
    finish_edges(adapter,.00025)
    # Cabinet plate seam is shading only, no false opening in a solid collider.
    m=stand.data.materials[0];nodes=m.node_tree.nodes;links=m.node_tree.links
    pos=nodes.new('ShaderNodeTexCoord');separate=nodes.new('ShaderNodeSeparateXYZ')
    links.new(pos.outputs['Generated'],separate.inputs[0])
    sub=nodes.new('ShaderNodeMath');sub.operation='SUBTRACT';sub.inputs[1].default_value=.965
    links.new(separate.outputs['Z'],sub.inputs[0])
    absolute=nodes.new('ShaderNodeMath');absolute.operation='ABSOLUTE';links.new(sub.outputs[0],absolute.inputs[0])
    line=nodes.new('ShaderNodeMath');line.operation='LESS_THAN';line.inputs[1].default_value=.0015;links.new(absolute.outputs[0],line.inputs[0])
    mix=nodes.new('ShaderNodeMixRGB');mix.inputs[1].default_value=(.055,.067,.075,1);mix.inputs[2].default_value=(.012,.015,.018,1)
    links.new(line.outputs[0],mix.inputs[0]);links.new(mix.outputs[0],nodes['Principled BSDF'].inputs['Base Color'])
