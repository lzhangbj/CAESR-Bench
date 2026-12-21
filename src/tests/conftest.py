"""Shared test setup: unit tests must not be able to reach the real cluster.

Two independent guards for the whole test session, so that a test whose fake is missing can
never list or delete objects on a real cluster:

* ``CAESRBENCH_AGENTPOD_NO_CLUSTER`` holds the real ``kubectl``'s path; ``caesrbench.agentpod.
  kube.Kube.run`` refuses to run that executable (also when it is given as an absolute path);
* a ``kubectl`` stub that fails is put first on ``PATH``, so code (or a subprocess) that calls
  ``kubectl`` some other way fails too.

Tests that inject a fake ``Kube`` or pass an explicit fake ``kubectl`` path are unaffected. A
deliberate cluster test opts out with ``CAESRBENCH_TESTS_ALLOW_CLUSTER=1`` in the environment
of the pytest process.
"""
import os
import shutil
import stat
import tempfile

import pytest

_STUB = """#!/bin/sh
echo "kubectl is blocked in unit tests (src/tests/conftest.py)" >&2
exit 97
"""


@pytest.fixture(scope="session", autouse=True)
def _no_real_cluster():
    if os.environ.get("CAESRBENCH_TESTS_ALLOW_CLUSTER") == "1":
        yield
        return
    old_path, old_flag = os.environ.get("PATH", ""), os.environ.get("CAESRBENCH_AGENTPOD_NO_CLUSTER")
    real = shutil.which("kubectl")
    real = os.path.realpath(real) if real else ""
    with tempfile.TemporaryDirectory(prefix="wb-no-kubectl-") as d:
        stub = os.path.join(d, "kubectl")
        with open(stub, "w") as fh:
            fh.write(_STUB)
        os.chmod(stub, stat.S_IRWXU)
        os.environ["PATH"] = d + os.pathsep + old_path
        if real:
            os.environ["CAESRBENCH_AGENTPOD_NO_CLUSTER"] = real
        try:
            yield
        finally:
            os.environ["PATH"] = old_path
            if old_flag is None:
                os.environ.pop("CAESRBENCH_AGENTPOD_NO_CLUSTER", None)
            else:
                os.environ["CAESRBENCH_AGENTPOD_NO_CLUSTER"] = old_flag


# Tests listed in public_release_skips.tsv need the Kubernetes backend, files or optional packages
# that are not part of the public release; they are skipped with the reason given there.
def _public_release_skips():
    out = {}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public_release_skips.tsv")
    with open(path, encoding="utf-8") as fh:
        for line in fh.read().splitlines():
            if line and not line.startswith("#"):
                test_id, _, reason = line.partition("\t")
                out[test_id] = reason
    return out


def pytest_collection_modifyitems(config, items):
    skips = _public_release_skips()
    for item in items:
        reason = skips.get(item.nodeid.rsplit("src/tests/", 1)[-1])
        if reason:
            item.add_marker(pytest.mark.skip(reason="not runnable in the public release: " + reason))
