"""Self-contained, bounded RGB PNG textures for animated reconstruction scenes."""
import base64
from copy import deepcopy
import hashlib

VERSION = 'mesh-capture-v6-image-dev'
MAX_SIDE = 4096
MAX_PIXELS = 32 * 1024 * 1024
MAX_BYTES = 96 * 1024 * 1024
MAX_IMAGES = 32


def decode(record):
    from caesrbench.perception.png import decode_rgb_data
    from .texture_assets import TextureImage
    if type(record) is not dict or set(record) != {'sha256', 'width', 'height', 'bytes', 'png_base64'}:
        raise ValueError('Invalid embedded texture record')
    if any(type(record[k]) is not int or not 1 <= record[k] <= MAX_SIDE for k in ('width', 'height')):
        raise ValueError('Embedded texture dimensions exceed 4096')
    if type(record['bytes']) is not int or not 1 <= record['bytes'] <= MAX_BYTES:
        raise ValueError('Embedded texture byte limit')
    value = record['png_base64']
    if type(value) is not str or len(value) != 4 * ((record['bytes'] + 2) // 3):
        raise ValueError('Embedded texture encoded byte limit')
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, UnicodeError) as error:
        raise ValueError('Invalid embedded PNG encoding') from error
    if len(data) != record['bytes'] or hashlib.sha256(data).hexdigest() != record['sha256']:
        raise ValueError('Embedded texture digest mismatch')
    width, height, pixels = decode_rgb_data(data, max_bytes=MAX_BYTES, max_side=MAX_SIDE)
    if (width, height) != (record['width'], record['height']):
        raise ValueError('Embedded texture dimensions mismatch')
    return TextureImage(width, height, pixels)


def validate(records):
    if type(records) is not list or len(records) > MAX_IMAGES:
        raise ValueError('Embedded texture count limit')
    pixels = size = 0
    for record in records:
        if type(record) is not dict:
            raise ValueError('Invalid embedded texture')
        for key in ('width', 'height', 'bytes'):
            if type(record.get(key)) is not int or record[key] < 1:
                raise ValueError('Invalid embedded texture limits')
        pixels += record['width'] * record['height']
        size += record['bytes']
    if pixels > MAX_PIXELS or size > MAX_BYTES:
        raise ValueError('Aggregate embedded texture limit')
    for record in records:
        decode(record)


def promote(scene):
    """Return an image-capable copy; attach per-triangle-corner UVs before texturing."""
    if scene['version'] == VERSION:
        return deepcopy(scene)
    if scene['version'] != 'mesh-capture-v1-dev':
        raise ValueError('Image textures promote plain numeric materials only')
    result = deepcopy(scene)
    result['version'] = VERSION
    result['textures'] = []
    for material in result['materials']:
        material['texture'] = None
    for mesh in result['meshes']:
        mesh['uvs'] = None
    return result


def add_texture(scene, path):
    """Embed an RGB PNG in a promoted scene; return its material texture index."""
    from pathlib import Path
    from caesrbench.perception.png import decode_rgb_data
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('Embedded texture byte limit')
    data = path.read_bytes()
    width, height, _ = decode_rgb_data(data, max_bytes=MAX_BYTES, max_side=MAX_SIDE)
    record = dict(sha256=hashlib.sha256(data).hexdigest(), width=width, height=height,
                  bytes=len(data), png_base64=base64.b64encode(data).decode('ascii'))
    if scene['version'] != VERSION:
        raise ValueError('Call embedded_textures.promote before adding textures')
    records = scene['textures'] + [record]
    validate(records)
    scene['textures'] = records
    return len(records) - 1
