"""D5.2 task consumer of the shared, recording-only global gate executor.

Acceptance, lease ownership, deadlines, fanout and reader authority are shared.
This module neither broadcasts a gate nor launches a candidate process.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import time

from caesrbench.harbor import artifact_global, artifact_groups, schema, verification, pipeline
from caesrbench.harbor.artifact_global import D52GlobalPlan, evaluate_d52_global, read_d52_global
from caesrbench.harbor.lifecycle import AcceptedArtifact
from caesrbench.harbor.pipeline import ReleasedDevelopment
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding
from .d5 import sha256
from .d5_artifact import D5Artifact, _unique


def implementation_files():
    return (
        FileIdentity('src/caesrbench/harbor/tasks/d5_global.py', sha256(Path(__file__))),
        *(FileIdentity('src/caesrbench/harbor/'+module.__name__.split('.')[-1]+'.py',
                       sha256(Path(module.__file__)))
          for module in (artifact_global, artifact_groups, schema, verification, pipeline)),
    )


def bind_global_consumer(task, binding):
    """Add this consumer's exact code before NEW acceptance, without file writes.

    The caller installs these files into its new bound package. Original
    public/runtime/case declarations and gate/probe allowlists remain unchanged.
    """
    if not isinstance(task, D5Artifact) or binding.task_id != 'D5.2':
        raise ContractError('D5.2 original artifact adapter required')
    task._row(binding)
    files = implementation_files()
    inputs = dict(binding.stage_inputs)
    inputs['judge'] = tuple(sorted(set(inputs['judge']) | {f.path for f in files}))
    rebuilt = replace(binding, private_files=_unique((*binding.private_files, *files)), stage_inputs=inputs)
    rebuilt.validate_identity(task.profiles['D5.2'])
    task._bindings['D5.2'] = rebuilt
    return rebuilt


NATIVE_LEGACY_CONTRACT='tasks/D5.2/native-bootstrap-contract.json'


NATIVE_MODULES=('d52_native','d52_native_projection','d52_native_guest','d52_native_owner',
    'owner_messages','scoring_dependencies','d52_native_metric','d52_native_job','d52_native_provider','d52_native_supervisor','d52_native_install','harbor_d52')


def native_implementation_files():
    """Version native controller bytes without importing Harbor or allocating."""
    return tuple(FileIdentity('src/caesrbench/harbor/'+name+'.py',
        sha256(Path(__file__).parents[1]/(name+'.py'))) for name in NATIVE_MODULES)


def bind_native_global_consumer(task,binding):
    binding=bind_global_consumer(task,binding)
    row=task.manifest['tasks']['D5.2']
    original=next(f for f in row['public_files'] if f['path']==row['public_root']+'/contract.json')
    files=(*native_implementation_files(),FileIdentity(NATIVE_LEGACY_CONTRACT,original['sha256']))
    inputs=dict(binding.stage_inputs);inputs['judge']=tuple(sorted(set(inputs['judge'])|{f.path for f in files}))
    result=replace(binding,private_files=_unique((*binding.private_files,*files)),stage_inputs=inputs)
    result.validate_identity(task.profiles['D5.2']);task._bindings['D5.2']=result
    return result


@dataclass(frozen=True)
class D52GlobalConsumer:
    task: D5Artifact
    binding: TaskBinding
    accepted: AcceptedArtifact
    development: ReleasedDevelopment
    plan: D52GlobalPlan

    @classmethod
    def create(cls, task, binding, accepted, development, *, backend_id):
        if not isinstance(task, D5Artifact) or binding.task_id != 'D5.2':
            raise ContractError('D5.2 original artifact adapter required')
        task._row(binding)
        if not set(implementation_files()) <= set(binding.private_files):
            raise ContractError('Bind installed D5.2 global consumer bytes before accepting a candidate')
        plan = D52GlobalPlan.create(adapter=task, binding=binding, profile=task.profiles['D5.2'],
            accepted=accepted, development=development, backend_id=backend_id)
        return cls(task, binding, accepted, development, plan)

    def _context(self):
        return dict(adapter=self.task, binding=self.binding, profile=self.task.profiles['D5.2'],
                    accepted=self.accepted, development=self.development, plan=self.plan)

    async def evaluate_recording(self, *, admission, controls, destination, gate_backend,
                                 case_backend_factory, clock=time.monotonic, wall_clock=time.time):
        """Explicit fixture entry; native backend/production registration is absent."""
        return await evaluate_d52_global(**self._context(), admission=admission, controls=controls,
            destination=destination, gate_backend=gate_backend, case_backend_factory=case_backend_factory,
            mode='model_free_fixture', clock=clock, wall_clock=wall_clock)

    async def evaluate_native(self,*,admission,controls,destination,provider):
        from caesrbench.harbor.d52_native import D52NativeFactory
        if (type(provider) is not D52NativeFactory or provider.recording_only
                or provider.plan is not self.plan or provider.admission is not admission
                or not set(native_implementation_files())<=set(self.binding.private_files)):
            raise ContractError('Exact installed independently owned D5.2 native provider required')
        return await evaluate_d52_global(**self._context(),admission=admission,controls=controls,
            destination=destination,gate_backend=provider.gate(),case_backend_factory=provider.case,mode='cluster_diagnostic')

    def read(self, result, *, admission):
        """Reauthenticate the full gate/official chains with the original decoder."""
        result.verify()
        return read_d52_global(**self._context(), admission=admission, gate=result.gate,
            chains=result.chains, max_report_bytes=admission.data['retained_output_bytes'])
