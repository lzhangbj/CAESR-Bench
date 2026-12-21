"""Current images-only D1.1 scene-package interface.

No private scene/generator/scorer imports and no generic numerical query adapter.
The root lifecycle composes development, frozen Blender build, and private judge
as three separate roles. Qualification is checked against the supplied case.
"""
from pathlib import Path

from caesrbench.domains.scene_limits import PROFILE
from caesrbench.tasks.d1_1_primitive_scene.blender_submission import inspect_package
from caesrbench.tasks.d1_1_primitive_scene.public_package import IMAGE_IDS, package


class ImagesOnlySceneTask:
    task_id='D1.1'
    profile=PROFILE
    pipeline='three_stage_blender'
    benchmark_eligible=False
    exclusion_reason='A case-bound qualification check is required.'

    def __init__(self, observations=None, *, case_dir=None):
        self.case_dir = Path(case_dir) if case_dir is not None else None
        if self.case_dir is not None:
            expected = {name: (self.case_dir/'public/observations'/(name+'.png')).read_bytes() for name in IMAGE_IDS}
            if observations is not None and observations != expected:
                raise ValueError('Observations differ from the qualification case')
            observations = expected
        # Export immediately validates exact public IDs, dimensions and PNGs,
        # strips metadata and permits no case directory or privileged labels.
        exported=package(observations)
        self._observations={identifier:exported['observations/'+identifier+'.png']
                            for identifier in IMAGE_IDS}
        if self.case_dir is not None:
            from caesrbench.tasks.d1_1_primitive_scene.readiness import status
            qualification = status(self.case_dir)
            self.benchmark_eligible = qualification['ready']
            self.exclusion_reason = None if self.benchmark_eligible else 'Case qualification is missing or stale.'

    def public_bundle(self, allocation, *, runtime_inventory, agent_limits=None, max_actions=None):
        from caesrbench.runtime.d1_1_development import operational_public_bundle
        return operational_public_bundle(self._observations,allocation,
            runtime_inventory=runtime_inventory,agent_limits=agent_limits,max_actions=max_actions)

    def validate_source(self, directory):
        """Static packaging only; never execute a submitted program or load a Blender scene."""
        return inspect_package(directory)

    async def develop(self, backend, agent, *, allocation, checkpoint,
                      trace=None, runtime=None, max_actions=None,
                      publish_deadline=None, final_checkpoint=None):
        from caesrbench.runtime.d1_1_development import run_development
        return await run_development(backend,agent,allocation=allocation,
            checkpoint=checkpoint,trace=trace,runtime=runtime,max_actions=max_actions,
            publish_deadline=publish_deadline,final_checkpoint=final_checkpoint)
