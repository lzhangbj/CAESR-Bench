"""Original six public development cases and private support/scorer inputs.

This immutable descriptor does not authorize a lease or turn a development
snapshot into an accepted submission. Private inputs are never facade files or
learner mounts. The post-submit twelve-case binding remains unchanged.
"""
from .d5_time_policy import EXECUTION_SECONDS
from dataclasses import dataclass
import json
from .artifact_backend import _plain
from .d54_native_policy import SOURCE_PINS,SOURCE_ROOT
from .d54_native_projection import LEARNER_SHARED,MODEL
from .d54_native_tools import FACADE_SOURCES
from .d5_time_policy import profiles as current_profiles
from .schema import ContractError,FileIdentity,TaskBinding,canonical_bytes,digest

SCHEMA='harbor-d54-development-context-v2'
CASES=('B0_matched','D2_pitch','D3_sway','D5_twist','T1_combo','T2_replant')
PUBLIC='tasks/D5.4/public/'
REFERENCES='tasks/D5.4/development_references.json'
ATLAS='assets/scoring/D5.4-atlas/atlas.npz'
CONFIG='tasks/D5.4/scoring_config.json'
METRIC='src/caesrbench/tasks/c2_common/metric.py'
TAIL_METRIC='src/caesrbench/tasks/d4_common/tail_metrics.py'


def _data(binding,root):
    if type(binding) is not TaskBinding or binding.task_id!='D5.4':raise ContractError('Exact original D54 binding required')
    profile=current_profiles()['D5.4'];binding.validate_identity(profile);root=_plain(root)
    public={f.path:f for f in binding.public_files};private={f.path:f for f in binding.private_files}
    if not public or any(not n.startswith(PUBLIC) for n in public):raise ContractError('Exact D54 public task namespace required')
    expected_sources={**{SOURCE_ROOT+n:s for n,s in SOURCE_PINS},**dict(FACADE_SOURCES)}
    if any(private.get(n)!=FileIdentity(n,s) for n,s in expected_sources.items()):
        raise ContractError('Original D54 facade/service/scorer sources changed')
    def read(name,group):
        if name not in group:raise ContractError('Unbound D54 development input: '+name)
        group[name].verify(root);return json.loads((root/name).read_bytes())
    refs=read(REFERENCES,private)
    expected={c:dict(trajectory='assets/references/D5.4/'+c+'/reference.npz') for c in CASES}
    if refs!=expected or set(CASES)&set(binding.case_ids):
        raise ContractError('Original D54 development reference cases changed or overlap private post cases')
    contract=read(PUBLIC+'contract.json',public)
    if contract.get('task_id')!='D5.4' or contract.get('lifecycle',{}).get('development_seconds')!=3600:
        raise ContractError('D54 canonical public must expose the one3600s development clock')
    cases={}
    for case in CASES:
        prefix=PUBLIC+'demos/'+case+'/'
        task=read(prefix+'task.json',public)
        if any(task.get(k)!=v for k,v in dict(case_id=case,role='public_development_demo',model_file='../../model.json',
                initial_state_file='../../initial_state.json',controls_file='controls.npz').items()):
            raise ContractError('Original D54 public development case namespace changed')
        selected=[PUBLIC+n for n in LEARNER_SHARED]+[prefix+'task.json',prefix+'controls.npz']
        if any(n not in public for n in selected):raise ContractError('Incomplete D54 development learner files')
        cases[case]=selected
    described={n.removeprefix(PUBLIC+'demos/').split('/')[0] for n in public if n.startswith(PUBLIC+'demos/') and n.endswith('/task.json')}
    if described!=set(CASES):raise ContractError('D54 facade exposes an unknown development case')
    selected=set(expected_sources)|{REFERENCES,ATLAS,CONFIG,METRIC,TAIL_METRIC}|{v['trajectory'] for v in refs.values()}
    selected|={n for n in private if n.startswith(MODEL)}
    if MODEL+'scene.xml' not in selected or not selected<=private.keys():raise ContractError('Incomplete D54 private support/scorer inputs')
    for identity in (*public.values(),*(private[n] for n in sorted(selected))):identity.verify(root)
    for name,sha in SOURCE_PINS:
        if name in LEARNER_SHARED and public.get(PUBLIC+name)!=FileIdentity(PUBLIC+name,sha):
            raise ContractError('D54 public learner source differs from original implementation')
    return dict(schema=SCHEMA,binding_sha256=binding.sha256,profile_sha256=profile.sha256,
        public_files=[dict(path=f.path,sha256=f.sha256) for f in sorted(public.values(),key=lambda f:f.path)],
        private_files=[dict(path=n,sha256=private[n].sha256) for n in sorted(selected)],
        references=refs,case_learner_paths=cases,model=MODEL+'scene.xml',atlas=ATLAS,config=CONFIG,
        public_cases=list(CASES),post_cases=list(binding.case_ids),development_seconds=3600,rollout_seconds=EXECUTION_SECONDS,
        candidate_snapshot_is_acceptance=False,private_inputs_exposed_to_facade=False,private_inputs_mounted_in_learner=False)


@dataclass(frozen=True)
class D54DevelopmentContext:
    _json: str

    @classmethod
    def create(cls,binding,root):return cls(canonical_bytes(_data(binding,root)).decode())
    @property
    def data(self):return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)
    def verify(self,binding,root):
        from .verification import published_result
        value=published_result('d54-context', [str(root), digest(binding.to_dict())], lambda:_data(binding,root))
        if self.data!=value:raise ContractError('Original D54 development context changed')
        return self.data
