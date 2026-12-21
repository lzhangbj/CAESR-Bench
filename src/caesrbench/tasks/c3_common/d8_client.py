# Public SDK extension; contains no task-private imports.
def _d8_rewind(self,n,*,include_images=True):
    return self.rpc.call('rewind',n=n,include_images=include_images,
                         episode_id=self.rpc.episode_id,expected_tick=self.rpc.tick)
def _d8_get_time(self):return self.rpc.call('get_time')
Client.rewind=_d8_rewind
Client.get_time=_d8_get_time
