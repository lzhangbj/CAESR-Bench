"""Keep a qualified D51 execution snapshot distinct from maintenance-only source."""
import json,os,subprocess,sys
from pathlib import Path
from .corpus_binding import sha

def read(p):return json.loads(Path(p).read_text())
def resolve(root,value):return (Path(root)/value).resolve()
def verify_documentation(candidate, original, root, record):
 from .delivery import inventory
 proof=resolve(root,record['equivalence']);boundary=resolve(root,record['boundary'])
 if sha(proof)!=record['equivalence_sha256'] or sha(boundary)!=record['boundary_sha256']:raise ValueError('Documentation admission evidence changed')
 p=read(proof);b=read(boundary)
 if not p.get('passed') or not b.get('passed') or not b.get('cleanup_confirmed') or b.get('model_calls')!=0:raise ValueError('Final public boundary not admitted')
 old=inventory(original/'package');new=inventory(Path(candidate)/'package');changed={n for n in old.keys()|new.keys() if old.get(n)!=new.get(n)}
 allowed=set(p['allowed_changed_package_files'])
 if changed!=allowed or allowed!={'manifest.json','public/EVALUATION.md','public/TASK_DETAILS.md'}:raise ValueError('Documentation-only package changed outside exact whitelist')
 for row in p['changes']:
  if old.get(row['path'])!=row['old_sha256'] or new.get(row['path'])!=row['new_sha256']:raise ValueError('Documentation change does not match admitted bytes')
 for name in ['stage_code','extended']:
  if inventory(original/name)!=inventory(Path(candidate)/name):raise ValueError('Documentation revision changed execution inputs')
 if (original/'task_config.json').read_bytes()!=(Path(candidate)/'task_config.json').read_bytes():raise ValueError('Documentation revision changed execution configuration')
 return b

def verify(candidate,root):
 path=Path(candidate)/'execution_binding.json'
 if not path.exists():return None
 binding=read(path)
 if binding.get('task_id')!='D5.1' or binding.get('family')!='c2_visual':raise ValueError('Unsupported native controller binding')
 controller=resolve(root,binding['controller']);readiness=resolve(root,binding['readiness']);runtime=resolve(root,binding['runtime'])
 if sha(readiness)!=binding['readiness_sha256']:raise ValueError('Native readiness bytes changed')
 receipt=read(readiness);original=resolve(root,binding.get('actual_qualification_candidate',str(Path(candidate).resolve())))
 boundary=verify_documentation(Path(candidate),original,root,binding['documentation_revision']) if binding.get('documentation_revision') else None
 if not receipt.get('passed') or receipt.get('model_calls')!=0:raise ValueError('Missing model-free native readiness')
 for name,digest in receipt['identity']['sources'].items():
  if sha(controller/name)!=digest:raise ValueError('Qualified execution source changed: '+name)
 code="import json,sys;from pathlib import Path;from caesrbench.tasks.c2_visual.contract import source_identity;from caesrbench.tasks.c2_visual.readiness import validate_pilot_receipt;c=Path(sys.argv[1]);r=json.loads(Path(sys.argv[3]).read_text());assert source_identity(c,Path(sys.argv[2]))==r['identity'];validate_pilot_receipt(json.loads((c/'task_config.json').read_text()),c,r);print(json.dumps({'original':r['identity'],'public':source_identity(Path(sys.argv[4]),Path(sys.argv[2]))}))"
 env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(controller/'src'))
 result=subprocess.run([sys.executable,'-c',code,str(original),str(runtime),str(readiness),str(Path(candidate).resolve())],cwd=controller,env=env,capture_output=True,text=True,timeout=120)
 if result.returncode:raise ValueError('Qualified native candidate/runtime identity differs: '+result.stderr[-1500:])
 identities=json.loads(result.stdout)
 if boundary and (boundary['original_identity']!=identities['original'] or boundary['identity']!=identities['public']):raise ValueError('Documentation boundary identity differs from actual package/runtime/source')
 return dict(passed=True,actual_qualification_candidate=str(original),documentation_revision_verified=boundary is not None,controller=str(controller),readiness=str(readiness),runtime=str(runtime),readiness_sha256=binding['readiness_sha256'],scope='Original full model-free native readiness and exact execution source bytes')
def evaluate(candidate,submission,output,cases,root):
 checked=verify(candidate,root)
 if checked is None:raise ValueError('Missing native controller binding')
 controller=Path(checked['controller']);command=[sys.executable,'-m','caesrbench.tasks.c2_visual.cli','evaluate','--candidate',str(candidate),'--runtime',checked['runtime'],'--submission',str(submission),'--output',str(output),'--concurrency','3','--cases',*cases]
 env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(controller/'src'))
 log=Path(output).parent/'native_controller.log'
 with log.open('x') as stream:result=subprocess.run(command,cwd=controller,env=env,stdout=stream,stderr=subprocess.STDOUT)
 if result.returncode:raise RuntimeError('Qualified native evaluation failed; see '+str(log))
 return read(Path(output)/'report.json')
