"""Exact D5.4 learner/support Pod partitions, with the ordinary owner lifecycle.

The two containers impose separate CPU/RAM cgroups. They do not by themselves
isolate Pod networking or enforce the original single-process/RPC/file-count
ABI; the task worker must still install and verify that inner sandbox. No
candidate or agent may call these trusted transport methods directly.

Memory-backed emptyDir is tmpfs and charges its writer's memory cgroup:
https://kubernetes.io/docs/concepts/storage/volumes/#emptydir
Disk emptyDir remains an eviction limit, not a hard directory quota.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import time

from caesrbench.runtime.execution_profiles import ExecutionProfile
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox, quantity
from caesrbench.runtime.scheduling import scheduling_errors
from .budgets import Deadline
from .schema import ContractError, digest

SCHEMA = 'harbor-d54-split-pod-v1'
CONTROL_SCHEMA = 'harbor-d54-split-pod-v2'
ROLES = ('learner', 'support')


@dataclass(frozen=True)
class D54Partition:
    """Measured installation allocations, all inside the original stage totals."""
    learner_runtime_mib: int
    support_runtime_mib: int
    input_storage_mib: int
    rpc_storage_mib: int
    learner_control_mib: int = 0

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for k,v in asdict(self).items() if k!='learner_control_mib'):
            raise ContractError('Explicit positive integral D5.4 storage partitions required')
        if type(self.learner_control_mib) is not int or self.learner_control_mib not in (0,256):
            raise ContractError('D5.4 v2 has an explicit256MiB trusted learner control allocation')
        if self.learner_runtime_mib<=self.learner_control_mib:
            raise ContractError('D5.4 learner image allocation must remain positive')
        if self.learner_runtime_mib + self.support_runtime_mib != 24576:
            raise ContractError('D5.4 runtime partitions must sum to the original24GiB')
        if self.input_storage_mib < 5120 or self.rpc_storage_mib > 64 or self.support_work_mib < 1024:
            raise ContractError('D5.4 accepted-input/RPC/support workspace partition is invalid')

    @property
    def support_work_mib(self):
        return 65536 - 64 - self.input_storage_mib - self.rpc_storage_mib

    @property
    def identity(self):
        fields=asdict(self)
        if not self.learner_control_mib:fields.pop('learner_control_mib')
        return dict(schema=CONTROL_SCHEMA if self.learner_control_mib else SCHEMA, **fields, learner_scratch_mib=64,
                    support_work_mib=self.support_work_mib, workspace_total_mib=65536,
                    runtime_total_mib=24576, learner_cpu=1, learner_memory_mib=2048,
                    learner_gpu=0, support_cpu=15, support_memory_mib=30720, support_gpu=1)

    @property
    def sha256(self):
        return digest(self.identity)


def _resources(role,control_mib=0):
    # Container log/write-layer limits sum to the original Pod's88GiB request.
    # Shared emptyDir bytes also count toward the Pod aggregate; tmpfs is RAM.
    values = dict(cpu='1' if role == 'learner' else '15',
                  memory='2048Mi' if role == 'learner' else '30720Mi',
                  **{'ephemeral-storage': str(64+control_mib if role == 'learner' else 90048-control_mib)+'Mi'})
    if role == 'support':
        values['nvidia.com/gpu'] = '1'
    return dict(requests=values.copy(), limits=values.copy())


def project_spec(base, partition):
    """Project an already owned ordinary16CPU/32GiB/1H100 Pod, without API I/O."""
    if type(partition) is not D54Partition:
        raise ContractError('Exact D5.4 partition required')
    pod = json.loads(json.dumps(base)); spec = pod['spec']
    if len(spec.get('containers', [])) != 1 or spec.get('initContainers'):
        raise ContractError('Expected an original single-container projection source')
    original = spec['containers'][0]
    expected = {'cpu':16, 'memory':32768*1024**2, 'ephemeral-storage':90112*1024**2, 'nvidia.com/gpu':1}
    for kind in ('requests', 'limits'):
        if set(original['resources'][kind]) != set(expected) or any(
                quantity(original['resources'][kind][k]) != v for k,v in expected.items()):
            raise ContractError('D5.4 aggregate source resources differ')
    spec['shareProcessNamespace'] = False
    spec['volumes'] = [dict(name=name, emptyDir=dict(medium=medium, sizeLimit=str(size)+'Mi'))
        for name,size,medium in (
            ('learner-runtime',partition.learner_runtime_mib-partition.learner_control_mib,''),
            ('support-runtime',partition.support_runtime_mib,''),
            ('inputs',partition.input_storage_mib,''),
            ('rpc',partition.rpc_storage_mib,''),
            ('learner-scratch',64,'Memory'),
            ('support-work',partition.support_work_mib,''))]
    if partition.learner_control_mib:
        spec['volumes'].append(dict(name='learner-control',emptyDir=dict(medium='',sizeLimit='256Mi')))
    mounts = {
        'learner': [('learner-runtime','/runtime',True), ('inputs','/inputs',True),
                    ('rpc','/rpc',True), ('learner-scratch','/workspace/session/work',False),
                    ('learner-scratch','/tmp',False)],
        'support': [('support-runtime','/runtime',False), ('support-work','/workspace',False),
                    ('learner-runtime','/stage/learner-runtime',False), ('inputs','/stage/inputs',False),
                    ('rpc','/rpc',False)]}
    if partition.learner_control_mib:mounts['learner'].append(('learner-control','/control',False))
    spec['containers'] = []
    for role in ROLES:
        container = json.loads(json.dumps(original))
        container.update(name=role, resources=_resources(role,partition.learner_control_mib),
            env=([dict(name='NVIDIA_VISIBLE_DEVICES',value='void')] if role=='learner' else []) +
                [dict(name='NVIDIA_DRIVER_CAPABILITIES',value='compute,utility')],
            volumeMounts=[dict(name=name,mountPath=target,readOnly=readonly)
                         for name,target,readonly in mounts[role]])
        spec['containers'].append(container)
    pod['metadata'].setdefault('annotations', {})['caesrbench.harbor/partition-sha256'] = partition.sha256
    _shape(pod)
    return pod


def _shape(pod):
    """Independent exact-role admission; the original single-role gate stays closed."""
    spec = pod.get('spec', {})
    if (pod.get('api_error') or spec.get('automountServiceAccountToken') is not False
            or spec.get('enableServiceLinks') is not False or spec.get('shareProcessNamespace') is not False
            or any(spec.get(k) for k in ('hostNetwork','hostPID','hostIPC','initContainers','ephemeralContainers',
                                          'runtimeClassName','resourceClaims','hostAliases'))
            or scheduling_errors(pod)):
        raise ContractError('D5.4 Pod namespace/credential/queue mutation')
    containers = spec.get('containers', [])
    if [c.get('name') for c in containers] != list(ROLES):
        raise ContractError('D5.4 requires exactly ordered learner/support containers')
    # Preserve the already-qualified trusted outer gVisor bootstrap profile.
    # Unconfined here is not the learner's inner seccomp policy and does not
    # satisfy Kubernetes Restricted policy; no plain-container learner route.
    if spec.get('securityContext') != dict(runAsUser=1000,runAsGroup=1000,runAsNonRoot=True,
            fsGroup=1000,seccompProfile=dict(type='Unconfined')):
        raise ContractError('D5.4 Pod security context differs')
    for c in containers:
        if c.get('securityContext') != dict(allowPrivilegeEscalation=False,readOnlyRootFilesystem=True,
                                           capabilities=dict(drop=['ALL'])):
            raise ContractError('D5.4 container security context differs')
        if any(c.get(k) for k in ('envFrom','volumeDevices','ports','lifecycle','livenessProbe','readinessProbe',
                                  'startupProbe','stdin','stdinOnce','tty','restartPolicy')):
            raise ContractError('Injected D5.4 role behavior')
        if any(set(e) != {'name','value'} for e in c.get('env', [])):
            raise ContractError('D5.4 roles cannot receive environment references')
    for volume in spec.get('volumes', []):
        if set(volume) != {'name','emptyDir'} or set(volume['emptyDir']) - {'medium','sizeLimit'}:
            raise ContractError('D5.4 permits only exact ephemeral volumes')
    for key in pod.get('metadata', {}).get('annotations', {}):
        if key.startswith(('container.apparmor.security.beta.kubernetes.io/',
                           'container.seccomp.security.alpha.kubernetes.io/',
                           'seccomp.security.alpha.kubernetes.io/')):
            raise ContractError('D5.4 security annotations cannot override the requested context')


def verify_split_spec(pod, expected):
    _shape(expected); _shape(pod)
    def mount_with_default_readonly(mount):
        if not isinstance(mount,dict) or type(mount.get('readOnly',False)) is not bool:
            raise ContractError('D5.4 volumeMount readOnly must be a boolean')
        return {'readOnly':False,**mount}
    def equal(actual,wanted,key=None):
        if isinstance(wanted,dict):
            if key=='emptyDir' and isinstance(actual,dict):actual={'medium':'',**actual}
            return isinstance(actual,dict) and all(k in actual and equal(actual[k],v,k) for k,v in wanted.items())
        if isinstance(wanted,list):
            if key=='volumeMounts' and isinstance(actual,list):
                actual=[mount_with_default_readonly(m) for m in actual]
                wanted=[mount_with_default_readonly(m) for m in wanted]
            return isinstance(actual,list) and len(actual)==len(wanted) and all(equal(a,b) for a,b in zip(actual,wanted))
        if key in ('cpu','memory','ephemeral-storage','nvidia.com/gpu','sizeLimit'):
            try:return quantity(actual)==quantity(wanted)
            except ValueError:return False
        return type(actual) is type(wanted) and actual==wanted
    if not equal(pod,expected):
        raise ContractError('D5.4 admission changed requested fields')
    allowed_defaults = {'terminationMessagePath','terminationMessagePolicy'}
    for actual,wanted in zip(pod['spec']['containers'],expected['spec']['containers']):
        if set(actual)-set(wanted)-allowed_defaults:
            raise ContractError('Unexpected D5.4 container field')
        for kind in ('requests','limits'):
            if set(actual['resources'][kind]) != set(wanted['resources'][kind]):
                raise ContractError('D5.4 resource inventory changed')
        for actual_mount,wanted_mount in zip(actual['volumeMounts'],wanted['volumeMounts']):
            if mount_with_default_readonly(actual_mount) != mount_with_default_readonly(wanted_mount):
                raise ContractError('D5.4 mount flags/aliases changed')


class D54SplitSandbox(KubernetesSandbox):
    """Trusted control transport for one fresh, exact two-container D5.4 Pod."""
    def __init__(self,directory,*,partition,phase_seconds,queue_seconds,transfer_seconds,cleanup_seconds,**kwargs):
        if (type(partition) is not D54Partition or type(phase_seconds) not in (int,float)
                or not math.isfinite(phase_seconds) or not 0<phase_seconds<=3600):
            raise ContractError('D5.4 exact partition and original phase budget required')
        if 'profile' in kwargs:
            raise ContractError('D5.4 aggregate profile cannot be overridden')
        profile=ExecutionProfile(cpu_cores=16,memory_mib=32768,gpu_count=1,
            workspace_mib=65536,runtime_storage_mib=24576,workspace_medium='Disk',
            command_wall_seconds=phase_seconds)
        if kwargs.pop('wheel',b'') != b'':
            raise ContractError('D5.4 task-owned setup cannot accept an ambient wheel')
        for seconds in (transfer_seconds,cleanup_seconds):
            if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=3600:
                raise ContractError('Explicit finite D5.4 transfer and cleanup protections required')
        self._transfer_seconds=transfer_seconds;self._cleanup_seconds=cleanup_seconds
        super().__init__(directory,profile=profile,phase_seconds=phase_seconds,queue_seconds=queue_seconds,wheel=b'',**kwargs)
        self.partition=partition; self._partition_sha=partition.sha256
        self._role_views={role:_RoleView(self,role) for role in ROLES}
        self._control_views={role:_RoleView(self,role,True) for role in ROLES}
        self._active_deadline=None
        self._control_deadline=None

    def _prepare_spec(self):
        base,sources=super()._prepare_spec()
        return project_spec(base,self.partition),sources

    def _verify_requested_spec(self,pod,expected):
        if self.partition.sha256!=self._partition_sha:
            raise ContractError('D5.4 partition changed after binding')
        verify_split_spec(pod,expected)

    def role(self,name):
        if name not in ROLES:raise ContractError('Unknown D5.4 container role')
        return self._role_views[name]

    def bind_activity(self,deadline):
        if type(deadline) is not Deadline or self._active_deadline is not None:
            raise ContractError('Exactly one issued D5.4 activity deadline required')
        if self.closed or self.uid is None or not 0<deadline.remaining(now=time.monotonic())<=self.phase_seconds:
            raise ContractError('Live D5.4 allocation and unexpired clock required')
        self._active_deadline=deadline
        self._agent_started=True  # The shared scheduler must never replace active work.

    def bind_control(self,deadline):
        """One trusted stop/capture interval after activity, including timeout.

        This closes all activity transport permanently. It does not prove remote
        writer cancellation: the task must verify its original durable worker's
        stop receipt before capture and independently release the owned Pod.
        Agent/candidate commands must never receive a control role.
        """
        if (type(deadline) is not Deadline or self._active_deadline is None
                or self._control_deadline is not None or self.closed or self.uid is None
                or not 0<deadline.remaining(now=time.monotonic())<=self._transfer_seconds+self._cleanup_seconds):
            raise ContractError('One admitted post-activity control deadline required')
        self._control_deadline=deadline
        self._record('d54-control-deadline.json',dict(schema=SCHEMA,
            activity_deadline_monotonic=self._active_deadline.end,
            control_deadline_monotonic=deadline.end,activity_transport_closed=True,
            transfer_seconds=self._transfer_seconds,cleanup_seconds=self._cleanup_seconds,
            remote_worker_cleanup_verified=False))

    def control_role(self,name):
        if name not in ROLES or self._control_deadline is None:
            raise ContractError('Explicit post-activity trusted control role required')
        return self._control_views[name]

    def _exec_argv(self,command,timeout):
        raise ContractError('D5.4 requires an explicit trusted learner/support transport')

    async def prepare(self):
        raise ContractError('D5.4 requires task-owned split setup and inner sandbox verification')

    async def execute(self,*args,**kwargs):
        raise ContractError('D5.4 requires its task-owned durable single-process/RPC executor')

    async def audit_partitions(self):
        pod=await self._api(self.api.pods+'/'+self.name)
        self._verify_requested_spec(pod,self._allocation_spec)
        self._capture_ownership(pod)
        rows={}
        for role in ROLES:
            rows[role]=json.loads(await self.role(role)._exec(['/usr/bin/python3','-c',AUDIT],timeout=30))
        result=verify_partition_audits(rows,self.partition)
        self._record('d54-partition-audit.json',result)
        return result


@dataclass(frozen=True)
class _RoleView:
    """No mutable current-container setting; concurrent roles cannot cross-route."""
    owner: D54SplitSandbox
    role: str
    control: bool=False
    @property
    def name(self):return self.owner.name
    @property
    def directory(self):return self.owner.directory
    @property
    def api(self):return self.owner.api
    def _record(self,name,value):self.owner._record(self.role+'-'+name,value)
    def _remaining(self,seconds):
        owner=self.owner
        if (type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0
                or owner.closed or owner.uid is None or owner.partition.sha256!=owner._partition_sha
                or (owner._control_views if self.control else owner._role_views).get(self.role) is not self):
            raise ContractError('Live unchanged D5.4 role and finite transport protection required')
        if self.control:
            if owner._control_deadline is None:raise ContractError('No issued trusted control deadline')
            deadline=owner._control_deadline.end
        else:
            if owner._control_deadline is not None:raise ContractError('D5.4 activity transport is permanently closed')
            deadline=owner._active_deadline.end if owner._active_deadline is not None else owner.setup_deadline
        now=time.monotonic()
        if deadline is None or deadline<=now:raise TimeoutError('Original D5.4 phase deadline exhausted')
        return min(seconds,deadline-now)
    def _exec_argv(self,command,timeout):
        self._remaining(timeout)
        if not isinstance(command,(list,tuple)) or not command or any(not isinstance(x,str) or '\0' in x for x in command):
            raise ContractError('Explicit trusted role argv required')
        argv=KubernetesSandbox._exec_argv(self,command,timeout)
        boundary=argv.index('--')
        return argv[:boundary]+['-c',self.role]+argv[boundary:]
    async def _exec(self,command,data=b'',timeout=30,*,output_limit=2*1024**2):
        remaining=self._remaining(timeout)
        # This is bounded transport, not remote-process cancellation proof.
        # The task durable worker and independent parent own stop-all/release.
        return await KubernetesSandbox._exec(self,command,data,remaining,output_limit=output_limit)
    def _transfer_command(self,argv,timeout):
        return self._exec_argv(argv,self._remaining(timeout))


AUDIT = r'''
import json, os, pathlib
rows = {}
for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines():
    left, right = line.split(' - ', 1); a=left.split(); b=right.split()
    if a[4] in ('/', '/runtime', '/inputs', '/rpc', '/tmp', '/workspace/session/work', '/control',
                '/stage/learner-runtime', '/stage/inputs', '/workspace'):
        rows[a[4]]=dict(device=a[2],root=a[3],options=a[5].split(','),fstype=b[0])
scratch=pathlib.Path('/workspace/session/work')
v=os.statvfs(scratch) if scratch.is_dir() else None
value=dict(uid=os.getuid(),gid=os.getgid(),pid_namespace=os.readlink('/proc/self/ns/pid'),
    cgroup={n:(pathlib.Path('/sys/fs/cgroup')/n).read_text().strip()
            for n in ('cpu.max','cpuset.cpus.effective','memory.max')},
    mounts=rows,scratch_capacity_bytes=v.f_blocks*v.f_frsize if v else None,
    gpu_devices=sorted(p.name for p in pathlib.Path('/dev').glob('nvidia*')),
    service_account_present=pathlib.Path('/var/run/secrets/kubernetes.io/serviceaccount/token').exists())
print(json.dumps(value))
'''


def verify_partition_audits(rows,partition):
    """Check actual outer kernel bounds; leave inner ABI qualification explicit."""
    from .d62_native_worker import cpu_enforcement
    if type(partition) is not D54Partition or set(rows)!=set(ROLES):
        raise ContractError('Both exact D5.4 partition observations required')
    identities=[]
    for role,cpu,memory in (('learner',1,2048),('support',15,30720)):
        row=rows[role]
        if row.get('uid')!=1000 or row.get('gid')!=1000 or row.get('service_account_present') is not False:
            raise ContractError('D5.4 outer identity/credential boundary differs')
        try:
            cpu_enforcement(row['cgroup'],cpu)
            if row['cgroup']['memory.max']!=str(memory*1024**2):raise ValueError('RAM')
        except (ValueError,KeyError,TypeError) as exc:
            raise ContractError('D5.4 per-container CPU/RAM bound differs') from exc
        namespace=row.get('pid_namespace')
        if not isinstance(namespace,str) or not namespace.startswith('pid:[') or not namespace.endswith(']'):
            raise ContractError('D5.4 PID namespace observation missing')
        identities.append(namespace)
        mounts=row.get('mounts',{})
        if 'ro' not in mounts.get('/',{}).get('options',[]):
            raise ContractError('D5.4 outer image is writable')
        if role=='learner':
            if row.get('gpu_devices')!=[]:
                raise ContractError('Learner GPU device exposure')
            expected_mounts={'/','/runtime','/inputs','/rpc','/tmp','/workspace/session/work'}
            if partition.learner_control_mib:expected_mounts.add('/control')
            if set(mounts)!=expected_mounts:
                raise ContractError('Missing D5.4 learner mount observations')
            if any('ro' not in mounts[p]['options'] for p in ('/runtime','/inputs','/rpc')):
                raise ContractError('D5.4 learner immutable input mount is writable')
            work=mounts['/workspace/session/work'];temporary=mounts['/tmp']
            if (work['fstype']!='tmpfs' or temporary['fstype']!='tmpfs'
                    or any('rw' not in m['options'] for m in (work,temporary))
                    or (work['device'],work['root'])!=(temporary['device'],temporary['root'])
                    or row.get('scratch_capacity_bytes')!=64*1024**2):
                raise ContractError('D5.4 work/tmp do not share the exact64MiB tmpfs')
            if partition.learner_control_mib:
                control=mounts['/control'];key=(control.get('device'),control.get('root'))
                if (None in key or 'rw' not in control.get('options',[]) or control.get('fstype')=='tmpfs'
                        or any(key==(m.get('device'),m.get('root')) for p,m in mounts.items() if p!='/control')
                        or any(key==(m.get('device'),m.get('root')) for m in rows['support'].get('mounts',{}).values())):
                    raise ContractError('D5.4 control storage has a scratch/runtime or cross-role alias')
        elif '/control' in mounts:
            raise ContractError('D5.4 support cannot mount learner control state')
        elif len([name for name in row.get('gpu_devices',[]) if name.startswith('nvidia') and name[6:].isdecimal()])!=1:
            raise ContractError('D5.4 support GPU device not observed')
    if identities[0]==identities[1]:raise ContractError('D5.4 learner/support share a PID namespace')
    return dict(schema=partition.identity['schema'],partition_sha256=partition.sha256,observations=rows,
                kernel_cpu_memory_bounds_verified=True,separate_pid_namespaces=True,
                learner_tmpfs_capacity_verified=True,
                inner_seccomp_process_rpc_verified=False,pod_network_shared=True,
                hard_disk_quota=False,qualification_passed=False)
