"""EEVEE renderer with absolute physical encoder positions for display-only belts."""

from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
from .visual_belts import BELTS


class VisualRenderer(BlenderRenderer):
    def __init__(self, *args, **kwargs):
        # Lossless local RGB exchange; avoid compressing then decoding PNG per frame.
        kwargs.setdefault("rgb_format", "TARGA_RAW")
        super().__init__(*args, **kwargs)

    def sync(self, data, *, visual_state=None):
        phase = {
            name: -0.089
            * float(data.qpos[self.model.joint(name + "_wheel0").qposadr[0]])
            for name in BELTS
        }
        return super().sync(data, visual_state={"belt_displacement_m": phase})
