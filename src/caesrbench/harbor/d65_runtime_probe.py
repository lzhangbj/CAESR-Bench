"""Generate the exact CPU ABI/boundary probe; never import numerics on host."""
import json

BODY = r'''
import ctypes,hashlib,json,os,socket,sys,sysconfig
from pathlib import Path
import numpy,scipy,scipy.optimize,scipy.sparse.linalg
assert sys.version_info[:3]==(3,12,7)
assert numpy.__version__=='1.26.4' and scipy.__version__=='1.13.1'
assert sys.prefix=='/runtime' and os.getuid()==1000
assert sysconfig.get_config_var('SOABI')=='cpython-312-x86_64-linux-gnu'
mapped={};errors=[]
class Info(ctypes.Structure):
 _fields_=[('address',ctypes.c_void_p),('name',ctypes.c_char_p),('headers',ctypes.c_void_p),('count',ctypes.c_ushort)]
@ctypes.CFUNCTYPE(ctypes.c_int,ctypes.POINTER(Info),ctypes.c_size_t,ctypes.c_void_p)
def visit(info,size,data):
 try:
  name=info.contents.name.decode() if info.contents.name else sys.executable
  if name.startswith('linux-vdso'):return 0
  p=Path(name).resolve(strict=True);actual=hashlib.sha256(p.read_bytes()).hexdigest()
  assert EXPECTED.get(str(p).lstrip('/'))==actual
  mapped[str(p)]=actual
 except Exception as exc:errors.append(type(exc).__name__+': '+str(exc))
 return 0
libc=ctypes.CDLL(None);libc.dl_iterate_phdr.argtypes=[type(visit),ctypes.c_void_p]
assert libc.dl_iterate_phdr(visit,None)==0 and not errors,errors
assert not any('libmkl' in p or 'libiomp' in p for p in mapped)
for p in ('/workspace/worker.py','/var/run/secrets/kubernetes.io/serviceaccount/token'):
 assert not Path(p).exists()
for p in ('/runtime/.d65-write-check','/public/.d65-write-check'):
 try:Path(p).write_text('probe')
 except OSError:pass
 else:raise ValueError('Mutable original runtime/public projection')
with socket.socket() as sock:
 sock.settimeout(.5)
 try:sock.connect(('192.0.2.1',443))
 except OSError as exc:assert exc.errno==101
 else:raise ValueError('CPU guest network reachable')
print(json.dumps(dict(task_id='D6.5',python=sys.version,numpy=numpy.__version__,scipy=scipy.__version__,
 loaded_files=mapped,original_openblas=True,uid=os.getuid(),network_isolated=True,
 readonly_original_runtime=True,visible_gpu_devices=sorted(str(p) for p in Path('/dev').glob('nvidia*')),
 numerical_solver_calls=0,model_calls=0,qualification_passed=False)))
'''


def source(sealed):
    expected={name:row['sha256'] for name,row in sealed['files'].items()}
    return ('EXPECTED = '+repr(expected)+'\n'+BODY).encode()
