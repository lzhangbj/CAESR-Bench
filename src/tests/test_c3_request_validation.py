"""Malformed inputs do not escape a current adapter or advance physics."""
import hashlib
import json
import pytest
from caesrbench.tasks.c3_common.request_validation import fingerprint
from caesrbench.tasks.c3_common import wave1_profiles as profiles


def test_existing_canonical_retry_identity_is_unchanged():
    request=dict(op='execute',actions=[dict(target=[0.,1.])],request_id='one',session_id='test')
    encoded=json.dumps(request,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    assert fingerprint(request,len(encoded))==hashlib.sha256(encoded).hexdigest()
    with pytest.raises(ValueError):fingerprint(request,len(encoded)-1)
    assert fingerprint(dict(reversed(list(request.items()))),len(encoded))==fingerprint(request,len(encoded))


@pytest.mark.parametrize('task',list(profiles.TASK_PROFILES))
def test_cyclic_and_nonfinite_requests_are_recoverable(task):
    profile=profiles.TASK_PROFILES[task];w=profiles.build_world(profile,renderer=None)
    try:
        g=profiles.build_gateway(profile,w,session_id='invalid')
        nested={};nested['child']=nested
        for i,value in enumerate((nested,float('nan'),float('inf'))):
            reply=g.handle(dict(session_id='invalid',request_id=str(i),op='observe',extra=value))
            assert reply['error']['code']=='request_format' and g.tick==0
        reply=g.handle(dict(session_id='invalid',request_id='time',op='get_time'))
        assert reply['ok'] and g.tick==0
    finally:
        w.close()
        if 'g' in locals():
            for name in ('checkpoints','_seen'):
                close=getattr(getattr(g,name,None),'close',None)
                if close:close()


def test_parser_recursion_is_a_validation_error(monkeypatch):
    def exhausted(*args,**kwargs):raise RecursionError('parser depth')
    monkeypatch.setattr(json,'dumps',exhausted)
    with pytest.raises(ValueError,match='Finite bounded JSON'):
        fingerprint({},128*1024)
