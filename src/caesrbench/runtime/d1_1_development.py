"""Images-only D1.1 development loop using the shared coding-agent protocol.

This module does not allocate pods, expose private cases, call providers directly,
or execute submitted code on the controller. The lifecycle must prepare, provision
and warm the development backend before calling ``run_development`` and must
confirm its cleanup before starting the scene-preparation worker. Snapshot transport is an
injected trusted callback so large scene packages need not become byte mappings.
"""
import asyncio
import hashlib
import json
from pathlib import Path
import re
import time

from caesrbench.agents.transport import ProviderError
from caesrbench.domains.scene_limits import PACKAGE_BYTES, PACKAGE_FILES, PROFILE
from caesrbench.runtime.deadline_notifications import DeadlineNotifications
from caesrbench.runtime.d1_1_profiles import StageAllocation
from caesrbench.tasks.d1_1_primitive_scene.blender_submission import inspect_package
from caesrbench.tasks.d1_1_primitive_scene.public_package import package


def operational_public_bundle(observations, allocation, *, runtime_inventory,
                              agent_limits=None, max_actions=None, evaluation=False):
    """Create an images-only pilot bundle before releasing evidence to the agent.

    Inventory is public dependency/version information provided by the trusted
    stage setup. This changes no enforcement claims to 'qualified': measured
    qualification and campaign admission are separate lifecycle decisions.
    """
    if not isinstance(allocation, StageAllocation) or allocation.role!='development':
        raise ValueError('development allocation required')
    if max_actions is not None and (type(max_actions) is not int or not 1<=max_actions<=256):
        raise ValueError('controller action limit must be 1..256')
    if type(runtime_inventory) is not dict or not runtime_inventory:
        raise ValueError('explicit public runtime inventory required')
    allowed={'blender','terminal_python','blender_python','terminal_packages',
             'blender_packages','image_digest','render_device','network',
             'runtime_qualification','stage_profile'}
    if set(runtime_inventory)-allowed:
        raise ValueError('runtime inventory contains non-public fields')
    encoded_inventory=json.dumps(runtime_inventory,sort_keys=True,allow_nan=False).encode()
    if len(encoded_inventory)>32768:raise ValueError('runtime inventory too large')
    files=package(observations)
    text=files['TASK.md'].decode()
    start=text.index('Read interface/README.md')
    end=text.index('Package, validation',start)
    text=text[:start]+'''Read interface/README.md for commands and supported features, and
interface/RUNTIME.json for the disclosed runtime inventory. Read /public/budget.json
for stage/resource/tool limits. The controller announces your absolute submission
deadline after trusted setup and warmup; its remaining-time notices are authoritative.
No setup time is charged to your development budget. All work after evidence
release, including previews, package validation and public_check checkpoints,
consumes that budget. Explicit submit snapshots and structurally validates your
candidate within the remaining development time. A rejected candidate can be
repaired and submitted again. Acceptance freezes those exact bytes and stops
development. Later transfer uses separate time and cannot change the artifact.
Use public_check to save a structurally valid checkpoint without correctness feedback.
Checkpoints are diagnostic only, never automatic final submissions. You must
explicitly submit and receive acceptance before the deadline. Plain text is not submit.
Save a minimal valid scene package early, then improve it. Save a valid
checkpoint after substantial changes; do not defer all submission files until
the end of a long optimization. Transient provider failures are retried within
the deadline. An unrecoverable provider failure is an incomplete infrastructure
attempt, not a scored submission. Maintainer account-testing allowances may end
an implementation trial early; they are not benchmark request-count limits.
Use Bash, Git, curl, search/build utilities, Python, pip and /opt/blender/blender.
NumPy, SciPy and Pillow are preinstalled. Install additions under /work (for
example pip install --user); the base runtime is read-only. Full command logs
are readable under /work/logs after each command completes; responses may contain excerpts and log handles.
Commands may launch parallel children, but no child/background job survives the
end of a terminal call. Use one shell/script for parallel jobs and wait for them.
Development internet uses the supplied HTTP(S) proxy. Direct networking remains
blocked. Search for documentation and acquire useful packages/tools/general
models, but NEVER retrieve this case's reference scene, source dataset, hidden
annotations/cameras or leaked solutions, directly, via mirrors or external
services. Never bypass infrastructure protection. Observable destinations and
transfer sizes are audited; HTTPS paths/content are not inspected. Scene preparation and
judge are offline: include all scene dependencies in your submission. Development
programs and installed Python packages are not executed after acceptance.

'''+text[end:]
    if evaluation:
        text=text.replace('qualification pilot, not a released benchmark campaign.',
            'evaluation session using the current task specification.')
        text=text.replace('Maintainer account-testing allowances may end\nan implementation trial early; they are not benchmark request-count limits.',
            'No implementation-testing allowance applies to this evaluation.\nThe development deadline is the only agent runtime budget.')
    files['TASK.md']=text.encode()
    files['interface/RUNTIME.json']=encoded_inventory+b'\n'
    budget=json.loads(files['budget.json'])
    budget.update(schema='d1.1-operational-pilot-budget-v2',session_ready=True,
        lifecycle='d1.1-explicit-submission-v1',
        enforcement_qualified=False,submission_deadline_utc=None,
        deadline_source='controller initial-deadline and remaining-time notices after trusted readiness',
        allocation=allocation.disclosure(),agent_actions=max_actions,
        controller_limits={'actions':max_actions,'counts':'Every next_action call, including checkpoint and submit.',
                           'compaction_resets_budget':False,
                           'exhaustion':'No automatic final artifact: accepted explicit submit is required. '
                               'Optional action limits are diagnostic test guards only.'},
        agent_limits=agent_limits or {},
        development_network={'mode':'HTTP(S) proxy only; direct networking disabled',
            'ports':[80,443],'private_addresses':'blocked; DNS checked and connection address pinned',
            'prohibited_content':'case ground truth, hidden annotations/cameras, source data or leaked solutions',
            'audit':'destinations and byte counts; no HTTPS path/body inspection',
            'connection_limits':{'concurrent':64,'header_bytes':65536,'connect_seconds':20,
                                 'request_header_seconds':30,'idle_seconds':60},
            'failure_policy':'connection errors are recoverable within the development deadline'},
        command_lifecycle='Parallel children may run within one terminal call; children do not survive its completion.',
        note='Controlled qualification pilot. Requested resources are not by themselves enforcement evidence; '
             'disk emptyDir is an eviction threshold, not a hard filesystem quota.')
    budget['stages']['development']['seconds']=allocation.active_seconds
    if evaluation:
        budget.update(run_kind='evaluation',note='Authorized evaluation under the current development specification; '
            'no testing allowance. Disk emptyDir is an eviction threshold, not a hard filesystem quota.')
    budget['provider_attempts']=(agent_limits or {}).get('provider_requests')
    files['budget.json']=(json.dumps(budget,indent=2,allow_nan=False)+'\n').encode()
    if sum(map(len,files.values()))>8*1024*1024:raise ValueError('public bundle limit')
    return files


