"""Adapter from a wave-1 task object (D74Task, D85Task, D95Case, ...) to the gateway's world duck type.

The gateway only needs: reset(), step(row), observe(), result(), public_result(),
terminated, tick and close(). This base class supplies the observation assembly
(declared instruments + cameras rendered through the Blender bridge at the declared
sensor period + coarse sub-goal feedback) and the scoring plumbing; a task adapter
subclass implements `apply(row)` (flat validated action row -> task.step) and
`instruments()` (the declared own-body readings, nothing else).

Camera frames: a camera is rendered when `tick % every_ticks == 0` (and on reset);
on other ticks the previous frame is returned with its own tick and `fresh: false`
(C3 Section 3.2: publish timestamps and validity flags, never fill from truth).
Renderers: 'blender' (EEVEE through the bridge, the agent camera of record),
'mujoco' (native renderer, diagnostic/test use only, flagged in the frame) or None.
"""
import os
import time
from types import SimpleNamespace

import numpy as np

from .interface_spec import InterfaceSpec


class TaskWorld:
    spec: InterfaceSpec = None
    defer_blender_frames = False  # opt-in: materialize only images returned to the caller
    visual_snapshot_fields = ()  # optional state for task-specific display animation
    style = None              # path of the task's blender_style.py (subclass)
    renderer_label = {'blender': 'blender-eevee', 'mujoco': 'mujoco-diagnostic'}

    def __init__(self, task, spec=None, *, renderer='blender', style=None, blender=None, blender_env=None, eevee_samples=8):
        self.task = task
        if spec is not None:
            self.spec = spec
        if self.spec is None:
            raise ValueError('an InterfaceSpec is required')
        if renderer not in ('blender', 'mujoco', None):
            raise ValueError('renderer must be blender, mujoco or None')
        self.renderer_kind = renderer
        self.style = style or self.style
        self.blender = blender
        self.blender_env = blender_env          # environment for the Blender process (Pod: library paths of the provisioned runtime)
        self.eevee_samples = eevee_samples
        self._renderer = None
        self._frames = {}
        self._pending_frames = {}
        self.render_log = []      # (tick, seconds) per render call, for the runtime measurement
        self.reset()

    # -- subclass hooks -----------------------------------------------------------
    def apply(self, row):
        raise NotImplementedError

    def instruments(self):
        raise NotImplementedError

    @property
    def model(self):
        return self.task.world.model

    @property
    def data(self):
        return self.task.world.data

    # -- lifecycle --------------------------------------------------------------------
    def reset(self):
        self.task.reset()
        self._frames = {}
        self._pending_frames = {}

    def step(self, row):
        if self.terminated:
            raise RuntimeError('physical terminal condition reached; the episode must end')
        self.apply([float(x) for x in row])

    @property
    def tick(self):
        return int(self.task.ticks)

    @property
    def terminated(self):
        t = getattr(self.task, 'terminated', False)
        return bool(t)

    @property
    def termination_reason(self):
        t = getattr(self.task, 'terminated', False)
        return t if isinstance(t, str) else ('physical_terminal' if t else None)

    def close(self):
        if self._renderer is not None:
            try:
                self._renderer.close()
            except Exception:
                pass
            self._renderer = None

    # -- cameras ----------------------------------------------------------------------
    def _ensure_renderer(self):
        if self._renderer is not None or self.renderer_kind is None:
            return self._renderer
        cams = {c.name: (c.width, c.height) for c in self.spec.cameras}
        if self.renderer_kind == 'blender':
            from .blender_bridge import BlenderRenderer
            os.environ.setdefault('MUJOCO_GL', 'egl')
            self._renderer = BlenderRenderer(self.model, cams, style=self.style, blender=self.blender, env=self.blender_env,
                                             eevee_samples=self.eevee_samples)
        else:
            self._renderer = _MujocoDiagnosticRenderer(self.model, cams)
        return self._renderer

    def _due(self, cam):
        frame = self._pending_frames.get(cam.name) or self._frames.get(cam.name)
        if self.defer_blender_frames and self.renderer_kind == 'blender':
            return frame is None or (self.tick % cam.every_ticks == 0 and frame['tick'] != self.tick)
        return frame is None or self.tick % cam.every_ticks == 0

    def render(self, names=None):
        """Render the named (or all due) cameras now and store the frames."""
        r = self._ensure_renderer()
        if r is None:
            return {}
        names = list(names) if names is not None else [c.name for c in self.spec.cameras if self._due(c)]
        if not names:
            return {}
        out = self._render_at(r, names, self.data, self.tick)
        for name in out:
            self._pending_frames.pop(name, None)
        return out

    def _render_at(self, r, names, data, tick):
        began = time.perf_counter()
        r.sync(data)
        out = r.render(names)
        self.render_log.append((tick, time.perf_counter() - began))
        t = tick
        for name, (rgb, depth) in out.items():
            cam = self.spec.camera(name)
            if rgb.shape != (cam.height, cam.width, 3) or rgb.dtype != np.uint8:
                raise RuntimeError('renderer returned an RGB frame of the wrong shape for ' + name)
            frame = {'rgb': np.ascontiguousarray(rgb), 'tick': t, 'time_s': t * self.spec.control_dt_s,
                     'renderer': self.renderer_label[self.renderer_kind]}
            if cam.depth:
                depth = np.ascontiguousarray(depth, dtype='<f4')
                if depth.shape != (cam.height, cam.width) or not np.isfinite(depth).all():
                    raise RuntimeError('renderer returned an invalid depth frame for ' + name)
                frame['depth_m'] = depth
            self._frames[name] = frame
        return out

    def camera_frames(self, include_arrays=True):
        """Return the latest sensor sample, preserving its capture tick.

        Opt-in Blender deferral captures transforms at the declared rate and only
        rasterizes samples whose arrays are requested. Other backends stay eager.
        """
        if self.defer_blender_frames and self.renderer_kind == 'blender':
            # Copy visual transforms at the sensor tick, never the later return tick.
            # One shared snapshot per sampling tick; superseded samples are discarded.
            due = [c for c in self.spec.cameras if self._due(c)]
            if due:
                pose = SimpleNamespace(**{key: getattr(self.data, key).copy()
                    for key in ('xpos', 'xquat', 'cam_xpos', 'cam_xmat') + self.visual_snapshot_fields})
                for c in due:
                    self._pending_frames[c.name] = {'tick': self.tick,
                        'time_s': self.tick * self.spec.control_dt_s, 'pose': pose}
            if include_arrays and self._pending_frames:
                r = self._ensure_renderer()
                for tick in sorted({f['tick'] for f in self._pending_frames.values()}):
                    names = [n for n, f in self._pending_frames.items() if f['tick'] == tick]
                    self._render_at(r, names, self._pending_frames[names[0]]['pose'], tick)
                    for name in names:
                        del self._pending_frames[name]
        else:
            self.render()
        cams = {}
        for c in self.spec.cameras:
            f = self._pending_frames.get(c.name) or self._frames.get(c.name)
            if f is None:
                cams[c.name] = {'tick': None, 'time_s': None, 'fresh': False, 'omitted': True}
            elif include_arrays:
                cams[c.name] = {**f, 'fresh': f['tick'] == self.tick}
            else:
                cams[c.name] = {'tick': f['tick'], 'time_s': f['time_s'], 'fresh': False, 'omitted': True}
        return cams

    # -- observation and result -----------------------------------------------------
    def feedback(self):
        """Protocol-level feedback only. Sub-goal flags and success are private during the episode
        (task SCENE.md Section 4); the terminal result is returned when the episode ends."""
        return {'terminated': self.terminated, 'termination_reason': self.termination_reason}

    def observe(self, include_arrays=True):
        obs = dict(self.instruments())
        self.spec.validate_instruments(obs)
        obs['cameras'] = self.camera_frames(include_arrays)
        obs['feedback'] = self.feedback()
        return obs

    def result(self):
        out = dict(self.task.score())
        out['private_diagnostics'] = _jsonable(self.task.samples[-1])
        out['termination_reason'] = self.termination_reason
        return out

    def public_result(self):
        out = dict(self.task.score())
        out['termination_reason'] = self.termination_reason
        return out


