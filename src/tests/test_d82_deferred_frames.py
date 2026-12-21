"""Sensor-time equivalence when a batch omits intermediate RGB arrays."""
import unittest
from types import SimpleNamespace
import numpy as np
from caesrbench.tasks.c3_common.task_world import TaskWorld


class Renderer:
    def __init__(self): self.calls = []
    def sync(self, data): self.pose = int(data.xpos[0, 0])
    def render(self, names):
        self.calls.append((self.pose, tuple(names)))
        return {n: (np.full((1, 1, 3), self.pose, np.uint8), None) for n in names}


class World(TaskWorld):
    def __init__(self, deferred):
        self.defer_blender_frames = deferred
        cams = [SimpleNamespace(name=n, width=1, height=1, depth=False, every_ticks=p)
                for n, p in [('a', 4), ('b', 3)]]
        self.spec = SimpleNamespace(cameras=cams, control_dt_s=.05,
                                   camera=lambda n: next(c for c in cams if c.name == n))
        self.task = SimpleNamespace(ticks=0, reset=lambda: setattr(self.task, 'ticks', 0))
        self.task.world = SimpleNamespace(data=SimpleNamespace(**{
            k: np.zeros((1, 4)) for k in ('xpos', 'xquat', 'cam_xpos', 'cam_xmat')}))
        self.renderer_kind = 'blender'
        self._renderer = Renderer()
        self.render_log = []
        self.reset()
    def advance(self, tick):
        self.task.ticks = tick
        for k in ('xpos', 'xquat', 'cam_xpos', 'cam_xmat'):
            getattr(self.data, k)[:] = tick


class DeferredFramesTests(unittest.TestCase):
    def assert_frames_equal(self, a, b):
        self.assertEqual(a.keys(), b.keys())
        for name in a:
            self.assertEqual(a[name].keys(), b[name].keys())
            for key in a[name]:
                np.testing.assert_equal(a[name][key], b[name][key])

    def test_batches_non_aligned_terminal_reset_and_repeat(self):
        eager, lazy = World(False), World(True)
        for end in (20, 21, 23, 24, 29):
            for tick in range(eager.tick + 1, end + 1):
                for w in (eager, lazy): w.advance(tick)
                self.assert_frames_equal(eager.camera_frames(tick == end), lazy.camera_frames(tick == end))
            before = len(lazy.render_log)
            self.assert_frames_equal(eager.camera_frames(), lazy.camera_frames())
            self.assertEqual(before, len(lazy.render_log))
        self.assertLess(len(lazy.render_log), len(eager.render_log))
        for w in (eager, lazy):
            w.advance(32); w.camera_frames(False); w.reset(); w.advance(0)
        self.assert_frames_equal(eager.camera_frames(), lazy.camera_frames())
        self.assertFalse(lazy._pending_frames)

    def test_explicit_render_supersedes_pending_sample(self):
        w = World(True)
        w.advance(4); w.camera_frames(False)
        w.advance(5); w.render(['a'])
        frames = w.camera_frames()
        self.assertEqual(frames['a']['tick'], 5)
        self.assertEqual(frames['b']['tick'], 4)
        self.assertFalse(w._pending_frames)

    def test_snapshot_is_copied_and_bounded(self):
        w = World(True)
        for tick in range(1, 101):
            w.advance(tick); w.camera_frames(False)
            self.assertLessEqual(len(w._pending_frames), 2)
        self.assertEqual(len(w.render_log), 0)
        w.advance(101)
        frames = w.camera_frames()
        self.assertEqual(frames['a']['tick'], 100)
        self.assertEqual(frames['b']['tick'], 99)
        self.assertEqual(int(frames['a']['rgb'][0, 0, 0]), 100)
        self.assertEqual(int(frames['b']['rgb'][0, 0, 0]), 99)

if __name__ == '__main__': unittest.main()
