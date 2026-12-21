import json
import os
from pathlib import Path
import subprocess
import sys

from caesrbench.runtime.d1_5_evaluation import phase_runtime
from caesrbench.tasks.d1_5_street.qualification import fingerprint


def test_isolated_score_runtime_has_complete_fingerprint_dependencies(tmp_path):
    case = tmp_path / 'case'
    private = case / 'private'
    private.mkdir(parents=True)
    (private / 'reference.json').write_text(json.dumps({'cameras': {'inputs': [], 'hidden': []}}))
    (private / 'reference.npz').write_bytes(b'opaque-reference-for-fingerprint')
    expected = fingerprint(case)
    runtime = tmp_path / 'runtime'
    for name, data in phase_runtime('score').items():
        path = runtime / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # A fresh interpreter prevents already-imported host modules from hiding a
    # missing transported dependency. Compare the actual fingerprint, not a list.
    result = subprocess.run(
        [sys.executable, '-c',
         'import sys;from caesrbench.tasks.d1_5_street.qualification import fingerprint;print(fingerprint(sys.argv[1]))',
         str(case)], cwd=tmp_path, check=True, text=True, capture_output=True,
        env={**os.environ, 'PYTHONPATH': str(runtime), 'PYTHONDONTWRITEBYTECODE': '1'})
    assert result.stdout.strip() == expected
