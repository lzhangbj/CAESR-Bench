"""D7 startup adaptation: no model calls, cluster allocations or solving actions."""
from types import SimpleNamespace
import numpy as np
import mujoco
import pytest

from caesrbench.tasks.c3_common.startup_contract import (
    coverage, configure_startup, startup_spec, StartupSpec, StartupJournal, StartupError)
from caesrbench.tasks.c3_common.startup_checks import check_world, fingerprint
from caesrbench.tasks.c3_common.session import agent_service_files


def test_all_registered_d7_profiles_and_trusted_dependencies():
    from caesrbench.tasks.c3_common.wave1_profiles import PROFILES
    rows = coverage(('D7.',))
    expected = {p for p, v in PROFILES.items() if v['task_id'].startswith('D7.')}
    assert {r['profile'] for r in rows} == expected
    assert {f'D7.{i}' for i in range(2, 6)} <= {r['task_id'] for r in rows} <= {f'D7.{i}' for i in range(1, 6)}
    assert all(not r['task_id'].startswith('D7.') for r in coverage())
    for row in rows:
        cfg = configure_startup({'profile': row['profile']})
        assert cfg['startup']['task_id'] == row['task_id']
        assert {'startup_contract.py', 'startup_checks.py'} <= set(agent_service_files(row['profile']))
    assert 'startup' not in configure_startup({'profile': 'd7-drawer-online-v2', 'task_id': 'D7.0'})


class WrappedWorld:
    # Exercise the deliberately task-scoped image-cache exclusions.
    __module__ = 'caesrbench.tasks.d7_1_tool_assembly.interface'

    def __init__(self, fault=None):
        self.model = mujoco.MjModel.from_xml_string('<mujoco><worldbody><camera name="cam" pos="0 0 1"/><geom type="plane" size="1 1 .1"/></worldbody></mujoco>')
        self.data = mujoco.MjData(self.model)
        mujoco.mj_forward(self.model, self.data)
        self.spec = SimpleNamespace(cameras=[SimpleNamespace(name='cam', width=4, height=3, depth=False)])
        self.renderer_kind = 'blender'
        self._renderer = None
        self._frames = {}
        self._rendered_tick = None
        self.history = []
        self.fault = fault

    def start_renderer(self):
        world = self
        class Renderer:
            def __init__(self):
                self.process = SimpleNamespace(pid=123)
                self.requests = 0
                self.pose = None
            def sync(self, data):self.pose = data
            def render(self, names=None):
                self.requests += 1
                if self.requests == 2:
                    if world.fault == 'timeout':raise TimeoutError('blocked second render')
                    if world.fault == 'history':world.history.append('bad')
                    if world.fault == 'model':world.model.geom_friction[0, 0] += .1
                    if world.fault == 'restart':self.process.pid += 1
                request = 1 if world.fault == 'cache' else self.requests
                self.last_startup_receipt = {'request_id': str(request)}
                changed = self.pose.cam_xpos[0, 0] > .1 and world.fault != 'no_sync'
                return {'cam': (np.full((3, 4, 3), 2 if changed else 1, dtype=np.uint8), None)}
        self._renderer = SimpleNamespace(renderer=Renderer())

    def observe(self):
        if self._rendered_tick is None:
            self._renderer.renderer.sync(self.data)
            self._frames = self._renderer.renderer.render()
            self._rendered_tick = 0
        return {'cameras': {'cam': dict(rgb=self._frames['cam'][0], tick=0, time_s=0)}}


def test_wrapped_renderer_restores_initial_cache_without_actions(tmp_path):
    world = WrappedWorld()
    before = fingerprint(world)
    spec = StartupSpec('D7.1', 'fixture-wrapped-renderer', 'd7_wrapped', 'initial', 120, 30)
    journal = StartupJournal(tmp_path/'startup.json', spec)
    observation = check_world(world, spec, journal)
    assert journal.report['status'] == 'passed'
    assert world._renderer.renderer.requests == 3
    assert np.all(observation['cameras']['cam']['rgb'] == 1)
    assert fingerprint(world) == before
    assert not world.history


@pytest.mark.parametrize('fault', ['timeout', 'history', 'model', 'restart', 'cache', 'no_sync'])
def test_wrapped_startup_rejects_corruption_and_fake_second_frames(tmp_path, fault):
    world = WrappedWorld(fault)
    spec = StartupSpec('D7.1', 'fixture-wrapped-renderer', 'd7_wrapped', 'initial', 120, 30)
    with pytest.raises((StartupError, TimeoutError)):
        check_world(world, spec, StartupJournal(tmp_path/'startup.json', spec))


def test_getup_cache_exclusion_retains_judge_state():
    from caesrbench.tasks.d7_2_getup.session import GetupSession
    session = object.__new__(GetupSession)
    session._rgb = None
    session._window = SimpleNamespace(credit=0)
    world = SimpleNamespace(session=session)
    before = fingerprint(world)
    session._rgb = np.zeros((3, 4, 3), dtype=np.uint8)
    assert fingerprint(world) == before
    session._window.credit = 1
    assert fingerprint(world) != before


def test_getup_material_normalization_only_changes_render_copy(tmp_path, monkeypatch):
    from caesrbench.tasks.d7_2_getup import rendering
    model = mujoco.MjModel.from_xml_string('<mujoco><asset><material name="m" rgba=".2 .3 .4 1"/></asset><worldbody><geom type="plane" size="1 1 .1" material="m"/></worldbody></mujoco>')
    original = model.geom_rgba.copy()
    captured = []
    def renderer(copy_model, *args, **kwargs):
        captured.append(copy_model)
        return SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(rendering, 'BlenderRenderer', renderer)
    result = rendering.HeadRenderer(model, tmp_path/'mesh')
    try:
        assert captured[0] is not model
        np.testing.assert_array_equal(model.geom_rgba, original)
        np.testing.assert_array_equal(captured[0].geom_rgba[0], model.mat_rgba[0])
    finally:result.close()
