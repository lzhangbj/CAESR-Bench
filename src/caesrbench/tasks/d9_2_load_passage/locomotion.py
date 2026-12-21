"""Own-body-only adapter of the pinned Unitree G1 velocity policy.

Only a 12-leg-joint velocity controller. No path, object pose or upper-body
command is available here. Variable height is not supported by this checkpoint.
Observation ordering/scales follow unitree_rl_gym BSD-3-Clause deployment code.
"""

from dataclasses import dataclass
from pathlib import Path
import hashlib
import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[4]
VENDOR = Path(__file__).with_name("assets") / "controller"
REVISION = "276801e46c5d433564f24658bac64f254b7d2d4b"
DEFAULT = np.array([-0.1, 0, 0, 0.3, -0.2, 0] * 2)
KP = np.array([100, 100, 100, 150, 40, 40] * 2)
KD = np.array([2, 2, 2, 4, 2, 2] * 2)
POLICY_DT = 0.02


@dataclass(frozen=True)
class OwnState:
    joints: np.ndarray
    velocities: np.ndarray
    quaternion_wxyz: np.ndarray
    angular_velocity: np.ndarray
    estimated_velocity: np.ndarray | None = None


class Walking:
    def __init__(self, path=None):
        torch.set_num_threads(1)
        self.path = Path(path or VENDOR / "deploy/pre_train/g1/motion.pt")
        self.digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        if (
            self.digest
            != "cf668f75b90d1abf73d2b87612a6e76bccc61ff7e083b63582d3f6aaa3c1759d"
        ):
            raise ValueError("Unreviewed walking checkpoint hash")
        self.policy = torch.jit.load(str(self.path), map_location="cpu").eval()
        self.reset()

    def reset(self):
        self.previous = np.zeros(12, dtype=np.float32)
        self.tick = 0
        # Pinned export is recurrent (LSTM, 64 units). Each fresh reset clears it.
        self.policy.reset_memory()

    def snapshot(self):
        return dict(
            previous=self.previous.copy(),
            tick=np.array(self.tick),
            hidden_state=self.policy.hidden_state.detach().numpy().copy(),
            cell_state=self.policy.cell_state.detach().numpy().copy(),
            **{
                n: getattr(self, n).copy()
                for n in ("integral", "filtered")
                if hasattr(self, n)
            },
        )

    def restore(self, state):
        for name, shape in [
            ("previous", (12,)),
            ("hidden_state", (1, 1, 64)),
            ("cell_state", (1, 1, 64)),
        ] + [(n, (3,)) for n in ("integral", "filtered") if hasattr(self, n)]:
            value = np.asarray(state[name])
            if value.shape != shape or not np.isfinite(value).all():
                raise ValueError("Invalid controller state: " + name)
        tick = int(state["tick"])
        if tick < 0 or tick != state["tick"]:
            raise ValueError("Invalid controller phase")
        for name in ("previous", "integral", "filtered"):
            if name in state:
                setattr(self, name, np.array(state[name], copy=True))
        with torch.no_grad():
            for name in ("hidden_state", "cell_state"):
                getattr(self.policy, name).copy_(torch.as_tensor(state[name]))
        self.tick = tick

    def targets(self, state, command):
        command = np.asarray(command, dtype=float)
        if command.shape != (3,) or not np.isfinite(command).all():
            raise ValueError("Finite vx, vy, yaw-rate vector required")
        if np.any(np.abs(command) > 1.0):
            raise ValueError("Command exceeds pinned training command envelope")
        qw, qx, qy, qz = state.quaternion_wxyz
        gravity = np.array(
            [
                2 * (-qz * qx + qw * qy),
                -2 * (qz * qy + qw * qx),
                1 - 2 * (qw * qw + qz * qz),
            ]
        )
        phase = 2 * np.pi * (self.tick * POLICY_DT % 0.8) / 0.8
        obs = np.r_[
            state.angular_velocity * 0.25,
            gravity,
            command * [2, 2, 0.25],
            state.joints[:12] - DEFAULT,
            state.velocities[:12] * 0.05,
            self.previous,
            np.sin(phase),
            np.cos(phase),
        ].astype(np.float32)
        if obs.shape != (47,) or not np.isfinite(obs).all():
            raise ValueError("Invalid own-state observation")
        with torch.inference_mode():
            action = self.policy(torch.from_numpy(obs).unsqueeze(0)).numpy().reshape(12)
        if not np.isfinite(action).all():
            raise RuntimeError("Nonfinite walking policy output")
        self.previous = action.copy()
        self.tick += 1
        return DEFAULT + 0.25 * action


class VelocityFeedbackWalking(Walking):
    """Development PI correction using foot-kinematic velocity, no scene state."""

    # Carrying bias occupies about -0.42 of network command. Reserve braking
    # headroom inside the pinned training range [-1,1]; public limits unchanged.
    internal_forward_min = -0.8

    def reset(self):
        super().reset()
        self.integral = np.zeros(3)
        self.filtered = np.zeros(3)

    def targets(self, state, command):
        command = np.asarray(command, dtype=float)
        if command.shape != (3,) or not np.isfinite(command).all():
            raise ValueError("Invalid command")
        if np.any(np.abs(command) > [0.5, 0.3, 0.5]):
            raise ValueError("Command exceeds public envelope")
        if state.estimated_velocity is None:
            raise ValueError("Foot velocity estimate required")
        self.filtered += 0.12 * (
            np.r_[state.estimated_velocity[:2], state.angular_velocity[2]]
            - self.filtered
        )
        error = command - self.filtered
        self.integral = np.clip(self.integral + error * POLICY_DT, -0.8, 0.8)
        adjusted = np.clip(
            command + 0.8 * error + self.integral,
            [self.internal_forward_min, -0.3, -0.5],
            [0.5, 0.3, 0.5],
        )
        return super().targets(state, adjusted)
