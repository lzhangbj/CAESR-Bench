"""One original queue allowance shared across the exact D4.3 role sequence."""
import math
import time

from .schema import ContractError


class D43QueueAllowance:
    def __init__(self,seconds,*,clock=time.monotonic):
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0:
            raise ContractError('Finite D4.3 queue allowance required')
        self.initial=float(seconds);self.remaining=float(seconds);self.clock=clock;self.active=None

    def begin(self):
        if self.active is not None:raise ContractError('D4.3 original leases must allocate serially')
        if self.remaining<=0:raise TimeoutError('Original D4.3 queue allowance exhausted')
        self.active=self.clock()
        return self.remaining

    def finish(self):
        if self.active is None:raise ContractError('D4.3 queue scope was not started')
        elapsed=self.clock()-self.active
        if not math.isfinite(elapsed) or elapsed<0:raise ContractError('D4.3 monotonic queue clock changed')
        self.remaining=max(0.0,self.remaining-elapsed);self.active=None
