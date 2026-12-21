"""D54-specific tool descriptions; no repository/shell tool is admitted.

These descriptors do not wire a model harness or allocate a development lease.
The native factory/controller must authenticate the exact active session before
using them; argument validation is not authorization.
"""
from .d5_time_policy import EXECUTION_SECONDS
import json
from .schema import ContractError,FileIdentity,canonical_bytes,digest

FACADE_SOURCES=(
    ('src/caesrbench/tasks/d5_4_towing/pilot_session.py','99088a0e65547e2024dff56e9cc95eb277e847e9ea723bf7c6e0c2f2c7fd08b9'),
    ('src/caesrbench/tasks/d5_common/package_io.py','690d603f95d372e9c3cfbc269c7fb85c631d954967397dd29a0aec9c2627d149'),
    ('src/caesrbench/tasks/c2_common/submission.py','591105f5e7c8dc3bf099586b9978fc95b6fe0d311323efdbea35abc3961b4e1f'))


def _tool(name,description,properties=None,required=None):
    properties={} if properties is None else properties
    return dict(name=name,description=description,inputSchema=dict(type='object',properties=properties,
        required=list(properties) if required is None else required,additionalProperties=False))


_STRING={'type':'string'}
_TOOLS=canonical_bytes([
    _tool('list_public','List only original public task files.'),
    _tool('read_public','Read one original public file as base64; original32MiB file bound.',{'path':_STRING}),
    _tool('inspect_task','Read the original public task contract.'),
    _tool('write_solution','Write solution.py inside the submission package; never execute it.',{'source':_STRING}),
    _tool('write_file','Write a package-relative file with original link/path checks and5GiB aggregate package limit.',
        {'path':_STRING,'content':_STRING,'encoding':{'type':'string','enum':['utf-8','base64']}},['path','content']),
    _tool('check_submission','Original package/interface check; not acceptance or accuracy.',
        {'level':{'type':'string','enum':['package','interface']}},[]),
    _tool('public_check','Alias of the original package/interface check; not acceptance or accuracy.',
        {'level':{'type':'string','enum':['package','interface']}},[]),
    _tool('run_demo','Run an original public development case through the isolated learner and trusted service.',{'demo_id':_STRING}),
    _tool('run_development','Run only an original development case within min(remaining session time,1200seconds).',{'case':_STRING}),
    _tool('check_output','Original prediction validator for this session own run output; no accuracy claim.',{'path':_STRING}),
    _tool('compact_context','Save the agent supplied nonblank1–16384 UTF-8 byte summary; never renew time.',{'summary':_STRING}),
    _tool('read_memory','Read only this session saved memory file.',{'path':_STRING}),
    _tool('get_time','Read the one original3600-second session clock; never renew it.'),
    _tool('submit','Lifecycle control: stop writers, validate/freeze the current package, independently release development before post-submit.')
])
ORIGINAL_NAMES=frozenset(row['name'] for row in json.loads(_TOOLS)) - {'get_time','submit'}


def native_tools():return json.loads(_TOOLS)


def claude_allowed_tools():return tuple('mcp__caesrbench__'+row['name'] for row in native_tools())


def codex_dynamic_tools():
    return [dict(type='namespace',name='caesrbench',description='D5.4 original restricted task facade',
        tools=[dict(type='function',**row) for row in native_tools()])]


def hosted_tools():
    return [dict(name=row['name'],description=row['description'],parameters=row['inputSchema']) for row in native_tools()]


def verify_facade_sources(root):
    for name,sha in FACADE_SOURCES:FileIdentity(name,sha).verify(root)
    return dict(FACADE_SOURCES)


def validate_call(name,arguments):
    from .tool_errors import RecoverableToolError
    tools={row['name']:row for row in native_tools()}
    if type(name) is not str or name not in tools or type(arguments) is not dict:
        raise RecoverableToolError('invalid_arguments')
    schema=tools[name]['inputSchema'];properties=schema['properties']
    if set(arguments)-properties.keys() or not set(schema['required'])<=arguments.keys():
        raise RecoverableToolError('invalid_arguments')
    for key,value in arguments.items():
        if type(value) is not str or ('enum' in properties[key] and value not in properties[key]['enum']):
            raise RecoverableToolError('invalid_arguments')
    if name=='compact_context' and (not arguments['summary'].strip() or len(arguments['summary'].encode())>16384):
        raise RecoverableToolError('invalid_arguments')
    return dict(arguments)


def identity():
    return dict(schema='harbor-d54-original-tool-contract-v1',original_sources=dict(FACADE_SOURCES),
        native_tools_sha256=digest(native_tools()),hosted_tools_sha256=digest(hosted_tools()),
        original_tool_names=sorted(ORIGINAL_NAMES),lifecycle_controls=['get_time','submit'],
        development_seconds=3600,rollout_seconds=EXECUTION_SECONDS,package_bytes=5*1024**3,
        public_read_bytes=32*1024**2,compaction_bytes=16384,repository_or_shell_tools=False)
