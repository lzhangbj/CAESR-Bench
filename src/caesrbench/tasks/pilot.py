"""Legacy nonvisual diagnostics, excluded from the visual benchmark.

Retained to test numerical oracles and execution infrastructure, not task coverage.
References never enter public bundles.
"""
from dataclasses import dataclass
import ast
import asyncio
import hashlib
import json
import math
from pathlib import Path
import time

from caesrbench.core.codec import dumps, loads
from caesrbench.core.schemas import ArtifactManifest, QueryEnvelope, QueryResponse, safe_relative_path, validate_task_id


@dataclass
class PilotInstance:
    task_id: str
    public_files: dict[str, bytes]
    queries: list[dict]
    references: list[dict]
    metadata: dict

    def __post_init__(self):
        validate_task_id(self.task_id)
        if not self.queries or len(self.queries) != len(self.references) or len(self.queries)>100:
            raise ValueError('bounded aligned queries/references required')
        ids=[]
        for query in self.queries:
            QueryEnvelope.from_dict(query)
            if query['reset'] is not True:raise ValueError('pilot queries are independent resets')
            ids.append(query['query_id'])
        if len(set(ids))!=len(ids):raise ValueError('duplicate query IDs')
        for name, data in self.public_files.items():
            safe_relative_path(name)
            if not name.startswith(('interface/','observations/')) or type(data) is not bytes:
                raise ValueError('task assets must be public interface/observations bytes')
        if len(self.public_files)>120 or sum(map(len,self.public_files.values()))>900000:
            raise ValueError('pilot public bundle too large')
        dumps(self.references);dumps(self.metadata)


# Same public executable wrapper is used in development self-tests and grading.
# This only validates the generic wire shape; it contains no cases or scoring.
PUBLIC_RUNNER = '''import json, math, os, selectors, signal, subprocess, sys, tempfile, time
def pairs(items):
    result={}
    for key,value in items:
        if key in result:raise ValueError('duplicate JSON key')
        result[key]=value
    return result
def bad(value):raise ValueError('nonfinite JSON number')
def parse(raw):
    obj=json.loads(raw,object_pairs_hook=pairs,parse_constant=bad)
    stack=[(obj,0)];count=0
    while stack:
        value,depth=stack.pop();count+=1
        if depth>64 or count>100000:raise ValueError('JSON structure limit')
        if type(value) is float and not math.isfinite(value):raise ValueError('nonfinite number')
        if type(value) is dict:stack.extend((v,depth+1) for v in value.values())
        elif type(value) is list:stack.extend((v,depth+1) for v in value)
    return obj
raw=sys.stdin.buffer.read(65537)
if len(raw)>65536:raise ValueError('query exceeds 65536 bytes')
q=parse(raw)
if (type(q) is not dict or set(q)!={'schema_version','query_id','method','payload','reset'} or
    q['schema_version']!='0.1' or type(q['query_id']) is not str or type(q['method']) is not str or
    type(q['payload']) is not dict or q['reset'] is not True):raise ValueError('invalid query envelope')
with tempfile.TemporaryFile() as incoming:
    incoming.write(raw); incoming.seek(0)
    p=subprocess.Popen(['python3','main.py'],stdin=incoming,stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,cwd='/work/submission',start_new_session=True)
    out=bytearray(); err=bytearray(); deadline=time.monotonic()+5
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(p.stdout,selectors.EVENT_READ,out)
            selector.register(p.stderr,selectors.EVENT_READ,err)
            while selector.get_map():
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError('query process deadline')
                for key,_ in selector.select(remaining):
                    chunk=os.read(key.fileobj.fileno(),8192)
                    if not chunk:selector.unregister(key.fileobj);continue
                    key.data.extend(chunk)
                    if len(out)>65536 or len(err)>16384:raise ValueError('query output limit')
            p.wait(timeout=max(.001,deadline-time.monotonic()))
    finally:
        try:os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        p.wait();p.stdout.close();p.stderr.close()
if p.returncode:raise SystemExit(p.returncode)
r=parse(bytes(out))
if (type(r) is not dict or set(r)!={'schema_version','query_id','status','output'} or
    r['schema_version']!='0.1' or r['query_id']!=q['query_id'] or r['status']!='ok' or
    type(r['output']) is not dict):raise ValueError('invalid response envelope')
sys.stdout.buffer.write(out)
'''

