"""C2-only prompt extension; generic and C1 agents keep their existing behavior."""
from caesrbench.agents.controlled import ControlledAgent
from caesrbench.runtime.c2_c3_instructions import with_optimization_guidance


class C2ControlledAgent(ControlledAgent):
    def _context_request_bytes(self, context_message, delivered_context):
        # The base class has assembled its authoritative opening by this point.
        # Include this guidance before byte accounting and model invocation, so
        # transcripts, compaction and context recovery retain the same authority.
        opening = self.messages[0]
        opening['content'] = with_optimization_guidance(opening['content'], 'simulation')
        return super()._context_request_bytes(context_message, delivered_context)
