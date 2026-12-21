"""Bounded allocation-phase journals for the existing independent controller.

Only trusted split-mode workers publish here. This is not a sandbox boundary.
The parent can enforce deadlines while its child is blocked in synchronous work.
"""
import ctypes
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid

ENV = 'CAESRBENCH_ALLOCATION_PHASE_CHANNEL'
SCHEMA = 'caesrbench-allocation-phase-channel-v1'
MAX_EVENTS = 128
MAX_UNITS = 16
MAX_ALLOCATIONS = 256
MAX_FILE_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
_LOCK = threading.Lock()
_HISTORY = {}


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _start(pid):
    return int(Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19])


def _plain(path):
    path = Path(path).absolute()
    if path != path.resolve() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Linked allocation channel path')
    return path


def _read(path, maximum=MAX_FILE_BYTES, *, canonical=True):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        row = os.fstat(fd)
        if (not stat.S_ISREG(row.st_mode) or row.st_uid != os.getuid()
                or row.st_nlink != 1 or row.st_size > maximum):
            raise ValueError('Invalid bounded allocation channel file')
        raw = os.read(fd, maximum + 1)
        if len(raw) != row.st_size or len(raw) > maximum:
            raise ValueError('Allocation channel read changed or exceeded its bound')
        value = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite channel number')))
        if canonical and _bytes(value) != raw:
            raise ValueError('Noncanonical allocation channel file')
        return value, len(raw)
    finally:
        os.close(fd)


def _write(path, value, *, replace=False):
    raw = _bytes(value)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError('Allocation phase journal exceeds its byte limit')
    temporary = path.parent / ('.publish-' + uuid.uuid4().hex)
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fchmod(stream.fileno(), 0o444)
        if replace:
            os.replace(temporary, path)
        else:
            # Same exclusive Linux publication primitive as d54_native_control:
            # unlike hard-link publication, readers never see nlink==2.
            libc=ctypes.CDLL(None,use_errno=True);rename=getattr(libc,'renameat2',None)
            if rename is None:raise RuntimeError('Atomic exclusive renameat2 required')
            rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            rename.restype=ctypes.c_int
            if rename(-100,os.fsencode(temporary),-100,os.fsencode(path),1)!=0:
                error=ctypes.get_errno();raise OSError(error,os.strerror(error),str(path))
    finally:
        temporary.unlink(missing_ok=True)


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('Finite nonnegative allocation phase time required')
    return value


def _snapshot(value, config, previous=None):
    keys = {'schema','allocation_id','started_monotonic','observed_monotonic',
            'pod_create_seconds','queue_seconds','overall_end','closed','units'}
    if (type(value) is not dict or set(value) != keys
            or value['schema'] != 'caesrbench-allocation-phase-v1'
            or type(value['allocation_id']) is not str or not re.fullmatch('[0-9a-f]{32}', value['allocation_id'])
            or type(value['closed']) is not bool
            or type(value['units']) is not dict or not 1 <= len(value['units']) <= MAX_UNITS):
        raise ValueError('Invalid bounded allocation snapshot')
    for key in ('pod_create_seconds','queue_seconds'):
        if type(value[key]) is not int or value[key] != config[key]:
            raise ValueError('Allocation phase budget changed')
    started = _number(value['started_monotonic']); observed = _number(value['observed_monotonic'])
    if started < config['created_monotonic'] or observed < started or observed > time.monotonic() + .1:
        raise ValueError('Allocation phase clock moved backwards or into the future')
    expected = started + len(value['units']) * (config['pod_create_seconds'] + config['queue_seconds'])
    if abs(_number(value['overall_end']) - expected) > 1e-5:
        raise ValueError('Allocation overall deadline changed')
    for unit, row in value['units'].items():
        if (type(unit) is not str or not re.fullmatch('[A-Za-z0-9_.:-]{1,128}', unit)
                or type(row) is not dict or set(row) != {'phase','creation_elapsed_seconds','wait_elapsed_seconds','phase_deadline_monotonic'}
                or row['phase'] not in ('create','wait','scheduled','cleanup','pending')):
            raise ValueError('Invalid allocation unit phase')
        create = _number(row['creation_elapsed_seconds']); wait = _number(row['wait_elapsed_seconds'])
        phase = row['phase']; end = row['phase_deadline_monotonic']
        if phase in ('create','wait'):
            limit, used = (config['pod_create_seconds'], create) if phase == 'create' else (config['queue_seconds'], wait)
            if type(end) not in (int,float) or not math.isfinite(end) or abs(end-(observed+limit-used)) > 1e-5:
                raise ValueError('Allocation phase deadline differs from consumed budget')
        elif end is not None:
            raise ValueError('Inactive allocation phase has a deadline')
    if previous is None:
        if set(value['units']) != {'entry'} or value['units']['entry']['phase'] != 'create' or value['closed']:
            raise ValueError('Allocation must publish entry before preparation')
        return
    if previous['closed'] or observed < previous['observed_monotonic']:
        raise ValueError('Closed or reordered allocation journal')
    for key in ('allocation_id','started_monotonic','pod_create_seconds','queue_seconds'):
        if previous[key] != value[key]:
            raise ValueError('Allocation identity or original budget changed')
    old, new = previous['units'], value['units']
    binding = set(old) == {'entry'} and set(new) != {'entry'}
    if set(old) != set(new) and not binding:
        raise ValueError('Allocation unit topology was renewed')
    for unit, row in new.items():
        prior = old['entry'] if binding else old[unit]
        if binding and (row['phase'] != 'pending' or row['wait_elapsed_seconds'] != 0):
            raise ValueError('Native unit binding must inherit preflight before creation')
        for key in ('creation_elapsed_seconds','wait_elapsed_seconds'):
            if row[key] + 1e-6 < prior[key]:
                raise ValueError('Allocation consumed time was reset')
        if (not binding and row['phase'] == prior['phase'] and row['phase_deadline_monotonic'] is not None
                and row['phase_deadline_monotonic'] > prior['phase_deadline_monotonic'] + 1e-5):
            raise ValueError('Allocation phase deadline was renewed')


