"""Thin installed genuine D54 provider; no resource or model side effects."""
from contextlib import nullcontext
from .artifact_backend import _plain
from .c2_public import PreparedC2Public
from .d52_native_job import pinned_json
from .d54_development_backend import D54DevelopmentFactory
from .d54_development_binding import installed_adapter
from .d54_development_context import D54DevelopmentContext
from .d54_development_remote_inputs import D54FacadeStaticInputs
from .d54_native_runtime import D54RoleRuntime
from .d54_harness import CONTRACT
from .development_run import DevelopmentJob
from .harbor_integration import EntryLaunchGate
from .lifecycle import TransferProtection
from .pipeline import ControlLimits
from .schema import ContractError,TaskBinding,TaskProfile,canonical_bytes
from .scheduling import SchedulingScope
from .verification import installation_verification,current_verification

VERSION='harbor-d54-genuine-job-inputs-v1'
SHELL_VERSION='harbor-d54-genuine-job-inputs-v2'


def harness_from_config(value,*,interface=None):
    from .d54_shell_controller import CONTRACT as SHELL_CONTRACT
    if interface not in (None,SHELL_CONTRACT):raise ContractError('Unknown D54 interface')
    if type(value) is not dict:raise ContractError('Explicit D54 restricted harness configuration required')
    h=dict(value);kind=h.pop('kind',None)
    if kind=='claude-native':
        from .native_harness import ClaudeNativeHarness
        if set(h)-{'credential_file'} not in ({'binary','executable_sha256','route','model'},
                {'binary','executable_sha256','route','model','reasoning_effort'}):
            raise ContractError('Explicit native Claude route/model/binary identity required')
        return ClaudeNativeHarness(**h,allow_live=True,tool_contract=CONTRACT if interface is None else None)
    if kind=='hosted':
        from .hosted_harness import HostedDevelopmentHarness
        if set(h)!={'provider','model','reasoning_effort','credential_file'}:
            raise ContractError('Explicit hosted provider/model/credential identity required')
        return HostedDevelopmentHarness(**h,allow_live=True,tool_contract=CONTRACT if interface is None else None)
    if kind=='codex-native' and interface==SHELL_CONTRACT:
        from .codex_harness import CodexNativeHarness
        if set(h)-{'credential_key'}!={'binary','executable_sha256','model','reasoning_effort','credential_file'}:
            raise ContractError('Explicit generic Codex binary/model/credential identity required')
        return CodexNativeHarness(**h,allow_live=True)
    if kind=='codex-native':
        raise ContractError('D54 Codex native remains unsupported: builtin tool suppression is not proven before launch')
    raise ContractError('D54 requires its exact supported original-tool harness; no provider fallback')


def make_job(config):
    required={'schema','package_root','binding','profile','controls','runtime','destination','authorization','harness',
        'scheduling','creation_ledger','summary_seconds','manifest','public','context','inputs','report_bytes'}
    optional={'diagnostic_development_seconds','diagnostic_seed','published_release'}
    shell=type(config) is dict and config.get('schema')==SHELL_VERSION
    if shell:required=required|{'interface'}
    from .d54_shell_controller import CONTRACT as SHELL_CONTRACT
    if (type(config) is not dict or not required<=set(config)<=required|optional or config['schema'] not in (VERSION,SHELL_VERSION)
            or shell and config['interface']!=SHELL_CONTRACT):
        raise ContractError('Exact installed D54 genuine configuration required')
    if any(key in config and config[key] is None for key in optional):
        raise ContractError('Explicit D54 diagnostic overrides cannot be null')
    if 'published_release' in config:
        from .d54_published_release import activate,check_config
        publication=activate(config['published_release']);check_config(config)
        config=dict(config,harness=publication.claude_config(config['harness']))
    binding=TaskBinding.from_dict(pinned_json(config['binding']));profile=TaskProfile.from_dict(config['profile'])
    controls=dict(config['controls']);controls['transfer']=TransferProtection(**controls['transfer']);controls=ControlLimits(**controls)
    operation=installation_verification(binding,_plain(config['package_root']));current=current_verification()
    reuse=(current is not None and current._active and current.root==operation.root and current.identities==operation.identities)
    with nullcontext(current) if reuse else operation:
        binding.verify(operation.root,profile)
        descriptors={}
        for name,cls in (('runtime',D54RoleRuntime),('inputs',D54FacadeStaticInputs)):
            value=config[name]
            if type(value) is not dict or set(value)!={'directory','receipt_sha256'}:
                raise ContractError('Exact D54 '+name+' descriptor required')
            descriptors[name]=cls(_plain(value['directory']),value['receipt_sha256'])
        value=config['public']
        if type(value) is not dict or set(value)!={'path','sha256'}:raise ContractError('Exact D54 canonical public descriptor required')
        public=PreparedC2Public(_plain(value['path']),value['sha256'])
        registered=installed_adapter(operation.root,binding,profile,pinned_json(config['manifest']),public)
        context=D54DevelopmentContext(canonical_bytes(pinned_json(config['context'])).decode());gate=EntryLaunchGate()
        f=D54DevelopmentFactory(binding=binding,profile=profile,package_root=operation.root,controls=controls,
            runtime=descriptors['runtime'],directory=_plain(config['destination'])/'development-backend',launch_check=gate,
            scheduling=SchedulingScope.from_dict(config['scheduling']),creation_ledger=config['creation_ledger'],
            authorization=config['authorization'],registered=registered,public=public,context=context,inputs=descriptors['inputs'],
            report_bytes=config['report_bytes'],summary_seconds=config['summary_seconds'],interface=config.get('interface'),
            diagnostic_development_seconds=config.get('diagnostic_development_seconds'),diagnostic_seed=config.get('diagnostic_seed'))
        job=DevelopmentJob(binding,profile,operation.root,controls,f.backend_id,f,f.validate_submission,
            harness_from_config(config['harness'],interface=config.get('interface')),f.build_post_job,f.post_template_id,f.case_ids,5*1024**3,None,
            f.authorization,'cluster_diagnostic',gate)
        job.check();return job
