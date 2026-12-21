"""MuJoCo integration snapshots for task adapters; mutable model fields explicit."""

import copy
import mujoco
import numpy as np


def capture(model,data,model_fields=()):
    flag=mujoco.mjtState.mjSTATE_INTEGRATION
    state=np.empty(mujoco.mj_stateSize(model,flag))
    mujoco.mj_getState(model,data,state,flag)
    return dict(state=state,bias=data.qfrc_bias.copy(),warnings=data.warning.number.copy(),
        warning_info=data.warning.lastinfo.copy(),derived={k:getattr(data,k).copy() for k in ('xpos','xmat','site_xpos','site_xmat')},model={k:getattr(model,k).copy() for k in model_fields})


def restore(model,data,s):
    for key,value in s['model'].items():getattr(model,key)[:]=value
    mujoco.mj_resetData(model,data)
    mujoco.mj_setState(model,data,s['state'],mujoco.mjtState.mjSTATE_INTEGRATION)
    warm=data.qacc_warmstart.copy();mujoco.mj_forward(model,data);data.qacc_warmstart[:]=warm
    for key,value in s['derived'].items():getattr(data,key)[:]=value
    data.qfrc_bias[:]=s['bias'];data.warning.number[:]=s['warnings'];data.warning.lastinfo[:]=s['warning_info']


# Compatibility import: scoring has no dependency on MuJoCo snapshots.
from .scoring_math import checkpoint_score as score
