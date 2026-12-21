"""Exact original public-development projection relocation, before any activity.

This is not post-submit acceptance. The controller authenticates this descriptor
against its current facade request and one original session before transfer.
"""
import hashlib
import json
import math
from pathlib import Path
import re
import time
from . import d54_native_install as _base

CASES=('B0_matched','D2_pitch','D3_sway','D5_twist','T1_combo','T2_replant')


def install_projection(stage,identity,identity_sha256,*,seconds,input_bytes,support_bytes,
                       learner_target=Path('/stage/inputs/case'),support_target=Path('/workspace/case')):
    if (type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=3600
            or any(type(n) is not int or n<=0 for n in (input_bytes,support_bytes))):
        raise ValueError('Explicit remaining original D54 session and role capacities required')
    keys={'schema','binding_sha256','snapshot_sha256','context_sha256','request_nonce','facade_request_sha256',
        'case_id','learner_files','support_files','is_accepted_artifact','learner_has_private_physics',
        'learner_has_future_cases','scientific_sources_modified'}
    if (type(identity) is not dict or set(identity)!=keys
            or identity['schema']!='harbor-d54-development-case-projection-v1'
            or identity['case_id'] not in CASES
            or any(identity[k] is not False for k in ('is_accepted_artifact','learner_has_private_physics',
                'learner_has_future_cases','scientific_sources_modified'))
            or any(type(identity[k]) is not str or re.fullmatch('[0-9a-f]{64}',identity[k]) is None
                for k in ('binding_sha256','snapshot_sha256','context_sha256','facade_request_sha256'))
            or type(identity['request_nonce']) is not str or re.fullmatch('[0-9a-f]{32}',identity['request_nonce']) is None):
        raise ValueError('Exact unaccepted public-development D54 projection required')
    raw=json.dumps(identity,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if hashlib.sha256(raw).hexdigest()!=identity_sha256:raise ValueError('D54 development projection changed')
    result=_base._relocate_projection(stage,identity,identity_sha256,end=time.monotonic()+seconds,
        input_bytes=input_bytes,support_bytes=support_bytes,learner_target=learner_target,support_target=support_target)
    return dict(result,schema='harbor-d54-development-case-relocation-v1',
        request_nonce=identity['request_nonce'],facade_request_sha256=identity['facade_request_sha256'],
        is_accepted_artifact=False,resource_release_confirmed=False)


def program():
    # Both source files are supplied from the fixed controller inventory; the
    # remote stdlib interpreter has no ambient caesrbench import dependency.
    source=Path(__file__).read_text();line='from . import d54_native_install as _base\n'
    if source.count(line)!=1:raise ValueError('D54 development installer import boundary changed')
    source=source.replace(line,'')
    return ('import types\n_base_namespace={}\nexec('+repr(Path(_base.__file__).read_text())+',_base_namespace)\n'
        '_base=types.SimpleNamespace(**_base_namespace)\n'+source+'''\nimport sys
raw=sys.stdin.buffer.read(64*1024**2+1)
if len(raw)>64*1024**2:raise ValueError('D54 development metadata protection exceeded')
print(json.dumps(install_projection(sys.argv[1],_base._json(raw),sys.argv[2],seconds=float(sys.argv[3]),
    input_bytes=int(sys.argv[4]),support_bytes=int(sys.argv[5]))))
''')
