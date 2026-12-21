"""Trusted D5.5 member transition; invoked only with stopped guest writers."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys


def plain(path):
    path=Path(path)
    if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Linked D5.5 trusted path')
    return path


def alias(root,name,target,*,replace_known=()):
    path=root/name
    if path.is_symlink():
        old=os.readlink(path)
        if old==target:return
        if old not in replace_known:raise ValueError('Unreviewed D5.5 alias')
        path.unlink()
    elif path.exists():path.rmdir()
    path.parent.mkdir(parents=True,exist_ok=True);path.symlink_to(target,target_is_directory=True)


def state(base):return plain(base/'d55-member.json')


def install(base,runtime,stage):
    if stage not in ('compile','judge'):raise ValueError('D5.5 starts only compile or independent judge')
    base=plain(base);runtime=plain(runtime);work=plain(base/'work')
    if state(base).exists():raise ValueError('D5.5 member initialization cannot repeat')
    output=work/'output'
    if output.exists() or output.is_symlink():raise ValueError('D5.5 output must start fresh')
    output.mkdir();output.chmod(0o777)
    alias(runtime,'output','/work/output');alias(runtime,'upstream','/stage/upstream')
    alias(runtime,'submission','/stage/submission',replace_known=('/work/submission',))
    alias(runtime,'opt/vendor/caesrbench','/package/src/caesrbench')
    if stage=='judge':alias(runtime,'opt/vendor/scripts','/package/scripts')
    state(base).write_text(json.dumps(dict(stage=stage,transition=False)))
    return dict(stage=stage,readonly_work_alias_required=True,hidden_execution_inputs_uploaded=False)


def pending(base):
    base=plain(base);row=json.loads(state(base).read_bytes())
    if row!={'stage':'compile','transition':False}:raise ValueError('D5.5 compile-to-execution transition cannot repeat')
    marker=plain(base/'harbor-stage-mounts.json');old=json.loads(marker.read_bytes())
    if old.get('schema')!='harbor-workspace-stage-v1' or old.get('state')!='ready':raise ValueError('Previous projection is not ready')
    marker.write_text(json.dumps(dict(schema='harbor-workspace-stage-v1',state='pending',trees={})))
    # Shared worker rejects the pending marker. The trusted caller has already
    # stopped writers and authenticated the original compiler output snapshot.
    shutil.rmtree(plain(base/'work/harbor-stage-inputs'))
    output=plain(base/'work/output');shutil.rmtree(output);output.mkdir();output.chmod(0o777)
    state(base).write_text(json.dumps(dict(stage='compile',transition=True)))
    return dict(state='pending',old_writable_output_removed=True)


def plugin(base,expected):
    base=plain(base);stage=plain(base/'work/harbor-stage-inputs/stage');root=plain(stage/'upstream')
    manifest=plain(stage/'plugin-identity.json')
    if manifest.stat().st_size>256*1024**2:raise ValueError('D5.5 plugin identity metadata protection')
    files=json.loads(manifest.read_bytes())
    raw=json.dumps(files,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
    if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('D5.5 expected plugin inventory changed')
    observed={}
    for path in root.rglob('*'):
        path=plain(path)
        if path.is_dir():continue
        info=path.stat()
        if not path.is_file() or info.st_nlink!=1 or info.st_mode&0o222:raise ValueError('D5.5 compiler output must be independently readonly')
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1024**2),b''):h.update(block)
        observed[path.relative_to(root).as_posix()]=h.hexdigest()
    if observed!=files or 'contact.so' not in files or not any(n.startswith('sdk/') for n in files):
        raise ValueError('D5.5 compiled library/SDK bytes changed')
    return dict(plugin_inventory_sha256=expected,plugin_readonly=True)


def activate(base,expected):
    base=plain(base)
    if json.loads(state(base).read_bytes())!={'stage':'compile','transition':True}:raise ValueError('D5.5 execution transition is not pending')
    marker=json.loads(plain(base/'harbor-stage-mounts.json').read_bytes())
    if marker.get('state')!='ready':raise ValueError('D5.5 execution projection was not authenticated')
    result=plugin(base,expected);state(base).write_text(json.dumps(dict(stage='execution',transition=False)))
    return result


def main():
    base=Path('/workspace/session');action=sys.argv[1]
    if action=='install':result=install(base,Path('/runtime'),sys.argv[2])
    elif action=='pending':result=pending(base)
    elif action=='activate':result=activate(base,sys.argv[2])
    elif action=='plugin':result=plugin(base,sys.argv[2])
    else:raise ValueError('Unknown D5.5 trusted action')
    print(json.dumps(result))


if __name__=='__main__':main()
