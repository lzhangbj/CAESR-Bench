"""Trusted serial session state machine for the sub-goal tasks (C3 .1–.5), task-generic.

Same wire semantics as the drawer gateways (request ids, idempotent replies,
stale-tick protection, bounded batches, budgets) but the action schema, control
period and camera set come from the world's `InterfaceSpec`, and results are the
sub-goal scoring record. Three modes:

  online   (D7): one irrevocable episode, no reset/end_episode/export_actions, no
                 tick horizon, invalid actions are recoverable protocol errors
  offline  (D8): resettable development trials within the development budget;
                 export_actions returns the executed rows; finish is a controller tool
  policy   (D9): resettable development trials on the declared development cases;
                 case selection by `reset(case=...)`; final cases run by the policy runner

Image frames are large (a 640x480 RGB-D camera is about 2.1 MB), so a batch reply
carries camera arrays only in its last observation; intermediate observations list
the frame tick with `omitted: true`. A single `step` or `observe` always carries the
arrays. This schedule is public (INTERFACE.md) and is a communication limit, not a
sensor-rate change: rendering still happens at the declared sensor period.
"""
from collections import OrderedDict
import threading
import time
import uuid

import numpy as np

from .budget import Budget
from .request_validation import fingerprint

MODES = ('online', 'offline', 'policy')
MAX_BATCH = 20


