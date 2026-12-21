"""Horizontal bent handles anchored directly to a case wall.

The rigid carrying handle is fixed in its extended position. Rounded returns
are capsule chains; the grasp bar retains a flat 24 x 40 mm contact section.
There are no pedestal blocks, weld constraints or extra actuated joints.
"""
import math
import xml.etree.ElementTree as ET


def return_path(depth, lateral, height, side, arc_steps=2):
    """Centerline from wall to grip; 15 mm bend, 9 mm tube radius.

    Two physical arc chords differ from the smooth visual centerline by at
    most 1.15 mm. Capsule end caps cover the polyline joints.
    """
    x=-depth-.1
    points=[(-depth+.006,lateral+side*.065,height),
            (x+.015,lateral+side*.065,height)]
    for k in range(1,arc_steps+1):
        angle=(math.pi/2)+(math.pi/2)*k/arc_steps
        points.append((x+.015+.015*math.cos(angle),
                       lateral+side*(.05+.015*math.sin(angle)),height))
    return points


def add_handle(body,index,depth,lateral,height,theta=0.):
    c,s=math.cos(theta),math.sin(theta)
    def point(p):return (c*p[0]-s*p[1],s*p[0]+c*p[1],p[2])
    def text(v):return ' '.join(map(str,v))
    attrs=dict(contype='2',conaffinity='3',rgba='.25 .3 .35 1')
    grip=point((-depth-.1,lateral,height))
    ET.SubElement(body,'geom',name=f'handle_{index}',type='box',pos=text(grip),
                  size='.012 .05 .02',quat=f'{math.cos(theta/2)} 0 0 {math.sin(theta/2)}',**attrs)
    for side in (-1,1):
        points=return_path(depth,lateral,height,side)
        for k,(a,b) in enumerate(zip(points,points[1:])):
            ET.SubElement(body,'geom',name=f'handle_mount_{index}_{side}_{k}',type='capsule',
                          fromto=text((*point(a),*point(b))),size='.009',**attrs)
    return dict(index=index,position=list(grip),inward_yaw=theta)
