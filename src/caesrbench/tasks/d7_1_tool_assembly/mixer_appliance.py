"""Original mixer exterior with a hollow hinged hood and light collision shells."""
import xml.etree.ElementTree as ET
from .mixer_appliance_asset import ASSET

def install(root,world,lid):
    # Asset moving vertices use the original fixture datum (-.06,-.08,.26).
    # The actual full-hood hinge is at the rear lower seam (-.078,-.08,.158).
    def local(item):
        return [[v[0]+.018,v[1],v[2]+.102] for v in item['vertices']] if item['body']=='service_lid' else item['vertices']
    asset=root.find('asset')
    if asset is None:asset=ET.SubElement(root,'asset')
    bodies={'world':world,'service_lid':lid}
    def mesh(name,vertices,faces=None):
        attrs=dict(name=name,vertex=' '.join(str(x) for v in vertices for x in v))
        if faces:attrs['face']=' '.join(str(x) for f in faces for x in f)
        ET.SubElement(asset,'mesh',**attrs)
    for i,item in enumerate(ASSET['visuals']):
        name=f'appliance_{i}'
        mesh(name,local(item),item['faces'])
        ET.SubElement(asset,'material',name=name,rgba=' '.join(map(str,item['color'])),metallic=str(item['metal']),roughness=str(item['rough']))
        ET.SubElement(bodies[item['body']],'geom',name=name,type='mesh',mesh=name,material=name,contype='0',conaffinity='0',mass='0',group='2')
        # Main hollow hood and bowl use separate convex sectors below. Trim is
        # a thin decoration on those surfaces, never a solid hull across the opening.
        if item['name'] in ('Removable enamel motor hood','Stainless identification belt','Stainless mixing bowl','Rolled bowl lip','Welded bowl handle') or item['name'].startswith('Flat beater'):continue
        ET.SubElement(bodies[item['body']],'geom',name=name+'_collision',type='mesh',mesh=name,mass='0',group='3')
    for item in ASSET['collisions']:
        name='appliance_collision_'+item['name'];mesh(name,local(item))
        ET.SubElement(bodies[item['body']],'geom',name=name,type='mesh',mesh=name,mass='0',group='3')
    # Handle is a thin U-shaped tube; capsule segments retain its open center.
    import math
    pts=[(.0805,-.08+1.1*(-.094-.035*math.sin(t)),.56*(.145+.040*math.cos(t))) for t in [math.pi*i/12 for i in range(13)]]
    for i,(a,b) in enumerate(zip(pts,pts[1:])):
        ET.SubElement(world,'geom',name=f'appliance_bowl_handle_{i}',type='capsule',fromto=' '.join(map(str,(*a,*b))),size='.0044',group='3')
    # The stationary beater remains a real obstacle inside the bowl.
    beater_paths=[([(-.080,0,.201),(-.134,0,.180),(-.120,0,.088),(-.061,0,.079),(-.026,0,.097),(-.026,0,.180),(-.080,0,.201)],.0035),([(-.080,0,.199),(-.080,0,.084)],.003),([(-.128,0,.136),(-.080,0,.117),(-.026,0,.136)],.003)]
    for j,(points,radius) in enumerate(beater_paths):
        pts=[(.035-.7*x,-.08+1.1*y,.56*z) for x,y,z in points]
        for i,(a,b) in enumerate(zip(pts,pts[1:])):
            ET.SubElement(world,'geom',name=f'appliance_beater_{j}_{i}',type='capsule',fromto=' '.join(map(str,(*a,*b))),size=str(radius*1.1),group='3')
