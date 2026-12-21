"""C4 release entry point. A script, not a module: never import it.

Run only as (empty environment, cwd = a fresh host directory):

    <release>/runtime/python/bin/python3.12 -I -B c4_entry.py <command> <in.json> <out.json>

It puts ``<release>/controller`` first on ``sys.path`` and calls the release's own code.
Commands:

``validate``  ``{release, task_id, file}`` -> ``{ok, reason}``: the old field check on the
              bounded bytes. D10 v2 (three cases): ``{release, task_id, files: [path, ...]}`` ->
              ``{ok, reason, failed_index, results}``: the same check on each file in order;
              ``failed_index`` (0-based) names the first file refused (D10: ``caesrbench.runtime.d10_delivery.decode_submission``; D11:
              ``caesrbench.runtime.d11N_delivery.decode_submission``, as
              ``harbor/tasks/c4_d11.HiddenTargetOps.read_fields``).
              D12: ``{release, task_id, dir}`` (the host copy of ``/work/submission``) ->
              ``{ok, reason, kind, sha256, ...}``: the old program collection
              (``harbor/tasks/c4_d12.D12xOps.collect_program``; D12.3/D12.5 read
              ``estimator.zip`` from the directory, at most 32 MiB, regular file) and
              ``runtime/c4_agent_backend.validate_program`` (the release freezers), as the old
              ``public_check``/``submit`` (``harbor/c4_development._program``). Submitted code
              is never imported or executed; the frozen copy is made in the call directory
              and removed again (only its receipt is returned).
``judge``     ``{release, task_id, file, work_dir[, case_table]}`` -> ``{ok, score, report, ...}``
              (``case_table`` ``{path, sha256}``, D10/D12: see :func:`published`; the result then
              also names the table's ``case_id``): the old
              post-acceptance chain of ``harbor/c4_job.py`` + ``harbor/c4_run.py``: ``task_spec``,
              ``load_cases``, ``freeze_output`` (as ``C4Development._fields``), then
              ``harbor.c4_development.evaluate(..., judge_fn=local_judge)``. For D11 the bound
              ``session/private_field_snapshot.json`` that evaluation checks is re-created in
              ``work_dir/development/session`` from the release's private case by the release's
              own ``record_target_binding`` (as ``c4_d11.HiddenTargetOps.prepare`` did). The full
              report (with private truth) stays in ``work_dir``.
``target_prepare``  ``{release, task_id, out_dir}`` (D11 only) -> paths and sha256 values of
              ``out_dir/private_target.json`` (0600) and ``out_dir/private_field_snapshot.json``
              (0600; ``out_dir`` 0700) and of the release's trusted ``target_worker.py``: what
              ``c4_d11.HiddenTargetOps.prepare`` did on the host before staging the target. Only
              hashes are returned; case contents are never printed.

``d10_case_file``  ``{release, task_id, case_id, records}`` (D10 only) -> ``{ok, table}``: a
              one-case table in the release's case-file format whose truth is ``records`` (three
              field records), built as the release's published case and checked by its own
              ``validate_cases``. Never written here and never printed (the caller stores it).

``d12_info``  ``{release, task_id, parameters_list}`` (D12 only) -> ``{original, outcomes,
              worker_relative, worker_sha256}``: the release's ``d12_protocol.original_parameters``
              and, per entry of ``parameters_list`` (an object or null for the original
              parameters), ``validate_parameters`` as ``c4_development.test_submission`` called
              it: ``{ok: true, parameters}`` or ``{ok: false, reason, error_type}``; plus the
              trusted worker of ``harbor/tasks/c4_d12.FACTS``. No private case is read.

Exit 0 with ``out.json`` written; exit 2 on an internal error (``error_kind: 'internal'``).
"""
import sys

if not sys.dont_write_bytecode:      # checked before any further import: the release tree stays unchanged
    raise SystemExit('c4_entry: refusing to run without -B')

import os  # noqa: E402

