"""Guest-only image conversion; controller handles only bounded PNG transport."""
import base64
import json
import inspect
from caesrbench.perception.png import decode_rgb_data
from .schema import ContractError

# This source is executed by the existing resource-bound, public-only guest.
# Never evaluate it in the trusted controller process.
IMAGE_READER = ('import struct,zlib\nMAX_IMAGE_BYTES=1024*1024\nMAX_IMAGE_SIDE=2048\n'
                + inspect.getsource(decode_rgb_data) + '\n') + r'''import base64,io,json,os,stat,struct,sys,warnings
path=sys.argv[1];limit=min(int(sys.argv[2]),1024*1024);source_limit=32*1024*1024
parts=path.split('/')
if limit<1 or not path.startswith(('/public/','/work/')) or any(p in ('.','..','') for p in parts[1:]):raise ValueError('image path')
fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
try:
 for part in parts[1:-1]:
  child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=child
 f=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
 try:
  info=os.fstat(f)
  if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=source_limit:raise ValueError('image source bound')
  with os.fdopen(os.dup(f),'rb') as stream:data=stream.read(source_limit+1)
  if len(data)>source_limit:raise ValueError('image source bound')
 finally:os.close(f)
finally:os.close(fd)
try:
 from PIL import Image
except ImportError:
 # Minimal D54 runtime: bounded stdlib RGB8 PNG conversion inside the guest.
 if data[:8]!=b'\x89PNG\r\n\x1a\n' or len(data)<33:raise ValueError('Pillow unavailable: RGB8 PNG required')
 w,h=struct.unpack('>II',data[16:24])
 if not 0<w<=16384 or not 0<h<=16384 or w*h>16*1024*1024:raise ValueError('image pixel bound')
 w,h,pixels=decode_rgb_data(data,max_bytes=source_limit,max_side=16384)
 scale=min(1,512/max(w,h));pw=max(1,int(w*scale));ph=max(1,int(h*scale))
 rows=bytearray()
 for y in range(ph):
  rows.append(0)
  sy=min(h-1,int(y/scale))
  for x in range(pw):
   sx=min(w-1,int(x/scale));offset=(sy*w+sx)*3
   rows.extend(pixels[offset:offset+3])
 def chunk(kind,payload):return struct.pack('>I',len(payload))+kind+payload+struct.pack('>I',zlib.crc32(kind+payload))
 data=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',pw,ph,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(rows))+chunk(b'IEND',b'')
 metadata=dict(derived_preview=True,source_width=w,source_height=h,preview_width=pw,preview_height=ph,source_format='PNG',conversion='RGB nearest-neighbor viewing copy; original unchanged; Pillow unavailable')
else:
 Image.MAX_IMAGE_PIXELS=16*1024*1024
 warnings.simplefilter('error',Image.DecompressionBombWarning)
 with Image.open(io.BytesIO(data),formats=['PNG','JPEG','WEBP','BMP']) as original:
  w,h=original.size
  if w*h>16*1024*1024 or max(w,h)>16384:raise ValueError('image pixel bound')
  if getattr(original,'n_frames',1)!=1 or getattr(original,'is_animated',False):raise ValueError('animation requires explicit frame selection')
  if original.mode not in ('1','L','LA','P','RGB','RGBA','CMYK'):raise ValueError('scientific image mode unsupported')
  # Reject 16-bit PNG even when Pillow exposes it as RGB8.
  if original.format=='PNG' and data[24]>8:raise ValueError('PNG bit depth unsupported')
  source_format=original.format
  original.thumbnail((512,512))
  rgb=original.convert('RGB')
  clean=Image.new('RGB',rgb.size);clean.paste(rgb)
  output=io.BytesIO();clean.save(output,format='PNG');data=output.getvalue()
  metadata=dict(derived_preview=True,source_width=w,source_height=h,preview_width=clean.width,preview_height=clean.height,source_format=source_format,conversion='RGB viewing copy; original unchanged')
if len(data)>limit:raise ValueError('image preview bound')
print(json.dumps(dict(data=base64.b64encode(data).decode(),metadata=metadata),separators=(',',':')))
'''


class PreviewBytes(bytes):
    """Backwards-compatible bytes with bounded, non-authoritative guest metadata."""


def parse_image_result(result):
    if result.get('exit_code') != 0:
        from .tool_errors import RecoverableToolError
        raise RecoverableToolError('image_read_failed')
    try:
        raw=result['stdout'].strip()
        if len(raw)>1400000:raise ValueError('image transport bound')
        # Older recording transports may still return plain base64.
        if not raw.startswith('{'):return base64.b64decode(raw,validate=True)
        value=json.loads(raw)
        metadata=value['metadata']
        if not isinstance(metadata,dict) or len(json.dumps(metadata))>1024:raise ValueError('metadata bound')
        data=PreviewBytes(base64.b64decode(value['data'],validate=True))
        if len(data)>1024*1024:raise ValueError('image bound')
        data.preview_metadata=metadata
        return data
    except (ValueError,KeyError,TypeError) as exc:
        raise ContractError('Invalid image preview transport') from exc


def image_content(data):
    content=[dict(type='image',mimeType='image/png',data=base64.b64encode(data).decode())]
    metadata=getattr(data,'preview_metadata',None)
    if metadata is not None:
        content.append(dict(type='text',text='Image viewing metadata (guest reported): '+json.dumps(metadata,sort_keys=True)))
    return content
