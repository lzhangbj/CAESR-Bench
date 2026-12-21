"""D9 (policy program) development phase for the agent-in-Pod harness.

The D8 structure (:mod:`caesrbench.agentpod.tasks.d8`): the agent Pod talks to one standing
simulator Pod through the public SDK; ``caesrbench-submit`` validates (the session continues,
the last accepted submission is evaluated); ``caesrbench-finish`` ends the session. D9 changes:

* :class:`PolicyC3Task` -- the development simulator starts on ``dev_1`` (the agent switches
  among the three development cases with the public ``reset(case=...)``); the server and the
  front end get the run's ``feedback_config`` (``/public/feedback.json``, which must equal the
  contract's ``feedback_defaults``), and the server gets the explicit startup spec with
  ``representative_case='dev_1'``. That spec is what ``startup_contract.configure_startup``
  fills in by default for D9 anyway; it is passed explicitly, as the old Harbor launcher did
  (``harbor/c3_pair_run.py:230-233``), so the service request records it.
* :class:`PolicySimCompanion` -- ``validate(path)`` runs the original static D9 validation
  (``D9PolicyAdapter.validate_submission``: ``validate_manifest`` -> ``freeze_tree`` into a
  scratch directory -> ``verify_frozen_tree(require_identity=True)``, all with the explicit
  contract context of this run) inside the simulator Pod with the service Python. Nothing of
  the submission is executed. When the run accepts it and the entry of ``submission.json``
  ``command`` is not Python, the message says that the entry was not syntax-checked
  (:func:`entry_note`; the submit-time syntax gate checks only the ``.py`` files).
"""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from caesrbench.agentpod import sim_pod
from caesrbench.agentpod.sim_companion import SimCompanion
from caesrbench.agentpod.tasks_c3 import C3Task

CONTRACT_FILE = sim_pod.PRIVATE + '/d9/contract.json'
SCRATCH_DIR = sim_pod.PRIVATE + '/tmp'

# Runs in the simulator Pod with the service Python and environment (argv: profile, submission
# directory, contract file, scratch directory). One ``WB_VALIDATE=`` JSON line. Rejections are
# the exception types the original adapter turns into a rejection (d9_adapter.py:96-106); any
# other error is a validator failure (``ok: null``), not a verdict.
# The prepared D9 r2 simulator sources predate the ``context=`` keyword of ``freeze_tree`` /
# ``verify_frozen_tree`` (their ``artifact_identity`` resolves the contract from the task module).
# There the explicit contract is bound the way the repository's ``artifact_identity`` does it
# with a context: ``identity``/``validate`` of that module are replaced, for this process only,
# by the explicit-context versions; ``wave1_lifecycle`` imports them at call time.
VALIDATE_POLICY = r'''import inspect,json,sys,tempfile
from pathlib import Path
from caesrbench.tasks.c3_common import artifact_identity
from caesrbench.tasks.c3_common.effective_contract import ExplicitContractContext
from caesrbench.tasks.c3_common.policy_runner import validate_manifest
from caesrbench.tasks.c3_common.wave1_lifecycle import freeze_tree, verify_frozen_tree
profile, sub, contract, scratch = sys.argv[1:5]
try:
    ctx = ExplicitContractContext.from_dict(json.loads(Path(contract).read_text()))
    explicit = ctx.resolve(profile)
    native = 'context' in inspect.signature(freeze_tree).parameters
    if native:
        kw = {'context': ctx}
    else:
        kw = {}
        def identity(p):
            c = ctx.resolve(p)
            return dict(protocol_version=c.protocol_version, contract_sha256=c.digest)
        def validate(receipt, p):
            expected = identity(p)
            if any(receipt.get(k) != v for k, v in expected.items()):
                raise ValueError('Frozen artifact contract does not match the evaluator')
        artifact_identity.identity, artifact_identity.validate = identity, validate
except Exception as e:
    print('WB_VALIDATE='+json.dumps({'ok':None,'error':('contract: '+type(e).__name__+': '+str(e))[:500]}))
    sys.exit(0)
try:
    validate_manifest(sub, profile)
    with tempfile.TemporaryDirectory(prefix='d9-validate-', dir=scratch) as t:
        frozen = Path(t)/'frozen'
        receipt = freeze_tree(sub, frozen, profile=profile, **kw)
        verify_frozen_tree(frozen, profile, require_identity=True, **kw)
    if (receipt.get('contract_sha256'), receipt.get('protocol_version')) != (explicit.digest, explicit.protocol_version):
        raise RuntimeError('receipt identity differs from the explicit contract')
    print('WB_VALIDATE='+json.dumps({'ok':True,'files':len(receipt['files']),'bytes':receipt['total_bytes'],
                                     'receipt_sha256':receipt['sha256'],'context_keyword':native}))
except (ValueError, OSError, UnicodeError) as e:
    print('WB_VALIDATE='+json.dumps({'ok':False,'reason':str(e)[:500] or type(e).__name__}))
except Exception as e:
    print('WB_VALIDATE='+json.dumps({'ok':None,'error':(type(e).__name__+': '+str(e))[:500]}))
'''


