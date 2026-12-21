"""Explicit pure-Python import closure for the support facade process.

The returned prelude contains fixed installed helper bytes, not a task program
selected by a candidate. It does not start a facade, allocate resources, import
science or authorize a continuation. The future exact launcher must bind this
identity and append its fixed entry point. Empty package paths prevent fallback
to an ambient checkout or another installed caesrbench package.
"""
import hashlib
from pathlib import Path

from .schema import ContractError,digest

MODULES=(
    ('caesrbench','__init__.py',True),
    ('caesrbench.runtime','runtime/__init__.py',True),
    ('caesrbench.harbor','harbor/__init__.py',True),
    ('caesrbench.runtime.agent_time','runtime/agent_time.py',False),
    ('caesrbench.harbor.schema','harbor/schema.py',False),
    ('caesrbench.harbor.tool_errors','harbor/tool_errors.py',False),
    ('caesrbench.harbor.verification','harbor/verification.py',False),
    ('caesrbench.harbor.budgets','harbor/budgets.py',False),
    ('caesrbench.harbor.results','harbor/results.py',False),
    ('caesrbench.harbor.adapters','harbor/adapters.py',False),
    ('caesrbench.harbor.lifecycle','harbor/lifecycle.py',False),
    ('caesrbench.harbor.d54_native_control','harbor/d54_native_control.py',False),
    ('caesrbench.harbor.d54_native_install','harbor/d54_native_install.py',False),
    ('caesrbench.harbor.d54_native_policy','harbor/d54_native_policy.py',False),
    ('caesrbench.harbor.d54_native_tools','harbor/d54_native_tools.py',False),
    ('caesrbench.harbor.d54_development_facade','harbor/d54_development_facade.py',False),
    ('caesrbench.harbor.d54_development_mailbox','harbor/d54_development_mailbox.py',False),
    ('caesrbench.harbor.d54_development_remote','harbor/d54_development_remote.py',False),
    ('caesrbench.harbor.d54_development_remote_inputs','harbor/d54_development_remote_inputs.py',False),
    ('caesrbench.harbor.d54_development_install','harbor/d54_development_install.py',False),
    ('caesrbench.harbor.d54_development_remote_projection','harbor/d54_development_remote_projection.py',False),
    ('caesrbench.harbor.d54_native_worker','harbor/d54_native_worker.py',False),
    ('caesrbench.harbor.d54_native_support','harbor/d54_native_support.py',False),
    ('caesrbench.harbor.d54_native_validation','harbor/d54_native_validation.py',False),
    ('caesrbench.harbor.d54_native_daemon','harbor/d54_native_daemon.py',False),
    ('caesrbench.harbor.d54_native_lifecycle','harbor/d54_native_lifecycle.py',False),
    ('caesrbench.harbor.d54_development_worker','harbor/d54_development_worker.py',False),
    ('caesrbench.harbor.d54_native_pair','harbor/d54_native_pair.py',False),
    ('caesrbench.harbor.artifact_stream','harbor/artifact_stream.py',False),
    ('caesrbench.harbor.d54_development_remote_validation','harbor/d54_development_remote_validation.py',False),
    ('caesrbench.harbor.d54_development_remote_witness','harbor/d54_development_remote_witness.py',False),
    ('caesrbench.harbor.d54_development_archive','harbor/d54_development_archive.py',False),
    ('caesrbench.harbor.d54_development_history','harbor/d54_development_history.py',False),
    ('caesrbench.harbor.d54_development_remote_finish','harbor/d54_development_remote_finish.py',False),
    ('caesrbench.harbor.d54_development_submission','harbor/d54_development_submission.py',False),
    ('caesrbench.harbor.d54_development_remote_server','harbor/d54_development_remote_server.py',False),
)


def sources():
    root=Path(__file__).parents[1]
    return {name:(root/path).read_text() for name,path,_ in MODULES}


def identity():
    return dict(schema='harbor-d54-support-facade-payload-v1',
        sources={name:hashlib.sha256(raw.encode()).hexdigest() for name,raw in sources().items()},
        original_facade_files='verified_again_before_original_PilotSession_construction',
        imports_scientific_runtime=False,starts_processes=False)


def program():
    selected=sources()
    if tuple(selected)!=tuple(row[0] for row in MODULES):raise ContractError('D54 facade payload closure differs')
    source=['import sys,types\n',
        'if any(n=="caesrbench" or n.startswith("caesrbench.") for n in sys.modules):'
        'raise RuntimeError("D54 facade payload namespace collision")\n']
    for name,_,package in MODULES:
        source.append('_module=types.ModuleType('+repr(name)+')\n'
            '_module.__file__='+repr('<d54-bound-payload:'+name+'>')+'\n'
            '_module.__package__='+repr(name if package else name.rpartition('.')[0])+'\n'
            +('_module.__path__=[]\n' if package else '')
            +'sys.modules['+repr(name)+']=_module\n')
        if '.' in name:
            parent,_,member=name.rpartition('.')
            source.append('setattr(sys.modules['+repr(parent)+'],'+repr(member)+',_module)\n')
        source.append('exec(compile('+repr(selected[name])+',_module.__file__,"exec"),_module.__dict__)\n')
    source.append('D54_FACADE_PAYLOAD_SHA256='+repr(digest(identity()))+'\n')
    return ''.join(source)


def server_program():
    return program()+'from caesrbench.harbor.d54_development_remote_server import main\nmain(payload_sha256=D54_FACADE_PAYLOAD_SHA256)\n'
