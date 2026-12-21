"""Agent-side animation construction; trusted judging independently revalidates."""
from copy import deepcopy
from .animation_capture import VERSION


class Animation:
    def __init__(self, interval, assets):
        self.assets=assets
        self.capture={'version':VERSION,'interval':list(interval),'bindings':[]}

    def register_rigid_motion(self,target_id,asset_id,times,translations,quaternions,*,active_intervals=None):
        self.register_articulated_motion(target_id,asset_id,times,translations,quaternions,{})
        if active_intervals is not None:
            self.capture['bindings'][-1]['active_intervals']=deepcopy(active_intervals)
        return self

    def register_articulated_motion(self,target_id,asset_id,times,root_translations,root_quaternions,joint_values):
        self.capture['bindings'].append(deepcopy({'target_id':target_id,'asset_id':asset_id,
            'asset_sha256':self.assets[asset_id]['sha256'],'times':list(times),
            'translations':root_translations,'quaternions':root_quaternions,'joints':joint_values}))
        return self

    def to_capture(self):
        return deepcopy(self.capture)
