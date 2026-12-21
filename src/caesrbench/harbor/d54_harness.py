"""Exact D54 harness contract and lossless hosted facade adapter.

No resource or model authorization is granted here. The separately owned exact
controller/backend supplies it; other task harness defaults are unchanged.
"""
import json

from caesrbench.agents.controlled import ControlledAgent
from .schema import ContractError, canonical_bytes, digest
from . import d54_native_tools as tools

CONTRACT = 'harbor-d54-original-tool-contract-v1'
MESSAGE_BYTES = 64*1024**2
CLI_STREAM_BYTES = 256*1024**2


class D54TransportLimit(ContractError):
    code = 'd54_transport_protection_exhausted'


def check_cli_streams(counters):
    if (set(counters) != {'stdout_bytes','stderr_bytes'}
            or any(type(value) is not int or value < 0 for value in counters.values())):
        raise ContractError('Exact D54 CLI stream observations required')
    if sum(counters.values()) > CLI_STREAM_BYTES:
        raise D54TransportLimit('D54 combined stdout/stderr exceeds explicit 256 MiB protection')


def contract_identity(value):
    if value is None:
        return None
    if type(value) is not str or value != CONTRACT:
        raise ContractError('Exact named D54 original facade harness contract required')
    return dict(schema='harbor-d54-harness-contract-v1', tool_contract=tools.identity(),
        tools_sha256=digest(tools.native_tools()),
        mcp_request_bytes=MESSAGE_BYTES, mcp_response_bytes=MESSAGE_BYTES,
        cli_line_bytes=MESSAGE_BYTES, cli_combined_stdout_stderr_bytes=CLI_STREAM_BYTES,
        hosted_feedback_bytes=MESSAGE_BYTES,
        overflow='infrastructure_error_without_excerpt',
        maximum_legal_payload_qualification=False)


def is_d54_controller(controller):
    from .d54_development_controller import D54DevelopmentController
    from .d54_shell_controller import D54ShellDevelopmentController
    if isinstance(controller,D54ShellDevelopmentController):
        if type(controller) is not D54ShellDevelopmentController:
            raise ContractError('D54 shell rejects controller subclasses')
        controller._exact_backend()
        return False
    if isinstance(controller, D54DevelopmentController):
        if type(controller) is not D54DevelopmentController:
            raise ContractError('D54 harness rejects controller subclasses')
        return True
    binding = getattr(getattr(controller, 'job', None), 'binding', None)
    if getattr(binding, 'task_id', None) == 'D5.4':
        raise ContractError('D54 cannot use a generic or substituted controller')
    return False


def verify_controller_contract(controller, configured):
    identity = contract_identity(configured)
    if is_d54_controller(controller):
        if identity is None or controller.tool_contract() != tools.identity():
            raise ContractError('D54 controller requires its explicitly bound original tool contract')
        controller._sync_none(controller._exact_backend())
        return identity
    if identity is not None:
        raise ContractError('D54 tool contract cannot authorize another controller')
    return None


def refuse_codex(controller):
    if is_d54_controller(controller):
        raise ContractError('D54 Codex route closed: forbidden built-ins are not proven disabled before startup')


def compile_action(name, arguments):
    arguments = tools.validate_call(name, arguments)
    # Even get_time goes through the exact controller, never a derived clock.
    return dict(type='d54_tool', name=name, arguments=arguments)


class D54ControlledAgent(ControlledAgent):
    """Original values and memory acknowledgements, with no shell recovery."""
    def __init__(self, model, *, settings):
        super().__init__(model, settings=settings, max_requests=None,
            max_context_bytes=None, max_retries=0, explicit_submission=True,
            tools=tools.hosted_tools(), action_compiler=compile_action)

    def public_limits(self):
        value = super().public_limits()
        value.update(tool_feedback_bytes=MESSAGE_BYTES,
            tool_feedback_excerpt_characters=None,
            tool_feedback_overflow='Explicit infrastructure failure; original feedback is never excerpted.',
            tool_argument_transport_bytes=MESSAGE_BYTES, file_chunk_bytes=None,
            image_transport_bytes=None, image_transport_max_side=None,
            provider_context_overflow='Explicit failure; no repository or shell recovery tool exists.')
        return value

    async def _feedback(self, feedback):
        call = self.inflight
        if call is None:
            return
        if feedback is None:
            raise ContractError('D54 facade returned no original tool feedback')
        raw = canonical_bytes(feedback)
        if len(raw) > MESSAGE_BYTES:
            raise D54TransportLimit('D54 original tool feedback exceeds explicit 64 MiB transport protection')
        if call['name'] == 'compact_context':
            if (type(feedback) is dict and feedback.get('memory_saved') is True
                    and feedback.get('path') == '/work/memory/context-summary.md'):
                self.compaction_pending = call['arguments']['summary']
            elif not (type(feedback) is dict and feedback.get('repairable') is True):
                raise ContractError('D54 compaction lacks the original saved-memory acknowledgement')
        # Preserve empty lists/dicts and every original value; no stdout wrapper,
        # learner-tail shortening or generic 12000-character excerpt.
        text = raw.decode('utf-8')
        self.completed[call['id']] = dict(fingerprint=call['fingerprint'], content=text)
        self.messages.append(dict(role='tool', tool_call_id=call['id'], name=call['name'], content=text))
        self.inflight = None

    def _begin_context_recovery(self):
        raise ContractError('D54 provider context exhausted; use original agent-authored compact_context before overflow')

    def _recovery_action(self, feedback):
        raise ContractError('D54 forbids generic shell-based context recovery')


def decode_content(content):
    if (type(content) is not list or not content or type(content[0]) is not dict
            or content[0].get('type') != 'text' or type(content[0].get('text')) is not str):
        raise ContractError('D54 facade requires its original JSON text feedback')
    if len(content[0]['text'].encode()) > MESSAGE_BYTES:
        raise D54TransportLimit('D54 tool response exceeds explicit 64 MiB transport protection')
    value = json.loads(content[0]['text'])
    canonical_bytes(value)
    notices = []
    for item in content[1:]:
        if type(item) is not dict or item.get('type') != 'text' or type(item.get('text')) is not str:
            raise ContractError('D54 controller notices must remain text')
        notices.append(item['text'])
    return value, notices
