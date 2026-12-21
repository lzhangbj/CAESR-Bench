"""Common public contract envelope; native ABI/state semantics remain authoritative."""
from copy import deepcopy
from caesrbench.runtime.c2_c3_instructions import optimization_guidance

SCHEMA = 'c2-public-contract-2'
MAX_SUBMISSION_BYTES = 5 * 1024**3
FRACTIONS = [0.10, 0.25, 0.50, 1.0]


def normalize_contract(native, *, task_id=None):
    c = deepcopy(native)
    task = task_id or c.get('task_id')
    if task not in [f'D{d}.{n}' for d in (4, 5, 6) for n in range(1, 6)]:
        raise ValueError('Unknown C2 task')
    c.update(schema=SCHEMA, task_id=task)
    c.setdefault('task_version', 'c2-interface-v2')
    c.setdefault('interface_profile', c.get('submission_kind', 'native'))
    c.setdefault('output_schema', {'defined_in': 'task-specific ABI documentation'})
    submission = c.setdefault('submission', {})
    policy = submission.setdefault('check_policy', {})
    policy.update(max_bytes=MAX_SUBMISSION_BYTES, max_files=None)
    policy.pop('allowed_suffixes', None)
    submission.update(total_unfolded_bytes=MAX_SUBMISSION_BYTES,
        auxiliary_files='Any regular code, data, configuration or weight files',
        explicit_submit_required=True, check_is_submission=False,
        accepted_is_accuracy_success=False,
        integrity='No links, special files, escaping paths or changing frozen bytes')
    c['common_operations'] = {
        'inspect_task': 'Read contract.json and the public demonstration index',
        'run_demo': 'Use the declared task-specific public runner and demo ID',
        'check_submission': {'levels': ['package', 'interface'],
            'result': 'checked/not_checked; no submission implied'},
        'check_output': 'Validate own output; reference accuracy is not implied',
        'get_time': 'Read the original fixed development deadline',
        'submit': 'Explicit check, freeze and acceptance; ends development',
        'finish': 'Compatibility alias for explicit submit'}
    c['common_time_policy'] = dict(formal_seconds=6000,
        diagnostic_seconds=900, elapsed_reminder_seconds=1200,
        remaining_warning_seconds=600, retries_reset_deadline=False,
        development_total_budget='deadline_only', cumulative_token_limit=None,
        model_request_limit=None, public_test_count_limit=None,
        per_response_tokens='Model adapter capability, not a task budget',
        tool_duration='Requested duration bounded by remaining development time',
        finalization_notice_is_restriction=False,
        included=['reasoning','tools','compilation','public runs','submission finalization'])
    c['common_metric'] = dict(report_fractions=FRACTIONS,
        score_units='percent', primary_metric='scores.tail_25.avg',
        columns=['ordinary','challenging','avg'],
        groups={'ordinary':6,'challenge':6}, demo_count=6,
        within_case='Preserve native temporal errors, tau, weights and tail boundary',
        across_cases='Equal fixed means within each group; avg=(ordinary+challenging)/2',
        incomplete='No primary score for missing cases or infrastructure failure')
    c['feedback_policy'] = dict(private_reference_access=False,
        public_numeric_feedback=(task == 'D5.4'),
        description=('Existing public development numerical feedback is retained.' if task == 'D5.4'
            else 'Public validity and own-output diagnostics; no private accuracy feedback.'))
    c['qualification_stages'] = ['technical_admission','agent_smoke','formal_launch_admission','formal_eval']
    return c


def instruction(contract):
    """Shared opening, generated from the same machine contract as checkers."""
    c = normalize_contract(contract)
    return f'''# {c['task_id']} — C2 development and submission

Read contract.json first, then the listed task-specific ABI, physics and public
inputs. Build a reusable solution for unseen controls. Six public demonstrations
are separate from the six ordinary and six challenging evaluation cases.

{optimization_guidance('simulation')}

Place the complete self-contained package in the declared submission directory.
The total unfolded regular-file limit is {MAX_SUBMISSION_BYTES} bytes (5 GiB).
Auxiliary modules, configurations, data and weights are allowed; preserve the
required entrypoint and ABI. Runtime outputs, messages and state have separately
declared limits. Package/interface checks do not submit or establish accuracy.
Use explicit submit; acceptance freezes the checked bytes and ends development.

The run's budget and initial time notice define the actual development allowance
and fixed deadline, including any explicit diagnostic override. Reasoning, tools, compilation, checks and submission all
consume the original deadline. Use get_time; retries never reset the clock.
There is no cumulative token, model-call or public-test quota. The final
10-minute notice advises submission; it does not forbid further public tests.
Model response limits and declared compute/ABI boundaries still apply.

The evaluator computes and reports scores using the task's public evaluation
contract, including its declared metrics, aggregation rules and diagnostic fields.
Read that contract for the applicable scoring configuration. You submit the
implementation; you are not required to compute unavailable evaluation scores.
{c['feedback_policy']['description']}

'''


def public_inputs(public, contract):
    """Normalize existing public observations without exposing private case IDs.

    Original roles, clocks, view metadata and exposure labels are carried
    verbatim. Only publicly declared demo IDs identify complete demonstrations;
    other observed assets (including D6.5 preparation clips) remain separate.
    """
    import hashlib, json
    from pathlib import Path
    public=Path(public)
    observations=json.loads((public/'observations.json').read_text())
    corpus=json.loads((public/'corpus.json').read_text())
    demos=corpus['demo_cases']
    if len(demos)!=6 or len(set(demos))!=6:raise ValueError('Six public demo IDs required')
    files=[]
    for raw in observations['files']:
        name=raw['path'];relative=Path(name)
        if relative.is_absolute() or '..' in relative.parts:raise ValueError('Escaping public observation')
        path=public/relative
        if not path.is_file() or path.is_symlink():raise ValueError('Missing public observation '+name)
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1024**2),b''):h.update(block)
        files.append(dict(raw,sha256=h.hexdigest()))
    demo_rows=[]
    for demo in demos:
        members=[f['path'] for f in files if (
            f['path'].startswith(('demos/'+demo+'/', 'cases/'+demo+'/')) or
            (Path(f['path']).parent == Path('demos') and Path(f['path']).name.startswith(demo+'_')))]
        if not members:raise ValueError('Public demo has no bound observation assets: '+demo)
        demo_rows.append(dict(demo_id=demo,role='complete_public_demonstration',files=members))
    return dict(schema='c2-public-inputs-2',task_id=contract['task_id'],
        demos=demo_rows,files=files,
        clocks=observations.get('clocks',observations.get('output_clock',contract.get('clock'))),
        coordinates=observations.get('coordinates',contract.get('units_and_coordinates')),
        native_observation_metadata={k:v for k,v in observations.items() if k!='files'},
        interpretation='Only demos lists complete demonstrations; retain native roles for preparation/history and all other public observations.',
        private_references_included=False)
