"""D12 evaluation commands of ``c4_entry.py``. A script part, not a module: never import it.

``c4_entry.py`` loads this file (with ``-I -B``, release interpreter, ``<release>/controller`` first on
``sys.path``) and registers :data:`COMMANDS`. Every function runs the release's own code; submitted
code is never imported or executed, and nothing from a program Pod reaches the release code except
as bytes (the result file, given to the release's ``decode_submission``).

``d12_freeze``       ``{release, task_id, submission_dir, out_dir}`` -> the old acceptance and freeze
                     (``harbor/tasks/c4_d12.D12xOps.collect_program`` bounds, then
                     ``runtime/c4_agent_backend.validate_program``) into ``out_dir/program``;
                     ``artifact.json`` = ``{kind, path, binding}`` as ``c4_development._program``.
``d12_case_prepare`` ``{release, task_id, case_index, out_dir}`` -> ``out_dir`` (the case directory,
                     0700) with the session files of ``harbor/c4_d12_session.CaseSession.prepare``
                     (``private_target.json`` 0600, ``private_field_snapshot.json`` 0600,
                     ``provisioning.json``); hashes only, never case contents.
``d12_case_row``     ``{release, task_id, facts, case_dir}`` -> the case row of ``run_case`` of
                     ``harbor/tasks/c4_d12.py`` from host-recorded facts, plus the files the old
                     evaluator expects of a case.
``d12_judge``        ``{release, task_id, program_dir, cases_dir, work_dir, program_sha256}`` -> the
                     release's ``harbor/c4_development.evaluate`` (-> ``runtime/c4_agent_evaluation``,
                     ``harbor/c4_judge.local_judge``) with an engine that returns the recorded cases.
"""
import hashlib
import json
import math
import os
import shutil
import stat
from pathlib import Path

import __main__ as entry  # c4_entry.py: static_config, published, read_regular, sha256_bytes, D12_FORMS

RESULT_BYTES = 65536                       # harbor/tasks/c4_d12.py:23
TRUSTED_JSON_MAX = 1 << 20
TIMINGS_MAX = 8 * 1024 ** 2                # harbor/c4_d12_session.py:35 TIMINGS_BYTES
LEDGER = {'D12.1': 'private_cost.json', 'D12.2': 'private_cost.json', 'D12.3': 'private_accounting.json',
          'D12.4': 'private_cost.json', 'D12.5': 'private_accounting.json'}
RESULT_FILES = {'D12.1': 'result.json', 'D12.2': 'diagnosis.json', 'D12.3': 'diagnosis.json',
                'D12.4': 'result.json', 'D12.5': 'diagnosis.json'}
DELIVER = {'directory': '/work/submission', 'executable': '/work/submission', 'archive': '/work/estimator.zip'}
# Front outcomes of a program request that the old relay could only have met by losing the worker
# (c4_d12_session.py:254-260, 307-308: UnitError while the case clock runs, TimeoutError after it).
LOST = ('infrastructure_failure', 'front_error', 'response_invalid')
FINISH_AWARE = ('D12.3', 'D12.4')          # c4_d12_session.py:163-164 Variant.finish_aware
REFUSED = ('missing', 'link', 'not_file', 'special', 'too_large')


def _module(task):
    return {'D12.1': 'd12_1_balance', 'D12.2': 'd12_2_humanoid', 'D12.3': 'd12_3_quadruped',
            'D12.4': 'd12_4_panel', 'D12.5': 'd12_5_tray_ball'}[task]


def _abs(path, what):
    p = Path(path)
    if not p.is_absolute():
        raise ValueError(f'{what} must be absolute')
    return p


def _write_private_json(path, value):
    """``runtime/c4_target_diagnostics.save_private`` format (indent 2, 0600)."""
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')
    path.chmod(0o600)


def _read_trusted_json(path, limit=TRUSTED_JSON_MAX):
    """A copied-out trusted target file: dict/list/... or None if absent, unreadable or invalid."""
    if not path:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        raw = f.read(limit + 1)
    if len(raw) > limit:
        return None
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return None