def inspect_snapshot(directory):
    """Static controller validation of a safely collected, quiescent directory.

    This never loads Blender scenes or executes submission programs. Collection must already have
    rejected links and special files. ``inspect_package`` rechecks those rules.
    """
    result=inspect_package(directory)
    manifest={'profile':PROFILE,'files':result['files'],'total_bytes':result['total_bytes']}
    digest=hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'path':str(Path(directory).absolute()),'digest':digest,**manifest}


async def run_development(backend, agent, *, allocation, checkpoint,
                          trace=None, runtime=None, max_actions=None, publish_deadline=None,
                          final_checkpoint=None, submit=None, transfer_submission=None,
                          network="proxy_only", resource_notes=None,
                          task_description="Scene reconstruction from images: read /public/TASK.md."):
    """Run only the active development stage against a prepared backend.

    ``checkpoint(deadline_monotonic)`` must snapshot the current source package,
    validate it statically, and return ``inspect_snapshot``-compatible metadata.
    It must not select a new snapshot at/after the deadline. It may raise
    ValueError for invalid agent packaging; infrastructure faults propagate.
    The callback must preserve the ability to continue development after a
    checkpoint. No hidden build, evaluator or correctness scorer is invoked here.

    A finish action is a submission request only when it carries explicit=True.
    With ``submit``, validation returns an opaque frozen-snapshot receipt inside
    the active deadline. After stopping the agent, ``transfer_submission`` may
    copy exactly those bytes under a separate infrastructure watchdog. Without
    these callbacks, the checkpoint callback supplies an already collected
    snapshot (legacy/offline-test mode). Invalid candidates remain repairable;
    accepted bytes are never replaced by a later workspace export.

    If supplied, ``final_checkpoint()`` exports diagnostic stopped-workspace
    evidence only, with a separate 600-second transfer cap. It is never graded
    or promoted to final, including after timeout or provider failure.

    The caller owns pod cleanup and must prohibit downstream work until confirmed.
    This function returns no mutable agent workspace as an accepted artifact.
    """
    if not isinstance(allocation,StageAllocation) or allocation.role!='development':
        raise ValueError('development allocation required')
    if max_actions is not None and (type(max_actions) is not int or not 1<=max_actions<=256):
        raise ValueError('controller action limit must be 1..256')
    if not callable(checkpoint):raise ValueError('trusted checkpoint callback required')
    if final_checkpoint is not None and not callable(final_checkpoint):
        raise ValueError('trusted final checkpoint callback required')
    if (submit is None)!=(transfer_submission is None):
        raise ValueError('submit and post-freeze transfer callbacks must be supplied together')
    if submit is not None and (not callable(submit) or not callable(transfer_submission)):
        raise ValueError('trusted submission callbacks required')
    trace=trace or (lambda kind,**data:None)
    notices=DeadlineNotifications(allocation.active_seconds)
    selected=None
    last_checkpoint=None
    diagnostic_snapshot=None
    acceptance=None
    actions=0
    feedback=None
    reason='action_budget_exhausted'
    provider_error=None
    initial=notices.start()
    pending=[initial.to_dict()]
    trace('deadline_notice',notice=initial.to_dict())
    active_started=time.monotonic()
    active_elapsed=None
    frozen_at=None
    def freeze_agent():
        nonlocal active_elapsed,frozen_at
        if frozen_at is None:
            frozen_at=time.monotonic()
            active_elapsed=frozen_at-active_started
            notices.freeze()
            if callable(getattr(agent,'freeze',None)):agent.freeze()
            trace('development_cutoff',at_monotonic=frozen_at,
                  deadline_monotonic=notices.deadline_monotonic,
                  active_elapsed_seconds=active_elapsed,reason=reason)

    def validate_receipt(snapshot):
        if (type(snapshot) is not dict or type(snapshot.get('path')) is not str
                or type(snapshot.get('digest')) is not str or len(snapshot['digest'])!=64):
            raise RuntimeError('invalid trusted snapshot receipt')

    try:
        if publish_deadline is not None:
            await asyncio.wait_for(publish_deadline(notices.deadline_utc), notices.remaining_seconds())
        while max_actions is None or actions<max_actions:
            if notices.expired:
                reason='development_deadline'
                break
            warning=notices.take_warning()
            if warning:
                pending.append(warning.to_dict())
                trace('deadline_notice',notice=warning.to_dict())
            context={
                'task':task_description,
                'workspace':'/work','submission':'/work/submission',
                'task_file':'/public/TASK.md','interface_directory':'/public/interface',
                'observations_directory':'/public/observations','budget_file':'/public/budget.json',
                'memory_directory':'/work/memory','network':network,
                'deadline_utc':notices.deadline_utc,'remaining_seconds':notices.remaining_seconds(),
                'deadline_monotonic':notices.deadline_monotonic,
                'development_seconds':allocation.active_seconds,
                'periodic_time_only':True,'time_notice_owner':'controller',
                'notices':pending,'execution_profile':allocation.execution.to_dict(),
                'gpu':runtime,'controller_limits':{'actions':max_actions,'compaction_resets_budget':False},
                'controller_action_budget':{'used':actions,'remaining':None if max_actions is None else max_actions-actions,'includes_current_action':True},
                'packaging_limits':{'submission_bytes':allocation.snapshot_bytes,'files':PACKAGE_FILES},
                'resource_notes':resource_notes or 'Whole GPU; RAM includes shared memory; disk emptyDir capacity is enforced by eviction, not a hard disk quota. '
                    'All development computation and previews consume the current active deadline.',
            }
            trace('agent_request',context=context,feedback=feedback)
            try:
                actions+=1
                action=await asyncio.wait_for(agent.next_action(context,feedback),notices.remaining_seconds())
            except ProviderError as exc:
                if exc.code=='development_deadline':
                    reason='development_deadline'
                    break
                if exc.retryable:
                    trace('provider_retry',code='transient_provider_failure')
                    await asyncio.sleep(min(1,notices.remaining_seconds()))
                    continue
                provider_error=(exc.code if type(exc.code) is str and
                    re.fullmatch(r'[a-z][a-z0-9_]{0,63}',exc.code) else 'provider_error')
                reason='provider_error'
                trace('provider_stopped',code=provider_error)
                break
            except TimeoutError:
                reason='development_deadline'
                break
            trace('agent_action',action=action)
            pending=[]
            if notices.expired:
                reason='development_deadline'
                break
            if type(action) is not dict or action.get('type') not in ('exec','checkpoint','finish','stop'):
                reason='invalid_agent_action'
                break
            kind=action['type']
            if kind=='stop':
                reason='agent_stopped_without_submission'
                break
            if kind=='finish' and action.get('explicit') is not True:
                feedback={'status':'explicit_submit_required',
                          'error':'Plain completion is not submission. Call submit with a complete package.'}
                continue
            if kind=='exec':
                argv=action.get('argv')
                if (type(argv) is not list or not argv or any(type(x) is not str or '\x00' in x for x in argv)
                        or len(json.dumps(argv).encode())>65536):
                    feedback={'status':'invalid_command','error':'Bounded string argv required.'}
                    continue
                try:
                    remaining=notices.remaining_seconds()
                    feedback=await asyncio.wait_for(backend.execute(argv,min(
                        allocation.execution.command_wall_seconds,remaining)),remaining)
                except TimeoutError:
                    reason='development_deadline'
                    break
                feedback={**feedback,'remaining_seconds':notices.remaining_seconds()}
                trace('tool_result',response=feedback)
            else:
                if not getattr(backend,'clean',True):
                    reason='backend_cleanup_unconfirmed'
                    break
                try:
                    callback=submit if kind=='finish' and submit is not None else checkpoint
                    snapshot=await asyncio.wait_for(callback(notices.deadline_monotonic),notices.remaining_seconds())
                    if notices.expired:
                        reason='development_deadline'
                        break
                    validate_receipt(snapshot)
                    feedback={'status':'structurally_valid','remaining_seconds':notices.remaining_seconds()}
                    if kind=='finish':
                        selected=snapshot
                        acceptance={'status':'submission_accepted','digest':snapshot['digest'],
                                    'accepted_monotonic':time.monotonic(),
                                    'deadline_utc':notices.deadline_utc}
                        trace('submission_accepted',receipt=acceptance)
                        if callable(getattr(agent,'submission_accepted',None)):
                            agent.submission_accepted(acceptance)
                        reason='agent_submitted'
                        break
                    last_checkpoint=snapshot
                    trace('checkpoint_accepted',digest=snapshot['digest'],diagnostic_only=True)
                except ValueError as exc:
                    feedback={'status':'invalid_submission','error':str(exc),
                              'remaining_seconds':notices.remaining_seconds()}
                    trace('structural_error',response=feedback)
                except TimeoutError:
                    reason='development_deadline'
                    break
        # Freeze inference before exporting. The callback can only copy/validate
        # the stopped source tree; it must never resume commands or repair files.
        freeze_agent()
        final_transfer_seconds=0.0
        if selected is not None and transfer_submission is not None:
            transfer_started=time.monotonic()
            transferred=await asyncio.wait_for(transfer_submission(selected),
                2400 if allocation.snapshot_bytes > 512*1024**2 else 600)
            validate_receipt(transferred)
            if transferred['digest']!=selected['digest']:
                raise RuntimeError('accepted artifact changed during transfer')
            selected=transferred
            final_transfer_seconds=time.monotonic()-transfer_started
        if final_checkpoint is not None and selected is None:
            if getattr(backend,'clean',True):
                transfer_started=time.monotonic()
                try:
                    snapshot=await asyncio.wait_for(final_checkpoint(),600)
                    validate_receipt(snapshot)
                    diagnostic_snapshot=snapshot
                    trace('diagnostic_workspace_saved',digest=snapshot['digest'],eligible_for_grading=False)
                except ValueError as exc:
                    trace('final_submission_invalid',error=str(exc),
                          retained_digest=None if last_checkpoint is None else last_checkpoint['digest'])
                finally:
                    final_transfer_seconds=time.monotonic()-transfer_started
            else:
                trace('final_collection_skipped',reason='backend_cleanup_unconfirmed')
        return {'status':'frozen' if selected else ('testing_allowance_exhausted' if provider_error=='account_runtime_budget_exhausted'
                    else 'provider_failed' if provider_error else 'no_final_submission'),
                'reason':reason,
                'stop_reason':reason,'snapshot':selected,'actions':actions,
                'acceptance':acceptance,'last_checkpoint':last_checkpoint,
                'diagnostic_snapshot':diagnostic_snapshot,
                'provider_error':provider_error,
                'deadline_utc':notices.deadline_utc,
                'active_elapsed_seconds':active_elapsed,
                'development_cutoff_monotonic':frozen_at,
                'final_transfer_seconds':final_transfer_seconds,
                'active_budget_seconds':allocation.active_seconds,
                'cleanup_required':True,'benchmark_eligible':False}
    except BaseException as exc:
        # An externally lost pod must not inherit the loop's fallback label.
        # Preserve an already-frozen accepted submission's cutoff reason.
        if frozen_at is None:
            reason='infrastructure_error'
        trace('development_infrastructure_error',error_type=type(exc).__name__)
        raise
    finally:
        freeze_agent()
        trace('development_frozen',digest=None if selected is None else selected['digest'])
