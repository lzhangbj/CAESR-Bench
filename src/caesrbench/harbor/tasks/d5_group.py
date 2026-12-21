"""Task-owned D5.5 projection over the shared original-plan/report bridge."""
from dataclasses import replace

from caesrbench.harbor.d5_integration import D55ArtifactBridge
from caesrbench.harbor.artifact_data import ConfigFile, ReceiptValue
from .d5_data import project_stage


class D55RegisteredBridge(D55ArtifactBridge):
    """Keep shared lease/skip/reader semantics and the original native codec."""

    def post_submit_stages(self, binding, accepted_receipt):
        return tuple(project_stage(binding, plan)
                     for plan in super().post_submit_stages(binding, accepted_receipt))

    def candidate_failure_invocations(self):
        # The shared dispatcher uses ONE pre-admitted failure branch for either
        # compiler or execution failure. A skipped execution cannot supply data;
        # a successful compile is not proof of successful execution. The trusted
        # group failure selection supplies --candidate-failed, as in the shared
        # bridge. No capture is fabricated or needed by the original failed
        # candidate scorer, which still validates trusted references first.
        result = {}
        for plan in super().post_submit_stages(self.binding, self.accepted.verify()):
            if plan.stage_id != 'judge':
                continue
            projected = project_stage(self.binding,
                replace(plan, argv=(*plan.argv, '--candidate-failed')), predecessor='compile')
            data = replace(projected.data_plan,
                inputs=tuple(i for i in projected.data_plan.inputs if i.source != 'stage'),
                configs=(ConfigFile('/stage/outcome.json', {
                    'status': 'candidate_failed',
                    'compile_status': ReceiptValue('stage', ('status',), 'compile'),
                }),))
            result[plan.case_key, 'judge'] = replace(projected, data_plan=data)
        return result