def publish_allocation_phase(snapshot):
    """Publish only a phase boundary or final close; absence of a parent refuses."""
    location = os.environ.get(ENV)
    if not location:
        raise RuntimeError('Split allocation requires its independent phase controller')
    config_path = _plain(location); root = config_path.parent
    config, _ = _read(config_path)
    if (config.get('schema') != SCHEMA or config.get('root') != str(root)
            or config.get('parent_pid') != os.getppid() or _start(os.getppid()) != config.get('parent_start')):
        raise ValueError('Allocation phase parent identity changed')
    ready, _ = _read(root.parent/'controller_monitor_ready.json',4096,canonical=False)
    pid = os.getpid(); start = _start(pid)
    if (ready.get('pid') != os.getppid() or ready.get('worker_pid') != pid or ready.get('worker_start') != start):
        raise ValueError('Allocation phase publisher is not the supervised worker')
    with _LOCK:
        allocation = snapshot.get('allocation_id') if type(snapshot) is dict else None
        key = (str(root), allocation)
        history = _HISTORY.get(key, [])
        if len(history) >= MAX_EVENTS:
            raise ValueError('Allocation phase event limit exceeded')
        _snapshot(snapshot, config, history[-1] if history else None)
        history = [*history, json.loads(_bytes(snapshot))]
        target = root/(allocation+'.json')
        envelope = dict(schema=SCHEMA,root=str(root),nonce=config['nonce'],worker_pid=pid,
            worker_start=start,snapshots=history)
        _write(target,envelope,replace=bool(_HISTORY.get(key)))
        _HISTORY[key] = history


