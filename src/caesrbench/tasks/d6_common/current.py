"""Registry adapter to the existing, receipt-gated D6 maintenance dispatcher."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
PROFILE = 'd6-maintenance-v1'

class D6Task:
    profile = PROFILE
    benchmark_eligible = False

    def __init__(self, task_id, case_dir=None):
        from .profiles import PROFILES
        if task_id not in PROFILES:
            raise ValueError('Unknown D6 task')
        self.task_id = task_id
        self.case_dir = Path(case_dir).resolve() if case_dir else None

    def inspect(self):
        from caesrbench.tasks.c2_maintenance import inspect
        return inspect(self.task_id)

    def _dispatch(self, action, *args):
        from caesrbench.tasks.c2_common.release import selected
        try:
            row = selected(self.task_id, ROOT/'doc/release/task_spec/D6_CURRENT.json')
        except ValueError as exc:
            raise ValueError('Full execution admission unavailable; metric-only evidence does not authorize execution') from exc
        if row is None:
            raise ValueError('Full execution admission unavailable; metric-only evidence does not authorize execution')
        if self.case_dir:
            if self.case_dir != Path(row['package']).resolve():
                raise ValueError('Explicit case directory differs from the selected admitted package')
            args=('--candidate',str(self.case_dir),*args)
        result = subprocess.run([sys.executable, str(ROOT/'scripts/d6_common/manage.py'), action,
                                 self.task_id, *map(str,args)], cwd=ROOT, check=True,
                                capture_output=True, text=True)
        return dict(task_id=self.task_id, action=action, stdout=result.stdout,
                    benchmark_eligible=False, qualification_inherited=False)

    def check(self):
        return self._dispatch('check')

    def evaluate(self, submission, *, output):
        # Release and self-contained submission are sufficient; no pilot state.
        return self._dispatch('evaluate', '--submission', Path(submission).resolve(),
                              '--out', Path(output).resolve())
