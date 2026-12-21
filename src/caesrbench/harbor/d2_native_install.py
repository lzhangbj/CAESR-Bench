"""Standalone trusted offline provisioner, executed only before guest release."""
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import sys
import urllib.request


def offline_opener(bundle, manifest):
    mapping={url:sha for sha,row in manifest['assets'].items() for url in row['urls']}
    def open_asset(request, *args, **kwargs):
        url=request.full_url if isinstance(request,urllib.request.Request) else request
        if url not in mapping: raise ValueError('Unbound installer URL; network fallback prohibited')
        sha=mapping[url]; path=bundle/'assets'/sha
        if path.is_symlink() or path.stat().st_size > manifest['assets'][sha]['max_bytes']:
            raise ValueError('Invalid offline dependency')
        with path.open('rb') as source:
            digest=hashlib.file_digest(source,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else _hash(source)
        if digest != sha: raise ValueError('Offline dependency changed')
        return path.open('rb')
    return open_asset


def _hash(source):
    digest=hashlib.sha256()
    while block:=source.read(1024**2):digest.update(block)
    return digest.hexdigest()


def install(mode,bundle,expected,base,root):
    bundle,base,root=Path(bundle),Path(base),Path(root)
    raw=(bundle/'runtime_manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('Offline manifest changed')
    manifest=json.loads(raw)
    if any((base/name).exists() for name in ('agent-started','setup-started')):
        raise ValueError('Offline installation after guest release')
    original=urllib.request.urlopen; original_bytecode=sys.dont_write_bytecode
    try:
        # Imports must not add undeclared __pycache__ files to the authenticated
        # installer bundle between renderer and scientific inventory checks.
        sys.dont_write_bytecode=True
        urllib.request.urlopen=offline_opener(bundle,manifest)
        if mode=='renderer':
            if (base/'public-provisioned.json').exists():raise ValueError('Renderer after public release')
            spec=importlib.util.spec_from_file_location('offline_renderer',bundle/'offline_renderer.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            result=module.install(base,root,archive_path=bundle/'assets'/manifest['blender_archive_sha256'])
            result['provisioning_network']='offline';print(json.dumps(result))
        elif mode=='scientific':
            runpy.run_path(str(bundle/'scientific_runtime.py'),run_name='__main__')
        else:raise ValueError('Unknown offline provisioning mode')
    finally:
        urllib.request.urlopen=original
        sys.dont_write_bytecode=original_bytecode


if __name__=='__main__':install(*sys.argv[1:])

# This source is embedded by the trusted controller before executing any
# streamed installer code. The stream's own inventory is not its authorization.
VERIFY_AND_INSTALL = r'''
import hashlib,json,pathlib,runpy,sys
mode,bundle,expected,base,root=sys.argv[1:]
p=pathlib.Path(bundle);raw=(p/'runtime_manifest.json').read_bytes()
if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('Offline manifest drift')
m=json.loads(raw)
actual=set()
for f in p.rglob('*'):
 if f.is_symlink():raise ValueError('Linked offline input')
 if f.is_file():actual.add(str(f.relative_to(p)))
expected_names=set(m['files'])|{'runtime_manifest.json'}
if actual!=expected_names:
 missing=sorted(expected_names-actual);extra=sorted(actual-expected_names)
 raise ValueError('Offline input inventory drift: '+json.dumps(dict(
  missing_count=len(missing),unexpected_count=len(extra),
  missing=[n[:160] for n in missing[:8]],unexpected=[n[:160] for n in extra[:8]])))
for name,expected_file in m['files'].items():
 parts=pathlib.PurePosixPath(name).parts
 if not parts or name.startswith('/') or any(x in ('.','..') for x in parts):raise ValueError('Offline path')
 h=hashlib.sha256()
 with (p/name).open('rb') as f:
  while b:=f.read(1024**2):h.update(b)
 if h.hexdigest()!=expected_file:raise ValueError('Offline source identity drift')
sys.argv=[str(p/'offline_install.py'),mode,bundle,expected,base,root]
sys.dont_write_bytecode=True
runpy.run_path(str(p/'offline_install.py'),run_name='__main__')
'''
