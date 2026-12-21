"""Rigid extended bail handles on real transport cases; ordinary contact only."""
import math
import xml.etree.ElementTree as ET


def install(body, body_xy=(.5,2.4)):
    """Replace prototype handles with six horizontal bails across four faces.

    An overhead gripper closes across the bail depth (local x). The rigid
    bail carries horizontal load through ordinary contact. Original
    joint efforts, friction and all collision responses remain unchanged.
    """
    for geom in list(body.findall('geom')):
        if geom.get('name','').startswith(('handle_','upright_')):body.remove(geom)
    from .case_handles import add_handle
    x,y=body_xy;frames=[]
    for face,(theta,depth,offsets) in enumerate([(0.,x/2,(-.75,.75)),(math.pi,x/2,(-.75,.75)),(math.pi/2,y/2,(0.,)),(-math.pi/2,y/2,(0.,))]):
        for lateral in offsets:
            frame=add_handle(body,len(frames),depth,lateral,.30,theta)
            frame['face']=face;frames.append(frame)
    return frames
