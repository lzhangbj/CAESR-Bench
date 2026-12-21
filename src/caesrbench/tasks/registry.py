"""Current task-profile dispatch, explicitly excluding retained diagnostics.

Current D1/D2/D3 and the pneumatic D4.2 candidate are dispatched.
"""
from caesrbench.domains.scene_limits import PROFILE


def available_tasks():
    # A C2 distribution contains shared validators but does not install other
    # task families. Do not eagerly import their task rosters in that package.
    from pathlib import Path
    import json
    release = Path(__file__).resolve().parents[3]/'release.json'
    if release.is_file() and json.loads(release.read_text()).get('schema') == 'c2-release-1':
        return _d42_records() + _d4_records() + _d5_records() + _d6_records()
    return ({'task_id':'D1.1','profile':PROFILE,'pipeline':'three_stage_blender',
             'benchmark_eligible':False,'status':'qualification_candidate'},) + _d1_records() + _d2_records() + _d3_records() + _d42_records() + _d4_records() + _d5_records() + _d6_records()


def _d1_records():
    from caesrbench.runtime.d1_profiles import TASKS, profile_id
    return tuple(dict(task_id=t,profile=profile_id(t),pipeline='three_stage_blender',benchmark_eligible=False,status='engineering_implementation') for t in TASKS)


def _d2_records():
    from caesrbench.domains.reconstruction_capture import TASKS
    from caesrbench.runtime.d2_reconstruction_stages import profile_id
    return tuple({'task_id': task,
                  'profile': profile_id(task),
                  'pipeline': 'direct_scene_reconstruction', 'benchmark_eligible': False,
                  'status': 'engineering_implementation'} for task in TASKS)


def _d3_records():
    from caesrbench.tasks.d3_construction.contract import TASKS,current_profile as profile_id
    return tuple(dict(task_id=t,profile=profile_id(t),pipeline='native_construction',benchmark_eligible=False,status='engineering_implementation') for t in TASKS)


def _d42_records():
    # Family-specific distributions may omit this optional task package.
    try:
        from caesrbench.tasks.d4_2_pneumatic import PROFILE as profile
    except ModuleNotFoundError as error:
        if error.name != 'caesrbench.tasks.d4_2_pneumatic':
            raise
        return ()
    return ({'task_id': 'D4.2', 'profile': profile, 'pipeline': 'pneumatic_prediction',
             'benchmark_eligible': False, 'status': 'engineering_implementation'},)



def _d4_records():
    # C1-only source distributions intentionally omit the D4 family.
    try:
        from caesrbench.tasks.d4_common.contracts import PROFILES
        from caesrbench.tasks.d4_common.current import PROFILE
    except ModuleNotFoundError as error:
        if error.name != 'caesrbench.tasks.d4_common':
            raise
        return ()
    return tuple(dict(task_id=t,profile=PROFILE,pipeline=p['kind'],benchmark_eligible=False,
                      status='maintenance_candidate') for t,p in PROFILES.items() if t!='D4.2')


def _d5_records():
    try:
        from caesrbench.tasks.d5_common.contracts import PROFILES
        from caesrbench.tasks.d5_common.current import PROFILE
    except ModuleNotFoundError as error:
        if error.name != 'caesrbench.tasks.d5_common':raise
        return ()
    return tuple(dict(task_id=t,profile=PROFILE,pipeline=p['kind'],benchmark_eligible=False,status='maintenance_candidate') for t,p in PROFILES.items())


def _d6_records():
    try:
        from caesrbench.tasks.d6_common.profiles import PROFILES
        from caesrbench.tasks.d6_common.current import PROFILE
    except ModuleNotFoundError as error:
        if error.name != 'caesrbench.tasks.d6_common':
            raise
        return ()
    return tuple(dict(task_id=t, profile=PROFILE, pipeline=p['submission_kind'],
                      benchmark_eligible=False, status='maintenance_dispatch')
                 for t, p in PROFILES.items())


def load_task(task_id, *, observations=None, profile=None, case_dir=None):
    if task_id in ('D6.1','D6.2','D6.3','D6.4','D6.5'):
        from caesrbench.tasks.d6_common.current import D6Task
        task = D6Task(task_id, case_dir)
        if profile is not None and profile != task.profile:
            raise ValueError('Unknown current D6 profile')
        return task
    if task_id in ('D5.1','D5.2','D5.3','D5.4','D5.5'):
        from caesrbench.tasks.d5_common.current import D5Task
        task=D5Task(task_id,case_dir)
        if profile is not None and profile!=task.profile:raise ValueError('Unknown current D5 profile')
        return task
    if task_id == 'D4.2':
        if not _d42_records():
            raise ValueError('D4.2 is not installed in this task-family distribution')
        from caesrbench.tasks.d4_2_pneumatic.task import PneumaticTask
        task = PneumaticTask(case_dir)
        if profile is not None and profile != task.profile:
            raise ValueError('Unknown current D4.2 profile; gear diagnostics are retired')
        return task
    if task_id in ('D4.1','D4.3','D4.4','D4.5'):
        if not _d4_records():
            raise ValueError('D4 is not installed in this task-family distribution')
        from caesrbench.tasks.d4_common.current import D4Task
        task=D4Task(task_id,case_dir)
        if profile is not None and profile!=task.profile:raise ValueError('Unknown current D4 profile')
        return task
    if task_id.startswith('D3.'):
        from caesrbench.tasks.d3_construction.task import ConstructionTask
        task = ConstructionTask(task_id, case_dir)
        if profile is not None and profile != task.profile:
            raise ValueError('Unknown current D3 profile')
        return task
    if task_id in ('D1.2','D1.3','D1.4','D1.5'):
        from caesrbench.tasks.d1_static_task import StaticReconstructionTask
        task=StaticReconstructionTask(task_id,case_dir)
        if profile is not None and profile!=task.profile:raise ValueError('unknown static profile')
        return task
    if task_id.startswith('D2.'):
        from caesrbench.tasks.d2_reconstruction.task import ReconstructionTask
        task = ReconstructionTask(task_id, case_dir)
        if profile is not None and profile != task.profile:
            raise ValueError('unknown D2 profile')
        return task
    profile = PROFILE if profile is None else profile
    if task_id!='D1.1' or profile!=PROFILE:
        raise ValueError('unknown current task/profile; legacy diagnostics are not dispatched')
    from caesrbench.tasks.d1_1_primitive_scene.images_only_task import ImagesOnlySceneTask
    return ImagesOnlySceneTask(observations, case_dir=case_dir)
