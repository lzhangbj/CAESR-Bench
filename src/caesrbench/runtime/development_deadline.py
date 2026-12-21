"""Publish the development deadline for the current isolated D1/D2 harnesses."""
import hashlib
import json
from pathlib import Path


async def publish_deadline(backend, deadline, public_archive=None):
    """Trusted controller writes the immutable budget before the first model call."""
    if backend._agent_started:
        raise RuntimeError('deadline cannot be republished after agent release')
    script = """import json,pathlib,sys,os,hashlib
p=pathlib.Path('/runtime' if os.environ.get('CAESRBENCH_RUNTIME_VOLUME')=='1' else '/workspace/session/rootfs')/'public/budget.json'
v=json.loads(p.read_text());v['submission_deadline_utc']=json.loads(sys.stdin.buffer.read(1024))
b=(json.dumps(v,indent=2)+'\\n').encode()
# Public files are already readonly to the guest. Only the trusted owner may
# temporarily change this file's mode before evidence release; restore it even
# on write failure. The guest root mount remains readonly throughout.
p.chmod(0o600)
try:p.write_bytes(b)
finally:p.chmod(0o444)
print(json.dumps({'sha256':hashlib.sha256(b).hexdigest()}))
"""
    response = json.loads(await backend._exec(['/usr/bin/python3', '-c', script], json.dumps(deadline).encode(), timeout=10))
    if public_archive is not None:
        path = Path(public_archive)/'budget.json'
        budget = json.loads(path.read_bytes())
        budget['submission_deadline_utc'] = deadline
        data = (json.dumps(budget, indent=2)+'\n').encode()
        if hashlib.sha256(data).hexdigest() != response['sha256']:
            raise RuntimeError('delivered deadline budget does not match archived bytes')
        path.write_bytes(data)
        manifest = {str(p.relative_to(public_archive)): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in Path(public_archive).rglob('*') if p.is_file()}
        (Path(public_archive).parent/'public-manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')

