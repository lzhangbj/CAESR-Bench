"""Static original-public D54 instructions; no clock, model or admission action."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from .c2_public import PreparedC2Public, PUBLIC_METADATA, RELEASE, ROOT_PINS, verify_public
from .d54_harness import CONTRACT, MESSAGE_BYTES, contract_identity
from .d54_native_tools import native_tools
from .d5_time_policy import profiles as current_profiles
from .schema import ContractError, FileIdentity, canonical_bytes, digest

SCHEMA = 'harbor-d54-development-instruction-v1'
TASK = 'D5.4'
PREFIX = 'tasks/D5.4/public'


def _sha(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class D54DevelopmentInstruction:
    text: str
    _identity_bytes: bytes

    def __post_init__(self):
        if type(self.text) is not str or type(self._identity_bytes) is not bytes:
            raise ContractError('Immutable exact D54 instruction values required')
        value=json.loads(self._identity_bytes)
        if (canonical_bytes(value)!=self._identity_bytes or value.get('schema')!=SCHEMA
                or value.get('text_sha256')!=_sha(self.text.encode())
                or len(self.text.encode())>MESSAGE_BYTES):
            raise ContractError('D54 instruction identity/text/protection differs')

    @property
    def identity(self):
        return json.loads(self._identity_bytes)

    @property
    def sha256(self):
        return _sha(self._identity_bytes)

    def verify(self, public):
        if type(self) is not D54DevelopmentInstruction:
            raise ContractError('Exact D54 instruction required')
        current=build(public,diagnostic_development_seconds=self.identity.get('diagnostic_development_seconds'))
        if current.text!=self.text or current._identity_bytes!=self._identity_bytes:
            raise ContractError('D54 original public instruction identity changed')


def build(public,*,diagnostic_development_seconds=None):
    """Fresh verification of canonical public bytes, never a session deadline copy.

    Receipt selection/authenticity still belongs to the exact task factory. This
    result binds static content; it cannot authorize execution or acceptance.
    """
    from .d54_development_budget import development_seconds
    seconds=development_seconds(diagnostic_development_seconds)
    if type(public) is not PreparedC2Public:
        raise ContractError('Exact canonical PreparedC2Public required for D54 instruction')
    profile=current_profiles()[TASK]
    verify_public(public,profile)
    receipt=public.receipt()
    metadata,metadata_sha=PUBLIC_METADATA[TASK]
    if (receipt.get('task_id')!=TASK or receipt.get('source_release')!=RELEASE
            or receipt.get('source_public_prefix')!=PREFIX
            or receipt.get('source_root_pins')!=ROOT_PINS
            or receipt.get('source',{}).get('public_metadata')!={
                'path':'tasks/D5.4/'+metadata,'sha256':metadata_sha}):
        raise ContractError('D54 instruction requires the selected original public provenance')
    texts={};members={}
    for name in ('TASK.md','contract.json'):
        original=receipt['source_public_files'].get(name);published=receipt['public_files'].get(name)
        if original is None or published is None:
            raise ContractError('D54 original public instruction member missing')
        FileIdentity(name,original);member=FileIdentity(name,published);member.verify(public.public)
        path=public.public/name
        if path.stat().st_size>MESSAGE_BYTES:
            raise ContractError('D54 startup instruction exceeds explicit 64 MiB protection')
        raw=path.read_bytes()
        if _sha(raw)!=published:raise ContractError('D54 instruction member changed while reading')
        texts[name]=raw.decode('utf-8')
        members[name]=dict(original_sha256=original,public_sha256=published,bytes=len(raw))
    contract=json.loads(texts['contract.json'])
    if contract.get('task_id')!=TASK:
        raise ContractError('D54 public contract task differs')
    tools=native_tools();names=[row['name'] for row in tools]
    guidance=('D5.4 restricted original task interface\n\n'
        'Use only these 14 tools: '+', '.join(names)+'.\n'
        'Task access is through this facade. No repository, shell, generic process, or external network tools are authorized. '
        'Use list_public/read_public/inspect_task for public evidence; write_solution/write_file for the self-contained package; '
        'check_submission/public_check/check_output for their declared checks; run_demo/run_development only for original public cases. '
        'Checks and saved files do not submit or establish accuracy.\n\n'
        'Harbor active development is 3600 seconds on the controller\'s single fixed deadline. '
        'The controller announces that deadline and elapsed 20/40/50-minute notices. Use get_time when needed; '
        'reasoning, tools, retries, compaction and submission consume that same allowance and never reset it. '
        'No new clock or per-turn countdown is supplied here.\n\n'
        'Use compact_context with your own nonblank 1–16384 UTF-8 byte summary. Only a successful original memory_saved '
        'acknowledgement for /work/memory/context-summary.md permits agent-owned compaction; read_memory rereads those notes. '
        'A failed save does not compact. Provider context overflow is an infrastructure failure, not permission for shell recovery.\n\n'
        'Explicit submit is the only exposed lifecycle completion tool. It stops writers and validates/freezes the current package. '
        'Only accepted submission ends development; repair rejected submissions within the unchanged deadline. '
        'The trusted controller independently releases development before post-submit evaluation. '
        'References to compatible aliases or shell-enabled tasks in original public text add no tools to this exact allowlist.\n\n'
        'The following TASK.md and contract.json are the authenticated canonical public bytes, reproduced without rewriting '
        'their physical clocks, metrics, ABI, resource descriptions or public data. Read their referenced public files using the facade.\n\n')
    if diagnostic_development_seconds is not None:
        guidance=guidance.replace('3600 seconds',str(seconds)+' seconds').replace(
            'elapsed 20/40/50-minute notices','shared elapsed/remaining-time notices')
        guidance+='This explicitly authorized short diagnostic overrides the formal public development duration only. It is not a full-budget capability evaluation.\n\n'
    text=guidance+'--- BEGIN ORIGINAL CANONICAL TASK.md ---\n'+texts['TASK.md']+'\n--- END ORIGINAL CANONICAL TASK.md ---\n\n'
    text+='--- BEGIN ORIGINAL CANONICAL contract.json ---\n'+texts['contract.json']+'\n--- END ORIGINAL CANONICAL contract.json ---\n'
    if len(text.encode())>MESSAGE_BYTES:raise ContractError('D54 startup instruction exceeds explicit 64 MiB protection')
    # No mutable runtime authorization is cached in this static result.
    FileIdentity('public_binding.json',public.receipt_sha256).verify(public.directory)
    identity=dict(schema=SCHEMA,task_id=TASK,profile_sha256=profile.sha256,
        public_receipt_sha256=public.receipt_sha256,prepared_public_sha256=receipt['prepared_public_sha256'],
        source_release=receipt['source_release'],source_root_pins=receipt['source_root_pins'],source=receipt['source'],
        source_public_prefix=PREFIX,public_members=members,tool_contract=contract_identity(CONTRACT),
        tools_sha256=digest(tools),tool_names=names,active_seconds=seconds,new_clock_created=False,
        generator_sha256=_sha(Path(__file__).read_bytes()),text_sha256=_sha(text.encode()),
        maximum_instruction_bytes=MESSAGE_BYTES,runtime_qualified=False,execution_authorized=False)
    if diagnostic_development_seconds is not None:identity['diagnostic_development_seconds']=seconds
    return D54DevelopmentInstruction(text,canonical_bytes(identity))