# Children inherit it: release code spawns ``sys.executable -c ...`` without -B (``import mujoco``
# -> ``glfw/library.py`` probes the GLFW version in a subprocess), which wrote .pyc files into the
# D11.1 release during ``target_prepare``.
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

import hashlib  # noqa: E402
import json  # noqa: E402
import stat  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402

HARD_CAP = 1 << 20
D11_DELIVERY = {f'D11.{n}': f'caesrbench.runtime.d11{n}_delivery' for n in range(1, 6)}


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + '\n')


def read_bounded(path, limit):
    """At most ``limit`` + 1 bytes of a regular file, opened without following a link."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError('Regular submission file required')
        return f.read(min(limit, HARD_CAP) + 1)


def setup(release):
    root = Path(release).resolve()
    if not Path(sys.executable).resolve().is_relative_to(root):
        raise SystemExit('c4_entry: interpreter is not the release interpreter')
    sys.path.insert(0, str(root / 'controller'))
    import caesrbench
    if not Path(caesrbench.__file__).resolve().is_relative_to(root / 'controller'):
        raise SystemExit('c4_entry: caesrbench is not the release controller copy')
    return root


def static_config(root, task_id):
    cfg = json.loads((root / 'verified.json').read_text())['static_config']
    if cfg.get('task_id') != task_id:
        raise ValueError('release static_config belongs to another task')
    return cfg


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def decoder(task):
    """The release's own submission decoder of ``task`` (raises ValueError on a bad submission)."""
    if task in D11_DELIVERY:
        import importlib
        module = importlib.import_module(D11_DELIVERY[task])
        return lambda data: module.decode_submission(data)
    from caesrbench.runtime.d10_delivery import decode_submission
    return lambda data: decode_submission(task, data)


def validate(root, req):
    if str(req.get('task_id', '')) in D12_FORMS:
        return validate_d12(root, req)
    from caesrbench.runtime.c4_field_delivery import task_contract
    task = req['task_id']
    static_config(root, task)
    limit = task_contract(task).data['limits']['max_bytes']
    decode = decoder(task)
    if 'files' in req:
        return validate_files(req['files'], limit, decode)
    try:
        data = read_bounded(req['file'], limit)
        decode(data)
    except (OSError, ValueError) as exc:
        return {'ok': False, 'reason': str(exc)[:2000]}
    return {'ok': True, 'reason': 'field format accepted', 'bytes': len(data),
            'sha256': hashlib.sha256(data).hexdigest()}


