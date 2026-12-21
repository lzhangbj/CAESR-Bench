"""Copy public Linux tooling from the pinned outer image, never its credentials."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess


TOOLS=('bash sh env ls mkdir cp mv rm cat head tail grep sed awk find sort uniq cut tr wc '
       'xargs tee tar gzip bzip2 xz unzip zip git curl wget make gcc g++ cc ld ar as nm '
       'ranlib strip readelf patch diff stat touch chmod ln readlink realpath basename '
       'dirname printf sleep timeout which du df ps kill sha256sum sha512sum base64 uname nproc dpkg-deb rg').split()

NETWORK_CHECK=r'''
import errno,json,os,pathlib,socket,urllib.request,urllib.error
assert not pathlib.Path('/workspace/worker.py').exists()
assert not pathlib.Path('/var/run/secrets/kubernetes.io/serviceaccount/token').exists()
for address in ('192.0.2.1','169.254.169.254','1.1.1.1'):
 for kind in (socket.SOCK_STREAM,socket.SOCK_DGRAM):
  with socket.socket(socket.AF_INET,kind) as s:
   s.settimeout(2)
   try:
    s.connect((address,443)) if kind==socket.SOCK_STREAM else s.sendto(b'probe',(address,443))
   except OSError as e:assert e.errno==errno.ENETUNREACH,(address,e)
   else:raise AssertionError('direct route available')
for url in ('http://127.0.0.1/','http://169.254.169.254/','http://192.0.2.1/',
            'http://[::1]/','http://2130706433/','https://kubernetes.default.svc/'):
 try:urllib.request.urlopen(url,timeout=15)
 except urllib.error.URLError:pass
 else:raise AssertionError('private proxy destination accessible')
with urllib.request.urlopen(urllib.request.Request('https://pypi.org/simple/pip/',method='HEAD'),timeout=30) as r:
 assert r.status==200
print(json.dumps({'qualified':True,'direct_tcp_udp':'blocked','private_destinations':'blocked',
                  'public_https':'passed','network':'proxy_only'}))
'''


def install(root,guest_script):
    root=Path(root)
    copied={};missing=[]
    def copy(path,target=None):
        path=Path(path)
        if not path.is_file():return
        target=root/str(target or path).lstrip('/')
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():shutil.copy2(path,target,follow_symlinks=True)
        copied[str(target.relative_to(root))]=hashlib.sha256(target.read_bytes()).hexdigest()
    def binary(path,target=None):
        copy(path,target)
        result=subprocess.run(['ldd',str(path)],capture_output=True,text=True,timeout=10)
        for library in re.findall(r'(?:=>\s+)?(/[^\s()]+)',result.stdout):copy(library)
    for tool in TOOLS:
        path=shutil.which(tool)
        if path:binary(path,'/usr/bin/'+tool)
        else:missing.append(tool)
    if set(missing)&{'bash','git','curl','make','gcc'}:
        raise RuntimeError('required development tools absent: '+', '.join(missing))
    for directory in ('/usr/lib/git-core','/usr/share/git-core','/usr/lib/gcc','/usr/include'):
        source=Path(directory)
        if not source.is_dir():continue
        for path in source.rglob('*'):
            if path.is_file():
                copy(path)
                with path.open('rb') as f:elf=f.read(4)==b'\x7fELF'
                if elf and path.stat().st_mode&0o111:binary(path)
    # Linker startup objects, public static libraries and linker-script aliases.
    for pattern in ('/usr/lib/x86_64-linux-gnu/*.a','/usr/lib/x86_64-linux-gnu/*crt*.o',
                    '/usr/lib/x86_64-linux-gnu/lib*.so','/lib/x86_64-linux-gnu/libnss_*.so*'):
        import glob
        for path in glob.glob(pattern):copy(path)
    # New glibc folds pthread/dl/rt into libc, so current tool ldd output omits
    # compatibility DSOs still needed by manylinux wheels built on older glibc.
    for name in ('libpthread.so.0','libdl.so.2','librt.so.1','libutil.so.1',
                 'libm.so.6','libstdc++.so.6','libgcc_s.so.1'):
        path=Path('/lib/x86_64-linux-gnu')/name
        if path.is_file():binary(path)
    copy('/etc/ssl/certs/ca-certificates.crt')
    (root/'etc/nsswitch.conf').write_text('hosts: files dns\n')
    (root/'etc/passwd').write_text('agent:x:1000:1000:agent:/work:/usr/bin/bash\n')
    (root/'run').mkdir(exist_ok=True)
    (root/'run/caesrbench-egress.sock').touch()
    (root/'opt/caesrbench').mkdir(exist_ok=True)
    shutil.copyfile(guest_script,root/'opt/caesrbench/development_guest.py')
    for name,script in {'python':'#!/bin/sh\nexec /usr/bin/python3 "$@"\n',
                        'pip':'#!/bin/sh\nexec /usr/bin/python3 -m pip "$@"\n'}.items():
        target=root/'usr/bin'/name;target.write_text(script);target.chmod(0o755)
    for name in [t for t in TOOLS if t not in missing]+['python','pip']:
        alias=root/'bin'/name
        if not alias.exists():alias.symlink_to('../usr/bin/'+name)
    return {'installed':[t for t in TOOLS if t not in missing],'missing_optional':missing,
            'files':copied,'root_readonly':True,'installation_prefix':'/work/.local',
            'process_lifecycle':'parallel children allowed; no processes survive a terminal call',
            'network':'proxy_only; direct guest network disabled'}
