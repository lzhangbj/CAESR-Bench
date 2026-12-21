from caesrbench.tasks.c3_common.current_scoring import reference_ticks
from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction
import itertools, copy
import numpy as np
import mujoco
from shapely.geometry import Polygon, MultiPoint
from .scene import World

SCORING_ID = "d95-absolem-checkpoints-linear-v5"
REFERENCE_TICKS = reference_ticks('D9.5')
CHECKPOINT_WEIGHTS = dict(stairs=10, turn=10, gap=10, goal=15, stopped=15)
TERRAIN_KEYS = {"A": "stairs", "B": "turn", "C": "gap"}


class Task:

    def _sample_geometry(self):
        w = self.world
        m, d = (w.model, w.data)
        points = np.vstack(
            [
                corners @ d.geom_xmat[g].reshape(3, 3).T + d.geom_xpos[g]
                for g, corners in self.local
            ]
        )
        inside = self.corridor.covers(MultiPoint(points[:, :2]))
        support = [False, False]
        bad = []
        for c in d.contact:
            if c.dist > 0.002:
                continue
            a, b = (int(c.geom1), int(c.geom2))
            if m.geom_bodyid[a] != 0:
                a, b = (b, a)
            if m.geom_bodyid[a] != 0:
                continue
            name = m.geom(b).name or ""
            if a not in self.support_ids:
                if (m.geom(a).name or "").startswith("pit_catch"):
                    bad.append("pit_floor")
                continue
            if abs(c.frame[2]) < 0.7 or abs(c.pos[2] - self.support_ids[a]) > 0.012:
                continue
            if "_wheel" in name:
                if "left" in name:
                    support[0] = True
                if "right" in name:
                    support[1] = True
        upright = max(abs(w.rpy()[:2])) < np.deg2rad(45)
        tail = float(min(self.project(points[:, :2])))
        progress = (
            float(sum(tail > self.ends + 0.005) / len(self.ends))
            if inside and all(support) and upright and (not bad)
            else 0.0
        )
        theta = w.layout["goal_heading"]
        direction = np.array([np.cos(theta), np.sin(theta)])
        side = np.array([-direction[1], direction[0]])
        rel = points[:, :2] - w.layout["goal"][:2]
        goal = bool(
            inside
            and all(support)
            and (not bad)
            and (progress == 1.0)
            and (max(abs(rel @ direction)) < 0.85)
            and (max(abs(rel @ side)) < self.case.width / 2 - 0.015)
        )
        stopped = bool(
            np.linalg.norm(d.qvel[:3]) < 0.02
            and max(abs(d.qvel[w.tv])) < 0.1
            and (max(abs(d.qvel[3:6])) < 0.05)
        )
        return dict(
            tick=w.tick,
            progress=progress,
            goal=goal,
            stopped=stopped,
            support=support,
            inside=bool(inside),
            tail_s=tail,
            invalid_support=bad,
            position=d.qpos[:3].tolist(),
        )

    def __init__(self, case=None, physics_dt=None):
        self.world = World(case, physics_dt=physics_dt)
        self.case = self.world.case
        w = self.world
        self.corridor = Polygon(w.layout["footprint"]).buffer(0.003)
        self.route = np.array([[r["x"], r["y"]] for r in w.layout["route"]])
        self.vectors = np.diff(self.route, axis=0)
        self.lengths = np.linalg.norm(self.vectors, axis=1)
        self.arc = np.r_[0, np.cumsum(self.lengths)]
        self.ends = self.project(np.array([z["end"] for z in w.layout["zones"]]))
        self.support_ids = {
            w.model.geom(s["name"]).id: s["level"] for s in w.layout["support_surfaces"]
        }
        self.local = []
        for g in range(w.model.ngeom):
            if not w.model.geom_bodyid[g] or not w.model.geom_contype[g]:
                continue
            s = w.model.geom_size[g]
            kind = w.model.geom_type[g]
            if kind == mujoco.mjtGeom.mjGEOM_MESH:
                mesh = w.model.geom_dataid[g]
                start = w.model.mesh_vertadr[mesh]
                count = w.model.mesh_vertnum[mesh]
                self.local.append((g, w.model.mesh_vert[start:start+count].copy()))
                continue
            h = (
                s
                if kind == mujoco.mjtGeom.mjGEOM_BOX
                else [
                    s[0],
                    s[0],
                    s[1] if kind == mujoco.mjtGeom.mjGEOM_CYLINDER else s[0],
                ]
            )
            self.local.append(
                (g, np.array(list(itertools.product((-1, 1), repeat=3))) * h)
            )
        self.reset()

    def project(self, points):
        points = np.atleast_2d(points)
        v = points[:, None, :] - self.route[:-1]
        t = np.clip(np.sum(v * self.vectors, axis=2) / self.lengths**2, 0, 1)
        delta = v - t[:, :, None] * self.vectors
        idx = np.argmin(np.sum(delta**2, axis=2), axis=1)
        return self.arc[idx] + t[np.arange(len(points)), idx] * self.lengths[idx]

    @property
    def ticks(self):
        return self.world.tick

    @property
    def terminated(self):
        return self.world.terminated

    def reset(self):
        self.world.reset()
        self.samples = [self.sample()]
        self.earned = {key: False for key in TERRAIN_KEYS.values()}

    def sample(self):
        sample = self._sample_geometry()
        valid = sample["progress"] > 0
        sample["terrain_checkpoints"] = {
            TERRAIN_KEYS[zone["kind"]]: bool(valid and sample["tail_s"] > end + 0.005)
            for zone, end in zip(self.world.layout["zones"], self.ends)
        }
        return sample

    def step(self, speeds, angles):
        self.world.step(speeds, angles)
        self.samples.append(self.sample())
        window = self.samples[-21:]
        if len(window) == 21:
            for key in self.earned:
                if all(s["terrain_checkpoints"][key] for s in window):
                    self.earned[key] = True

    def score(self):
        window = self.samples[-21:]
        enough = len(window) == 21
        credit = {key: bool(self.earned[key]) for key in TERRAIN_KEYS.values()}
        credit["goal"] = bool(self.samples[-1]["goal"] and (not self.terminated))
        credit["stopped"] = bool(
            enough
            and (not self.terminated)
            and all((s["goal"] and s["stopped"] for s in window))
        )
        success = all(credit.values())
        completion = sum(
            (CHECKPOINT_WEIGHTS[key] * value for key, value in credit.items())
        )
        efficiency = (
            40.0 * efficiency_fraction(success,self.ticks,REFERENCE_TICKS)
        )
        return dict(
            score=completion + efficiency,
            success=success,
            completion_score=float(completion),
            success_score=0.0,
            efficiency_score=efficiency,
            progress=completion / 60.0,
            subgoals={
                key: dict(weight=weight, credit=float(credit[key]))
                for key, weight in CHECKPOINT_WEIGHTS.items()
            },
            scoring_id=SCORING_ID,
            reference_ticks=REFERENCE_TICKS,
            exponent_k=1.0,
            control_ticks=self.ticks,
            draft=True,
        )

    def snapshot(self):
        w = self.world
        kind = mujoco.mjtState.mjSTATE_INTEGRATION
        state = np.empty(mujoco.mj_stateSize(w.model, kind))
        mujoco.mj_getState(w.model, w.data, state, kind)
        return dict(
            state=state,
            qacc=w.data.qacc.copy(),
            sensors=w.data.sensordata.copy(),
            tick=w.tick,
            terminated=w.terminated,
            target=w.target.copy(),
            speeds=w.speeds.copy(),
            samples=copy.deepcopy(self.samples[-21:]),
            earned=dict(self.earned),
        )

    def restore(self, snapshot):
        w = self.world
        mujoco.mj_setState(
            w.model, w.data, snapshot["state"], mujoco.mjtState.mjSTATE_INTEGRATION
        )
        w.tick = snapshot["tick"]
        w.terminated = snapshot["terminated"]
        w.target = snapshot["target"].copy()
        w.speeds = snapshot["speeds"].copy()
        self.samples = copy.deepcopy(snapshot["samples"])
        self.earned = dict(snapshot["earned"])
        mujoco.mj_forward(w.model, w.data)
        mujoco.mj_setState(
            w.model, w.data, snapshot["state"], mujoco.mjtState.mjSTATE_INTEGRATION
        )
        w.data.qacc[:] = snapshot["qacc"]
        w.data.sensordata[:] = snapshot["sensors"]
