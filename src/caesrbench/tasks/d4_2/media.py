"""Hash-bound ffmpeg decoder bundle for C2 guests (shared by the D4.2 cluster stages and
the C2 visual/common sandboxes), kept apart from the cluster backend."""
import re
import shutil
import subprocess
from pathlib import Path

from caesrbench.tasks.d4_3_cloth.cluster_backend import directory_inventory, sha256


def media_bundle(directory):
    """Version/hash-bound decoder closure, isolated from compiler/Python libc."""
    root=Path(directory);(root/'bin').mkdir();(root/'lib').mkdir()
    executable=Path(shutil.which('ffmpeg') or '/nonexistent')
    result=subprocess.run(['ldd',str(executable)],capture_output=True,text=True,check=True,timeout=30)
    if 'not found' in result.stdout:raise ValueError('Incomplete ffmpeg runtime')
    paths=[executable,*[Path(p) for p in re.findall(r'(?:=>\s+)?(/[^\s()]+)',result.stdout)]]
    sources={}
    for source in paths:
        destination=root/('bin' if source==executable else 'lib')/source.name
        shutil.copy2(source,destination,follow_symlinks=True);sources[str(source)]=sha256(source)
    version=subprocess.run([str(executable),'-version'],capture_output=True,text=True,check=True,timeout=30).stdout.splitlines()[0]
    return dict(version=version,sources=sources,files=directory_inventory(root,max_bytes=512*1024**2))

INSTALL_MEDIA=r'''
import pathlib,json
root=pathlib.Path('/runtime');media=root/'opt/d42-media'
loader=next((media/'lib').glob('ld-linux*'));loader.chmod(0o755)
p=root/'usr/bin/ffmpeg'
p.write_text('#!/bin/sh\nexec /opt/d42-media/lib/'+loader.name+' --library-path /opt/d42-media/lib /opt/d42-media/bin/ffmpeg "$@"\n');p.chmod(0o755)
print(json.dumps({'decoder':'ffmpeg','private_loader':True}))
'''