def _read_result(path):
    """Bounded bytes of the copied result file: ``(bytes, None)`` or ``(None, refused kind)``.
    Never parsed here; only the release's ``decode_submission`` sees the bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None, 'missing'
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None, 'not_file'
        raw = f.read(RESULT_BYTES + 1)
    if len(raw) > RESULT_BYTES:
        return None, 'too_large'
    return raw, None


# --------------------------------------------------------------------------- d12_freeze
def d12_freeze(root, req):
    import zipfile
    from caesrbench.runtime.c4_agent_backend import validate_program
    task = req['task_id']
    entry.static_config(root, task)
    source = _abs(req['submission_dir'], 'submission_dir')
    out = _abs(req['out_dir'], 'out_dir')
    out.mkdir(parents=False, exist_ok=False)
    form = entry.D12_FORMS[task]
    try:
        if form == 'zip':
            # harbor/tasks/c4_d12.py:355-369 D123Ops.collect_program (get_file <= 32 MiB, BadZipFile -> ValueError)
            archive = out / 'source' / 'estimator.zip'
            archive.parent.mkdir()
            archive.write_bytes(entry.read_regular(source / 'estimator.zip', entry.D12_ZIP_MAX))
            try:
                artifact = validate_program(task, archive, out / 'program')
            except zipfile.BadZipFile as exc:
                raise ValueError('Invalid estimator.zip; use the public archive validator') from exc
            except (OSError, ValueError):
                raise
            except Exception as exc:  # noqa: BLE001 - any other archive defect is a refusal (c4_entry.validate_d12)
                raise ValueError(f'Invalid estimator.zip ({type(exc).__name__}: {exc})'[:1000]) from exc
            shutil.rmtree(out / 'source')
        else:
            # harbor/tasks/c4_d12.py:67-71 / 244-249 collect_program; c4_agent_backend.py:45-68 validate_program
            if source.is_symlink() or not source.is_dir():
                raise ValueError('Ordinary submission directory required')
            artifact = validate_program(task, source, out / 'program')
    except (OSError, ValueError) as exc:
        return {'ok': False, 'reason': str(exc)[:2000] or type(exc).__name__}
    # c4_development._program: an archive's path is the frozen estimator.zip, otherwise the directory
    if artifact['kind'] == 'archive':
        artifact['path'] = str(out / 'program' / 'estimator.zip')
    (out / 'artifact.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    binding = artifact['binding']
    deliver_source = Path(artifact['path']) / 'program' if artifact['kind'] == 'executable' else Path(artifact['path'])
    return {'ok': True, 'kind': artifact['kind'], 'path': artifact['path'], 'sha256': binding['sha256'],
            'artifact': str(out / 'artifact.json'),
            'deliver': {'source': str(deliver_source), 'target': DELIVER[artifact['kind']],
                        'type': 'file' if artifact['kind'] == 'archive' else 'dir'}}


# --------------------------------------------------------------------------- d12_case_prepare
def d12_case_prepare(root, req):
    import importlib
    from caesrbench.harbor.tasks.c4_d12 import FACTS
    from caesrbench.runtime.c4_field_delivery import ROOT, record_target_binding
    task = req['task_id']
    index = req['case_index']
    if type(index) is not int or not 0 <= index < 5:
        raise ValueError('case_index must be an integer in 0..4')
    out = _abs(req['out_dir'], 'out_dir')
    spec, cases, cases_sha = entry.published(root, task, req.get('case_table'))
    case = cases[index]
    parameters = case['parameters']
    # run_case validates before staging (HT:96 properties, :172 validate, :265 validate, :391 properties)
    check = {'D12.2': 'validate', 'D12.4': 'validate'}.get(task, 'properties')
    getattr(importlib.import_module('caesrbench.tasks.' + _module(task) + '.parameters'), check)(parameters)
    out.mkdir(mode=0o700, parents=False, exist_ok=False)
    out.chmod(0o700)
    # D12.2's session directory is the case directory (HT:236-239, :260); the others use <case>/session (HT:92)
    session = out if task == 'D12.2' else out / 'session'
    if session != out:
        session.mkdir(mode=0o700)
    # c4_d12_session.py:211-222 CaseSession.prepare (the transfers are done by the caller)
    target_file = session / 'private_target.json'
    target_file.write_text(json.dumps(parameters))
    target_file.chmod(0o600)
    binding = record_target_binding(task, target_file, spec.public, case_id=case['id'])
    report = {'model_calls': 0, 'max_concurrent_units': 2, 'field_binding': binding}
    (session / 'provisioning.json').write_text(json.dumps(report, indent=2) + '\n')
    worker = ROOT / FACTS[task]['worker']
    if worker.is_symlink() or not worker.is_file() or not worker.resolve().is_relative_to(root):
        raise ValueError('Trusted target worker missing: ' + FACTS[task]['worker'])
    snap = session / 'private_field_snapshot.json'
    return {'ok': True, 'task_id': task, 'case_index': index, 'case_id': case['id'], 'case_dir': str(out),
            'session_dir': str(session), 'private_target': str(target_file),
            'private_target_sha256': entry.sha256_bytes(target_file.read_bytes()),
            'snapshot_sha256': entry.sha256_bytes(snap.read_bytes()),
            'worker': str(worker), 'worker_relative': FACTS[task]['worker'],
            'worker_sha256': entry.sha256_bytes(worker.read_bytes()), 'private_cases_sha256': cases_sha,
            'case_ids': [c['id'] for c in cases]}


# --------------------------------------------------------------------------- d12_case_row
class _Facts:
    """Host-recorded facts of one case (trusted side only)."""

    def __init__(self, task, facts):
        f = dict(facts)
        self.task = task
        self.infra = [str(e)[:500] for e in f.get('infrastructure_errors') or []]
        self.started = bool(f.get('program_started'))
        code = f.get('program_exit_code')
        self.exit_code = code if type(code) is int else None
        self.timed_out = bool(f.get('program_timed_out'))
        self.processes_gone = f.get('program_processes_confirmed_gone') is True
        left = f.get('case_seconds_left_at_end')
        self.left = float(left) if isinstance(left, (int, float)) and not isinstance(left, bool) \
            and math.isfinite(left) else None
        self.expired = self.left is not None and self.left <= 0      # budget.remaining() <= 0
        self.result_file = f.get('result_file')
        self.result_refused = f.get('result_refused')
        t = dict(f.get('target') or {})
        self.ready = t.get('ready') is True
        self.open_error = t.get('open_error')
        self.ended_by = t.get('ended_by')
        self.host_finish = t.get('host_finish') if isinstance(t.get('host_finish'), dict) else None
        self.failure_file = t.get('failure')
        self.failure = _read_trusted_json(self.failure_file)
        self.failure_present = bool(t.get('infrastructure_failure')) or self.failure is not None
        self.ledger_file = t.get('ledger')
        ledger = _read_trusted_json(self.ledger_file)
        self.ledger = ledger if isinstance(ledger, dict) else None
        self.timings_file = t.get('timings')
        rpc = t.get('rpc_outcomes') if isinstance(t.get('rpc_outcomes'), dict) else {}
        self.rpc = {str(k): int(v) for k, v in rpc.items() if type(v) is int}
        p = f.get('protocol_error') or {}
        self.protocol = int(p.get('rows') or 0) > 0 if isinstance(p, dict) else bool(p)
        self.protocol_reasons = list(p.get('reasons') or [])[:10] if isinstance(p, dict) else []
        self.cleanup_confirmed = f.get('cleanup_confirmed') is True
        self.program_sha256 = f.get('program_sha256')

    def target_lost(self):
        """The program met a lost worker (old relay: ``_worker_stopped``). A finish-aware task's
        ``session_closed`` after its own ``finish`` is not a loss (c4_d12_session.py:262-282)."""
        if any(self.rpc.get(k) for k in LOST):
            return True
        if self.rpc.get('target_closed'):
            return not (self.task in FINISH_AWARE and self.ended_by == 'finish')
        return False

    def result_bytes(self):
        """``(raw, refused)``: the copied bytes, or the refusal (missing/link/... from the copy)."""
        if self.result_refused in REFUSED or not self.result_file:
            return None, self.result_refused or 'missing'
        return _read_result(self.result_file)


def _infra_text(facts, default):
    return '; '.join(facts.infra)[:1000] if facts.infra else default


def _row_d121(task, f, case_dir, decode):
    """HT:85-150 (D121Ops.run_case) and HT:160-231 (D124Ops.run_case)."""
    d124 = task == 'D12.4'
    out = Path(case_dir)
    result = dict(status='infrastructure_error', model_calls=0)           # HT:93 / HT:169

    def infra(error):
        result.update(status='infrastructure_error', infrastructure_failure=True, error=error)
        return result

    def other_exception(error):
        # D12.1 HT:137-142: expired -> timeout, else infrastructure.
        # D12.4 HT:214-223: failure file -> infrastructure; expired -> timeout; protocol -> invalid; else infra.
        if d124 and f.failure_present:
            return infra(error)
        if f.expired:
            result['status'] = 'timeout'
            result['error'] = error
            return result
        return infra(error)

    # HT:97-99 / HT:173-175 prepare and transfers (UnitError -> HT:134-136 / HT:211-213)
    if f.infra:
        return infra(_infra_text(f, 'infrastructure'))
    # c4_d12_session.py:224-252 start -> wait_target_ready: worker gone -> UnitError; deadline -> TimeoutError
    if not f.ready:
        if f.open_error == 'deadline' or f.expired:
            return other_exception("TimeoutError('Session expired during target startup')")
        return infra("UnitError('Private simulator failed to start')")
    # relay inside session.execute: a lost worker (c4_d12_session.py:254-260, 307-308)
    if f.target_lost():
        if f.expired:
            return other_exception("TimeoutError('Session expired; private simulator stopped')")
        return infra("UnitError('Private simulator stopped before response')")
    # relay protocol errors: D12.1 HT:129-131 (ClientProtocolError); D12.4 HT:219-220 (ValueError list)
    if f.protocol:
        if d124:
            if f.failure_present:
                return infra("ProgramProtocolError('Invalid RPC file')")
            if f.expired:
                result['status'] = 'timeout'
                return result
        result['status'] = 'invalid_submission'
        result['error'] = 'Program protocol error: ' + ', '.join(map(str, f.protocol_reasons))[:300]
        return result
    if not f.started:
        return infra('program command did not start')
    # HT:179-180 (D12.4 only): estimator process cleanup unconfirmed -> RuntimeError -> HT:214-223
    if d124 and not f.processes_gone:
        return other_exception("RuntimeError('Estimator process cleanup unconfirmed')")
    # HT:103-118 / HT:181-196
    if f.timed_out or f.expired:
        result['status'] = 'timeout'
    elif f.exit_code != 0:
        result['status'] = 'crashed'
    else:
        raw, refused = f.result_bytes()
        if raw is None:
            raw = b'null'                                                    # HT:73-83 _read_result
        try:
            decode(raw)
            result['records'] = json.loads(raw)
            result['status'] = 'completed'
            (out / 'frozen_result.json').write_bytes(raw)
            result['result_sha256'] = hashlib.sha256(raw).hexdigest()
        except (ValueError, TypeError, OverflowError):
            result['status'] = 'invalid_submission'
        except Exception as exc:  # noqa: BLE001 - outside the old except clause: generic handler
            return other_exception(repr(exc)[:300])
    # HT:197-201 (D12.4): the front sent the host finish at close; refused -> RuntimeError -> HT:214-223
    if d124 and f.host_finish is not None and not f.host_finish.get('accepted'):
        return other_exception("RuntimeError('Target finalization failed')")
    # HT:119-123 / HT:202-205: trusted cost ledger, never the guest receipt
    cost = f.ledger
    if cost is None and result['status'] not in ('timeout', 'crashed'):
        return infra("ContractError('Trusted cost ledger unavailable')")
    result['cost'] = cost or dict(actions=0, resets=0)
    if d124 and f.expired:                                                     # HT:206-207
        result['status'] = 'timeout'
    if not d124:
        # HT:124-128: timings copy; a failure is recorded, not fatal
        timings = _read_trusted_json(f.timings_file, TIMINGS_MAX)
        if timings is None:
            result['timing_collection_error'] = 'unavailable'
        else:
            (out / 'private_timings.json').write_text(json.dumps(timings, indent=2) + '\n')
    return result


def _row_d122(task, f, case_dir, decode):
    """HT:251-335 (D122Ops.run_case)."""
    directory = Path(case_dir)
    failed = dict(infrastructure_failure=True, status='infrastructure_error', model_calls=0)   # HT:261
    program_row = dict(infrastructure_failure=False, program_sha256=f.program_sha256, model_calls=0)  # HT:262
    ledger_cost = (f.ledger or {}).get('cost', 0) if f.ledger else 0         # session.cost from the ledger

    def fail(error):
        return dict(failed, error=error)

    def timeout():
        return dict(program_row, status='timeout', failure='timeout', cost=ledger_cost, cost_complete=False)

    if f.infra:                                                                # HT:318-321
        return fail(_infra_text(f, 'infrastructure'))
    # wait_ready=False (c4_d12_session.py:234-236): the worker starts with the program; a worker that
    # dies before ready or during a request is a UnitError (HT:320-321) or a timeout after expiry (HT:313-315)
    if f.open_error == 'target_failure' or f.target_lost():
        return timeout() if f.expired else fail("UnitError('Private simulator stopped before response')")
    if f.protocol:                                                             # HT:311-312
        return dict(program_row, status='invalid_request', failure='invalid_request', cost=ledger_cost)
    if not f.started:
        return fail('program command did not start')
    failure, raw = None, None
    if f.timed_out or f.expired:                                               # HT:273-274
        failure = 'timeout'
    elif f.exit_code != 0:                                                     # HT:275-276
        failure = 'program_failure'
    elif not f.processes_gone:                                                 # HT:277-278 -> HT:322-326
        return timeout() if f.expired else fail("RuntimeError('Program child cleanup not confirmed')")
    cost = ledger_cost
    if not f.expired:                                                          # HT:279-287
        if not f.ready:
            if f.open_error == 'deadline':
                pass                                                           # HT:285-286 (deadline)
            else:
                return fail("UnitError('Private simulator failed to start')")
        if f.ready:
            if f.ledger is None:                                               # HT:288-290
                return fail("ContractError('Trusted cost ledger unavailable')")
            if 'cost' not in f.ledger:
                return fail("KeyError('cost')")
            cost = f.ledger['cost']                                            # HT:291
            if f.failure_present:                                              # HT:292-293
                return fail("RuntimeError('Trusted simulation infrastructure failure')")
            if not failure:                                                    # HT:294-300
                got, refused = f.result_bytes()
                try:
                    if got is None:
                        raise ValueError('Missing, linked, special or oversized diagnosis: ' + str(refused))
                    decode(got)
                    (directory / 'frozen_result.json').write_bytes(got)
                    raw = got
                except (KeyError, ValueError):
                    raw, failure = None, 'invalid_submission'
                except Exception as exc:  # noqa: BLE001 - HT:322-326
                    return timeout() if f.expired else fail(repr(exc)[:300])
    result = dict(program_row, status=failure or 'completed', failure=failure, cost=cost,     # HT:303-305
                  cost_complete=failure != 'timeout',
                  result_sha256=hashlib.sha256(raw).hexdigest() if raw is not None else None)
    return result


def _row_d123(task, f, case_dir, decode):
    """HT:371-442 (D123Ops.run_case, D125Ops)."""
    out = Path(case_dir)
    result = dict(status='infrastructure_failure', model_calls=0, program_sha256=f.program_sha256)   # HT:388

    def finish(res):
        cost = res.get('accounting')                                           # HT:435-438 (finally)
        res['accounting_available'] = cost is not None
        if cost is None and res['status'] == 'ok':
            res['status'] = 'infrastructure_failure'
        return res

    def unit_error(error):                                                     # HT:425-427
        result.update(status='infrastructure_failure', infrastructure_failure=True, error=error)
        return finish(result)

    def exception(error):                                                      # HT:428-430
        result['status'] = 'timeout' if f.expired else 'infrastructure_failure'
        result['error'] = error
        return finish(result)

    if f.infra:
        return unit_error(_infra_text(f, 'infrastructure'))
    if not f.ready:                                                            # c4_d12_session.py:240-252
        if f.open_error == 'deadline' or f.expired:
            return exception("TimeoutError('Session expired during target startup')")
        return unit_error("UnitError('Private simulator failed to start')")
    if f.target_lost():                                                        # c4_d12_session.py:254-260
        if f.expired:
            return exception("TimeoutError('Session expired; private simulator stopped')")
        return unit_error("UnitError('Private simulator stopped before response')")
    if f.protocol:                                                             # HT:422-424
        result['status'] = 'crash'
        result['error'] = 'Malformed target request file'
        return finish(result)
    if not f.started:
        return unit_error('program command did not start')
    if f.timed_out or f.expired:                                               # HT:399-400
        result['status'] = 'timeout'
    elif f.exit_code != 0:                                                     # HT:401-402
        result['status'] = 'crash'
    else:                                                                      # HT:403-414, 444-461
        raw, refused = f.result_bytes()
        try:
            if raw is None:
                raise ValueError('Missing, linked, oversized or unreadable submission')
            records = decode(raw)
            result['records'] = records
            (out / 'frozen_result.json').write_bytes(raw)
            result['result_sha256'] = hashlib.sha256(raw).hexdigest()
            result['status'] = 'ok'
        except ValueError as exc:
            result['status'] = 'invalid'
            result['output_error'] = str(exc)[:500]
        except Exception as exc:  # noqa: BLE001 - HT:428-430
            return exception(repr(exc)[:300])
    result['accounting'] = f.ledger                                            # HT:415
    if f.failure_present or (f.ledger or {}).get('failed'):                    # HT:416-419
        result['status'] = 'infrastructure_failure'
        result['infrastructure_error'] = f.failure
    if f.expired and result['status'] != 'infrastructure_failure':            # HT:420-421
        result['status'] = 'timeout'
    return finish(result)


ROWS = {'D12.1': _row_d121, 'D12.4': _row_d121, 'D12.2': _row_d122, 'D12.3': _row_d123, 'D12.5': _row_d123}


def d12_case_row(root, req):
    import importlib
    task = req['task_id']
    entry.static_config(root, task)
    case_dir = _abs(req['case_dir'], 'case_dir')
    if not case_dir.is_dir() or case_dir.is_symlink():
        raise ValueError('case_dir must be the prepared case directory')
    facts = _Facts(task, req['facts'])
    decode = importlib.import_module('caesrbench.tasks.' + _module(task) + '.submission').decode_submission
    session = case_dir if task == 'D12.2' else case_dir / 'session'
    for name in ('frozen_result.json',):                                      # a fresh row each call
        if (case_dir / name).exists():
            (case_dir / name).unlink()
    row = ROWS[task](task, facts, case_dir, decode)
    # runtime/c4_target_diagnostics.py:22-61 (CaseSession.close): trusted target files into the session dir
    summary = dict(version='c4-target-diagnostics-v1', files=[], errors={}, source='agentpod-copy-out')
    for name, path, limit in (('private_timings.json', facts.timings_file, TIMINGS_MAX),
                              ('infrastructure_failure.json', facts.failure_file, TRUSTED_JSON_MAX),
                              (LEDGER[task], facts.ledger_file, TRUSTED_JSON_MAX)):
        value = _read_trusted_json(path, limit)
        if value is not None:
            _write_private_json(session / name, value)
            summary['files'].append(name)
            if name == 'infrastructure_failure.json':
                summary['failure'] = value
        elif path:
            summary['errors'][name] = 'unreadable'
    _write_private_json(session / 'private_target_diagnostics.json', summary)
    # harbor/c4_development.py:240-246 (attempt): cleanup.json and row['cleanup_confirmed']
    (case_dir / 'cleanup.json').write_text(json.dumps(dict(cleanup_confirmed=facts.cleanup_confirmed)) + '\n')
    if task == 'D12.2':
        row['case_id'] = req['facts'].get('case_id')                          # HT:331
        (case_dir / 'result.json').write_text(json.dumps(row, indent=2) + '\n')
    else:
        (case_dir / 'report.json').write_text(json.dumps(row, indent=2) + '\n')
    row['cleanup_confirmed'] = facts.cleanup_confirmed
    brief = {k: row.get(k) for k in ('status', 'infrastructure_failure', 'result_sha256', 'cleanup_confirmed')}
    brief['error'] = str(row.get('error'))[:300] if row.get('error') else None
    brief['infrastructure_class'] = bool(row.get('infrastructure_failure')
                                         or row.get('status') in ('infrastructure_error', 'infrastructure_failure'))
    return {'ok': True, 'row': brief, 'row_file': str(case_dir / ('result.json' if task == 'D12.2' else 'report.json'))}


# --------------------------------------------------------------------------- d12_judge
ROW_FILES = ('report.json', 'result.json', 'frozen_result.json', 'provisioning.json', 'program_execution.json',
             'private_cost.json', 'private_timings.json', 'private_target.json', 'private_field_snapshot.json',
             'private_target_diagnostics.json', 'infrastructure_failure.json', 'cleanup.json')


def _copy_case(src, dest):
    """The old-layout files of one recorded case (no links, regular files only)."""
    for name in ROW_FILES:
        p = src / name
        if p.is_file() and not p.is_symlink():
            shutil.copyfile(p, dest / name)
    s = src / 'session'
    if s.is_dir() and not s.is_symlink():
        (dest / 'session').mkdir(exist_ok=True)
        for p in s.iterdir():
            if p.is_file() and not p.is_symlink():
                shutil.copyfile(p, dest / 'session' / p.name)


def _attempts(cases_dir, index):
    """Recorded attempts of case ``index`` in order: ``case_<i>.infrastructure-<k>`` (k ascending), then ``case_<i>``."""
    failed = []
    for p in cases_dir.iterdir():
        prefix = f'case_{index}.infrastructure-'
        if p.name.startswith(prefix) and p.name[len(prefix):].isdigit() and p.is_dir() and not p.is_symlink():
            failed.append((int(p.name[len(prefix):]), p))
    final = cases_dir / f'case_{index}'
    return [p for _, p in sorted(failed)] + ([final] if final.is_dir() and not final.is_symlink() else [])


def d12_judge(root, req):
    import asyncio
    from caesrbench.harbor.c4_contract import UnitError
    from caesrbench.harbor.c4_development import evaluate
    from caesrbench.harbor.c4_judge import local_judge
    task = req['task_id']
    entry.static_config(root, task)
    work = _abs(req['work_dir'], 'work_dir')
    work.mkdir(parents=False, exist_ok=False)
    cases_dir = _abs(req['cases_dir'], 'cases_dir')
    program_dir = _abs(req['program_dir'], 'program_dir')
    artifact = json.loads((program_dir / 'artifact.json').read_text())
    if req.get('program_sha256') is not None and artifact['binding'].get('sha256') != req['program_sha256']:
        raise ValueError('frozen program binding differs from the freeze receipt')
    if not Path(artifact['path']).resolve().is_relative_to(program_dir.resolve()):
        raise ValueError('frozen program path outside program_dir')
    spec, cases, cases_sha = entry.published(root, task, req.get('case_table'))
    index = {c['id']: i for i, c in enumerate(cases)}
    queues = {i: _attempts(cases_dir, i) for i in range(len(cases))}
    served = []

    class Provider:
        """Units of the recorded cases: release() returns the recorded cleanup of the last attempt."""
        clean = False

        async def acquire(self, role, *, purpose):
            return dict(role=role, purpose=purpose)

        async def release(self, unit):
            return Provider.clean

    class RecordedOps:
        """``ops.run_case`` that returns the recorded attempt instead of running Pods."""
        task_id = task

        async def run_case(self, units, spec_, program, parameters, destination, *, seconds, case_id, **_):
            i = index[case_id]
            if not queues[i]:
                Provider.clean = True
                raise UnitError(f'no recorded attempt left for case {i}')
            src = queues[i].pop(0)
            _copy_case(src, Path(destination))
            row = json.loads((src / ('result.json' if task == 'D12.2' else 'report.json')).read_text())
            cleanup = json.loads((src / 'cleanup.json').read_text())
            Provider.clean = cleanup.get('cleanup_confirmed') is True
            served.append(dict(case=i, attempt=src.name, status=row.get('status')))
            return row

    dev = work / 'development'
    dev.mkdir()
    result = asyncio.run(evaluate(spec, cases, artifact, work / 'evaluation', development_dir=dev,
                                  ops=RecordedOps(), provider=Provider(), judge_fn=local_judge))
    judgment = (result.get('evaluation') or {}).get('judgment') or {}
    report = dict(task_id=task, status=result['status'], score=result['score'], error=result.get('error'),
                  evaluation=result.get('evaluation'), inputs=spec.receipt(), private_cases_sha256=cases_sha,
                  program=artifact, attempts_served=served)
    (work / 'report.json').write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + '\n')
    (work / 'report.json').chmod(0o600)
    rows = (result.get('evaluation') or {}).get('cases') or []
    return {'ok': result['status'] == 'completed', 'status': result['status'], 'score': result['score'],
            'error': None if result.get('error') is None else str(result['error'])[:1000],
            'cases': [{'case_id': c.get('case_id'), 'status': c.get('status'), 'score': c.get('score')}
                      for c in judgment.get('cases') or []],
            'executions': [{'status': r.get('status'), 'attempts': len(r.get('infrastructure_attempts') or []) + 1}
                           for r in rows],
            'attempts_served': served, 'report': str(work / 'report.json'),
            'metric_version': judgment.get('metric_version'),
            'judgment_sha256': hashlib.sha256(json.dumps(judgment, sort_keys=True).encode()).hexdigest(),
            'program_sha256': artifact['binding'].get('sha256')}


COMMANDS = {'d12_freeze': d12_freeze, 'd12_case_prepare': d12_case_prepare, 'd12_case_row': d12_case_row,
            'd12_judge': d12_judge}