def _jsonable(v):
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, np.ndarray):
        return _jsonable(v.tolist())
    if isinstance(v, (np.floating,)):
        return float(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


class _MujocoDiagnosticRenderer:
    """Native MuJoCo renderer with the bridge's call shape. Diagnostic use only (C3 Section 3.6)."""

    def __init__(self, model, cameras):
        import mujoco
        os.environ.setdefault('MUJOCO_GL', 'egl')
        self.mj = mujoco
        self.model = model
        self.cameras = dict(cameras)
        self._renderers = {}
        for name, (w, h) in self.cameras.items():
            self._renderers[name] = (mujoco.Renderer(model, height=h, width=w), mujoco.Renderer(model, height=h, width=w))
            self._renderers[name][1].enable_depth_rendering()
        self.data = None

    def sync(self, data):
        self.data = data

    def render(self, names=None):
        out = {}
        for name in (names or self.cameras):
            rgb_r, depth_r = self._renderers[name]
            rgb_r.update_scene(self.data, camera=name)
            depth_r.update_scene(self.data, camera=name)
            rgb = rgb_r.render().copy()
            depth = depth_r.render().astype(np.float32)
            out[name] = (rgb, depth)
        return out

    def close(self):
        for a, b in self._renderers.values():
            a.close()
            b.close()
        self._renderers = {}
