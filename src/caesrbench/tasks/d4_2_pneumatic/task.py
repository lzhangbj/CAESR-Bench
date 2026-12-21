"""Registry adapter for the current three-stage pneumatic cluster workflow."""
import asyncio
from pathlib import Path

from . import PROFILE
from .package import DEFAULT_CANDIDATE, DEFAULT_RUNTIME, validate


class PneumaticTask:
    task_id = 'D4.2'
    profile = PROFILE
    benchmark_eligible = False

    def __init__(self, case_dir=None):
        self.case_dir = Path(case_dir) if case_dir else DEFAULT_CANDIDATE
        if case_dir is not None:
            validate(self.case_dir)

    def inspect(self):
        from caesrbench.tasks.d4_common.current import inspect
        return inspect(self.task_id,self.case_dir)

    def check(self):
        from caesrbench.tasks.d4_common.current import check
        return check(self.task_id,self.case_dir)

    def prepare(self, output, *, source=DEFAULT_CANDIDATE):
        from .package import prepare
        result = prepare(output, source=source)
        self.case_dir = Path(output)
        return result

    def evaluate(self, submission, *, output, runtime=DEFAULT_RUNTIME):
        from caesrbench.tasks.c2_visual.session import evaluate
        validate(self.case_dir)
        from .evaluate import finalize_result
        return finalize_result(asyncio.run(evaluate(self.case_dir, runtime, submission, output)),
                               self.case_dir, output)
