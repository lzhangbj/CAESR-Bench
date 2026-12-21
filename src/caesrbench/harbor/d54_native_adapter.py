"""D54 native failure-output declaration over the unchanged original task codec."""
from dataclasses import replace
from .tasks.d5_bridge import D5RegisteredAdapter
from .schema import ContractError


class D54NativeAdapter:
    def __init__(self,registered):
        if type(registered) is not D5RegisteredAdapter:raise ContractError('Exact original D54 registered adapter required')
        self.registered=registered

    def post_submit_stages(self,binding,accepted):
        if binding.task_id!='D5.4':raise ContractError('D54 adapter cannot select another task')
        # Original candidate failures may have no prediction. Declare that
        # existing outcome explicitly; normal output and every byte/argv stay.
        return tuple(replace(i,failure_outputs=()) if i.stage_id=='execution' else i
            for i in self.registered.post_submit_stages(binding,accepted))

    def decode_result(self,binding,reports,lifecycle):return self.registered.decode_result(binding,reports,lifecycle)
    def aggregate_results(self,binding,reports):return self.registered.aggregate_results(binding,reports)
