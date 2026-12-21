"""Immutable public image handles, explicit temporal selection and crop provenance."""
from dataclasses import dataclass
import hashlib
import math
import re
import struct
import zlib

MAX_MANIFEST_PIXELS = 16 * 1024 * 1024  # 48 MiB immutable RGB payload in memory.


def encode_rgb_png(width,height,pixels):
    """Encode already validated RGB bytes; callers own their image-size limits."""
    def chunk(kind, data):
        return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
    scanlines=b''.join(b'\0'+pixels[y*width*3:(y+1)*width*3] for y in range(height))
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))
            +chunk(b'IDAT',zlib.compress(scanlines))+chunk(b'IEND',b''))


@dataclass(frozen=True)
class RGBImage:
    width: int
    height: int
    pixels: bytes

    def __post_init__(self):
        if any(type(v) is not int or not 1 <= v <= 2048 for v in (self.width, self.height)):
            raise ValueError("image dimensions must be in [1,2048]")
        if type(self.pixels) is not bytes or len(self.pixels) != self.width * self.height * 3:
            raise ValueError("expected immutable RGB8 bytes")

    @property
    def sha256(self):
        return hashlib.sha256(struct.pack(">II", self.width, self.height) + self.pixels).hexdigest()

    def png(self):
        """Deterministic lossless RGB PNG; no external codec dependencies."""
        return encode_rgb_png(self.width,self.height,self.pixels)


@dataclass(frozen=True)
class PublicFrame:
    frame_id: str
    timestamp: float
    image: RGBImage

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", self.frame_id):
            raise ValueError("invalid public frame ID")
        if isinstance(self.timestamp, bool) or not math.isfinite(self.timestamp) or self.timestamp < 0:
            raise ValueError("invalid timestamp")
        if not isinstance(self.image, RGBImage):
            raise ValueError("expected RGBImage")


@dataclass(frozen=True)
class Crop:
    frame_id: str
    source_sha256: str
    bounds: tuple[int, int, int, int]
    image: RGBImage


@dataclass(frozen=True)
class EvidenceManifest:
    """Construct only from the task's explicit public export, never a full source scan.

    Selection exposes neither the number nor identities of withheld frames. This
    trusted-controller object does not itself classify private source data.
    """
    frames: tuple[PublicFrame, ...]

    def __post_init__(self):
        if type(self.frames) is not tuple or not 1 <= len(self.frames) <= 256:
            raise ValueError("expected 1..256 immutable public frames")
        if any(not isinstance(f, PublicFrame) for f in self.frames):
            raise ValueError("invalid frame")
        if sum(f.image.width * f.image.height for f in self.frames) > MAX_MANIFEST_PIXELS:
            raise ValueError("public manifest exceeds total pixel limit")
        if len({f.frame_id for f in self.frames}) != len(self.frames):
            raise ValueError("duplicate frame IDs")
        if any(a.timestamp >= b.timestamp for a, b in zip(self.frames, self.frames[1:])):
            raise ValueError("timestamps must be strictly increasing; no implicit sorting/interpolation")

    @classmethod
    def from_frames(cls, frames):
        return cls(tuple(frames))

    def select(self, frame_ids):
        ids = tuple(frame_ids)
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("empty or repeated selection")
        lookup = {f.frame_id: f for f in self.frames}
        if any(key not in lookup for key in ids):
            raise ValueError("frame unavailable in public evidence")
        selected = tuple(lookup[key] for key in ids)
        if any(a.timestamp >= b.timestamp for a, b in zip(selected, selected[1:])):
            raise ValueError("select frames in chronological order")
        return selected

    def public_metadata(self):
        return [{"frame_id": f.frame_id, "timestamp": f.timestamp, "width": f.image.width,
                 "height": f.image.height, "sha256": f.image.sha256} for f in self.frames]

    def crop(self, frame_id, bounds):
        frame = self.select((frame_id,))[0]
        if len(bounds) != 4 or any(type(v) is not int for v in bounds):
            raise ValueError("integer half-open crop bounds required")
        x0, y0, x1, y1 = bounds
        if not (0 <= x0 < x1 <= frame.image.width and 0 <= y0 < y1 <= frame.image.height):
            raise ValueError("crop outside source")
        pixels = b"".join(frame.image.pixels[(y*frame.image.width+x0)*3:(y*frame.image.width+x1)*3]
                          for y in range(y0, y1))
        return Crop(frame_id, frame.image.sha256, tuple(bounds), RGBImage(x1-x0, y1-y0, pixels))
