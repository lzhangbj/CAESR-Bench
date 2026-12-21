"""Bounded static package inspection. Does NOT execute or sandbox a submission."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat

if __package__:
    from caesrbench.domains.scene_limits import PROFILE,PACKAGE_BYTES,PACKAGE_FILES,MANIFEST_BYTES,PATH_BYTES,PATH_COMPONENT_BYTES,PATH_COMPONENTS
else:
    from scene_limits import PROFILE,PACKAGE_BYTES,PACKAGE_FILES,MANIFEST_BYTES,PATH_BYTES,PATH_COMPONENT_BYTES,PATH_COMPONENTS


def inspect_package(root, *, require_manifest=True, profile=PROFILE, entrypoint="scene.blend", package_bytes=PACKAGE_BYTES):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Submission must be a real directory')
    files={}
    size=0
    directories=0
    transport={}
    def walk(directory):
        with os.scandir(directory) as entries:
            for entry in entries:
                path=Path(entry.path)
                yield path
                if entry.is_dir(follow_symlinks=False):yield from walk(path)
    metadata_bytes=0
    for path in walk(root):
        metadata=path.lstat()
        name=path.relative_to(root).as_posix()
        if (len(name.encode())>PATH_BYTES or len(name.split('/'))>PATH_COMPONENTS
                or any(len(part.encode())>PATH_COMPONENT_BYTES for part in name.split('/'))
                or '\\' in name):
            raise ValueError('Package path safety bounds')
        if stat.S_ISDIR(metadata.st_mode):
            directories+=len(name.encode())+1
            if directories>package_bytes:raise ValueError('Package directory metadata byte budget')
            continue
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink!=1:
            raise ValueError('Symlinks, hardlinks and special files are not allowed')
        size+=metadata.st_size
        if size>package_bytes:
            raise ValueError('Package aggregate limit')
        metadata_bytes+=len(json.dumps({name:{'bytes':metadata.st_size,'sha256':'0'*64}},ensure_ascii=False).encode())
        if metadata_bytes>package_bytes:raise ValueError('Transfer manifest too large')
        if name=='submission.json' and metadata.st_size>package_bytes:
            raise ValueError('Manifest too large')
        digest=hashlib.sha256()
        descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(descriptor,'rb') as stream:
            before=os.fstat(stream.fileno())
            if before!=metadata:
                raise ValueError('Package changed during inspection')
            remaining=metadata.st_size
            while remaining:
                chunk=stream.read(min(remaining,1024*1024))
                if not chunk:
                    raise ValueError('Package changed during inspection')
                remaining-=len(chunk)
                digest.update(chunk)
            extra=stream.read(1)
            after=os.fstat(stream.fileno())
            if extra or (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(before.st_size,before.st_mtime_ns,before.st_ctime_ns):
                raise ValueError('Package changed during inspection')
        files[name]=digest.hexdigest()
        transport[name]={'bytes':metadata.st_size,'sha256':files[name]}
    if sum(len(part.encode()) for part in json.JSONEncoder(ensure_ascii=False).iterencode(transport))>package_bytes:
        raise ValueError('Transfer manifest too large')
    if not {entrypoint,'summary.md'}<=set(files):
        raise ValueError(entrypoint+' and summary.md are required')
    if entrypoint == 'scene.blend':
        if any(name in files for name in ('build_scene.py', 'setup_build.py')):
            raise ValueError('D1 requires completed scene.blend assets; Python build entry points are obsolete')
        if __package__:
            from caesrbench.domains.blend_submission import read_scene_metadata
        else:
            from blend_submission import read_scene_metadata
        task_id = 'D1.4' if profile.startswith('d1.4-') else None
        read_scene_metadata(root, task_id=task_id, package_bytes=package_bytes)
        if task_id == 'D1.4' and 'bodies.json' not in files:
            raise ValueError('D1.4 requires bodies.json')
    if require_manifest:
        if 'submission.json' not in files:
            raise ValueError('submission.json is required; use the package command')
        with (root/'submission.json').open('rb') as stream:
            raw=stream.read(package_bytes+1)
        if len(raw)>package_bytes:
            raise ValueError('Manifest too large')
        def pairs(items):
            result={}
            for key,value in items:
                if key in result:
                    raise ValueError('Duplicate manifest key')
                result[key]=value
            return result
        try:
            manifest=json.loads(raw,object_pairs_hook=pairs)
        except (RecursionError, OverflowError) as exc:
            raise ValueError('Manifest nesting or numeric complexity exceeds parser limits') from exc
        expected=dict(profile=profile,entrypoint=entrypoint,
                      files={name:digest for name,digest in files.items() if name!='submission.json'})
        if manifest!=expected:
            raise ValueError('Manifest/profile/file hashes do not match package')
    return dict(files=files,total_bytes=size,profile=profile)


def seal_package(root):
    """Agent packaging convenience; controller still freezes/revalidates separately."""
    result=inspect_package(root,require_manifest=False)
    manifest=dict(profile=PROFILE,entrypoint='scene.blend',
                  files={name:digest for name,digest in result['files'].items() if name!='submission.json'})
    path=Path(root)/'submission.json'
    if path.is_symlink():
        raise ValueError('Manifest must not be a symlink')
    encoded=(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n').encode()
    if len(encoded)>PACKAGE_BYTES:
        raise ValueError('Manifest too large')
    path.write_bytes(encoded)
    return inspect_package(root)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('inspect','package'))
    parser.add_argument('submission')
    args=parser.parse_args()
    result=(seal_package if args.command=='package' else inspect_package)(args.submission)
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