class Gateway:
    ALLOW_IMAGE_OMISSION = False
    REQUEST_LIMIT = 400000  # task adapters may explicitly opt out of a call quota
    def __init__(self, world, task_id, *, mode, session_id=None, stage_seconds=6000, horizon=None,
                 dev_ticks=60000, dev_episodes=64, clock=time.monotonic, profile=None, case_names=None):
        if mode not in MODES:
            raise ValueError('mode must be one of %s' % (MODES,))
        if mode == 'online' and horizon is not None:
            raise ValueError('online mode has no tick horizon')
        self.world = world
        self.spec = world.spec
        self.task_id = task_id
        self.mode = mode
        self.profile = profile or self.spec.profile
        self.session_id = session_id or uuid.uuid4().hex
        self.development = mode != 'online'
        self.budget = Budget(stage_seconds, horizon, dev_ticks, dev_episodes, clock, max_horizon=max(3000, horizon or 0))
        self.case_names = list(case_names or [])
        self.case = self.case_names[0] if self.case_names else None
        self.tick = 0
        self.episode_id = uuid.uuid4().hex
        self.terminal = None
        self.finished = False
        self._lock = threading.RLock()
        self._cache = OrderedDict()
        self._seen = {}
        self.actions = []
        self.history = {}
        self.audit = []

    # -- observation and result -----------------------------------------------------
    def observation(self, include_arrays=True):
        obs = self.world.observe(include_arrays=include_arrays)
        out = {'schema_version': 'c3-observation-v2', 'episode_id': self.episode_id, 'tick': self.tick,
               'time_s': self.tick * self.spec.control_dt_s}
        if self.case is not None:
            out['case'] = self.case
        for f in self.spec.instruments:
            out[f.name] = obs[f.name]
        out['cameras'] = obs['cameras']
        out['feedback'] = obs['feedback']
        out['budget'] = self.budget.remaining(self.tick, self.development)
        return out

    def result(self):
        r = self.world.public_result()
        out = {'episode_id': self.episode_id, 'tick': self.tick, 'time_s': self.tick * self.spec.control_dt_s,
               'task_id': self.task_id, 'profile': self.profile, 'mode': self.mode,
               'score': float(r['score']), 'success': bool(r['success']),
               'completion_score': float(r['completion_score']), 'success_score': float(r['success_score']),
               'efficiency_score': float(r['efficiency_score']), 'progress': float(r['progress']),
               'subgoals': {k: {'weight': float(v['weight']), 'credit': float(v['credit'])} for k, v in r['subgoals'].items()},
               'scoring_id': r['scoring_id'], 'reference_ticks': int(r['reference_ticks']), 'exponent_k': float(r['exponent_k']),
               'control_ticks': int(r['control_ticks']), 'termination_reason': self.terminal}
        if self.case is not None:
            out['case'] = self.case
        if self.terminal is not None and 'diagnostics' in r:
            out['diagnostics'] = r['diagnostics']
        return out

    def _end(self, reason):
        if self.terminal is None:
            self.terminal = reason
            entry = {'report': self.result(), 'case': self.case}
            if self.mode != 'online':
                entry['actions'] = [list(a) for a in self.actions]
            private = self.world.result().get('private_diagnostics')
            if private is not None:
                entry['private_diagnostics'] = private
            self.history[self.episode_id] = entry
            self.audit.append({'op': 'terminal', 'episode_id': self.episode_id, 'tick': self.tick, 'reason': reason})
        return self.result()

    def terminate(self, reason='agent_fault'):
        with self._lock:
            return self._end(reason)

    def _error(self, code, message, terminal=False):
        out = {'ok': False, 'error': {'code': code, 'message': message}}
        if terminal:
            out['terminal'] = self.result()
        return out

    # -- request handling ------------------------------------------------------------
    def handle(self, request):
        with self._lock:
            return self._handle(request)

    def _handle(self, r):
        if not isinstance(r, dict) or r.get('session_id') != self.session_id:
            return self._error('unauthorized', 'Invalid session')
        op = r.get('op')
        rid = r.get('request_id')
        if not isinstance(rid, str) or not 1 <= len(rid) <= 128:
            return self._error('request_id', 'A bounded request ID is required')
        try:
            digest = fingerprint(r, max(128 * 1024, min(1024 * 1024, self.spec.batch_max_actions * 2048)))
        except ValueError:
            return self._error('request_format', 'Finite bounded JSON required')
        if rid in self._seen:
            if self._seen[rid] != digest:
                return self._error('retry_conflict', 'Request ID has a different payload')
            if rid in self._cache:
                return self._cache[rid]
            return self._error('response_expired', 'Already processed; no action repeated. Read current observation.')
        if self.REQUEST_LIMIT is not None and len(self._seen) >= self.REQUEST_LIMIT:
            return self._error('request_limit', 'Session request limit reached')
        if self.budget.expired():
            self.finished = True
            self._end('stage_timeout')
            out = self._error('stage_timeout', 'Stage deadline exceeded', True)
        else:
            out = self._dispatch(r, op)
        self._seen[rid] = digest
        self._cache[rid] = out
        while len(self._cache) > 4:
            self._cache.popitem(last=False)
        return out

    def _dispatch(self, r, op):
        include_images = r.get('include_images', True)
        if type(include_images) is not bool or (not include_images and not self.ALLOW_IMAGE_OMISSION):
            return self._error('observation_options', 'Image omission is not supported or option is not boolean')
        if op not in ('observe', 'step', 'execute', 'reset', 'end_episode', 'export_actions', 'finish'):
            return self._error('operation', 'Operation not permitted by world gateway')
        if not self.development and op in ('reset', 'end_episode', 'export_actions'):
            return self._error('forbidden', 'D7 has one irrevocable episode; there is no reset, end_episode or export')
        if self.finished:
            return self._error('finished', 'Session is finished', True)
        if op == 'observe':
            return {'ok': True, 'observation': self.observation(include_arrays=include_images), **({'terminal': self.result()} if self.terminal else {})}
        if op == 'finish':
            if self.development:
                return self._error('use_end_episode', 'End trials with end_episode; the submit tool freezes the artifact')
            self.finished = True
            return {'ok': True, 'terminal': self._end('finish')}
        if op == 'end_episode':
            return {'ok': True, 'terminal': self._end('end_episode')}
        if op == 'export_actions':
            eid = r.get('episode_id', self.episode_id)
            rows = self.actions if eid == self.episode_id else self.history.get(eid, {}).get('actions')
            if rows is None:
                return self._error('episode', 'Unknown session episode')
            chunks = [np.asarray(rows[i:i + 4000], dtype='<f8').reshape(-1, self.spec.action_size).copy() for i in range(0, len(rows), 4000)]
            return {'ok': True, 'episode_id': eid, 'actions': {'control_dt_s': self.spec.control_dt_s, 'columns': self.spec.action_columns,
                                                               'action_chunks': chunks, 'rows': len(rows)}}
        if op == 'reset':
            if self.budget.episodes >= self.budget.dev_episodes or self.budget.total_ticks >= self.budget.dev_ticks:
                return self._error('development_budget', 'No development trial capacity remains')
            case = r.get('case', self.case)
            if self.case_names and case not in self.case_names:
                return self._error('case', 'Unknown development case %r; declared: %s' % (case, self.case_names))
            previous_terminal = self._end('reset')
            if self.case_names and case != self.case:
                self.world.select_case(case)
            self.case = case
            self.world.reset()
            self.budget.episodes += 1
            self.tick = 0
            self.episode_id = uuid.uuid4().hex
            self.terminal = None
            self.actions = []
            out = {'ok': True, 'observation': self.observation()}
            if 'diagnostics' in previous_terminal:
                out['previous_terminal'] = previous_terminal
            if self.mode == 'policy' and hasattr(self.world, 'public_case'):
                out['case_file'] = self.world.public_case()       # the public case file (what a policy receives on init)
            return out
        if self.terminal:
            return self._error('episode_terminal', 'Reset or finish required', True)
        if self.world.terminated:
            self._end(self.world.termination_reason or 'physical_terminal')
            return self._error('episode_terminal', 'Physical terminal condition reached; reset or finish required', True)
        if r.get('episode_id') != self.episode_id or type(r.get('expected_tick')) is not int or r['expected_tick'] != self.tick:
            return self._error('stale_tick', 'Episode or expected tick does not match')
        try:
            batch = [r['action']] if op == 'step' else r['actions']
            if not isinstance(batch, list) or not 1 <= len(batch) <= self.spec.batch_max_actions:
                raise ValueError('Batch length must be 1–%d' % self.spec.batch_max_actions)
            rows = [self.spec.validate_action(a) for a in batch]
        except (ValueError, KeyError, TypeError) as exc:
            return self._error('invalid_action', str(exc))
        if (self.budget.horizon is not None and self.tick + len(rows) > self.budget.horizon) or \
           (self.development and self.budget.total_ticks + len(rows) > self.budget.dev_ticks):
            return self._error('tick_budget', 'Batch exceeds remaining ticks; submit a shorter batch')
        observations = []
        for i, row in enumerate(rows):
            if self.budget.expired():
                self._end('stage_timeout')
                self.finished = True
                break
            self.world.step(row)
            self.tick += 1
            self.budget.total_ticks += 1
            self.actions.append(row)
            last = i == len(rows) - 1
            self.audit.append({'op': 'step', 'episode_id': self.episode_id, 'tick': self.tick, **({} if self.mode == 'online' else {'action': row})})
            if self.world.terminated:
                self._end(self.world.termination_reason or 'physical_terminal')
                observations.append(self.observation(include_arrays=include_images))
                break
            if self.tick == self.budget.horizon:
                self._end('horizon')
            elif self.development and self.budget.total_ticks == self.budget.dev_ticks:
                self._end('development_ticks')
            observations.append(self.observation(include_arrays=include_images and (last or self.terminal is not None)))
            if self.terminal:
                break
        out = {'ok': True}
        if op == 'step' and observations:
            out['observation'] = observations[0]
        else:
            out['observations'] = observations
        if self.terminal:
            out['terminal'] = self.result()
        return out
