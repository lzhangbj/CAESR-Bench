"""Numeric sketch projection and raster comparison for garment scoring."""
import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_dilation, binary_erosion, distance_transform_edt

def project(vertices,camera):
    m=np.asarray(camera['world_from_camera']);local=(vertices-m[:3,3])@m[:3,:3]
    return local[:,:2]*(camera['width']/camera['ortho_scale'])+np.array([camera['width'],camera['height']])/2

def polygon_mask(polygons,size=512):
    image=Image.new('1',(size,size));draw=ImageDraw.Draw(image)
    for p in polygons:draw.polygon([tuple(x) for x in p],fill=1)
    return np.asarray(image,dtype=bool)

def mesh_mask(mesh,camera):
    xy=project(mesh['vertices'],camera)
    # Out-of-frame geometry stays outside the mask; native limits bound coordinates.
    return polygon_mask(xy[mesh['triangles']].tolist(),camera['width'])

def sketch_quality(actual,target):
    if not actual.any() or not target.any():return dict(quality=0.,iou=0.,outline_error_pixels=724.)
    da=binary_dilation(actual,iterations=2);dt=binary_dilation(target,iterations=2)
    precision=float((actual&dt).sum()/actual.sum());recall=float((target&da).sum()/target.sum())
    f=2*precision*recall/max(precision+recall,1e-12);iou=f/(2-f)
    ea=actual&~binary_erosion(actual);et=target&~binary_erosion(target)
    distance=.5*(distance_transform_edt(~et)[ea].mean()+distance_transform_edt(~ea)[et].mean())
    return dict(quality=float(.7*iou+.3*np.exp(-max(0.,distance-2)/8)),iou=float(iou),outline_error_pixels=float(distance))
