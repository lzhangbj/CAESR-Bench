"""Opt-in large batches retain bounded files and lossless metadata framing."""
import json
import threading
import time
import pytest
from caesrbench.tasks.c3_common.tools import Client
from caesrbench.tasks.c3_common.transport import encode


def test_large_batch_default_rejected_and_opt_in_round_trips(tmp_path):
    actions=[[.12345678901234567]*26 for _ in range(500)]
    with pytest.raises(ValueError,match='request bound'):
        Client(tmp_path).call('execute',actions=actions)
    assert not (tmp_path/'pending.json').exists()
    observations=[{'tick':i,'position':[.12345678901234567]*28,
                   'velocity':[.9876543210987654]*28,
                   'cameras':{'head':{'omitted':True}}} for i in range(500)]
    errors=[]
    def serve():
        try:
            end=time.monotonic()+5
            while not (tmp_path/'request.json').exists():
                if time.monotonic()>end:raise AssertionError('request timeout')
                time.sleep(.001)
            raw=(tmp_path/'request.json').read_bytes()
            assert 65536<len(raw)<1024*1024
            request=json.loads(raw);assert request['actions']==actions
            # Public RPC uses final observation tick/episode metadata.
            observations[-1]['episode_id']='fixture'
            frame=encode({'request_id':request['request_id'],
                          'response':{'ok':True,'observations':observations}})
            assert len(frame)>256*1024
            temp=tmp_path/'reply.tmp';temp.write_bytes(frame);temp.replace(tmp_path/'response.bin')
        except BaseException as exc:errors.append(exc)
    thread=threading.Thread(target=serve);thread.start()
    try:
        c=Client(tmp_path,timeout=5,max_request_bytes=1024*1024)
        result=c.call('execute',actions=actions)
        assert result['observations']==observations and c.tick==499
        assert not (tmp_path/'pending.json').exists()
    finally:thread.join(6)
    assert not errors
