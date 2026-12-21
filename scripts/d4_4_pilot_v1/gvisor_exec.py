"""Isolated guest bootstrap: original D4.4 seccomp and process-count supervision.

Invoked with Python -I -S before any public or submission module can be imported.
"""
import ctypes
import os
from pathlib import Path
import signal
import sys
import time


class Filter(ctypes.Structure):
    _fields_ = [('code', ctypes.c_ushort), ('jt', ctypes.c_ubyte),
                ('jf', ctypes.c_ubyte), ('k', ctypes.c_uint)]


class Program(ctypes.Structure):
    _fields_ = [('len', ctypes.c_ushort), ('filter', ctypes.POINTER(Filter))]


def main():
    process_limit = int(sys.argv[1])
    data = Path('/trusted/seccomp.bpf').read_bytes()
    if not 0 < len(data) <= 4096 * 8 or len(data) % 8:
        raise ValueError('Invalid pinned seccomp program')
    filters = (Filter * (len(data) // 8)).from_buffer_copy(data)
    program = Program(len(filters), filters)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(38, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'Cannot set no-new-privileges')
    if libc.syscall(ctypes.c_long(317), ctypes.c_ulong(1), ctypes.c_ulong(0), ctypes.byref(program)):
        raise OSError(ctypes.get_errno(), 'Cannot install original D4.4 seccomp')
    pid = os.fork()
    if pid == 0:
        os.execvpe(sys.argv[2], sys.argv[2:], os.environ)
    while True:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            return os.waitstatus_to_exitcode(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status)
        # Ignore this trusted supervisor when applying the original task limit.
        count = sum(p.name.isdigit() for p in Path('/proc').iterdir()) - 1
        if count > process_limit:
            os.kill(-1, signal.SIGKILL)
            return 125
        time.sleep(.05)


if __name__ == '__main__':
    raise SystemExit(main())
