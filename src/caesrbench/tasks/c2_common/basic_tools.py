"""Small, inventoried awk closure; independent of the numerical Python libc."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

REQUIRED_COMMANDS = ('bash', 'awk', 'sed', 'grep', 'head', 'tail', 'sort',
                     'cut', 'tr', 'wc', 'find', 'xargs')


def bundle_awk(destination):
    root = Path(destination)
    (root/'bin').mkdir(parents=True)
    (root/'lib').mkdir()
    executable = shutil.which('awk')
    if executable is None:
        raise ValueError('Required awk build tool is unavailable')
    executable = Path(executable)
    # ldd inherits loader instrumentation from the controller. Preloaded/audit
    # libraries (for example NCCL) are not dependencies of the selected tool.
    # Scope this change to discovery; do not modify the controller or GPU jobs.
    discovery_env = dict(os.environ)
    for name in ('LD_PRELOAD', 'LD_AUDIT'):
        discovery_env.pop(name, None)
    result = subprocess.run(['ldd', str(executable)], capture_output=True, text=True,
                            check=True, timeout=30, env=discovery_env)
    if 'not found' in result.stdout:
        raise ValueError('Incomplete awk runtime closure')
    libraries = sorted(set(re.findall(r'(?:=>\s+)?(/[^\s()]+)', result.stdout)))
    for source, target in [(executable, root/'bin/awk'),
                           *((Path(p), root/'lib'/Path(p).name) for p in libraries)]:
        if target.exists() and target.read_bytes() != source.read_bytes():
            raise ValueError('Conflicting awk dependency basename')
        shutil.copy2(source, target, follow_symlinks=True)
    if len(list((root/'lib').glob('ld-linux*'))) != 1:
        raise ValueError('Expected one private awk loader')
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


INSTALL_AWK = r'''
import json,pathlib
root=pathlib.Path('/runtime');bundle=root/'opt/c2-tools'
loader=next((bundle/'lib').glob('ld-linux*'));loader.chmod(0o755)
path=root/'usr/bin/awk'
if path.is_symlink():path.unlink()
path.write_text('#!/bin/sh\nexec /opt/c2-tools/lib/'+loader.name+' --library-path /opt/c2-tools/lib /opt/c2-tools/bin/awk "$@"\n')
path.chmod(0o755)
print(json.dumps({'awk':'private-loader closure','network_enabled':False}))
'''

CHECK_COMMANDS = r'''
import json,shutil,subprocess,sys
commands=json.loads(sys.argv[1]);missing=[name for name in commands if shutil.which(name) is None]
assert not missing, 'Missing required commands: '+','.join(missing)
result=subprocess.run(['awk','BEGIN { print 6 * 7 }'],capture_output=True,text=True,check=True,timeout=10)
assert result.stdout.strip()=='42', 'awk executable smoke failed'
print(json.dumps({'passed':True,'commands':commands,'awk_smoke':42}))
'''
