"""Trusted Pod-local workspace accounting; no task imports or agent code.

Copied into the outer Pod, outside the guest's mounts/PID namespace. The
controller enforces limits; the sticky exceeded receipt survives temporary RPC
loss. This is monitoring, not a filesystem hard quota.
"""
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import time


def scan(base, full):
    size = entries = 0
    roots = [base / 'work', *base.glob('command-tmp-*'), *base.glob('query-work-*')]
    if full:
        roots.append(base / 'logs')
    def failed(exc):
        if not isinstance(exc, FileNotFoundError):
            raise exc
    for root in roots:
        for directory, dirs, files in os.walk(root, followlinks=False, onerror=failed):
            for name in dirs + files:
                try:
                    item = (Path(directory) / name).lstat()
                except FileNotFoundError:
                    continue
                # Submission has a byte cap, never an entry-count cap.
                path = Path(directory) / name
                if not path.is_relative_to(base / 'work' / 'submission'):
                    entries += 1
                if stat.S_ISREG(item.st_mode) or stat.S_ISLNK(item.st_mode):
                    size += item.st_size
    return dict(bytes=size, entries=entries)


def serve(root, base, full, limit, interval=2):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / 'lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # Lost start ACK: a second start cannot create two monitors.
        sequence = 0
        exceeded = None
        while True:
            began = time.monotonic()
            sequence += 1
            packet = dict(sequence=sequence, scan_started=began)
            try:
                usage = scan(base, full)
                if usage['bytes'] > limit or (not full and usage['entries'] > 200000):
                    exceeded = exceeded or usage
                packet.update(usage=usage, exceeded=exceeded)
            except Exception as exc:
                packet.update(error_type=type(exc).__name__, error=str(exc)[:1000], exceeded=exceeded)
            packet['scan_finished'] = time.monotonic()
            temporary = root / 'sample.tmp'
            temporary.write_text(json.dumps(packet))
            temporary.replace(root / 'sample.json')
            time.sleep(interval)


# Each read uses ONE raw exec and returns a small record. A final barrier requests
# a scan that began after command completion, not merely a cached sample.
READ = r'''import json,pathlib,sys,time
root=pathlib.Path(sys.argv[1]);barrier=sys.argv[2]
if barrier:
 p=root/('barrier-'+barrier)
 if not p.exists():p.write_text(str(time.monotonic()))
 required=float(p.read_text())
else:required=0
try:sample=json.loads((root/'sample.json').read_text())
except FileNotFoundError:sample={}
print(json.dumps({'sample':sample,'now':time.monotonic(),'required':required}),flush=True)
'''

START = r'''import pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True,mode=0o700)
with (root/'daemon.log').open('ab',buffering=0) as log:
 subprocess.Popen(['/usr/bin/python3',str(root/'monitor.py'),str(root),'/workspace/session',sys.argv[2],sys.argv[3]],stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
print('started',flush=True)
'''

if __name__ == '__main__':
    serve(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == 'full', int(sys.argv[4]))
