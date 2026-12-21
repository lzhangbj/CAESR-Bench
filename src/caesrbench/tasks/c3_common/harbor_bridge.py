"""Opt-in D7.1/D8.1 development service identity and conservative cross-host activation clock.

No world, task import or Harbor dependency. The transport authenticates these
maintainer-only configs and messages; candidate SDK requests cannot activate.
"""
import hashlib
import json
import math
import re
import time
import uuid

SCHEMA='harbor-c3-native-service-v1'
POLICY_SCHEMA='harbor-c3-native-policy-service-v1'
TASK_SCHEMA='harbor-c3-native-task-service-v1'
TASK_SERVICES={'D7.2': ('d72-g1-getup-online-dev-v3', 'online', False), 'D7.3': ('d73-bdouble-checkpoints-online-dev-v4', 'online', False), 'D7.4': ('d74-fetch-recovery-online-dev-v2', 'online', False), 'D7.5': ('d75-g1-table-tennis-online-dev-v12', 'online', False), 'D8.2': ('d82-heavy-lift-offline-dev-v5', 'offline', True), 'D8.3': ('d83-deadstick-offline-dev-v5', 'offline', True), 'D8.4': ('d84-beam-installation-offline-dev-v4', 'offline', True), 'D8.5': ('d85-tiago-vestibule-offline-dev-v4', 'offline', True), 'D9.2': ('d92-load-passage-policy', 'policy', True), 'D9.3': ('d93-docking-policy', 'policy', True), 'D9.4': ('d94-slung-load-policy', 'policy', True), 'D9.5': ('d95-absolem-policy', 'policy', True)}
TASK_CASES={'D7.2': ('live_episode',), 'D7.3': ('live_episode',), 'D7.4': ('live_episode',), 'D7.5': ('live_episode',), 'D8.2': ('fixed_scene',), 'D8.3': ('fixed_scene',), 'D8.4': ('fixed_scene',), 'D8.5': ('fixed_scene',), 'D9.2': ('dev_1', 'dev_2', 'dev_3', 'hidden_1', 'hidden_2', 'hidden_3'), 'D9.3': ('dev_1', 'dev_2', 'dev_3', 'heldout_1', 'heldout_2', 'heldout_3'), 'D9.4': ('dev_1', 'dev_2', 'dev_3', 'test_1', 'test_2', 'test_3'), 'D9.5': ('dev_1', 'dev_2', 'dev_3', 'hidden_1', 'hidden_2', 'hidden_3')}
POLICY_CASES=('dev_1','dev_2','dev_3','heldout_1','heldout_2','heldout_3')
PROFILE='d71-mixer-quick-service-dev-v1'
SERVICE_TASKS={'D7.1':(PROFILE,'online',False),
               'D8.1':('d81-cable-assembly-offline-dev-v7','offline',True),
               'D9.1':('d91-inhand-policy','policy',True)}


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _number(value):
    return type(value) in (int,float) and math.isfinite(value)


