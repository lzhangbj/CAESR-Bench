"""Public, piecewise planar development terrain; shared by checks and meshes.

North/east/up metres. Each hill is a rectangular truncated pyramid. Any contact
with a hill is terminal; ground handling on slopes is outside this task.
"""
HILLS=(dict(name='Approach ridge',north_m=-1000.,east_m=300.,height_m=240.,half_north_m=150.,half_east_m=200.,slope_north_m=100.,slope_east_m=100.),)


def height(north,east,hill):
    return hill['height_m']*max(0.,min(1.,(hill['half_north_m']-abs(north-hill['north_m']))/hill['slope_north_m'],(hill['half_east_m']-abs(east-hill['east_m']))/hill['slope_east_m']))


def maximum_under_box(north,east,half_north,half_east,hill):
    # The closest point in a rectangle to a hill's centre maximises both factors.
    n=max(north-half_north,min(north+half_north,hill['north_m']))
    e=max(east-half_east,min(east+half_east,hill['east_m']))
    return height(n,e,hill)


def mesh(hill):
    n,e,h=hill['north_m'],hill['east_m'],hill['height_m']
    hn,he=hill['half_north_m'],hill['half_east_m']
    tn,te=hn-hill['slope_north_m'],he-hill['slope_east_m']
    verts=[(n+dn,-(e+de),z) for z,x,y in [(0,hn,he),(h,tn,te)] for dn,de in [(-x,-y),(x,-y),(x,y),(-x,y)]]
    faces=[(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7),(4,5,6,7)]
    return verts,faces
