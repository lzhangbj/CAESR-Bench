"""Parallel camera transport must preserve complete snapshots and fail atomically."""
from types import SimpleNamespace
import threading
from unittest.mock import patch
import pytest
from caesrbench.tasks.c3_common.blender_bridge import CameraGroupRenderer


class Worker:
    instances = []
    barrier = None
    fail = None
    def __init__(self, model, cameras, **kw):
        self.options=kw;self.process=SimpleNamespace(pid=len(self.instances)+1)
        self.hello={'blender':[4,5,3]};self.closed=False;self.calls=[]
        self.instances.append(self)
    def sync(self,data):self.pose=data
    def render(self,names):
        self.calls.append(names)
        if self.barrier:self.barrier.wait(timeout=3)
        if self.fail in names:raise RuntimeError('worker failure')
        self.last_camera_spans={n:{'render_s':.1} for n in names}
        self.last_startup_receipt={'pid':self.process.pid,'request_id':str(len(self.calls))}
        return {n:(self.pose,None) for n in names}
    def cleanup(self):self.closed=True


@pytest.fixture
def workers():
    Worker.instances=[];Worker.barrier=None;Worker.fail=None
    with patch('caesrbench.tasks.c3_common.blender_bridge.BlenderRenderer',Worker):yield


def test_parallel_groups_same_pose_and_subset(tmp_path,workers):
    r=CameraGroupRenderer(None,dict.fromkeys(['a','b','c','d'],(10,10)),out_dir=tmp_path/'rgb')
    try:
        Worker.barrier=threading.Barrier(2)
        pose=object();r.sync(pose);frames=r.render(['d','a'])
        assert list(frames)==['d','a'] and all(v[0] is pose for v in frames.values())
        assert [w.calls for w in r.workers]==[[['a']],[['d']]]
        assert sum(w.options['process_threads'] for w in r.workers)==8
        assert sum(w.options['render_threads'] for w in r.workers)==8
        assert len(r.last_startup_receipt['workers'])==2
        Worker.barrier=None
        assert r.render([])=={}
        with pytest.raises(ValueError):r.render(['a','a'])
        with pytest.raises(ValueError):r.render(['unknown'])
    finally:r.close()
    r.close()
    assert all(w.closed for w in Worker.instances)
    assert not (tmp_path/'rgb').exists()


def test_failure_waits_for_all_workers_and_returns_no_partial_frames(tmp_path,workers):
    r=CameraGroupRenderer(None,dict.fromkeys(['a','b'],(10,10)),out_dir=tmp_path/'rgb')
    try:
        Worker.barrier=threading.Barrier(2);Worker.fail='a';r.sync(object())
        with pytest.raises(RuntimeError,match='worker failure'):r.render()
        assert all(len(w.calls)==1 for w in r.workers)
        Worker.fail=None;assert set(r.render())=={'a','b'}
    finally:r.close()


def test_partial_initialization_is_cleaned(tmp_path,workers):
    def factory(*a,**kw):
        if Worker.instances:raise RuntimeError('launch failure')
        return Worker(*a,**kw)
    with patch('caesrbench.tasks.c3_common.blender_bridge.BlenderRenderer',factory):
        with pytest.raises(RuntimeError,match='launch failure'):
            CameraGroupRenderer(None,{'a':(10,10),'b':(10,10)},out_dir=tmp_path/'rgb')
    assert Worker.instances[0].closed and not (tmp_path/'rgb').exists()
