from types import SimpleNamespace
import json
from unittest.mock import Mock
import numpy as np
import pytest
from caesrbench.tasks.d9_1_inhand.preflight import check_renderer
from caesrbench.tasks.c3_common import session

class World:
    tick=0
    resets=0
    spec=SimpleNamespace(cameras=[SimpleNamespace(name=n,width=2,height=1) for n in ('left','right','south')])
    def reset(self): self.resets+=1
    def observe(self): return {'cameras':{c.name:{'rgb':np.zeros((1,2,3),dtype=np.uint8)} for c in self.spec.cameras}}

def test_three_views_and_reset():
    w=World();r=check_renderer(w)
    assert r['before_active_budget'] and w.resets==1 and w.tick==0
    assert set(r['rows'][0]['frame_sha256'])=={'left','right','south'}

def test_changed_reset_rejected():
    w=World();observe=w.observe
    def changed():
        o=observe();o['cameras']['south']['rgb'][:]=w.resets;return o
    w.observe=changed
    with pytest.raises(RuntimeError,match='changed initial RGB'):check_renderer(w)

def test_slow_renderer_rejected(monkeypatch):
    from caesrbench.tasks.d9_1_inhand import preflight
    times=iter([0.,0.,121.]);monkeypatch.setattr(preflight.time,'monotonic',lambda:next(times))
    with pytest.raises(RuntimeError,match='cold rendering'):check_renderer(World())

def test_rpc_retains_first_failure_phase_without_payload(tmp_path,monkeypatch):
    c=session.TLSClient.__new__(session.TLSClient)
    c.config={'tls_dir':str(tmp_path/'tls'),'session_id':'secret-session','host':'host'}
    c.stream=Mock();c.context=Mock();c.context.wrap_socket.side_effect=TimeoutError('handshake timed out')
    monkeypatch.setattr(session,'send',lambda *a:None)
    monkeypatch.setattr(session,'receive',Mock(side_effect=TimeoutError('response timed out')))
    monkeypatch.setattr(session.socket,'create_connection',Mock(return_value=Mock()))
    with pytest.raises(TimeoutError):c.call({'op':'reset','request_id':'same-id','private_payload':'do not log'})
    text=(tmp_path/'rpc-attempts.jsonl').read_text();rows=[json.loads(x) for x in text.splitlines()]
    assert [r['phase'] for r in rows]==['receive','tls_handshake','tls_handshake']
    assert all(r['request_id']=='same-id' for r in rows)
    assert 'secret-session' not in text and 'private_payload' not in text

def test_startup_watchdog_captures_owner_without_native_timer(monkeypatch):
    import threading
    import traceback
    import faulthandler
    captured=threading.Event()
    frames=[]
    def record(frame,**kwargs):
        frames.append(frame);captured.set()
    monkeypatch.setattr(traceback,'print_stack',record)
    monkeypatch.setattr(faulthandler,'dump_traceback_later',Mock(side_effect=AssertionError('unsafe native watchdog')))
    stop=session.startup_stack_watchdog(.01)
    try:
        assert captured.wait(1.)
        names=[];frame=frames[0]
        while frame is not None:
            names.append(frame.f_code.co_name);frame=frame.f_back
        assert 'test_startup_watchdog_captures_owner_without_native_timer' in names
    finally:
        stop();frames.clear()