class NativeServiceBridge:
    def __init__(self,config,*,role,clock=time.monotonic):
        self.config=json.loads(json.dumps(config,allow_nan=False))
        c=self.config
        variant=c.get('schema')==TASK_SCHEMA
        services=TASK_SERVICES if variant else SERVICE_TASKS
        policy=c.get('schema')==POLICY_SCHEMA or variant and str(c.get('task_id','')).startswith('D9.')
        fields={'schema','task_id','profile','session_id','request_sha256','context_sha256',
                'contract_sha256','effective_contract','roles','role','setup_seconds'}
        if policy or variant:fields|={'session_mode','case_id','active_seconds'}
        if (set(c)!=fields or c['schema'] not in (SCHEMA,POLICY_SCHEMA,TASK_SCHEMA)
                or not variant and (c['task_id']=='D9.1')!=policy or c['task_id'] not in services
                or c['profile']!=services[c['task_id']][0]
                or role not in ('agent','simulator') or c['role']!=role
                or not isinstance(c['session_id'],str) or not c['session_id']
                or not _number(c['setup_seconds']) or c['setup_seconds']<=0):
            raise ValueError('Invalid Harbor native service config/role')
        for key in ('request_sha256','context_sha256','contract_sha256'):
            if not isinstance(c[key],str) or not re.fullmatch('[0-9a-f]{64}',c[key]):
                raise ValueError('Invalid Harbor native service identity')
        contract=c['effective_contract']
        if (not isinstance(contract,dict) or _digest(contract)!=c['contract_sha256']
                or contract.get('task_id')!=c['task_id'] or contract.get('profile')!=c['profile']
                or contract.get('protocol_version')!='harbor-c3-runtime-v1'
                or contract.get('mode')!=services[c['task_id']][1] or contract.get('active_stage_seconds')!=3600
                or contract.get('allow_reset') is not services[c['task_id']][2]):
            raise ValueError('Invalid explicit native development contract')
        cases=TASK_CASES[c['task_id']] if variant else POLICY_CASES
        if variant and not policy and (c['session_mode']!=('online' if services[c['task_id']][1]=='online' else 'development')
                or c['case_id'] not in cases or c['active_seconds']!=3600):
            raise ValueError('Exact task mode/case/development clock required')
        if policy and (c['session_mode'] not in ('development','policy')
                or c['case_id'] not in cases
                or c['session_mode']=='development' and c['case_id'] not in cases[:3]
                or c['active_seconds']!=(3600 if c['session_mode']=='development' else 1200)
                or contract.get('final_evaluation_seconds')!=1200):
            raise ValueError('Explicit original policy case/mode clock required')
        self.active_seconds=c['active_seconds'] if policy or variant else 3600
        self.stage='evaluation' if policy and c['session_mode']=='policy' else 'development'
        roles=c['roles']
        if not isinstance(roles,dict) or set(roles)!={'agent','simulator'}:
            raise ValueError('Exact pair identities required')
        for name,value in roles.items():
            if (not isinstance(value,dict) or set(value)!={'role','uid','workload_uid','worker','workspace_id'}
                    or value['role']!=name or any(not isinstance(v,str) or not v for v in value.values())):
                raise ValueError('Incomplete native role identity')
        if any(roles['agent'][key]==roles['simulator'][key] for key in ('uid','workload_uid','worker','workspace_id')):
            raise ValueError('Native roles must use different allocations/workers/workspaces')
        self.clock=clock;self.sample=None;self.activation=None;self.deadline=None

    @property
    def native_context(self):
        from .effective_contract import ExplicitContractContext
        return ExplicitContractContext.from_dict(self.config['effective_contract'])

    def prepare(self):
        if self.sample is None:
            self.sample=dict(schema='harbor-c3-clock-sample-v1',session_id=self.config['session_id'],
                request_sha256=self.config['request_sha256'],context_sha256=self.config['context_sha256'],
                role=self.config['role'],resource_uid=self.config['roles'][self.config['role']]['uid'],
                nonce=uuid.uuid4().hex,remote_monotonic=self.clock())
        return dict(self.sample)

    def freeze_gateway(self,gateway):
        # Setup observation/preflight is outside activity; all public calls are
        # separately gated by server until the one original activation arrives.
        gateway.budget.clock=lambda:0.
        gateway.budget.start=0.

    def activate(self,value,*,gateway=None):
        if self.activation is not None:raise ValueError('Harbor service already activated')
        if (not isinstance(value,dict) or set(value)!={'schema','sample','clock','remaining_at_receipt'}
                or value['schema']!='harbor-c3-native-activation-v1'
                or self.sample is None or value['sample']!=self.sample):
            raise ValueError('Activation sample identity mismatch')
        wire=value['clock'];remaining=value['remaining_at_receipt']
        if (not isinstance(wire,dict) or set(wire)!={'session_id','request_sha256','clock_id',
                    'issued_unix','expires_unix','active_seconds'}
                or wire['session_id']!=self.config['session_id']
                or wire['request_sha256']!=self.config['request_sha256']
                or not isinstance(wire['clock_id'],str) or not wire['clock_id']
                or wire['active_seconds']!=self.active_seconds
                or not all(_number(wire[k]) for k in ('issued_unix','expires_unix','active_seconds'))
                or wire['expires_unix']-wire['issued_unix']!=self.active_seconds
                or not _number(remaining) or not 0<remaining<=self.active_seconds):
            raise ValueError('Invalid original activation clock')
        # Sample happened no later than the controller received it. Using the
        # remaining lifetime at receipt therefore subtracts, never adds, transit.
        deadline=self.sample['remote_monotonic']+remaining
        now=self.clock()
        if not 0<deadline-now<=self.active_seconds:raise ValueError('Expired or future native activation')
        if now-self.sample['remote_monotonic']>self.config['setup_seconds']:
            raise ValueError('Native activation sample expired')
        self.activation=json.loads(json.dumps(value));self.deadline=deadline
        if gateway is not None:
            gateway.budget.clock=self.clock
            gateway.budget.start=deadline-self.active_seconds
        return dict(ok=True,session_id=self.config['session_id'],clock_id=wire['clock_id'],
            protocol_version=self.config['effective_contract']['protocol_version'],
            contract_sha256=self.config['contract_sha256'],remaining_seconds=max(0.,deadline-now),
            deadline_monotonic=deadline,role=self.config['role'])

    def identity_matches(self,request):
        return (isinstance(request,dict) and request.get('session_id')==self.config['session_id']
            and request.get('protocol_version')==self.config['effective_contract']['protocol_version']
            and request.get('contract_sha256')==self.config['contract_sha256'])
