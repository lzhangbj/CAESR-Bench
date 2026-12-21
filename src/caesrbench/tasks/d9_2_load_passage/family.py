"""Maintainer-only six-case authority. Never copied into public packages."""

from dataclasses import dataclass, asdict
from .scene import SceneSpec


@dataclass(frozen=True)
class Case:
    name: str
    turn_sign: int
    door_width: float
    door_to_corner: float
    second_length: float

    def scene(self):
        return SceneSpec(
            layout="corridor",
            load=True,
            turn_sign=self.turn_sign,
            door_width=self.door_width,
            door_x=2.40 - self.door_to_corner,
            corridor_end=self.second_length + 0.60,
            goal_y=self.second_length + 0.05,
        )


CASES = (
    Case("dev_1", 1, 0.78, 1.55, 2.60),
    Case("dev_2", -1, 0.90, 1.15, 3.10),
    Case("dev_3", 1, 0.84, 1.35, 2.85),
    Case("hidden_1", -1, 0.81, 1.45, 2.75),
    Case("hidden_2", 1, 0.87, 1.25, 3.0),
    Case("hidden_3", -1, 0.85, 1.30, 2.95),
)


def case_names():
    return [c.name for c in CASES]


def development_names():
    return case_names()[:3]


def get_case(name):
    return next(c for c in CASES if c.name == name)


def public_case(case):
    return dict(
        name="evaluation", load_mass_kg=2.0, load_dimensions_m=[0.25, 0.55, 0.20]
    )
