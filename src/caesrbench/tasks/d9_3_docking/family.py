"""Private, preselected six-case fixtures; never exported to the policy bundle."""

from .scene import Case


def development_cases():
    return [
        Case(
            name="dev_1",
            target="A",
            distance=8.0,
            lateral=1.2,
            vertical=0.3,
            rotation=0.002,
            yaw=0.05,
        ),
        Case(
            name="dev_2",
            target="B",
            distance=9.5,
            lateral=-0.9,
            vertical=-0.2,
            rotation=-0.003,
            yaw=-0.06,
            approach_velocity=-0.025,
        ),
        Case(
            name="dev_3",
            target="A",
            distance=11.0,
            lateral=-0.5,
            vertical=0.5,
            rotation=-0.0015,
            yaw=0.08,
            approach_velocity=0.02,
        ),
    ]


def held_out_cases():
    return [
        Case(
            name="heldout_1",
            target="B",
            distance=8.6,
            lateral=0.65,
            vertical=0.15,
            rotation=0.0025,
            yaw=-0.035,
            approach_velocity=-0.012,
        ),
        Case(
            name="heldout_2",
            target="A",
            distance=10.2,
            lateral=-1.1,
            vertical=-0.25,
            rotation=-0.0022,
            yaw=0.065,
            approach_velocity=0.014,
        ),
        Case(
            name="heldout_3",
            target="B",
            distance=9.8,
            lateral=0.95,
            vertical=0.4,
            rotation=0.0012,
            yaw=-0.075,
            approach_velocity=0.005,
        ),
    ]


def case_by_name(name):
    for c in development_cases() + held_out_cases():
        if c.name == name:
            return c
    raise ValueError("Unknown case")


def describe(case):
    return dict(
        name=case.name,
        target_port=case.target,
        goal="Capture selected port and maintain stable lock over the final 2 seconds",
    )
