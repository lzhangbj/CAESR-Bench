"""Trusted D5.2 host projection helper; candidate code never runs here."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys


def plain(path):
    path=Path(path)
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('Linked D5.2 trusted path')
    return path


def alias(root,name,target,*,replace_known=()):
    path=root/name
    if path.is_symlink():
        previous=os.readlink(path)
        if previous==target:return
        if previous not in replace_known:raise ValueError('Unreviewed D5.2 alias')
        path.unlink()
    elif path.exists():path.rmdir()  # Refuse a preexisting nonempty tree or regular file.
    path.parent.mkdir(parents=True,exist_ok=True);path.symlink_to(target,target_is_directory=True)


def install(base,runtime,*,judge):
    base=plain(base);runtime=plain(runtime)
    work=plain(base/'work');output=work/'output'
    if output.exists() or output.is_symlink():raise ValueError('D5.2 output must start fresh')
    output.mkdir();output.chmod(0o777)
    alias(runtime,'output','/work/output')
    alias(runtime,'upstream','/stage/upstream')
    alias(runtime,'submission','/stage/submission',replace_known=('/work/submission',))
    if judge:
        # Only the bound original task/scorer namespace, never the controller wheel.
        alias(runtime,'opt/vendor/caesrbench','/package/src/caesrbench')
        alias(runtime,'opt/vendor/scripts','/package/scripts')
    return dict(output='/output',upstream='/upstream',submission='/submission',
        readonly_stage=True,readonly_package=True,judge=judge)


def plugin(base,sha):
    root=plain(Path(base)/'work/harbor-stage-inputs/stage/upstream')
    if {p.name for p in root.iterdir()}!={'candidate.so'}:
        raise ValueError('Exact D5.2 plugin inventory required')
    path=plain(root/'candidate.so');row=path.stat()
    if not path.is_file() or row.st_nlink!=1 or row.st_mode&0o222:
        raise ValueError('Readonly independent D5.2 plugin required')
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024**2),b''):h.update(block)
    if h.hexdigest()!=sha:raise ValueError('D5.2 plugin hash changed')
    return dict(fixed_plugin_sha256=sha,plugin_readonly=True)


def reset_output(base):
    root=plain(Path(base)/'work/output')
    if not root.is_dir():raise ValueError('D5.2 output root changed')
    shutil.rmtree(root);root.mkdir();root.chmod(0o777)
    return dict(output_reset=True)


def main():
    base=Path('/workspace/session')
    if sys.argv[1]=='install':value=install(base,Path('/runtime'),judge=sys.argv[2]=='judge')
    elif sys.argv[1]=='plugin':value=plugin(base,sys.argv[2])
    elif sys.argv[1]=='reset':value=reset_output(base)
    else:raise ValueError('Unknown trusted D5.2 action')
    print(json.dumps(value))


if __name__=='__main__':main()