class AllocationPhaseMonitor:
    """Owned by run_controller; all concurrently open IDs remain observable."""
    def __init__(self, workdir, *, pod_create_seconds, queue_seconds):
        self.root = _plain(workdir)/'allocation-phases'
        self.root.mkdir(mode=0o700)
        self.config = dict(schema=SCHEMA,root=str(self.root),nonce=uuid.uuid4().hex,
            parent_pid=os.getpid(),parent_start=_start(os.getpid()),created_monotonic=time.monotonic(),
            pod_create_seconds=pod_create_seconds,queue_seconds=queue_seconds)
        _write(self.root/'channel.json',self.config)
        self.previous = {}; self.observation = dict(allocations=0,events=0,active_allocations=0)

    @property
    def environment(self):
        return {ENV:str(self.root/'channel.json')}

    def check(self, *, worker_pid, worker_start, now=None):
        now = time.monotonic() if now is None else now
        _plain(self.root)
        current, config_bytes = _read(self.root/'channel.json')
        if current!=self.config or self.root.stat().st_uid!=os.getuid():
            raise ValueError('Allocation channel ownership changed')
        files=[]
        with os.scandir(self.root) as entries:
            for entry in entries:
                if len(files)>=2*MAX_ALLOCATIONS+1:
                    raise ValueError('Allocation channel entry limit exceeded')
                files.append(self.root/entry.name)
        paths = [p for p in files if re.fullmatch('[0-9a-f]{32}\\.json',p.name)]
        if len(paths)>MAX_ALLOCATIONS or any(p.name!='channel.json' and p not in paths and not p.name.startswith('.publish-') for p in files):
            raise ValueError('Allocation channel namespace limit exceeded')
        if not set(self.previous) <= {p.stem for p in paths}:
            raise ValueError('An allocation journal disappeared')
        total = config_bytes; events = active = 0; earliest = None
        for temporary in (p for p in files if p.name.startswith('.publish-')):
            try:row=temporary.lstat()
            except FileNotFoundError:continue
            if not stat.S_ISREG(row.st_mode) or row.st_uid!=os.getuid() or row.st_nlink!=1 or row.st_size>MAX_FILE_BYTES:
                raise ValueError('Invalid allocation publication temporary')
            total+=row.st_size
        if total>MAX_TOTAL_BYTES:
            raise ValueError('Allocation channel metadata limit exceeded')
        for path in paths:
            value, size = _read(path); total += size
            if total > MAX_TOTAL_BYTES:
                raise ValueError('Allocation channel metadata limit exceeded')
            if (set(value)!={'schema','root','nonce','worker_pid','worker_start','snapshots'}
                    or value['schema']!=SCHEMA or value['root']!=str(self.root) or value['nonce']!=self.config['nonce']
                    or value['worker_pid']!=worker_pid or value['worker_start']!=worker_start
                    or type(value['snapshots']) is not list or not 1<=len(value['snapshots'])<=MAX_EVENTS):
                raise ValueError('Foreign or unbounded allocation journal')
            history=value['snapshots']; old=self.previous.get(path.stem,[])
            if len(history)<len(old) or history[:len(old)]!=old:
                raise ValueError('Allocation journal prefix was rewritten')
            for i,event in enumerate(history):
                if event.get('allocation_id')!=path.stem:
                    raise ValueError('Allocation journal ID changed')
                _snapshot(event,self.config,history[i-1] if i else None)
                if event['observed_monotonic']>=event['overall_end']:
                    expired=dict(allocation_id=path.stem,unit=None,phase='overall',deadline_monotonic=event['overall_end'])
                    if earliest is None or expired['deadline_monotonic']<earliest['deadline_monotonic']:earliest=expired
                # Closing or replacing a phase cannot erase a deadline already
                # exceeded between parent samples.
                for unit,row in event['units'].items():
                    for phase,key,limit in [('create','creation_elapsed_seconds',self.config['pod_create_seconds']),
                                             ('wait','wait_elapsed_seconds',self.config['queue_seconds'])]:
                        if row[key]>=limit:
                            expired=dict(allocation_id=path.stem,unit=unit,phase=phase,
                                deadline_monotonic=event['observed_monotonic']+limit-row[key])
                            if earliest is None or expired['deadline_monotonic']<earliest['deadline_monotonic']:earliest=expired
            self.previous[path.stem]=history;events+=len(history);last=history[-1]
            if last['closed']:continue
            active+=1
            ends=[(last['overall_end'],'overall',None)]
            ends.extend((row['phase_deadline_monotonic'],row['phase'],unit)
                for unit,row in last['units'].items() if row['phase_deadline_monotonic'] is not None)
            end,phase,unit=min(ends)
            if earliest is None or end<earliest['deadline_monotonic']:
                earliest=dict(allocation_id=path.stem,unit=unit,phase=phase,deadline_monotonic=end)
        self.observation=dict(allocations=len(paths),events=events,active_allocations=active,metadata_bytes=total,
            earliest=earliest,limits=dict(allocations=MAX_ALLOCATIONS,events_per_allocation=MAX_EVENTS,
                units_per_allocation=MAX_UNITS,journal_bytes=MAX_FILE_BYTES,total_metadata_bytes=MAX_TOTAL_BYTES))
        if earliest is not None and now>=earliest['deadline_monotonic']:
            return dict(earliest,observed_monotonic=now)
        return None
