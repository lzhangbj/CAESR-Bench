"""Local development session; no target access and no production sandbox claim."""
import time
import mujoco
import numpy as np
from .model_v3 import Vehicle, DT

class Session:
    def __init__(self, payload=(0.0,0.0,0.0), budget_seconds=6000, clock=time.monotonic):
        if not np.isfinite(budget_seconds) or budget_seconds <= 0:
            raise ValueError('budget must be positive')
        self.clock=clock
        self.deadline=clock()+budget_seconds
        self.payload=payload
        self.revision=0
        self._install()

    def get_time(self):
        return max(0.0,self.deadline-self.clock())

    def _check(self):
        if self.clock() >= self.deadline:
            raise TimeoutError('fixed session deadline expired')

    def _install(self):
        self._check()
        candidate=Vehicle(self.payload,DT)
        for _ in range(round(2/DT)):
            self._check()
            candidate.step([0,0,1])
        candidate.data.time=0.0
        self._check()
        self.vehicle=candidate
        self.revision+=1
        self.history=[]
        self._save()

    def _save(self):
        v=self.vehicle
        kind=mujoco.mjtState.mjSTATE_INTEGRATION
        state=np.empty(mujoco.mj_stateSize(v.model,kind))
        mujoco.mj_getState(v.model,v.data,state,kind)
        self.history.append((state,v.deflection.copy(),v.normal.copy(),v.slip.copy()))

    def execute(self, actions):
        self._check()
        actions=np.asarray(actions,dtype=float)
        if actions.ndim != 2 or actions.shape[1]!=3 or not np.isfinite(actions).all():
            raise ValueError('actions must have shape (N,3)')
        if np.any(np.abs(actions[:,0])>500) or np.any(np.abs(actions[:,1])>0.35) or np.any((actions[:,2]<0)|(actions[:,2]>1)):
            raise ValueError('action outside domain')
        for action in actions:
            for _ in range(50):
                self._check()
                self.vehicle.step(action)
            self._save()
        return self.vehicle.snapshot()

    def rewind(self, index):
        self._check()
        if isinstance(index,bool) or not isinstance(index,int) or not 0<=index<len(self.history):
            raise ValueError('invalid history index')
        state,deflection,normal,slip=self.history[index]
        v=self.vehicle
        mujoco.mj_setState(v.model,v.data,state,mujoco.mjtState.mjSTATE_INTEGRATION)
        mujoco.mj_forward(v.model,v.data)
        v.deflection[:]=deflection;v.normal[:]=normal;v.slip[:]=slip
        del self.history[index+1:]
        return v.snapshot()

    def reset(self):
        """Rebuild and settle the world from the current source (same payload); preserves deadline."""
        self._install()

    def export(self, path):
        """Write local saved control-frame states without changing the active state."""
        self._check()
        v=self.vehicle;data=mujoco.MjData(v.model);states=[]
        for state,deflection,normal,slip in self.history:
            self._check()
            mujoco.mj_setState(v.model,data,state,mujoco.mjtState.mjSTATE_INTEGRATION)
            mujoco.mj_forward(v.model,data)
            states.append(dict(qpos=data.qpos.copy(),qvel=data.qvel.copy(),body_position=data.xpos.copy(),body_rotation=data.xmat.copy(),deflection=deflection,normal_force=normal))
        result={k:np.array([s[k] for s in states]) for k in states[0]}
        result['times']=np.arange(len(states))/30
        result['body_names']=np.array([v.model.body(i).name for i in range(v.model.nbody)])
        np.savez_compressed(path,**result)
