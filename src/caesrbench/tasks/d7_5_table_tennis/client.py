# Appended to the public c3_client.py; no private simulator imports.
def _get_time(self):
    return self.rpc.call('get_time')


def _refresh_ball(self):
    return self.rpc.call('refresh_ball', episode_id=self.rpc.episode_id,
                         expected_tick=self.rpc.tick)


def _local_outcome_actions(self, actions):
    for index, action in enumerate(actions):
        try:
            self.spec.validate_action(action)
        except (ValueError, KeyError, TypeError) as exc:
            return {'ok': False, 'observation': None, 'terminal': None,
                    'requested_actions': len(actions), 'executed_actions': 0,
                    'control_ticks': self.rpc.tick, 'episode_id': self.rpc.episode_id,
                    'error': {'code': 'invalid_action', 'message': str(exc),
                              'source': 'local_validation', 'action_index': index}}
    return None


Client.get_time = _get_time
Client.refresh_ball = _refresh_ball
Client._local = _local_outcome_actions


def _outcome_execute(self, actions, *, include_images=True):
    try:
        rows = list(actions)
    except TypeError:
        rows = None
    if rows is None or not 1 <= len(rows) <= self.spec.batch_max_actions:
        return {'ok': False, 'observation': None, 'terminal': None,
                'requested_actions': None if rows is None else len(rows),
                'executed_actions': 0, 'control_ticks': self.rpc.tick,
                'episode_id': self.rpc.episode_id,
                'error': {'code': 'invalid_action', 'source': 'local_validation',
                          'message': 'Batch must contain 1–20 actions'}}
    return self._local(rows) or self.rpc.call('execute', actions=rows,
        **({} if include_images else {'include_images': False}))


Client.execute = _outcome_execute
