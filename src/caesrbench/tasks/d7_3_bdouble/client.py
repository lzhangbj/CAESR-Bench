# Appended to the public c3_client.py; no simulator imports.
def _get_time(self):
    return self.rpc.call('get_time')
Client.get_time = _get_time

def _local_checkpoint_actions(self, actions):
    for index, action in enumerate(actions):
        try:
            self.spec.validate_action(action)
        except (ValueError, KeyError, TypeError) as exc:
            return {'ok': False, 'observation': None, 'terminal': None,
                    'error': {'code': 'invalid_action', 'message': str(exc),
                              'source': 'local_validation', 'action_index': index}}
    return None
Client._local = _local_checkpoint_actions
