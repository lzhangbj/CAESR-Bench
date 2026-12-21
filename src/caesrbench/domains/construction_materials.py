"""Inspect the supported packed texture material without executing shaders."""
import hashlib


def material_image(mat):
    if mat is None or not mat.use_nodes or mat.animation_data:return None
    tree=mat.node_tree
    if tree.animation_data:return None
    outputs=[n for n in tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output]
    if len(outputs)!=1:return None
    links=outputs[0].inputs['Surface'].links
    if len(links)!=1 or links[0].from_node.type!='BSDF_PRINCIPLED':return None
    bsdf=links[0].from_node
    if bsdf.inputs['Alpha'].is_linked or bsdf.inputs['Alpha'].default_value<.999:return None
    for name in ('Emission Color','Transmission Weight'):
        if name in bsdf.inputs and bsdf.inputs[name].is_linked:return None
    if bsdf.inputs['Transmission Weight'].default_value>0:return None
    if bsdf.inputs['Emission Strength'].default_value>0 and max(bsdf.inputs['Emission Color'].default_value[:3])>0:return None
    links=bsdf.inputs['Base Color'].links
    if len(links)!=1 or links[0].from_node.type!='TEX_IMAGE' or links[0].from_socket.name!='Color':return None
    node=links[0].from_node
    if node.projection!='FLAT' or node.image is None or node.image.packed_file is None:return None
    uv=None
    if node.inputs['Vector'].is_linked:
        link=node.inputs['Vector'].links[0]
        if link.from_node.type!='UVMAP':return None
        uv=link.from_node.uv_map
    return hashlib.sha256(bytes(node.image.packed_file.data)).hexdigest(),uv
