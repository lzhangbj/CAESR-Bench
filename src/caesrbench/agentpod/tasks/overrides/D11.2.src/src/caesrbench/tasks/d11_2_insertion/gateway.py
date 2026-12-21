"""Versioned D11.2 service semantics, independent of historical C4 gateways."""
from collections import OrderedDict
import copy
import hashlib
import json
import time

import numpy as np

from .resources import DEVELOPMENT_SECONDS


class Gateway:
    def __init__(self, world, *, seconds=DEVELOPMENT_SECONDS, clock=time.monotonic, allow_reset=True):
        if type(allow_reset) is not bool:raise ValueError('Boolean reset permission required')
        self.allow_reset=allow_reset
        if not np.isfinite(seconds) or seconds<=0:raise ValueError('Positive development budget required')
        self.world=world;self.clock=clock;self.deadline=clock()+seconds
        self.final=False;self.stopped=False;self.episode=0;self.total_actions=0;self.resets=0
        self.seen={};self.cache=OrderedDict()

    def remaining(self):return max(0.0,self.deadline-self.clock())

    def handle(self,request):
        if not isinstance(request,dict):return dict(ok=False,error='invalid_request')
        rid=request.get('request_id')
        if not isinstance(rid,str) or not 1<=len(rid)<=128:return dict(ok=False,error='request_id_required')
        try:encoded=json.dumps(request,sort_keys=True,allow_nan=False)
        except (TypeError,ValueError,RecursionError):return dict(ok=False,error='invalid_request')
        digest=hashlib.sha256(encoded.encode()).hexdigest()
        if (self.final or self.remaining()==0) and request.get('op') not in ('get_time','time_left'):
            self.final=True;return dict(ok=False,error='session_closed',executed_actions=0)
        if rid in self.seen:
            if self.seen[rid]!=digest:return dict(ok=False,error='request_id_conflict')
            if rid in self.cache:return copy.deepcopy(self.cache[rid])
            return dict(ok=False,error='response_expired',executed_actions=0)
        before=self.world.tick;total_before=self.total_actions
        try:
            reply=self._dispatch(request)
        except Exception:
            # Cache failures after execution as well: retries must never repeat
            # completed actions, and private simulator paths/messages stay private.
            self.stopped=True
            executed=max(0,self.world.tick-before) if request.get('op') in ('step','execute') else 0
            self.total_actions=total_before+executed
            reply=dict(ok=False,error='simulator_or_observation_failure',
                       executed_actions=executed,
                       total_actions=self.total_actions,recovery='reset required' if self.allow_reset else 'infrastructure failure; no reset recovery')
        self.seen[rid]=digest;self.cache[rid]=copy.deepcopy(reply)
        while len(self.cache)>4:self.cache.popitem(last=False)
        return reply

    def _dispatch(self,r):
        op=r.get('op')
        if not isinstance(op,str):return dict(ok=False,error='invalid_operation')
        allowed={'get_time':set(),'time_left':set(),'finish':set(),'end_episode':set(),'reset':set(),'observe':set(),
                 'step':{'action','episode','expected_tick'},'execute':{'actions','episode','expected_tick'}}
        if op not in allowed:return dict(ok=False,error='unsupported_operation')
        if set(r) != {'op','request_id'} | allowed[op]:return dict(ok=False,error='invalid_fields')
        if op in ('get_time','time_left'):return dict(ok=True,remaining_s=self.remaining(),total_actions=self.total_actions,resets=self.resets)
        if self.final or self.remaining()==0:
            self.final=True;return dict(ok=False,error='session_closed',executed_actions=0)
        if op=='rewind':return dict(ok=False,error='rewind_disabled',executed_actions=0)
        if op=='end_episode':
            self.stopped=True;return dict(ok=True,ended=True,episode=self.episode)
        if op=='finish':self.final=True;return dict(ok=True,finished=True)
        if op=='reset':
            if not self.allow_reset:
                return dict(ok=False,error='reset_disabled',executed_actions=0,
                            total_actions=self.total_actions,resets=self.resets,episode=self.episode)
            self.world.reset();self.episode+=1;self.resets+=1;self.stopped=False
            return self._receipt(0,0)
        if op=='observe':return self._receipt(0,0)
        if op not in ('step','execute'):return dict(ok=False,error='unknown_operation')
        if self.stopped:return dict(ok=False,error='episode_stopped',executed_actions=0)
        if (type(r.get('episode')) is not int or r['episode']!=self.episode or
            type(r.get('expected_tick')) is not int or r['expected_tick']!=self.world.tick):
            return dict(ok=False,error='stale_state',executed_actions=0)
        batch=[r.get('action')] if op=='step' else r.get('actions')
        if not isinstance(batch,list) or not 1<=len(batch)<=20:
            return dict(ok=False,error='invalid_batch',executed_actions=0)
        try:rows=[self.world.validate_action(a) for a in batch]
        except (ValueError,TypeError,OverflowError):return dict(ok=False,error='invalid_action',executed_actions=0)
        count=0;reason=None
        for row in rows:
            if self.remaining()==0:self.final=True;reason='deadline';break
            self.world.step(row);count+=1;self.total_actions+=1
            # Physical outcomes (fall, contact, joint error, workspace exit)
            # never shorten execution or produce a numeric threshold oracle.
        return self._receipt(len(rows),count,reason)

    def _receipt(self,requested,executed,reason=None):
        raw=self.world.observe()
        observation={k:copy.deepcopy(raw[k]) for k in ('tick','time_s','applied_target')}
        if set(raw['cameras'])!={'overview','left_gripper','right_gripper'}:raise RuntimeError('Observation bundle mismatch')
        observation['cameras']={n:{k:copy.deepcopy(raw['cameras'][n][k]) for k in ('rgb','tick','time_s')} for n in ('overview','left_gripper','right_gripper')}
        if self.remaining()==0:
            self.final=True
            return dict(ok=False,error='session_closed',executed_actions=executed,total_actions=self.total_actions)
        return dict(ok=True,observation=observation,episode=self.episode,
                    requested_actions=requested,executed_actions=executed,
                    total_actions=self.total_actions,stop_reason=reason,remaining_s=self.remaining())
