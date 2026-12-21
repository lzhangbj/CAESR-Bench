"""Maintainer static reconstruction dispatch; no official agent evaluations."""
import importlib,json
from pathlib import Path
from caesrbench.runtime.d1_profiles import profile_id
MODULES={'D1.2':'d1_2_complex_object','D1.3':'d1_3_rigid_objects','D1.4':'d1_4_multi_human','D1.5':'d1_5_street'}
class StaticReconstructionTask:
    def __init__(self,task_id,case_dir=None):
        self.task_id=task_id;self.profile=profile_id(task_id);self.case_dir=Path(case_dir) if case_dir else None;self.benchmark_eligible=False
        if task_id=='D1.2' and self.case_dir is not None:
            from caesrbench.tasks.d1_2_complex_object.readiness import status
            self.benchmark_eligible=status(self.case_dir)['ready']
        elif task_id=='D1.4' and self.case_dir is not None:
            from caesrbench.tasks.d1_4_multi_human.readiness import status
            self.benchmark_eligible=status(self.case_dir)['ready']
    def prepare(self,source,output,**kwargs):
        suffix='.data'
        if self.task_id=='D1.3':
            suffix='.scannetpp'
            kwargs.setdefault('full_scene',True);kwargs.setdefault('input_count',16)
            kwargs.setdefault('hidden_count',4);kwargs.setdefault('per_object',1000)
        module=importlib.import_module('caesrbench.tasks.'+MODULES[self.task_id]+suffix)
        result=module.prepare_case(source,output,**kwargs)
        from caesrbench.runtime.d1_stages import install_interface
        install_interface(Path(output)/'public',self.task_id);self.case_dir=Path(output);return result
    def evaluate(self,capture,**kwargs):
        if self.case_dir is None:raise ValueError('Case required')
        if json.loads((self.case_dir/'private/reference.json').read_text())['task_id']!=self.task_id:raise ValueError('Case task mismatch')
        from caesrbench.tasks.d1_common.evaluation import evaluate
        return evaluate(capture,self.case_dir,**kwargs)
