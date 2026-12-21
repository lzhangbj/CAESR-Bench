"""Offline original C2 Pillow and C2 media closure; no runtime downloading."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil
import stat
import time

from .artifact_backend import _plain
from .schema import ContractError,FileIdentity,canonical_bytes,digest

SCHEMA='harbor-c2-original-development-dependencies-v1'
WHEEL='pillow-10.4.0-cp312-cp312-manylinux_2_28_x86_64.whl'
WHEEL_SHA='86dcb5a1eb778d8b25659d5e4341269e8590ad6b4e8b44d9f4b07f8d136c414a'
MAX_BYTES=544*1024**2


def inventory(root):
    root=_plain(root);files={};total=0;deadline=time.monotonic()+180
    if not root.is_dir():raise ContractError('C2 dependency directory required')
    for index,p in enumerate(sorted(root.rglob('*'))):
        if index>=10000:raise ContractError('C2 dependency entry bound')
        if time.monotonic()>=deadline:raise TimeoutError('C2 dependency verification deadline')
        mode=p.lstat().st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise ContractError('C2 dependency links/special files forbidden')
        if p.is_dir():continue
        if p.stat().st_nlink!=1:raise ContractError('C2 dependencies require independent regular files')
        total+=p.stat().st_size
        if total>MAX_BYTES:raise ContractError('C2 dependency byte bound')
        files[p.relative_to(root).as_posix()]=dict(bytes=p.stat().st_size,
            sha256=hashlib.sha256(p.read_bytes()).hexdigest(),executable=bool(mode&0o111))
    return files


@dataclass(frozen=True)
class PinnedDevelopmentDependencies:
    directory: Path
    receipt_sha256: str

    def verify(self):
        from .verification import shared_static_result
        return shared_static_result('shared.development-dependencies-v1',
            [str(self.directory), self.receipt_sha256], self._verify_static)

    def _verify_static(self):
        root=_plain(self.directory);FileIdentity('dependencies.json',self.receipt_sha256).verify(root)
        p=root/'dependencies.json'
        if p.stat().st_size>4*1024**2:raise ContractError('C2 dependency metadata bound')
        m=json.loads(p.read_bytes())
        if (set(m)!={'schema','wheel','decoder','files'} or m['schema']!=SCHEMA
                or m['wheel']!=dict(path='wheels/'+WHEEL,sha256=WHEEL_SHA)
                or not isinstance(m['decoder'],dict)):
            raise ContractError('C2 original development dependency identity changed')
        actual=inventory(root);actual.pop('dependencies.json')
        if actual!=m['files']:raise ContractError('C2 development dependency inventory changed')
        FileIdentity('wheels/'+WHEEL,WHEEL_SHA).verify(root)
        media={p.removeprefix('media/'):row for p,row in actual.items() if p.startswith('media/')}
        if (m['decoder'].get('files')!=media or not media or 'bin/ffmpeg' not in media
                or not any(p.startswith('lib/ld-linux') for p in media)):
            raise ContractError('Complete original offline decoder closure required')
        return m

    @property
    def identity(self):
        m=self.verify()
        return dict(schema=SCHEMA,directory=str(_plain(self.directory)),receipt_sha256=self.receipt_sha256,
            files_sha256=digest(m['files']),wheel=m['wheel'],decoder=m['decoder'])

    def prepare_pillow_wheel(self):
        self.verify();return _plain(self.directory)/'wheels'/WHEEL

    def prepare_media_bundle(self,destination):
        m=self.verify();destination=_plain(destination)
        if not destination.is_dir() or any(destination.iterdir()):raise ContractError('Fresh empty C2 media destination required')
        for name,row in m['decoder']['files'].items():
            source=_plain(self.directory)/'media'/name;target=destination/name
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
            target.chmod(0o555 if row['executable'] else 0o444)
        if inventory(destination)!=m['decoder']['files']:raise ContractError('C2 media copy changed')
        self.verify();return m['decoder']


def prepare(*,wheel,destination):
    """Explicit CPU-only offline construction using original media_bundle output."""
    from caesrbench.tasks.d4_2.media import media_bundle
    root=_plain(destination);wheel=_plain(wheel)
    FileIdentity(wheel.name,WHEEL_SHA).verify(wheel.parent)
    if root.exists():raise ContractError('Fresh C2 offline dependency destination required')
    root.mkdir(parents=True);(root/'wheels').mkdir();target=root/'wheels'/WHEEL
    shutil.copy2(wheel,target);target.chmod(0o444);FileIdentity('wheels/'+WHEEL,WHEEL_SHA).verify(root)
    (root/'media').mkdir();decoder=media_bundle(root/'media')
    files=inventory(root)
    m=dict(schema=SCHEMA,wheel=dict(path='wheels/'+WHEEL,sha256=WHEEL_SHA),decoder=decoder,files=files)
    raw=canonical_bytes(m);(root/'dependencies.json').write_bytes(raw);(root/'dependencies.json').chmod(0o444)
    result=PinnedDevelopmentDependencies(root,hashlib.sha256(raw).hexdigest());result.verify();return result
