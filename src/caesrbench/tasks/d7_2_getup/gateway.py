"""D7.2 continuous online gateway; private result and public view are separate."""
from dataclasses import dataclass, asdict
from caesrbench.tasks.c3_common.subgoal_gateway import Gateway as BaseGateway


from caesrbench.tasks.c3_common.online_feedback import FeedbackConfig


class Gateway(BaseGateway):
    ALLOW_IMAGE_OMISSION = True
    REQUEST_LIMIT = None

    def __init__(self, *args, feedback_config=None, **kwargs):
        super().__init__(*args, **kwargs)
        if self.mode != 'online':
            raise ValueError('D7.2 requires one online episode')
        self.visibility = FeedbackConfig.parse(feedback_config)
        self.invalid = False
        self.fault = None

    def _feedback(self):
        state = self.world.checkpoints()
        value = dict(terminated=self.finished, can_continue=not self.finished, valid=not self.invalid)
        if self.visibility.task_success:
            value['success'] = bool(state['success'] and not self.invalid)
        if self.visibility.task_progress:
            value['checkpoints'] = dict(state['predicates'])
        return value

    def observation(self, include_arrays=True):
        value = super().observation(include_arrays)
        value.pop('budget', None)  # Remaining time is requested via get_time().
        value['feedback'] = self._feedback()
        return value

    def public_terminal(self):
        out = dict(episode_id=self.episode_id, tick=self.tick, control_ticks=self.tick,
                   time_s=self.tick*self.spec.control_dt_s, task_id=self.task_id,
                   profile=self.profile, mode=self.mode, **self._feedback())
        # A hidden success still closes the episode, but no reason aliases it.
        out['termination_reason'] = ('task_ended' if self.terminal == 'success'
                                     and not self.visibility.task_success else self.terminal)
        return out

    def result(self):
        """Trusted report only: never put this dictionary in a public response."""
        value = self.world.result()
        if self.invalid or not value.get('valid', True):
            self.invalid = True
            value = {**value, 'score': None, 'success': False, 'efficiency_score': None,
                     'completion_score': None, 'success_score': None, 'status': 'invalid', 'fault': self.fault}
        return {**value, 'valid': not self.invalid, 'episode_id': self.episode_id,
                'tick': self.tick, 'time_s': self.tick*self.spec.control_dt_s,
                'profile': self.profile, 'task_id': self.task_id, 'mode': self.mode,
                'termination_reason': self.terminal}

    def _end(self, reason):
        if self.terminal is None:
            self.terminal = reason
            self.finished = True
            self.world.finish()
            self.history[self.episode_id] = {'report': self.result()}
            self.audit.append(dict(op='terminal', tick=self.tick, reason=reason))
        return self.result()

    def _fault(self, exc):
        self.invalid = True
        self.fault = {'type': type(exc).__name__, 'message': str(exc),
                      'completed_tick': self.tick, 'physics_prefix': self.world.fault_state()}
        self.terminal = 'simulator_failure'
        self.finished = True
        self.world.invalidate()
        self.history[self.episode_id] = {'report': self.result()}
        self.audit.append(dict(op='terminal', tick=self.tick, reason=self.terminal))

    def _error(self, code, message, terminal=False):
        value = {'ok': False, 'error': {'code': code, 'message': message}}
        if terminal:
            value['terminal'] = self.public_terminal()
        return value

    def handle(self, request):
        # Base validation and tombstones are retained. _dispatch catches all
        # execution exceptions so even failed requests reach the dedup cache.
        with self._lock:
            return self._handle(request)

    def _handle(self, request):
        # Base expiry invokes _error, whose terminal payload is already filtered.
        return super()._handle(request)

    def _dispatch(self, r, op):
        if op in ('reset', 'rewind', 'end_episode', 'export_actions'):
            return self._error('forbidden', 'One irrevocable episode; operation forbidden')
        if op == 'get_time':
            now = self.budget.clock()
            return dict(ok=True, elapsed_seconds=max(0., now-self.budget.start),
                        remaining_seconds=max(0., self.budget.stage_seconds-(now-self.budget.start)),
                        deadline_monotonic=self.budget.start+self.budget.stage_seconds)
        if op not in ('observe', 'step', 'execute', 'finish'):
            return self._error('operation', 'Unknown operation')
        if self.finished:
            return (dict(ok=True, terminal=self.public_terminal()) if op in ('observe','finish')
                    else self._error('finished', 'Episode ended; no further actions', True))
        images = r.get('include_images', True)
        if type(images) is not bool:
            return self._error('observation_options', 'include_images must be boolean')
        if op == 'finish':
            self._end('finish')
            return dict(ok=True, terminal=self.public_terminal())
        if op == 'observe':
            try:
                return dict(ok=True, observation=self.observation(images))
            except Exception as exc:
                self._fault(exc)
                return self._error('simulator_failure', 'Observation failed; run invalid', True)
        if r.get('episode_id') != self.episode_id or type(r.get('expected_tick')) is not int or r['expected_tick'] != self.tick:
            return self._error('stale_tick', 'Observe to establish current episode/tick')
        try:
            batch = [r['action']] if op == 'step' else r['actions']
            if not isinstance(batch, list) or not 1 <= len(batch) <= self.spec.batch_max_actions:
                raise ValueError('Batch must contain 1–%d actions' % self.spec.batch_max_actions)
        except (KeyError, ValueError, TypeError) as exc:
            return self._error('invalid_action', str(exc))
        rows = []
        for index, action in enumerate(batch):
            try:
                rows.append(self.spec.validate_action(action))
            except (ValueError, KeyError, TypeError) as exc:
                out = self._error('invalid_action', str(exc))
                out['error']['action_index'] = index
                return out
        executed = 0
        for row in rows:
            if self.budget.expired():
                self._end('stage_timeout')
                break
            before = self.world.tick
            try:
                self.world.step(row)
            except Exception as exc:
                # A completed action followed by sensor/render failure still
                # counts. The session exposes its committed counter explicitly.
                if self.world.tick == before + 1:
                    self._record_action(row)
                    executed += 1
                self._fault(exc)
                break
            self._record_action(row)
            executed += 1
            if self.world.checkpoints()['success']:
                self._end('success')
                break
            if self.budget.expired():
                self._end('stage_timeout')
                break
        out = dict(ok=not self.invalid, requested_actions=len(rows), executed_actions=executed,
                   control_ticks=self.tick)
        if not self.invalid:
            try:
                out['observation'] = self.observation(images)
            except Exception as exc:
                self._fault(exc)
                out['ok'] = False
        if self.invalid:
            out['error'] = {'code':'simulator_failure', 'message':'Simulator or observation failed; run invalid'}
        if self.terminal:
            out['terminal'] = self.public_terminal()
        return out

    def _record_action(self, row):
        self.tick += 1
        self.budget.total_ticks += 1
        self.actions.append(list(row))
        self.audit.append(dict(op='step', episode_id=self.episode_id, tick=self.tick))
