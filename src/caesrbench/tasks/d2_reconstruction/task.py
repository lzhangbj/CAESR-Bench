"""Current direct-scene joint reconstruction dispatch."""
from pathlib import Path
from caesrbench.runtime.d2_reconstruction_stages import profile_id


class ReconstructionTask:
    def __init__(self, task_id, case_dir=None):
        self.task_id = task_id
        self.profile = profile_id(task_id)
        self.case_dir = Path(case_dir) if case_dir is not None else None
        self.benchmark_eligible = False

    def prepare(self, output, *, source=None, resolution=None, variant=0, mode='current', **kwargs):
        if mode=='current':
            if resolution is not None or variant or any(v is not None for k,v in kwargs.items() if k!='renderer'):
                raise ValueError('Current curated preparation preserves acquisition; use an explicit fixture/engineering mode for experiments')
            if kwargs.get('renderer','blender-cycles-v1')!='blender-cycles-v1':
                raise ValueError('Current curated cases require Blender CUDA')
            from .current_cases import prepare_case
            result=prepare_case(self.task_id,output,source=source)
        elif self.task_id in ('D2.1', 'D2.2'):
            from .synthetic import prepare_case
            if source is not None:
                raise ValueError('Synthetic task does not accept a source case')
            result = prepare_case(output, task_id=self.task_id, resolution=resolution or (256 if mode=='engineering' else 64), variant=variant, mode=mode, **kwargs)
        else:
            raise ValueError('Real current tasks require curated preparation; use real.prepare_real_case explicitly for source curation')
        self.case_dir = Path(output)
        return result

    def evaluate(self, capture):
        if self.case_dir is None:
            raise ValueError('Case directory required')
        from .evaluation import evaluate, InvalidSubmissionError
        from caesrbench.domains.animation_capture import parse_json
        contract = parse_json((self.case_dir / 'public/scene_contract.json').read_bytes())
        if contract['task_id'] != self.task_id:
            raise ValueError('Case task mismatch')
        try:
            return evaluate(capture, self.case_dir)
        except InvalidSubmissionError as error:
            return {'version': 'd2-joint-reconstruction-v1', 'task_id': self.task_id,
                    'status': 'invalid_submission', 'overall_score': 0., 'reason': str(error),
                    'qualified': False, 'official_run_qualified': False}