def validate_files(files, limit, decode):
    """D10 v2: the field check on each of several files (one per case), in order."""
    if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
        raise ValueError('files must be a non-empty list of paths')
    results = []
    for i, path in enumerate(files):
        try:
            data = read_bounded(path, limit)
            decode(data)
        except (OSError, ValueError) as exc:
            return {'ok': False, 'reason': str(exc)[:2000], 'failed_index': i, 'results': results}
        results.append({'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    return {'ok': True, 'reason': 'field format accepted', 'failed_index': None, 'results': results}


CASE_TABLE_MAX = 1 << 20
CASE_TABLE_FAMILIES = ('D10.', 'D12.')


def published(root, task, case_table=None):
    """``(spec, cases, cases_sha256)`` as ``C4PublishedInputs`` (harbor/c4_job.py) builds them.

    ``case_table`` (D12; D10 v2): ``{'path', 'sha256'}`` of a
    private case table kept OUTSIDE the release, in the release's own case-file format. It is read
    once, must have the pinned sha256, and is loaded and validated by the release's own
    ``load_cases``: bound to this task and public package (``public_manifest_sha256`` equals the
    release's ``public_sha256``). D12: five distinct cases, every change beyond the minimum
    distance. D10 (``c4-agent-cases-v1``): exactly one case, whose truth snapshot is bound to the
    task's contract, model and the case id, with three changed fields; a D10 v2 task has three
    such files, one per case. Without it the release's published private cases are used, as
    before."""
    import dataclasses
    from caesrbench.harbor.tasks import c4_publication
    from caesrbench.runtime.c4_agent_inputs import load_cases
    cfg = static_config(root, task)
    spec = c4_publication.task_spec(cfg)
    spec = dataclasses.replace(spec, public=spec.public.resolve(), runtime=spec.runtime.resolve(),
                               cuda_cache=None if spec.cuda_cache is None else spec.cuda_cache.resolve())
    if case_table is not None:
        if not task.startswith(CASE_TABLE_FAMILIES):
            raise ValueError('a case table is supported for D10 and D12 tasks only')
        cases_path = Path(case_table['path'])
        if not cases_path.is_absolute() or cases_path.resolve().is_relative_to(root):
            raise ValueError('the case table must be an absolute path outside the release')
        data = read_bounded(cases_path, CASE_TABLE_MAX)
        if len(data) > CASE_TABLE_MAX:
            raise ValueError('case table too large')
        cases_sha = hashlib.sha256(data).hexdigest()
        if cases_sha != case_table['sha256']:
            raise ValueError('Private case table differs from its pin')
        return spec, load_cases(spec, cases_path), cases_sha
    cases_path = c4_publication.private_cases_path(cfg)
    cases_sha = hashlib.sha256(cases_path.read_bytes()).hexdigest()
    if cases_sha != cfg['c4_publication']['private_cases']['sha256']:
        raise ValueError('Private case file differs from its publication pin')
    return spec, load_cases(spec, cases_path), cases_sha


def write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)
    Path(path).chmod(0o600)


def bind_target(spec, cases, directory):
    """``c4_d11.HiddenTargetOps.prepare`` up to the transfers: validate the private case, write
    ``directory/private_target.json`` (0600) and bind it (``private_field_snapshot.json`` next to it)."""
    from caesrbench.runtime.c4_agent_inputs import validate_cases
    from caesrbench.runtime.c4_field_delivery import record_target_binding
    case = validate_cases(spec, cases)[0]
    directory = Path(directory)
    target_file = directory / 'private_target.json'
    write_private(target_file, json.dumps(case['parameters']).encode())
    binding = record_target_binding(spec.task, target_file, spec.public, case_id=case['id'])
    return target_file, directory / 'private_field_snapshot.json', binding


def judge(root, req):
    import asyncio
    from caesrbench.harbor.c4_development import evaluate
    from caesrbench.harbor.c4_judge import local_judge
    from caesrbench.runtime.c4_field_delivery import task_contract
    from caesrbench.runtime.c4_field_judging import freeze_output
    task = req['task_id']
    static_config(root, task)
    work = Path(req['work_dir'])
    if not work.is_absolute():
        raise ValueError('work_dir must be absolute (the judge runs with cwd = its own directory)')
    work.mkdir(parents=True, exist_ok=False)
    # C4PublishedInputs.spec / _cases_file / cases (harbor/c4_job.py)
    spec, cases, cases_sha = published(root, task, req.get('case_table'))
    # C4Development._fields(submit=True): transferred.json, then the frozen accepted.json
    contract = task_contract(task)
    raw = read_bounded(req['file'], contract.data['limits']['max_bytes'])
    dev = work / 'development'
    dev.mkdir()
    binding = None
    if task in D11_DELIVERY:
        # C4Development.prepare -> HiddenTargetOps.prepare(..., directory=development/session)
        session = dev / 'session'
        session.mkdir(mode=0o700)
        _, snap, binding = bind_target(spec, cases, session)
        binding = {k: v for k, v in binding.items() if k != 'case_id'}
        binding['private_field_snapshot_sha256'] = sha256_bytes(snap.read_bytes())
    (dev / 'transferred.json').write_bytes(raw)
    receipt = freeze_output(dev / 'transferred.json', dev / 'accepted.json', contract,
                            expected_sha256=hashlib.sha256(raw).hexdigest())
    artifact = dict(kind='fields', path=str(dev / 'accepted.json'), binding=receipt)
    # c4_run.run_task after acceptance
    result = asyncio.run(evaluate(spec, cases, artifact, work / 'evaluation', development_dir=dev,
                                  ops=None, provider=None, judge_fn=local_judge))
    report = dict(task_id=task, status=result['status'], score=result['score'],
                  evaluation=result.get('evaluation'), error=result.get('error'),
                  inputs=spec.receipt(), private_cases_sha256=cases_sha, frozen=receipt)
    if binding is not None:
        report['target_binding'] = binding
    write_json(work / 'report.json', report)
    judgment = (result.get('evaluation') or {}).get('judgment') or {}
    out = {'ok': result['status'] == 'completed', 'status': result['status'], 'score': result['score'],
           'error': result.get('error'), 'report': str(work / 'report.json'),
           'metric_version': judgment.get('metric_version'),
           'judgment_sha256': hashlib.sha256(json.dumps(judgment, sort_keys=True).encode()).hexdigest(),
           'submission_sha256': receipt['sha256'], 'inputs': spec.receipt()}
    if binding is not None:
        out['target_binding'] = binding
    if req.get('case_table') is not None:
        out['case_id'] = cases[0]['id']
    return out


def d10_case_file(root, req):
    """A one-case D10 table (the release's case-file format) whose truth is ``records``."""
    from caesrbench.runtime.c4_agent_inputs import validate_cases
    from caesrbench.runtime.c4_field_delivery import task_contract
    from caesrbench.tasks.c4_common.field_contract import canonical_bytes, validate_records
    task = req['task_id']
    if not str(task).startswith('D10.'):
        raise ValueError(f'd10_case_file is for D10 tasks only, not {task!r}')
    case_id = req['case_id']
    if not isinstance(case_id, str) or not 0 < len(case_id) <= 128:
        raise ValueError('bounded case id required')
    spec, _, _ = published(root, task)
    contract = task_contract(task)
    rows = validate_records(req['records'], contract).require()
    payload = dict(task_id=contract.data['task_id'], task_version=contract.data['task_version'],
                   contract_sha256=contract.sha256, model_sha256=spec.model_sha256, case_id=case_id,
                   records=rows)
    truth = dict(payload, snapshot_sha256=hashlib.sha256(canonical_bytes(payload)).hexdigest())
    table = {'version': 'c4-agent-cases-v1', 'task_id': task, 'public_manifest_sha256': spec.public_sha256,
             'cases': [{'id': case_id, 'truth': truth}]}
    validate_cases(spec, [dict(c) for c in table['cases']])
    return {'ok': True, 'task_id': task, 'table': table}


def target_prepare(root, req):
    from caesrbench.harbor.tasks.c4_d11 import TASKS
    from caesrbench.runtime.c4_field_delivery import ROOT
    task = req['task_id']
    if task not in D11_DELIVERY or task not in TASKS:
        raise ValueError(f'target_prepare is for D11 tasks only, not {task!r}')
    out_dir = Path(req['out_dir'])
    if not out_dir.is_absolute():
        raise ValueError('out_dir must be absolute')
    out_dir.mkdir(mode=0o700, parents=False, exist_ok=False)
    out_dir.chmod(0o700)
    spec, cases, cases_sha = published(root, task)
    target, snap, binding = bind_target(spec, cases, out_dir)
    worker = ROOT / TASKS[task]['worker']
    if worker.is_symlink() or not worker.is_file() or not worker.resolve().is_relative_to(root):
        raise ValueError('Trusted target worker missing: ' + TASKS[task]['worker'])
    return {'ok': True, 'task_id': task, 'out_dir': str(out_dir),
            'private_target': str(target), 'private_target_sha256': sha256_bytes(target.read_bytes()),
            'private_target_mode': oct(stat.S_IMODE(target.stat().st_mode)),
            'snapshot': str(snap), 'snapshot_sha256': sha256_bytes(snap.read_bytes()),
            'snapshot_mode': oct(stat.S_IMODE(snap.stat().st_mode)),
            'binding': {k: v for k, v in binding.items() if k != 'case_id'},
            'worker': str(worker), 'worker_relative': TASKS[task]['worker'],
            'worker_sha256': sha256_bytes(worker.read_bytes()),
            'private_cases_sha256': cases_sha, 'public': str(spec.public),
            'public_sha256': spec.public_sha256}


D12_FORMS = {'D12.1': 'directory', 'D12.2': 'executable', 'D12.3': 'zip', 'D12.4': 'directory', 'D12.5': 'zip'}
D12_ZIP_MAX = 32 * 1024 ** 2          # harbor/tasks/c4_d12.D123Ops.collect_program get_file bound


def read_regular(path, limit):
    """All bytes of a regular file (no link) of at most ``limit`` bytes, else ValueError."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ValueError('Missing, linked or unreadable /work/submission/estimator.zip') from exc
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError('/work/submission/estimator.zip must be a regular file')
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'/work/submission/estimator.zip exceeds {limit} bytes')
    return data


def validate_d12(root, req):
    """Old D12 ``public_check``/``submit`` program check on the host copy ``req['dir']``."""
    import shutil
    import zipfile
    from caesrbench.runtime.c4_agent_backend import validate_program
    task = req['task_id']
    static_config(root, task)
    source = Path(req['dir'])
    if not source.is_absolute():
        raise ValueError('dir must be absolute')
    work = Path.cwd() / 'program-check'          # c4_host runs us with cwd = the fresh call directory
    work.mkdir()
    try:
        try:
            if D12_FORMS[task] == 'zip':
                archive = work / 'source' / 'estimator.zip'
                archive.parent.mkdir()
                archive.write_bytes(read_regular(source / 'estimator.zip', D12_ZIP_MAX))
                try:
                    artifact = validate_program(task, archive, work / 'frozen')
                except zipfile.BadZipFile as exc:
                    raise ValueError('Invalid estimator.zip; use the public archive validator') from exc
                except (OSError, ValueError):
                    raise
                except Exception as exc:  # noqa: BLE001 - any other archive defect is a refusal, not a crash
                    raise ValueError(f'Invalid estimator.zip ({type(exc).__name__}: {exc})'[:1000]) from exc
            else:
                artifact = validate_program(task, source, work / 'frozen')
        except (OSError, ValueError) as exc:
            return {'ok': False, 'reason': str(exc)[:2000] or type(exc).__name__}
        binding = artifact['binding']
        files = binding.get('files')
        return {'ok': True, 'reason': 'program packaging accepted', 'kind': artifact['kind'],
                'sha256': binding.get('sha256'), 'files': len(files) if isinstance(files, dict) else files,
                'bytes': binding.get('bytes'), 'expanded_bytes': binding.get('expanded_bytes')}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def d12_info(root, req):
    from caesrbench.harbor.tasks.c4_d12 import FACTS
    from caesrbench.runtime.c4_field_delivery import ROOT
    from caesrbench.runtime.d12_protocol import original_parameters, validate_parameters
    task = req['task_id']
    if task not in D12_FORMS:
        raise ValueError(f'd12_info is for D12 tasks only, not {task!r}')
    static_config(root, task)
    outcomes = []
    for parameters in req.get('parameters_list') or []:
        try:
            value = validate_parameters(task, original_parameters(task) if parameters is None else parameters)
            outcomes.append({'ok': True, 'parameters': value})
        except Exception as exc:  # noqa: BLE001 - the outcome is the point
            outcomes.append({'ok': False, 'reason': str(exc)[:500] or type(exc).__name__,
                             'error_type': type(exc).__name__})
    worker = ROOT / FACTS[task]['worker']
    if worker.is_symlink() or not worker.is_file() or not worker.resolve().is_relative_to(root):
        raise ValueError('Trusted target worker missing: ' + FACTS[task]['worker'])
    return {'ok': True, 'task_id': task, 'original': original_parameters(task), 'outcomes': outcomes,
            'worker': str(worker), 'worker_relative': FACTS[task]['worker'],
            'worker_sha256': sha256_bytes(worker.read_bytes())}


def d12_make_cases(root, req):
    """A new private D12 case table (never written here: returned to the host, which stores it in
    its private directory). Five cases drawn independently and uniformly over the public parameter
    ranges (log scale for log-ratio fields), rejecting a draw that the release's own
    ``validate_changes`` refuses (a change within the minimum distance of the original, or an
    infeasible combination). No spread or farthest-point selection (the published cases cluster
    at the range bounds because of it). Seeded; validated by the release's ``validate_cases``."""
    import math
    import random
    from caesrbench.runtime import d12_protocol as proto
    from caesrbench.runtime.c4_agent_inputs import validate_cases
    task = req['task_id']
    if task not in D12_FORMS:
        raise ValueError(f'd12_make_cases is for D12 tasks only, not {task!r}')
    seed, tag = req['seed'], req.get('tag', 'v3')
    if type(seed) is not int or not isinstance(tag, str) or not tag.isalnum():
        raise ValueError('integer seed and alphanumeric tag required')
    spec, _, _ = published(root, task)
    rng = random.Random(seed)
    schema = proto.bounds(task)
    cases, tried = [], 0
    while len(cases) < 5:
        tried += 1
        if tried > 100000:
            raise ValueError('cannot draw five feasible changed cases')
        p = {}
        for f, limits in schema:
            lo, hi, _, _ = proto.coordinates(f, limits, f['original'])
            value = lo + rng.random() * (hi - lo)
            p[f['binding']['key']] = math.exp(value) if f['precision_units'] == 'log-ratio' else value
        try:
            proto.validate_changes(task, p)
        except ValueError:
            continue
        cases.append(p)
    table = {'version': 'c4-agent-cases-v2', 'case_protocol': proto.VERSION, 'task_id': task, 'seed': seed,
             'public_manifest_sha256': spec.public_sha256,
             'cases': [{'id': f'{task}-{tag}-{i}', 'parameters': p} for i, p in enumerate(cases)]}
    validate_cases(spec, [dict(c) for c in table['cases']])
    return {'ok': True, 'task_id': task, 'draws': tried, 'selection': 'uniform-rejection-v1', 'table': table}


COMMANDS = {'validate': validate, 'judge': judge, 'target_prepare': target_prepare, 'd12_info': d12_info,
            'd12_make_cases': d12_make_cases, 'd10_case_file': d10_case_file}
# D12 evaluation: d12_freeze, d12_case_prepare, d12_case_row, d12_judge live in the
# sibling script part c4_d12_eval_entry.py, loaded from this file's directory only when one is called.
D12_EVAL_COMMANDS = ('d12_freeze', 'd12_case_prepare', 'd12_case_row', 'd12_judge')


def d12_eval_command(name):
    import importlib.util
    path = Path(__file__).resolve().with_name('c4_d12_eval_entry.py')
    spec = importlib.util.spec_from_file_location('c4_d12_eval_entry', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.COMMANDS[name]


def main(argv):
    if len(argv) == 4 and argv[1] in D12_EVAL_COMMANDS:
        COMMANDS[argv[1]] = d12_eval_command(argv[1])
    if len(argv) != 4 or argv[1] not in COMMANDS:
        raise SystemExit('usage: c4_entry.py validate|judge|target_prepare|d12_info|d12_make_cases|d10_case_file|'
                         + '|'.join(D12_EVAL_COMMANDS) + ' IN.json OUT.json')
    req = json.loads(Path(argv[2]).read_text())
    root = setup(req['release'])
    try:
        out = COMMANDS[argv[1]](root, req)
    except Exception as exc:  # noqa: BLE001 - reported to the host, which raises
        write_json(argv[3], {'ok': False, 'error_kind': 'internal', 'error': f'{type(exc).__name__}: {exc}'[:2000],
                             'traceback': traceback.format_exc()[-4000:]})
        return 2
    write_json(argv[3], out)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
