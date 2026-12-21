"""Independent expectations for current adapters and public/trusted boundaries."""
import itertools
import json
from pathlib import Path

import pytest

from caesrbench.tasks.c3_common import wave1_profiles
from caesrbench.tasks.c3_common.effective_contract import resolve
from caesrbench.tasks.c3_common.scoring_math import components

EXPECTED = [
    ('D7.1',5000,.02),('D7.2',500,.02),('D7.3',800,.1),('D7.4',1000,.05),('D7.5',600,.02),
    ('D8.1',1000,.02),('D8.2',300,.05),('D8.3',1000,.05),('D8.4',1000,.04),('D8.5',800,.05),
    ('D9.1',400,.02),('D9.2',500,.02),('D9.3',300,.1),('D9.4',1000,.02),('D9.5',500,.05),
]


@pytest.mark.parametrize('task,r,dt',EXPECTED)
def test_effective_adapter_contract(task,r,dt):
    profile=wave1_profiles.TASK_PROFILES[task]
    c=resolve(profile)
    assert c.control_dt_s == dt
    assert c.active_stage_seconds == 6000
    assert c.automatic_success_end == task.startswith('D7')
    assert c.feedback_defaults == dict(task_success=True,task_progress=False,task_failure_details=False,
                                      allow_rewind=not task.startswith('D7'))
    from caesrbench.tasks.c3_common.current_scoring import reference_ticks
    assert reference_ticks(task)==r
    assert 'reference_ticks' not in json.dumps(c.public())
    mod=wave1_profiles.task_module(profile)
    # Declaration survives the shared configure() call.
    if 'CONTENT_VERSION =' in Path(mod.__file__).read_text():
        assert c.content_version != '2026-10-29-current'


@pytest.mark.parametrize('n,expected',[(0,100),(2500,100),(5000,100),(10000,80),(20000,70),(5574,95.88087549336204)])
def test_arithmetic_independent_expected_values(n,expected):
    assert components(60,True,n,5000)['score']==pytest.approx(expected)
    assert components(60,False,n,5000)['score']==60
    assert components(15,False,n,5000)['score']==15


@pytest.mark.parametrize('switches',list(itertools.product([False,True],repeat=3)))
def test_d71_all_feedback_combinations_and_terminal(switches):
    from caesrbench.tasks.d7_1_tool_assembly import interface_mixer_quick as task
    config=dict(zip(('task_success','task_progress','task_failure_details'),switches))
    w=task.World(renderer=None)
    try:
        g=wave1_profiles.build_gateway(task.PROFILE,w,session_id='test',feedback_config=config)
        w._judge.checkpoints['lid_opened']=True
        reply=g.handle(dict(session_id='test',request_id='obs',op='observe',include_images=False))
        f=reply['observation']['feedback']
        assert ('success' in f)==switches[0]
        assert 'completion_score' not in f
        assert ('subgoals' in f)==switches[1]
        if switches[1]:assert f['subgoals']['lid_opened']=={'credit':1.}
        request=dict(session_id='test',request_id='end',op='finish',include_images=False)
        terminal=g.handle(request)
        assert g.handle(request)==terminal
        assert 'score' not in terminal['terminal'] and 'efficiency_score' not in terminal['terminal']
        assert g.result()['score']==15
        assert ('success' in terminal['terminal'])==switches[0]
    finally:w.close()


def test_new_sdk_rejects_old_service_before_any_action():
    from caesrbench.tasks.c3_common.public_client_v2 import _ContractRPC, SDKError
    calls=[]
    class Old:
        def call(self,op,**kw):calls.append(op);return dict(ok=True)
    rpc=_ContractRPC(Old(),dict(protocol_version='c3-runtime-v5',contract_sha256='new'))
    with pytest.raises(SDKError,match='contract_mismatch'):rpc.call('step',action={})
    assert calls==['get_time']


@pytest.mark.parametrize('value',[float('nan'),float('inf'),-1,61,True,'60'])
def test_scoring_rejects_invalid_completion(value):
    with pytest.raises(ValueError):components(value,True,1,5000)
