"""Bind core12 design identities to the files actually consumed by native D5 runners."""
from pathlib import Path
import hashlib,json

def read(p):return json.loads(Path(p).read_text())
def sha(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
 return h.hexdigest()
def records(value):return value if isinstance(value,list) else [value]
def verify_native_bindings(candidate,task,root):
 candidate,root=Path(candidate),Path(root);manifest=read(candidate/'corpus.json');design=read(root/manifest['design']['path'])
 refs=read(candidate/'references.json');demo_refs={}
 for name in ['demo_references.json','development_references.json']:
  if (candidate/name).exists():demo_refs.update(read(candidate/name))
 public=candidate/('package/public' if (candidate/'package/public').is_dir() else 'public');checked=[]
 for row in design['samples']:
  if row['role']=='extended_test':continue
  case=row['native_case_id'];demo=row['role']=='demo';reference=(demo_refs if demo else refs).get(case)
  if task=='D5.1' and demo:
   # Demo response is intentionally absent from public; renderer provenance binds it.
   primary=[root/r['path'] for r in records(row['reference_identity'])];inputs=[public/'demos'/case/'control.json',public/'initial_conditions'/('demo_'+case+'.json')]
  else:
   if reference is None:raise ValueError('Native reference missing: '+case)
   if task=='D5.1':
    directory=root/reference['directory'];primary=[directory/'reference_states.json'];inputs=[directory/'control.json',directory/'output_times_s.json',directory/'initial_state.json']
   elif task=='D5.2':
    primary=[root/reference['trajectory']];inputs=[root/reference['control'],public/'sdk/resets'/reference['shape_id']/'initial_state.npz']
    if reference.get('shape_id')!=row.get('native_shape_id',row['native_case_id'].removesuffix('_second')):raise ValueError('Native shape routing differs from design: '+case)
    control=read(inputs[0]);declared=read(candidate/('demo_controls.json' if demo else 'probe_controls.json'))[case]
    if control!=declared:raise ValueError('Native D52 controls differ from authoring: '+case)
   elif task=='D5.3':
    directory=root/reference['directory'];primary=[directory/'reference.npz'];inputs=[directory/'controls.json',directory/'initial_state.npz']
   elif task=='D5.4':
    primary=[root/reference['trajectory']];control=(public if demo else candidate/'private/evaluation_bundle/public')/'demos'/case/'controls.npz';inputs=[control]
    realized=row.get('realized_control_identity')
    if not realized or sha(root/realized['path'])!=sha(control):raise ValueError('Native D54 realized controls differ: '+case)
    inputs += [root/'private_data/d5_4/qualification_20261022_r3/reset.npz',root/'private_data/d5_4/qualification_20261022_r3/scene.xml']
   elif task=='D5.5':
    directory=root/reference['directory'];primary=[directory/'states'/f'{i:04d}.npz' for i in range(201)];inputs=[root/reference['control'],public/'inputs/initial_input.npz']
    geometry=root/'artifacts/d5_5/gpu_20261023/serial_surge';inputs.append(geometry/'geometry.json');inputs += [geometry/(p['name']+'.obj') for p in read(geometry/'geometry.json')['components'][7:]]
   else:raise ValueError('Unknown native D5 task')
  declared={str((root/r['path']).resolve()):r['sha256'] for r in records(row['reference_identity'])}
  actual={str(p.resolve()):sha(p) for p in primary}
  if actual!=declared:raise ValueError('Native reference mapping differs from design: '+case)
  declared_inputs={str((root/r['path']).resolve()):r['sha256'] for r in row.get('native_input_identities',[])}
  actual_inputs={str(p.resolve()):sha(p) for p in inputs}
  if actual_inputs!=declared_inputs:raise ValueError('Native input mapping differs from design: '+case)
  if task in ('D5.1','D5.3'):
   original=root/row['control_identity']['path']
   if read(original)!=read(inputs[0]):raise ValueError('Actual native control differs from frozen design: '+case)
  elif task in ('D5.2','D5.5'):
   if (root/row['control_identity']['path']).resolve()!=inputs[0].resolve() or row['control_identity']['sha256']!=sha(inputs[0]):raise ValueError('Actual native control path differs: '+case)
  if task in ('D5.1','D5.2','D5.3','D5.4','D5.5'):
   initial = inputs[1] if demo and task=='D5.1' or task in ('D5.2','D5.3','D5.4','D5.5') else inputs[2]
   expected_initial=row.get('initial_state_identity')
   if expected_initial and sha(initial)!=expected_initial['sha256']:raise ValueError('Actual native initial state differs: '+case)
  checked.append(case)
 return dict(passed=True,task_id=task,checked_samples=len(checked),demo_cases=manifest['demo_cases'],core_cases=manifest['cases'])
