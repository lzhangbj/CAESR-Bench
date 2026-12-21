"""Linux subreaper for one trusted native CLI and all its orphaned descendants.

No command/environment logging. This is lifecycle supervision, not a resource
cgroup or a boundary against hostile host programs. Candidate code stays remote.
"""
from __future__ import annotations
import ctypes
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from .diagnostic_controller import _process_table, _owned_processes, _signal_owned
from .schema import canonical_bytes


def run(receipt,argv,*,expected_parent):
    receipt=Path(receipt).absolute()
    if receipt.exists() or any(p.is_symlink() for p in (receipt,*receipt.parents)):
        raise RuntimeError('Fresh trusted native process receipt required')
    if type(expected_parent) is not int or expected_parent<=1:
        raise ValueError('Explicit live spawning worker PID required')
    libc=ctypes.CDLL(None,use_errno=True)
    stop=False;parent_exited=False
    def cancel(signum,frame):
        nonlocal stop,parent_exited
        stop=True;parent_exited=parent_exited or os.getppid()!=expected_parent
    for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,cancel)
    # Install the handler before arming the signal: parent death requests the
    # same bounded descendant drain, rather than killing this subreaper first.
    if libc.prctl(1,signal.SIGTERM,0,0,0)!=0:
        raise OSError(ctypes.get_errno(),'Cannot arm parent-death signal')
    if libc.prctl(36,1,0,0,0)!=0:raise OSError(ctypes.get_errno(),'Cannot enable child subreaper')
    # PDEATHSIG does not report a death that preceded prctl. Never adopt init
    # or a higher subreaper as authorization to start a new CLI.
    parent_exited=os.getppid()!=expected_parent
    stop=stop or parent_exited
    own=os.getpid();table=_process_table();identities={own:table[own]['start']}
    child=None;exit_code=None;clean=False;reaped=0
    def reap():
        nonlocal reaped,exit_code
        while True:
            try:pid,status=os.waitpid(-1,os.WNOHANG)
            except ChildProcessError:return
            if pid==0:return
            reaped+=1
            if child is not None and pid==child.pid:
                exit_code=os.waitstatus_to_exitcode(status);child.returncode=exit_code
    def descendants():
        table=_process_table()
        owned=_owned_processes(table,own,identities)
        owned.pop(own,None)
        return owned
    try:
        parent_exited=parent_exited or os.getppid()!=expected_parent
        stop=stop or parent_exited
        if not stop:child=subprocess.Popen(argv,start_new_session=True)
        while not stop and exit_code is None:
            descendants();reap();time.sleep(.05)
    finally:
        # Orphans, including double-fork + setsid children, are reparented here
        # by the kernel. Refresh ancestry after each signal/reap, even when the
        # original CLI leader exited between samples.
        end=time.monotonic()+5;term_until=time.monotonic()+1
        while time.monotonic()<end:
            reap();owned=descendants()
            if not owned:
                reap();clean=True;break
            _signal_owned(owned,signal.SIGTERM if time.monotonic()<term_until else signal.SIGKILL)
            time.sleep(.05)
        parent_exited=parent_exited or os.getppid()!=expected_parent
        value=dict(schema='harbor-native-process-v1',subreaper=True,cleanup_confirmed=clean,
            expected_parent_pid=expected_parent,parent_death_signal='SIGTERM',
            parent_exited=parent_exited,cli_started=child is not None,
            cli_exit_code=exit_code,reaped_children=reaped,observed_processes=len(identities)-1,
            scope='kernel-adopted and identity-checked CLI descendants; not hard resource containment')
        with receipt.open('xb') as f:f.write(canonical_bytes(value)+b'\n')
    return 0 if stop and clean else (exit_code if clean and exit_code is not None and exit_code>=0 else 1)


if __name__=='__main__':
    if len(sys.argv)<6 or sys.argv[1]!='--expected-parent' or sys.argv[4]!='--':
        raise SystemExit('--expected-parent PID receipt -- command required')
    raise SystemExit(run(sys.argv[3],sys.argv[5:],expected_parent=int(sys.argv[2])))
