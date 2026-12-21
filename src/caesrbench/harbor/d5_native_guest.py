"""Trusted ordinary D5 aliases, before readonly input publication/activity."""
import json
import os
from pathlib import Path
import sys

PUBLIC={'D5.1':'tasks/D5.1/package/public','D5.3':'tasks/D5.3/public'}


def plain(path):
    path=Path(path)
    if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Linked D5 trusted setup path')
    return path


def alias(root,name,target):
    path=root/name
    if path.is_symlink():
        if os.readlink(path)!=target:raise ValueError('Unexpected D5 guest alias')
        return
    if path.exists():path.rmdir()
    path.parent.mkdir(parents=True,exist_ok=True);path.symlink_to(target,target_is_directory=True)


def install(base,runtime,task,stage):
    if task not in PUBLIC or stage not in ('execution','judge'):raise ValueError('Exact ordinary D5 task/stage required')
    base=plain(base);runtime=plain(runtime);work=plain(base/'work')
    output=plain(work/'output')
    if output.exists():raise ValueError('D5 output must start fresh')
    output.mkdir();output.chmod(0o777)
    if task=='D5.3':
        submission=plain(work/'submission')
        if submission.exists() and (not submission.is_dir() or any(submission.iterdir())):
            raise ValueError('D5.3 nested accepted mount must start empty')
        submission.mkdir(exist_ok=True)
        if not plain(runtime/'opt/d53-extra').is_dir():raise ValueError('Original D5.3 extra tree missing')
        share=plain(runtime/'opt/share')
        if share.exists() and not share.is_dir():raise ValueError('Original D5.3 extra bind target must be a directory')
        share.mkdir(parents=True,exist_ok=True)
    alias(runtime,'output','/work/output')
    # These namespaces contain only original stage-bound files. No controller
    # installation or whole source checkout is mounted into the guest.
    alias(runtime,'opt/vendor/caesrbench','/package/src/caesrbench')
    if stage=='judge':alias(runtime,'opt/vendor/scripts','/package/scripts')
    return dict(task_id=task,stage_id=stage,output='/output',host_output='work/output',
        public='/package/'+PUBLIC[task],public_readonly_mount_required=True,
        original_bound_namespace=True,extra_readonly_bind_required=task=='D5.3',qualification_passed=False)


if __name__=='__main__':
    print(json.dumps(install(Path('/workspace/session'),Path('/runtime'),sys.argv[1],sys.argv[2])))
