"""Current D3 dispatch. Legacy fixtures cannot be promoted to new cases."""
from pathlib import Path
from .contract import current_profile,read_json,validate_contract


class ConstructionTask:
    def __init__(self,task_id,case_dir=None):
        self.task_id=task_id;self.profile=current_profile(task_id)
        self.case_dir=Path(case_dir) if case_dir else None
        self.benchmark_eligible=False
        if self.case_dir is not None and (self.case_dir/'public/scene_contract.json').is_file():
            spec=validate_contract(read_json(self.case_dir/'public/scene_contract.json'))
            if spec['task_id']!=self.task_id:raise ValueError('Case task mismatch')
            if spec['profile'] != current_profile(task_id):raise ValueError('Retired D3 case profile')
            self.profile=spec['profile']

    def prepare(self,output,*,source=None,variant=0):
        if source is None:
            raise ValueError('D3 construction requires a curated source case; legacy fixtures cannot prepare the new design')
        import shutil
        source=Path(source);target=Path(output)
        if target.exists():raise ValueError('Case destination already exists')
        spec=validate_contract(read_json(source/'public/scene_contract.json'))
        if spec['task_id']!=self.task_id:raise ValueError('Source case task mismatch')
        if spec['profile']!=current_profile(self.task_id):raise ValueError('Retired D3 source case profile')
        if not (source/'private').is_dir():raise ValueError('Curated case needs private reference')
        from .readiness import tree_manifest
        tree_manifest(source)
        shutil.copytree(source,target)
        # Qualification bindings are location-independent, but the destination
        # remains a candidate until its current source/evidence is checked.
        self.case_dir=target
        self.profile=spec['profile']
        return dict(task_id=self.task_id,case_dir=str(target),benchmark_eligible=False)

    def evaluate(self,capture,*,visual_review=None):
        if self.case_dir is None:raise ValueError('Case directory required')
        from .evaluation import evaluate
        spec=validate_contract(read_json(self.case_dir/'public/scene_contract.json'))
        if spec['task_id']!=self.task_id:raise ValueError('Case task mismatch')
        from .dress import is_dress
        if is_dress(spec):
            from .judging import evaluate_diagnostics
            if visual_review is not None: raise ValueError('Dress reconstruction uses numeric geometry/RGB judging')
            return evaluate_diagnostics(capture, self.case_dir/'private/reference_capture', contract=spec,
                task_policy={'evaluation_schedule': read_json(self.case_dir/'public/evaluation_schedule.json')})
        from .landscape_policy import is_landscape
        if is_landscape(spec):
            from .landscape_metrics import evaluate_landscape
            return evaluate_landscape(capture, contract=spec, task_policy={
                'evaluation_schedule': read_json(self.case_dir/'public/evaluation_schedule.json'),
                'visual_review': visual_review,
            })
        from .horse_contract import is_horse
        if is_horse(spec):
            from .horse_metrics import evaluate as evaluate_horse
            return evaluate_horse(capture,self.case_dir/'private/reference_capture',spec)
        from .judging import evaluate_diagnostics
        from .workshop_interior import task_policy, is_interior
        policy = task_policy(spec) if is_interior(spec) else {'evaluation_schedule': read_json(self.case_dir/'public/evaluation_schedule.json')}
        return evaluate_diagnostics(capture, self.case_dir/'private/reference_capture', contract=spec, task_policy=policy, visual_review=visual_review)
