"""Appended to the public SDK; rewind capability is selected at package build time."""
def _get_time(self):
    return self.rpc.call('get_time')
Client.get_time = _get_time
