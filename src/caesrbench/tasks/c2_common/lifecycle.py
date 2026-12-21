"""Shared monotonic development clock and inert acceptance boundary."""
import math
from pathlib import Path
import time
from .submission import inventory


def remaining_seconds(deadline, *, now=None):
    if not math.isfinite(deadline):raise ValueError('Finite absolute deadline required')
    return max(0.,deadline-(time.monotonic() if now is None else now))


def accept_staged(staged,destination,receipt,*,deadline):
    staged,destination=Path(staged),Path(destination)
    if destination.exists():raise FileExistsError('Submission already frozen')
    if inventory(staged)!=receipt['files']:raise ValueError('Checked submission changed before acceptance')
    if remaining_seconds(deadline)<=0:raise TimeoutError('Development deadline reached')
    staged.rename(destination)
    return receipt