# Transports only this query into the guest-side public runner; no references.
QUERY_LAUNCHER = '''import subprocess,sys
p=subprocess.run(['python3','/public/interface/run.py'],input=sys.argv[1].encode())
raise SystemExit(p.returncode)
'''


class PilotTask:
    """Legacy diagnostic adapter, NOT an eligible visual benchmark task."""
    benchmark_eligible=False
    exclusion_reason='No essential visual evidence or evaluated visual output; numerical diagnostic only.'
    def __init__(self, module, instance):
        if not isinstance(instance,PilotInstance):raise ValueError('PilotInstance required')
        self.module=module;self.instance=instance;self.task_id=instance.task_id
        self.task_version=getattr(module,'TASK_VERSION',instance.metadata.get('task_version','0.1.0'))

    def manifest(self, files):
        return {'schema_version':'0.1','task_id':self.task_id,'task_version':self.task_version,
                'profile':'numerical.pilot.v1','entrypoint':['python3','main.py'],
                'files':[{'path':name,'size_bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
                         for name,data in sorted(files.items()) if name!='submission.json'],
                'dependencies':[],'units':'SI','frames':{},
                'methods':sorted({q['method'] for q in self.instance.queries})}

    def package(self, source):
        files={'main.py':source.encode(),'summary.md':b'Maintainer reference baseline, not a model evaluation.\n'}
        files['submission.json']=(dumps(self.manifest(files))+'\n').encode()
        self.validate(files)
        return files

    def validate(self, files):
        if not {'main.py','summary.md','submission.json'}<=set(files):raise ValueError('required submission files missing')
        if len(files)>128 or sum(map(len,files.values()))>1048576:raise ValueError('submission bounds')
        for name,data in files.items():
            safe_relative_path(name)
            if type(data) is not bytes:raise ValueError('submission bytes required')
        manifest=ArtifactManifest.from_dict(loads(files['submission.json'])).to_dict()
        if manifest!=self.manifest(files):raise ValueError('manifest/profile/inventory/hash mismatch')
        # Structural only: never import a submission in the controller.
        for name,data in files.items():
            if name.endswith('.py'):
                try:ast.parse(data.decode(),filename=name,feature_version=(3,10))
                except (SyntaxError,UnicodeError) as exc:raise ValueError('invalid Python 3.10 source: '+name) from exc

    def public_bundle(self, profile, development_seconds, grading_seconds):
        from caesrbench.runtime.coding_controller import fixture_public_bundle
        budget=fixture_public_bundle(profile,development_seconds,grading_seconds)['budget.json']
        instructions='''\n## Common submission and runtime contract
Save main.py, summary.md and submission.json under /work/submission. Additional
relative package files are allowed and must appear in the manifest's SHA256/size
inventory (everything except submission.json itself). The fixed entrypoint is
["python3", "main.py"], Python 3.10.12 standard library only (pinned sandbox image).
The controller's development interpreter is separate. The public bundle
remains available read-only at the same paths during grading. Never rely on
unpackaged /work files, process state, caches, or a network connection.

Each invocation receives one JSON query on stdin, with schema_version "0.1",
query_id, method, payload and reset=true. Return one JSON object on stdout with
schema_version "0.1", the same query_id, status "ok", and task-specific output.
Fresh process and fresh scratch /work per hidden query; /work/submission is read-only
during grading. Development remains writable. Query and response limits: 65536 bytes
each; stderr limit 16384 bytes; 5-second
process limit inside the public runner (also bounded by the session deadline).
See interface/submission-contract.json and the task-specific interface files.
Run `python3 /public/interface/run.py` with YOUR OWN input on stdin to check the
same runtime/envelope used in grading. No supplied correctness examples or
hidden cases exist in the wrapper. public_check validates packaging only.

Maintain notes in /work/memory; compact_context saves your summary and starts a
fresh active conversation without resetting any budget. Read /public/budget.json
and the controller's absolute-deadline notices. Reminders arrive every 20 minutes
and at 10 minutes remaining; get_time queries do not extend the deadline. During
the last 10 minutes, finalize, validate and explicitly submit a valid executable
package with a written summary. A checkpoint is not a final submission.
Hidden results are never returned during development. No subagents, external
model calls, or Internet access are available in the controlled condition.
'''
        notice='# Nonvisual infrastructure diagnostic — excluded from benchmark coverage\n\n'
        files={**self.instance.public_files,'TASK.md':(notice+self.module.TASK_DESCRIPTION+instructions).encode(),
               'budget.json':budget,'interface/run.py':PUBLIC_RUNNER.encode(),
               'interface/submission-contract.json':(dumps({
                   'fixed_manifest_fields':{k:v for k,v in self.manifest({}).items() if k!='files'},
                   'files':'List all package files except submission.json; exact relative path, size_bytes and sha256.',
                   'required_files':['main.py','summary.md','submission.json'],
                   'queries':'Task-specific schema; no provided test cases.',
                   'validation':'Packaging, syntax and wire shape only; no correctness feedback.'})+'\n').encode()}
        if len(files)>128 or sum(map(len,files.values()))>1048576:raise ValueError('public bundle bounds')
        return files

    def archive_private(self, path):
        payload={'task_id':self.task_id,'task_version':self.task_version,'scorer_version':'0.1.0',
                 'benchmark_eligible':False,'condition':'legacy_nonvisual_diagnostic',
                 'queries':self.instance.queries,'references':self.instance.references,
                 'metadata':self.instance.metadata,'registered_queries':len(self.instance.queries)}
        target=path/'private-instance.json'
        with target.open('x') as output:output.write(dumps(payload)+'\n')
        target.chmod(0o600)

    async def grade(self, grader, deadline, profile):
        rows=[]
        for query,reference in zip(self.instance.queries,self.instance.references):
            remaining=deadline-time.monotonic()
            row={'query_id':query['query_id'],'score':0.0,'status':'grading_budget_exhausted'}
            if remaining>0 and getattr(grader,'clean',True):
                start=time.monotonic()
                try:
                    response=await asyncio.wait_for(grader.execute(
                        ['python3','-c',QUERY_LAUNCHER,dumps(query)],min(remaining,profile.command_wall_seconds)),remaining)
                    row['execution']=response
                    if response.get('exit_code')!=0:row['status']='runtime_error'
                    else:
                        parsed=QueryResponse.from_dict(loads(response['stdout'],max_bytes=65536)).to_dict()
                        if parsed['query_id']!=query['query_id'] or parsed['status']!='ok':raise ValueError('response mismatch')
                        row['status']='parsed'
                except ValueError:row['status']='invalid_output'
                except TimeoutError:row['status']='timeout'
                if row['status']=='parsed':
                    try:scored=self.module.score(query,reference,parsed['output'])
                    except ValueError:row['status']='invalid_output'
                    else:
                        value=scored['score']
                        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1:
                            raise RuntimeError('invalid trusted scorer value')
                        # Faults in trusted scoring/metrics are infrastructure
                        # faults, never silently charged as an agent score of zero.
                        try:dumps(scored)
                        except ValueError as exc:raise RuntimeError('invalid trusted scorer metrics') from exc
                        row.update(status='ok',**scored)
                row['elapsed_seconds']=time.monotonic()-start
            rows.append(row)
        return {'status':'completed','scientific_benchmark':False,'benchmark_eligible':False,
                'exclusion_reason':self.exclusion_reason,'task_id':self.task_id,
                'registered_queries':len(rows),'completed_queries':sum(r['status']=='ok' for r in rows),
                'score':sum(r['score'] for r in rows)/len(rows),'hidden_results':rows,
                'failure_aggregation':'All registered queries count; invalid/unattempted score zero.',
                'reuse_scope':'Frozen program across independent queries; not an R1–R3 panel.'}


def load_task(task_id, seed=0):
    from importlib import import_module
    if task_id=='D7.1':
        raise ValueError('D7.1 numerical diagnostic is retired; replacement tool-assembly task is not runnable')
    if task_id == 'D8.2':
        raise ValueError('D8.2 is the heavy-lift task; use a C3 heavy-lift profile. The retired friction diagnostic is available only as legacy:D8.2.')
    names={'legacy:D8.2':'legacy_friction','D10.3':'d10_3_interception'}
    if task_id not in names:raise ValueError('unknown pilot task')
    module=import_module('caesrbench.tasks.'+names[task_id]+'.task')
    return PilotTask(module,module.build(seed))
