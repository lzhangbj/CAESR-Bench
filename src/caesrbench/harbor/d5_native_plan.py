"""Lossless v2 factoring of one complete original D5 runtime inventory.

Every invocation still declares and validates its full FileIdentity tuple. Only
canonical serialization changes, for the exact opt-in native D5 factory. There
is no process cache, inference of missing files, or historical v1 rewrite.
"""
from dataclasses import replace

from .artifact_groups import invocation_data
from .schema import ContractError,FileIdentity,digest

SCHEMA='harbor-artifact-invocations-v2'


def factor(binding,rows):
    runtime={f.path:f for f in binding.runtime_files}
    if not runtime:raise ContractError('Complete D5 runtime inventory required for v2 plan')
    table=[dict(path=f.path,sha256=f.sha256) for f in sorted(runtime.values(),key=lambda f:f.path)]
    sha=digest(table);result=[]
    for (case,stage),invocation in sorted(rows.items()):
        found={f.path:f for f in invocation.inputs if f.path in runtime}
        if found!=runtime or len({f.path for f in invocation.inputs})!=len(invocation.inputs):
            raise ContractError('D5 v2 requires each exact complete runtime inventory')
        if tuple(sorted(invocation.inputs,key=lambda f:f.path))!=invocation.inputs:
            raise ContractError('D5 v2 requires original lexicographic input order')
        static=tuple(f for f in invocation.inputs if f.path not in runtime)
        result.append(dict(case_id=case,stage_id=stage,runtime_inputs_sha256=sha,
            **invocation_data(replace(invocation,inputs=static))))
    return dict(schema=SCHEMA,runtime_inputs=table,runtime_inputs_sha256=sha,
        input_order='lexicographic_path',rows=result)


def expand_rows(plan,binding):
    """Strict lossless reader for review/tests and explicit future consumers."""
    expected=[dict(path=f.path,sha256=f.sha256) for f in sorted(binding.runtime_files,key=lambda f:f.path)]
    table=plan.get('runtime_inputs')
    if (plan.get('schema')!=SCHEMA or plan.get('input_order')!='lexicographic_path'
            or table!=expected or plan.get('runtime_inputs_sha256')!=digest(expected)):
        raise ContractError('D5 v2 runtime table differs from complete binding inventory')
    bound={f.path:f.sha256 for f in (*binding.public_files,*binding.private_files)};runtime={f['path'] for f in table}
    result=[]
    for row in plan['rows']:
        if row.get('runtime_inputs_sha256')!=plan['runtime_inputs_sha256']:
            raise ContractError('D5 v2 invocation references another runtime inventory')
        static=row.get('inputs');seen=set()
        if not isinstance(static,list):raise ContractError('D5 v2 explicit nonruntime inputs required')
        for f in static:
            if (not isinstance(f,dict) or set(f)!={'path','sha256'} or f['path'] in runtime
                    or f['path'] in seen or bound.get(f['path'])!=f['sha256']):
                raise ContractError('D5 v2 nonruntime input identity differs')
            FileIdentity(**f);seen.add(f['path'])
        expanded={k:v for k,v in row.items() if k!='runtime_inputs_sha256'}
        expanded['inputs']=sorted([*table,*static],key=lambda f:f['path']);result.append(expanded)
    return result
