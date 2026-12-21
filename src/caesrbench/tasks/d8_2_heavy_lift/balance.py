"""Own-body-only candidate standing layer, with explicit agent stance commands.

Reuses the existing, unqualified standing IK/IMU prototype. No load model,
private object state, grasp selection or arm motion is added here.
"""
import numpy as np
from .standing import Standing, OwnState, own_state


class LiftBalance(Standing):
    def targets(self, state, *, height=.79, lean=(0.,0.), shift=(0.,0.), upper=None):
        shift=np.asarray(shift,dtype=float)
        if shift.shape != (2,) or not np.isfinite(shift).all() or np.any(np.abs(shift)>.025):
            raise ValueError('Stance shift must be a finite xy pair within 25 mm')
        self.support_center=np.array([.035,0.])+shift
        return super().targets(state,height=height,lean=lean,upper=upper)
