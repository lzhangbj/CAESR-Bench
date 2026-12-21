"""Defects found by the C3/C4 evaluation smoke on a real Docker engine (no Docker needed here)."""
from __future__ import annotations

import sys
import types

from caesrbench.agentpod.tasks import c4_d12_eval

# the cluster-only queue module, named at run time (it is not part of the public tree)
BORROW = c4_d12_eval.__name__.rsplit('.', 2)[0] + '.' + 'borrow'


def test_controller_dependencies_cover_the_c3_host_imports():
    """The C3 evaluation freezes submissions on the controller (c3_policy_eval / evaluate_c3_replay), with
    modules that import numpy: numpy is a declared controller dependency, scipy is not needed there."""
    import subprocess
    import tomllib
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2]
    deps = tomllib.loads((repo / 'pyproject.toml').read_text())['project']['dependencies']
    assert any(d.split('>')[0].split('=')[0].split('<')[0].strip() == 'numpy' for d in deps)
    code = ("import sys; sys.modules['scipy'] = None\n"
            "import caesrbench.agentpod.tasks.c3_policy_eval, caesrbench.agentpod.evaluate_c3_replay\n"
            "from caesrbench.tasks.c3_common.policy_runner import validate_manifest, aggregate\n"
            "from caesrbench.tasks.c3_common.d8_submission import Submission\n")
    r = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, cwd=repo,
                       env={**__import__('os').environ, 'PYTHONPATH': str(repo / 'src')})
    assert r.returncode == 0, r.stderr[-2000:]


def test_d12_case_queue_group_without_scheduler(monkeypatch):
    """Docker (no scheduler): no queue group and no import of the cluster-only borrow module."""
    monkeypatch.setitem(sys.modules, BORROW, None)   # not in the public tree
    assert c4_d12_eval.case_queue_group(types.SimpleNamespace(has_scheduler=False)) is None


def test_c4_targets_declare_their_port():
    """The D11 and D12 target Pods are reached on PORT; under Docker a Pod gets its own network (and so an
    IP) only when a container declares ports, so both start_offline_pod calls must pass ports=[PORT]."""
    import ast
    import inspect
    from caesrbench.agentpod.tasks import c4_target, c4_target_d12
    for mod in (c4_target, c4_target_d12):
        calls = [n for n in ast.walk(ast.parse(inspect.getsource(mod)))
                 if isinstance(n, ast.Call) and getattr(n.func, 'id', None) == 'start_offline_pod']
        assert calls, mod.__name__
        for call in calls:
            ports = [k.value for k in call.keywords if k.arg == 'ports']
            assert ports and ast.unparse(ports[0]) == '[PORT]', mod.__name__


def test_c3_replay_modules_import():
    """dt8 E1: the D8 offline replay imports harbor.c3_native_replay -> harbor.c3_pair_run, which imports the
    paired allocation module at load time (in the public tree a slim module with the same names)."""
    import subprocess
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2]
    pkg = c4_d12_eval.__name__.split('.')[0]
    code = (f"import {pkg}.harbor.c3_native_replay as r, {pkg}.harbor.c3_pair_run as p\n"
            f"import {pkg}.harbor.c3_native_d81, {pkg}.harbor.c3_native_d91, {pkg}.harbor.c3_native_policy\n"
            "assert isinstance(p.REMOTE_RUN, str) and p.PRIVATE.startswith('/')\n")
    r = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, cwd=repo,
                       env={**__import__('os').environ, 'PYTHONPATH': str(repo / 'src')})
    assert r.returncode == 0, r.stderr[-2000:]


def test_d12_case_queue_group_with_scheduler(monkeypatch):
    fake = types.ModuleType(BORROW)
    fake.QueueGroup = lambda: 'group'
    monkeypatch.setitem(sys.modules, BORROW, fake)
    assert c4_d12_eval.case_queue_group(types.SimpleNamespace(has_scheduler=True)) == 'group'