@dataclass
class PolicyC3Task(C3Task):
    """:class:`C3Task` for D9.1-D9.5: development case ``dev_1`` and the run's feedback switches."""
    case_id: str = 'dev_1'

    @property
    def package(self) -> Path:
        """The prepared D9 r2 packages keep the task package at ``package/package`` (D8: ``task/package``)."""
        d8_layout = Path(self.prepared) / 'task/package'
        return d8_layout if d8_layout.is_dir() else Path(self.prepared) / 'package/package'

    def feedback_config(self) -> dict:
        """``/public/feedback.json`` (read as data); it must equal the contract's ``feedback_defaults``."""
        path = self.public_dir / 'feedback.json'
        value = json.loads(path.read_text())
        defaults = self.context()['effective_contract'].get('feedback_defaults')
        if not isinstance(value, dict) or value != defaults:
            raise ValueError(f'{self.task_id}: {path} {value!r} differs from the contract feedback_defaults '
                             f'{defaults!r}; the agent text and the simulator filter would disagree')
        return dict(value)

    def startup(self, ctx: dict) -> dict:
        from caesrbench.tasks.c3_common.startup_contract import startup_spec
        value = startup_spec(ctx['profile'], self.task_id).to_dict()
        value['representative_case'] = self.case_id
        return value

    def server_config(self, ctx: dict, bridge: dict, **kw) -> dict:
        kw.setdefault('feedback_config', self.feedback_config())
        kw.setdefault('startup', self.startup(ctx))
        return super().server_config(ctx, bridge, **kw)

    def front_config(self, ctx: dict, **kw) -> dict:
        kw.setdefault('feedback_config', self.feedback_config())
        return super().front_config(ctx, **kw)


PYTHON_NAMES = ('python', 'python3')
ENTRY_META_MAX = 1 << 20      # submission.json larger than this is not read for the note


def entry_note(local_dir: Path) -> str:
    """``'; entry <last item of command> is not a Python file and was not syntax-checked'`` when the
    ``command`` of the host copy's ``submission.json`` (parsed as data, nothing of the submission is
    run) does not start a Python interpreter (file name of the first item not ``python``/``python3``)
    on a ``.py`` file (last item); ``''`` for a Python entry or when ``command`` cannot be read."""
    meta = Path(local_dir) / 'submission.json'
    try:
        st = os.lstat(meta)
        if not stat.S_ISREG(st.st_mode) or st.st_size > ENTRY_META_MAX:
            return ''
        command = json.loads(meta.read_bytes()).get('command')
    except (OSError, ValueError, AttributeError):
        return ''
    if not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command):
        return ''
    if command[0].rsplit('/', 1)[-1] in PYTHON_NAMES and command[-1].endswith('.py'):
        return ''
    entry = ' '.join(command[-1].split())[:200]
    return f'; entry {entry} is not a Python file and was not syntax-checked'


def validate_policy(sim, local_dir: Path, ctx: dict, n: int) -> tuple[bool, str]:
    """Upload the host copy of the submission into the simulator Pod and run :data:`VALIDATE_POLICY`."""
    dest = f'{sim_pod.PRIVATE}/submissions/{int(n):02d}'
    sim.upload_tree(Path(local_dir), dest, timeout=300)
    sim.put_private(CONTRACT_FILE, json.dumps(ctx['effective_contract'], sort_keys=True).encode())
    profile = ctx['profile']
    out = sim.exec(['env', *(f'{k}={v}' for k, v in sim_pod.service_env().items()),
                    *sim_pod.python_argv('-c', VALIDATE_POLICY, profile, dest, CONTRACT_FILE, SCRATCH_DIR)],
                   timeout=300)
    for line in out.stdout.decode(errors='replace').splitlines():
        if line.startswith('WB_VALIDATE='):
            value = json.loads(line[len('WB_VALIDATE='):])
            if value.get('ok') is True:
                return True, (f'{profile}: policy submission accepted ({value["files"]} files, '
                              f'{value["bytes"]} bytes)' + entry_note(local_dir))
            if value.get('ok') is False:
                return False, value.get('reason') or 'rejected'
            raise RuntimeError('policy validator failed: ' + str(value.get('error')))
    raise RuntimeError('validator produced no verdict: ' + out.stderr.decode(errors='replace')[-800:])


class PolicySimCompanion(SimCompanion):
    """:class:`SimCompanion` whose ``validate`` is the original static D9 policy validation."""

    def validate(self, path) -> tuple[bool, str]:
        n = self.validations
        self.validations += 1
        return validate_policy(self.sim, Path(path), self.ctx, n)
