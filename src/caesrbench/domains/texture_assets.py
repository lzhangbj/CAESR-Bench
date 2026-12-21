"""Bounded, data-only texture files for the D1.1 capture boundary."""
import hashlib
import os
from pathlib import Path
import re
import stat
from dataclasses import dataclass

if __package__:
    from caesrbench.perception.png import decode_rgb_data
    from caesrbench.perception.evidence import encode_rgb_png
    from .scene_limits import PACKAGE_BYTES,CAPTURE_BYTES,TEXTURE_SIDE,TEXTURE_PIXELS
else:
    from image_png import decode_rgb_data
    from image_evidence import encode_rgb_png
    from scene_limits import PACKAGE_BYTES,CAPTURE_BYTES,TEXTURE_SIDE,TEXTURE_PIXELS

MAX_TEXTURE_BYTES=CAPTURE_BYTES


@dataclass(frozen=True)
class TextureImage:
    width: int
    height: int
    pixels: bytes

    def __post_init__(self):
        if any(type(n) is not int or n<1 for n in (self.width,self.height)):
            raise ValueError('Texture dimensions exceed limit')
        if type(self.pixels) is not bytes or len(self.pixels)!=self.width*self.height*3:
            raise ValueError('Invalid texture RGB bytes')

    def png(self):
        return encode_rgb_png(self.width,self.height,self.pixels)


def decode_texture(data):
    return TextureImage(*decode_rgb_data(data,max_bytes=MAX_TEXTURE_BYTES,max_side=TEXTURE_SIDE))


def validate_metadata(records):
    if type(records) is not list:
        raise ValueError('Captured textures must be a list')
    seen=set()
    pixels=0
    for record in records:
        if type(record) is not dict or set(record)!=set('file sha256 width height bytes'.split()):
            raise ValueError('Invalid texture metadata')
        digest=record['sha256']
        if type(digest) is not str or not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError('Invalid texture hash')
        if record['file']!='texture_'+digest+'.png' or digest in seen:
            raise ValueError('Unsafe or duplicate texture filename')
        seen.add(digest)
        if any(type(record[k]) is not int or record[k]<1 for k in ('width','height')):
            raise ValueError('Texture dimensions must be positive integers')
        if type(record['bytes']) is not int or not 1<=record['bytes']<=MAX_TEXTURE_BYTES:
            raise ValueError('Texture byte limit')
        pixels+=record['width']*record['height']
    if sum(record['bytes'] for record in records)>CAPTURE_BYTES:
        raise ValueError('Aggregate texture byte limit')


def read_texture(root,record):
    validate_metadata([record])
    path=Path(root)/record['file']
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(descriptor,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size!=record['bytes']:
            raise ValueError('Texture must be an unchanged bounded regular file')
        data=stream.read(MAX_TEXTURE_BYTES+1)
    if len(data)!=record['bytes'] or hashlib.sha256(data).hexdigest()!=record['sha256']:
        raise ValueError('Texture content/hash mismatch')
    image=decode_texture(data)
    if (image.width,image.height)!=(record['width'],record['height']):
        raise ValueError('Texture dimensions do not match metadata')
    return image
