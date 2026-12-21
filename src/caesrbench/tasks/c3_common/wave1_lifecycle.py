"""Pieces shared by the wave-1 offline (D8) and policy (D9) Pod lifecycles.

`freeze_tree` copies an agent artifact byte for byte into a fresh controller-side directory with the
same safety rules as the D9.0 freeze (regular files and directories only, bounded, hashed receipt);
`case_result` and `public_trial_feedback` translate the trusted outer controller's case report
(`wave1_policy_outer`) into the per-case result shape of `policy_runner.run_case` and into the
public feedback a developing agent may see.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
from caesrbench.runtime.artifact_transport import safe_name

from . import wave1_profiles

from .submission_limits import POLICY_BYTES as MAX_BYTES, POLICY_FILE_BYTES as MAX_FILE_BYTES, POLICY_ENTRIES as MAX_ENTRIES


def error_record(exc):
    chain, seen = [], set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append({'error_type': type(current).__name__, 'message': str(current) or type(current).__name__})
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return {'error_type': type(exc).__name__, 'error': type(exc).__name__ + ': ' + (str(exc) or type(exc).__name__),
            'exception_chain': chain}


def freeze_tree(source, destination, *, profile=None, context=None):
    """Copy a submission tree into a fresh destination: regular files and directories only (no links, hardlinks
    or special files), bounded in bytes and entries; files become read-only. Writes freeze_receipt.json with
    per-file sha256 and a digest of the whole receipt, and returns that receipt."""
    if context is not None and profile is None:
        raise ValueError('Explicit contract context requires its exact profile')
    source, destination = Path(source), Path(destination)
    if source.is_symlink() or not source.is_dir():
        raise ValueError('Submission root must be a real directory')
    if destination.exists() or source.resolve() in destination.resolve().parents:
        raise ValueError('Fresh freeze destination outside the source is required')
    files, total, entries = [], 0, 0
    destination.mkdir(parents=True)
    for root, directories, names in os.walk(source, followlinks=False):
        for name in sorted(directories + names):
            original = Path(root) / name
            rel = safe_name(original.relative_to(source).as_posix())
            if rel == 'freeze_receipt.json':
                raise ValueError('Reserved receipt path in submission')
            info = original.lstat()
            entries += 1
            if entries > MAX_ENTRIES:
                raise ValueError('Too many submission entries')
            if stat.S_ISLNK(info.st_mode) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)) or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
                raise ValueError('Submission contains a link or special file: ' + rel)
            target = destination / rel
            if stat.S_ISDIR(info.st_mode):
                target.mkdir(exist_ok=True)
                continue
            if info.st_size > MAX_FILE_BYTES or total + info.st_size > MAX_BYTES:
                raise ValueError('Submission exceeds the byte limit')
            fd = os.open(original, os.O_RDONLY | os.O_NOFOLLOW)
            digest, count = hashlib.sha256(), 0
            with os.fdopen(fd, 'rb') as src, target.open('xb') as dst:
                actual = os.fstat(src.fileno())
                if not stat.S_ISREG(actual.st_mode) or (actual.st_dev, actual.st_ino, actual.st_nlink) != (info.st_dev, info.st_ino, 1):
                    raise ValueError('Submission changed during freeze')
                while chunk := src.read(1024 ** 2):
                    count += len(chunk)
                    if count > MAX_FILE_BYTES or total + count > MAX_BYTES:
                        raise ValueError('Submission grew beyond the byte limit')
                    digest.update(chunk)
                    dst.write(chunk)
            total += count
            target.chmod(0o555 if info.st_mode & 0o111 else 0o444)
            files.append({'path': rel, 'bytes': count, 'sha256': digest.hexdigest(), 'executable': bool(info.st_mode & 0o111)})
    receipt = {'schema': 'c3-wave1-freeze-v1', 'files': sorted(files, key=lambda f: f['path']), 'total_bytes': total}
    if profile is not None:
        from .artifact_identity import identity
        receipt.update(profile=profile, **(identity(profile) if context is None else identity(profile, context=context)))
    receipt['sha256'] = hashlib.sha256(json.dumps(receipt, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    (destination / 'freeze_receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    (destination / 'freeze_receipt.json').chmod(0o444)
    return receipt


def verify_frozen_tree(directory, profile=None, *, require_identity=False, context=None):
    """Recheck the accepted bytes before evaluation or staging, without executing code.

    Legacy receipts can still be inspected, but a current final evaluation must
    require the contract identity written by its acceptance path.
    """
    if context is not None and profile is None:
        raise ValueError('Explicit contract context requires its exact profile')
    directory = Path(directory)
    receipt_path = directory / 'freeze_receipt.json'
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('Frozen root must be a real directory')
    if receipt_path.is_symlink() or not receipt_path.is_file() or receipt_path.stat().st_size > 16 * 1024**2:
        raise ValueError('Invalid frozen receipt')
    receipt = json.loads(receipt_path.read_text())
    if not isinstance(receipt, dict) or receipt.get('schema') != 'c3-wave1-freeze-v1':
        raise ValueError('Invalid frozen receipt schema')
    body = {k: v for k, v in receipt.items() if k != 'sha256'}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    if receipt.get('sha256') != digest:
        raise ValueError('Frozen receipt digest mismatch')
    if require_identity and not all(k in receipt for k in ('profile', 'protocol_version', 'contract_sha256')):
        raise ValueError('Frozen artifact contract identity required')
    if profile is not None:
        if 'profile' in receipt and receipt['profile'] != profile:
            raise ValueError('Frozen artifact profile mismatch')
        from .artifact_identity import validate
        validate(receipt, profile) if context is None else validate(receipt, profile, context=context)
    files, total, entries = [], 0, 0
    for root, directories, names in os.walk(directory, followlinks=False):
        for name in sorted(directories + names):
            path = Path(root) / name
            rel = safe_name(path.relative_to(directory).as_posix())
            info = path.lstat()
            if rel == 'freeze_receipt.json':
                if info.st_nlink != 1:
                    raise ValueError('Linked frozen receipt')
                continue
            entries += 1
            if entries > MAX_ENTRIES:
                raise ValueError('Too many frozen entries')
            if stat.S_ISLNK(info.st_mode) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise ValueError('Frozen tree contains a link or special file')
            if stat.S_ISDIR(info.st_mode):
                continue
            if info.st_nlink != 1 or info.st_size > MAX_FILE_BYTES or total + info.st_size > MAX_BYTES:
                raise ValueError('Invalid frozen file or byte limit')
            h, count = hashlib.sha256(), 0
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
                actual = os.fstat(stream.fileno())
                if (actual.st_dev, actual.st_ino, actual.st_nlink) != (info.st_dev, info.st_ino, 1):
                    raise ValueError('Frozen file changed during verification')
                while chunk := stream.read(1024**2):
                    count += len(chunk)
                    if count > MAX_FILE_BYTES or total + count > MAX_BYTES:
                        raise ValueError('Frozen file grew beyond byte limit')
                    h.update(chunk)
            total += count
            files.append(dict(path=rel, bytes=count, sha256=h.hexdigest(), executable=bool(info.st_mode & 0o111)))
    if receipt.get('files') != sorted(files, key=lambda f: f['path']) or receipt.get('total_bytes') != total:
        raise ValueError('Frozen artifact integrity mismatch')
    return receipt


def case_result(record, *, horizon=None):
    """Map a trusted case report (`wave1_policy_outer.run_case`) to the per-case result shape of
    `policy_runner.run_case`, so the task's `policy_eval.aggregate` applies unchanged."""
    terminal = record.get('terminal')
    if not isinstance(terminal, dict) or 'score' not in terminal:
        raise RuntimeError('policy case %r ended without a scored terminal (status %s)' % (record.get('case'), record.get('status')))
    fault = record.get('fault')
    out = dict(terminal)
    out.update(case=record['case'], ticks=int(terminal.get('control_ticks', terminal.get('tick', 0))),
               horizon=horizon if horizon is not None else wave1_profiles.POLICY_CASE_TICKS,
               termination_reason='protocol_fault' if fault else terminal.get('termination_reason'),
               protocol_fault=fault['message'] if fault else None, fault_kind=fault['kind'] if fault else None,
               policy_status=record.get('status'), callbacks=record.get('callbacks'), callback_seconds=record.get('callback_seconds'),
               initialization_s=record.get('initialization_s'), policy_s=record.get('elapsed_policy_s'), wall_s=record.get('wall_s'),
               policy_stderr_tail=(record.get('policy_stderr_tail') or '')[-2000:])
    return out


def public_trial_feedback(record):
    """What a developing agent sees after test_policy: the public terminal record of its trial and the
    protocol bookkeeping of its own policy process (no paths, deployment identities or private diagnostics)."""
    terminal = record.get('terminal') or {}
    policy = {k: record.get(k) for k in ('status', 'callbacks', 'initialization_s', 'elapsed_policy_s', 'callback_seconds', 'limits') if record.get(k) is not None}
    fault = record.get('fault')
    if fault:
        policy['fault'] = {k: fault.get(k) for k in ('kind', 'message', 'exit_code')}
        policy['fault']['stderr_tail'] = (fault.get('stderr') or '')[-4000:]
    if record.get('policy_stderr_tail'):
        policy['stderr_tail'] = record['policy_stderr_tail'][-4000:]
    return {'result': terminal, 'policy': policy,
            'note': 'development trial through the final policy runner; budgets consumed; not a final score'}
