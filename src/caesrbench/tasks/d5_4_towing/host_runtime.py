"""Pinned host-only service dependencies, copied from the qualified runtime."""
import hashlib,json,sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[4]
DIRECTORY=ROOT/'artifacts/c2_formal_ready_20261101_r1/runtime/D5.4_host'

def digest(path):
 with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def binding():
 manifest=DIRECTORY/'runtime_manifest.json';record=json.loads(manifest.read_text())
 if record.get('schema')!='d54-trusted-host-runtime-1' or (record.get('mujoco_version'),record.get('numpy_version'))!=('3.3.7','1.26.4'):
  raise ValueError('Wrong trusted D5.4 service runtime')
 actual={}
 for path in DIRECTORY.rglob('*'):
  if '__pycache__' in path.parts or path.suffix=='.pyc':continue
  if path.is_symlink():raise ValueError('Linked D5.4 service dependency')
  if path.is_file() and path!=manifest:actual[str(path.relative_to(DIRECTORY))]=digest(path)
 if actual!=record['files']:raise ValueError('D5.4 service dependency bytes changed')
 return dict(path=str(DIRECTORY.resolve()),manifest=str(manifest.resolve()),sha256=digest(manifest),mujoco_version='3.3.7',numpy_version='1.26.4',verification='All host-only dependency bytes verified before use; never learner mounted')

def activate():
 record=binding();path=record['path']
 if path in sys.path:sys.path.remove(path)
 sys.path.insert(0,path)
 return record
