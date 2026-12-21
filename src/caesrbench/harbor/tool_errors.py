"""Narrow development-tool errors; no exception text enters failure evidence."""
import asyncio
from contextvars import ContextVar
from functools import wraps
import re

from .schema import ContractError, canonical_bytes


# Trusted, task-local transport metadata; never RPC IDs, headers or arguments.
mcp_failure_context = ContextVar('mcp_failure_context', default=None)


_FEEDBACK = {
    'submission_rejected': 'The task rejected the submission. Repair the candidate and submit again within the original deadline.',
    'invalid_arguments': 'Check the tool name, required arguments and their declared types.',
    'invalid_command': 'Use a nonempty argv list (at most 65536 characters) and positive finite seconds.',
    'd54_invalid_command': 'Use at most 256 argv entries totaling at most 32768 UTF-8 bytes for a D5.4 guest command.',
    'invalid_image_path': 'Read a regular PNG under /public or /work without links or parent traversal.',
    'image_read_failed': 'The image could not be read within the file bound. Check its path and create a smaller preview with exec.',
    'unsupported_image': 'Use a noninterlaced RGB8 PNG, at most 1 MiB and 2048 pixels per side. Create a preview with exec.',
    'command_output_limit': 'The stopped command exceeded the 2 MiB output limit. Redirect output to a workspace file and inspect a bounded excerpt.',
}


class RecoverableToolError(ContractError):
    """Only explicit, prevalidated candidate mistakes may use this type."""
    def __init__(self, code, *, candidate_reasons=()):
        if code not in _FEEDBACK:
            raise ValueError('Unknown recoverable tool code')
        if (type(candidate_reasons) is not tuple or len(candidate_reasons)>3
                or any(type(reason) is not str for reason in candidate_reasons)
                or sum(map(len,candidate_reasons))>512
                or candidate_reasons and code!='submission_rejected'):
            raise ValueError('Invalid bounded candidate feedback')
        self.code = code
        self.candidate_reasons = candidate_reasons
        super().__init__(_FEEDBACK[code])

    def content(self):
        return [dict(type='text', text=canonical_bytes(dict(
            error=self.code, message=_FEEDBACK[self.code], repairable=True,
            **({'reasons':list(self.candidate_reasons)} if self.candidate_reasons else {}))).decode())]


def failure_event(controller):
    event = getattr(controller, 'failure_event', None)
    if event is None:
        event = controller.failure_event = asyncio.Event()
    if getattr(controller, 'failure', None) is not None:
        event.set()
    return event


def record_failure(controller, exc, *, phase='tool', sequence=None):
    """First cause only, bounded labels; never str(exc), args or tool content."""
    def label(value, fallback):
        return value if type(value) is str and re.fullmatch(r'[A-Za-z0-9_.:-]{1,96}', value) else fallback
    kind = label(type(exc).__name__, 'Exception')
    if getattr(controller, 'first_failure', None) is None:
        old = getattr(controller, 'failure', None)
        seq = getattr(controller, '_call_sequence', 0) if sequence is None else sequence
        controller.first_failure = dict(type=kind,
            code=label(old, kind), phase=label(phase, 'tool'),
            sequence=seq if type(seq) is int and 0 <= seq <= 1000000 else 0)
        error_number = getattr(exc, 'errno', None)
        if type(error_number) is int and -65536 <= error_number <= 65536:
            controller.first_failure['errno'] = error_number
        context = mcp_failure_context.get()
        if context is not None:
            controller.first_failure['mcp'] = dict(context)
    if getattr(controller, 'failure', None) is None:
        controller.failure = controller.first_failure['type']
    failure_event(controller).set()


def tool_call(method):
    """Cover guards too, without changing candidate rejection recovery inside."""
    @wraps(method)
    async def guarded(self, name, arguments):
        self._call_sequence = getattr(self, '_call_sequence', 0) + 1
        sequence = self._call_sequence
        try:
            return await method(self, name, arguments)
        except RecoverableToolError:
            # A closed or expired session cannot be revived by malformed input.
            try:
                self._active()
            except BaseException as exc:
                record_failure(self, exc, sequence=sequence)
                raise
            raise
        except BaseException as exc:
            record_failure(self, exc, sequence=sequence)
            raise
    return guarded


async def call_tool(controller, name, arguments):
    """Common native/hosted result convention: (content, is_error)."""
    try:
        return await controller.call(name, arguments), False
    except RecoverableToolError as exc:
        return exc.content(), True
    except BaseException as exc:
        record_failure(controller, exc)
        raise


def check_command_result(result):
    """Stopped processes alone do not establish a healthy command transport."""
    if (not isinstance(result, dict) or result.get('cleanup_confirmed') is not True
            or result.get('status') in ('infrastructure_error', 'cancelled')
            or result.get('error') or result.get('operational_violation')):
        raise ContractError('Command transport, resource observation or cleanup failed')
