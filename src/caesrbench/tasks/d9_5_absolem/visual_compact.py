"""Offline-built manufactured enclosure. Shared outline with contact geometry."""
import runpy
from pathlib import Path
from mathutils import Matrix, Vector


def build(bpy, scene, bodies, helpers):
    spec=runpy.run_path(str(Path(__file__).with_name('compact_body.py')))
    mat,box,cylinder,finish,assign=(helpers[n] for n in ('mat','box','cylinder','finish','assign'))
    parent=bodies['base_link']
    for o in list(scene.objects):
        if o.parent==parent and o.type in ('MESH','CURVE'):
            o.hide_render=True
    paint=mat('warm_grey_enclosure',(.39,.405,.37),.44)
    dark=mat('graphite_protective_castings',(.045,.055,.057),.43,.35)
    metal=mat('brushed_aluminium_edges',(.38,.41,.43),.32,.85)
    seal=mat('recessed_epdm_seal',(.012,.016,.017),.83)
    steel=mat('stainless_hex_screws',(.32,.35,.38),.28,.9)
    orange=mat('muted_safety_orange',(.55,.15,.035),.48)
    glass=mat('optical_window',(.008,.025,.033),.16,.18)
    bs=glass.node_tree.nodes['Principled BSDF'];bs.inputs['Coat Weight'].default_value=.65
    # Fine finish does not add object count or procedural displacement.
    for key,(outline,width) in spec['PROFILES'].items():
        vertices,faces=spec['prism'](outline,width)
        me=bpy.data.meshes.new('compact_'+key);me.from_pydata(vertices,[],faces);me.update()
        o=bpy.data.objects.new('realism_compact_'+key,me);scene.collection.objects.link(o);o.parent=parent
        assign(o,paint if key=='hull' else dark);finish(o,.004 if key=='hull' else .0025)
    # Bolted sealed feet make the sensor supports part of a serviceable assembly.
    for x,half_x,half_y in ((.050,.069,.042),(-.302,.050,.039)):
        box('pedestal_foot',(x,0,.231), (half_x,half_y,.002),dark,parent,edge=.002)
        for sy in (-1,1):
            for sx in (-1,1):
                screw=cylinder('pedestal_bolt',(x+sx*(half_x-.009),sy*(half_y-.007),.2335),.0025,.001,steel,parent,12);screw.rotation_euler=(0,0,0)
    # A removable, gasketed top panel with physically attached screws.
    box('lid_gasket',(-.105,0,.2258),(.193,.111,.0008),seal,parent,edge=.004)
    box('service_lid',(-.105,0,.2280),(.190,.108,.0015),paint,parent,edge=.003)
    for x in (-.278,-.115,.069):
        for y in (-.093,.093):
            head=cylinder('lid_screw',(x,y,.2301),.0032,.0011,steel,parent,12);head.rotation_euler=(0,0,0)
            socket=cylinder('lid_hex',(x,y,.2307),.00135,.00015,seal,parent,6);socket.rotation_euler=(0,0,0)
    # Two recessed lifting grips within the deck footprint.
    for y in (-.073,.073):
        box('handle_pocket',(-.205,y,.230),(.047,.012,.0005),seal,parent,edge=.004)
        for x in (-.244,-.166):box('handle_end',(x,y,.233),(.004,.008,.003),metal,parent,edge=.0015)
        box('handle_grip',(-.205,y,.236),(.040,.004,.0025),metal,parent,edge=.002)
    # Side service plates, bonded perimeter seal and consistent mounting points.
    for side in (-1,1):
        y=side*.128
        box('side_seal',(-.12,y,.142),(.139,.0006,.043),seal,parent,edge=.002)
        box('side_panel',(-.12,y+side*.001,.142),(.135,.0008,.040),paint,parent,edge=.002)
        for x in (-.239,-.001):
            for z in (.113,.171):
                cylinder('side_screw',(x,y+side*.002,z),.0028,.0012,steel,parent,12)
                cylinder('side_socket',(x,y+side*.0027,z),.0012,.0002,seal,parent,6)
        box('front_identity_strip',(.041,y+side*.0005,.164),(.010,.0004,.028),orange,parent,edge=.001)
    # Skid edge follows the hull, with slight bright machined chamfers.
    box('belly_edge',(-.105,0,.052),(.244,.121,.002),dark,parent,edge=.002)
    for name in spec['CAMERAS']:
        position,forward,rotation=spec['camera_frame'](name)
        rot=Matrix(rotation.tolist()).to_euler()
        shell=box(name+'_camera_shell',position-forward*.032,(.032,.052,.024),dark,parent,edge=.004)
        shell.rotation_euler=rot
        bezel=box(name+'_camera_bezel',position-forward*.001,(.001,.047,.020),metal,parent,edge=.002)
        bezel.rotation_euler=rot
        window=box(name+'_camera_window',position-forward*.0003,(.0003,.042,.016),glass,parent,edge=.002)
        window.rotation_euler=rot
        # Single RGB lens, no fake extra sensor suite. Window is behind optical origin.
        lens=cylinder(name+'_lens',position-forward*.0001,.011,.00015,seal,parent,32)
        lens.rotation_mode='QUATERNION';lens.rotation_quaternion=Vector((0,0,1)).rotation_difference(Vector(forward))
        inner=cylinder(name+'_lens_glint',position-forward*.00001,.0065,.0001,glass,parent,24)
        inner.rotation_mode='QUATERNION';inner.rotation_quaternion=lens.rotation_quaternion
        # Discreet head cover seam and fasteners at the edges.
        lateral=rotation[:,1]
        for sign in (-1,1):
            p=position+lateral*sign*.047-forward*.0008
            screw=cylinder(name+'_face_screw',p,.0018,.0004,steel,parent,12)
            screw.rotation_mode='QUATERNION';screw.rotation_quaternion=lens.rotation_quaternion
    # Small engraved identification plate on the lid, visible in close-up.
    box('identity_plate',(-.105,0,.230),(.052,.027,.0004),dark,parent,edge=.001)
    text=bpy.data.curves.new('Unit identifier','FONT');text.body='D9 / 05';text.size=.016;text.align_x='CENTER';text.align_y='CENTER';text.extrude=0
    o=bpy.data.objects.new('realism_unit_identifier',text);scene.collection.objects.link(o);o.parent=parent;o.location=(-.105,0,.2305);text.materials.append(metal)
    bpy.ops.object.select_all(action='DESELECT');o.select_set(True);bpy.context.view_layer.objects.active=o;bpy.ops.object.convert(target='MESH')
