"""Authored rigid replicas; SI dimensions, not measured museum assets.

Compound collision geometry retains the teapot handle opening and separated
limbs. Each part receives an explicit fraction of the declared total mass.
"""
import math
import xml.etree.ElementTree as ET


def object_geoms(kind, mass):
    if not math.isfinite(mass) or mass <= 0:
        raise ValueError('Mass must be finite and positive')
    parts = []
    def add(typ, size, pos='0 0 0', weight=1.0, **attrs):
        parts.append((dict(type=typ, size=size, pos=pos, **attrs), weight))
    def capsule(a, b, radius, weight):
        add('capsule', str(radius), weight=weight,
            fromto=' '.join(str(x) for x in (*a, *b)))
        parts[-1][0].pop('pos')
    if kind == 'teapot':
        add('ellipsoid', '0.034 0.029 0.036', weight=70)
        add('cylinder', '0.023 0.004', '0 0 -0.037', weight=8)
        add('ellipsoid', '0.024 0.022 0.006', '0 0 0.035', weight=6)
        add('sphere', '0.006', '0 0 0.044', weight=1)
        for i in range(8):
            t0=-math.pi/2+i*math.pi/8; t1=t0+math.pi/8
            a=(-0.028-0.024*math.cos(t0),0,0.025*math.sin(t0))
            b=(-0.028-0.024*math.cos(t1),0,0.025*math.sin(t1))
            capsule(a,b,0.0045,1)
        for i in range(5):
            a=(0.025+i*0.006,0,0.003+i*0.006)
            b=(a[0]+0.006,0,a[2]+0.006)
            capsule(a,b,0.008-i*0.0009,1.4)
    elif kind == 'figurine':
        add('ellipsoid','0.024 0.018 0.027',weight=35)
        add('sphere','0.019','0 0 0.043',weight=22)
        capsule((0,0,0.023),(0,0,0.032),0.009,3)
        for side in (-1,1):
            capsule((side*0.019,0,0.016),(side*0.036,-0.004,-0.004),0.009,7)
            capsule((side*0.036,-0.004,-0.004),(side*0.028,-0.014,-0.021),0.008,4)
            capsule((side*0.012,0,-0.019),(side*0.016,0,-0.036),0.01,7)
            add('ellipsoid','0.013 0.018 0.007',f'{side*0.016} -0.006 -0.039',weight=2)
    else:
        raise ValueError('Unknown replica')
    total=sum(weight for _,weight in parts)
    return ''.join(ET.tostring(ET.Element('geom',name=f'object_part_{i}',
        mass=str(mass*weight/total),**attrs),encoding='unicode')
        for i,(attrs,weight) in enumerate(parts))
