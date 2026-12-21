"""Model-free evaluator checks against analytically known errors."""

import json
from pathlib import Path
import numpy as np
from scripts.d5_2.metric import score


def test_metric():
    # Include an internal body node: it must not affect surface-point scores.
    ref = dict(
        times_s=np.array([0.0, 0.04, 0.08]),
        cloth=np.zeros((3, 4, 3)),
        grip=np.array([0]),
        object_vertices=np.tile(
            np.array([[1.0, 0, 0], [0, 1, 0], [-1, 0, 0], [0, 0, 0]]), (3, 1, 1)
        ),
        object_faces=np.array([[0, 1, 2]]),
    )

    def copy():
        return {k: v.copy() for k, v in ref.items()}

    assert score(copy(), ref)["equal_group_mean_m"] == 0
    c = copy()
    c["cloth"][1:, 1:, 0] += 0.02
    c["object_vertices"][1:, :3, 0] += 0.01
    assert abs(score(c, ref)["equal_group_mean_m"] - 0.015) < 1e-14
    c = copy()
    c["cloth"][:, 0] = 100
    c["object_vertices"][:, 3] = 100
    c["cloth"][0] = 100
    assert score(c, ref)["equal_group_mean_m"] == 0
    c = copy()
    c["object_vertices"][1:, :, :2] *= -1
    assert abs(score(c, ref)["object_surface"]["mean_m"] - 2) < 1e-14
    assert abs(score(c, ref)["orientation_degrees"]["mean"] - 180) < 1e-5
    rejected = []
    for kind in ["missing", "shape", "nan", "clock"]:
        c = copy()
        if kind == "missing":
            del c["cloth"]
        if kind == "shape":
            c["cloth"] = c["cloth"][:-1]
        if kind == "nan":
            c["cloth"][1, 1, 0] = np.nan
        if kind == "clock":
            c["times_s"][1] += 0.001
        try:
            score(c, ref)
        except ValueError:
            rejected.append(kind)
        else:
            raise AssertionError(kind)
    a = score(copy(), ref)
    b = score(copy(), ref)
    assert a == b
