"""Small, bounded RGB8 PNG decoder for released visual evidence.

No palette, alpha, interlace, JPEG, animation, or metadata execution. Pixel
identity, not the compressor's byte representation, identifies evidence.
"""
import struct
import zlib

from .evidence import RGBImage

MAX_IMAGE_BYTES = 1024 * 1024
MAX_IMAGE_SIDE = 2048
MAX_IMAGE_PIXELS = 2048 * 2048
MAX_IMAGE_BASE64 = 4 * ((MAX_IMAGE_BYTES + 2) // 3)


def decode_rgb_png(data: bytes, *, max_bytes=MAX_IMAGE_BYTES, max_side=MAX_IMAGE_SIDE) -> RGBImage:
    # Public observations retain their own 2048-side RGBImage boundary.
    return RGBImage(*decode_rgb_data(data,max_bytes=max_bytes,max_side=max_side))


def decode_rgb_data(data: bytes, *, max_bytes=MAX_IMAGE_BYTES, max_side=MAX_IMAGE_SIDE):
    """Bounded raw decoder shared by observations and separately capped textures."""
    # The caller supplies the task's encoded-byte allowance. Capture budgets can
    # exceed the old 512 MiB submission budget; accepting that allowance must not
    # reject even a tiny valid texture. Observations keep their smaller default.
    if (type(max_bytes) is not int or max_bytes < 1
            or (max_side is not None and (type(max_side) is not int or max_side<1))):
        raise ValueError('Invalid PNG decoder limits')
    if type(data) is not bytes or not 0 < len(data) <= max_bytes:
        raise ValueError("PNG encoded byte limit")
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("PNG signature required")
    pos = 8
    header = None
    compressed = bytearray()
    ended = False
    idat_seen = False
    idat_closed = False
    chunks = 0
    while pos < len(data):
        chunks += 1
        if len(data) - pos < 12:
            raise ValueError("PNG chunk bounds")
        size = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        if any(not (65 <= c <= 90 or 97 <= c <= 122) for c in kind) or kind[2] & 32:
            raise ValueError("invalid PNG chunk type")
        stop = pos + 12 + size
        if stop > len(data):
            raise ValueError("truncated PNG chunk")
        payload = data[pos + 8:pos + 8 + size]
        crc = struct.unpack_from(">I", data, pos + 8 + size)[0]
        if zlib.crc32(kind + payload) != crc:
            raise ValueError("PNG CRC mismatch")
        if header is None and kind != b"IHDR":
            raise ValueError("PNG IHDR must be first")
        if kind == b"IHDR":
            if header is not None or size != 13:
                raise ValueError("invalid PNG IHDR")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            if (min(width,height)<1 or max(width,height)>2**31-1
                    or (max_side is not None and max(width,height)>max_side)):
                raise ValueError("PNG pixel limit")
            if (depth, color, compression, filtering, interlace) != (8, 2, 0, 0, 0):
                raise ValueError("only noninterlaced RGB8 PNG supported")
            header = (width, height)
        elif kind == b"IDAT":
            if idat_closed:
                raise ValueError("PNG IDAT chunks must be consecutive")
            idat_seen = True
            compressed.extend(payload)
        elif kind == b"IEND":
            if size or not idat_seen or stop != len(data):
                raise ValueError("invalid PNG ending")
            ended = True
            break
        elif kind in (b"acTL", b"fcTL", b"fdAT") or not kind[0] & 32:
            raise ValueError("unsupported PNG chunk")
        if idat_seen and kind != b"IDAT":
            idat_closed = True
        pos = stop
    if not ended or header is None:
        raise ValueError("incomplete PNG")
    width, height = header
    stride = width * 3
    expected = (stride + 1) * height
    inflater = zlib.decompressobj()
    try:
        # Never allocate from a hostile IHDR size alone. Grow only from actual
        # decoded bytes, in bounded chunks. Uncapped textures are decoded only
        # inside the resource-limited builder/judge, never on the controller.
        parts=[]
        count=0
        pending=bytes(compressed)
        while pending:
            block=inflater.decompress(pending,min(1024*1024,expected+1-count))
            count+=len(block)
            if count>expected:raise ValueError('PNG decompressed size mismatch')
            parts.append(block)
            pending=inflater.unconsumed_tail
        raw=b''.join(parts)
    except zlib.error as exc:
        raise ValueError("invalid PNG compression") from exc
    if len(raw) != expected or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise ValueError("PNG decompressed size/stream mismatch")
    pixels = bytearray(width * height * 3)
    previous = bytearray(stride)
    for y in range(height):
        offset = y * (stride + 1)
        mode = raw[offset]
        if mode > 4:
            raise ValueError("invalid PNG row filter")
        row = bytearray(raw[offset + 1:offset + 1 + stride])
        if mode == 0:
            pixels[y * stride:(y + 1) * stride] = row
            previous = row
            continue
        for x in range(stride):
            left = row[x - 3] if x >= 3 else 0
            above = previous[x]
            corner = previous[x - 3] if x >= 3 else 0
            if mode == 1:
                predictor = left
            elif mode == 2:
                predictor = above
            elif mode == 3:
                predictor = (left + above) // 2
            elif mode == 4:
                p = left + above - corner
                a, b, c = abs(p - left), abs(p - above), abs(p - corner)
                predictor = left if a <= b and a <= c else above if b <= c else corner
            else:
                predictor = 0
            row[x] = (row[x] + predictor) & 255
        pixels[y * stride:(y + 1) * stride] = row
        previous = row
    return width,height,bytes(pixels)
