"""Pure D9.2 observation options; shared validators may import this without engines.

This is the task's single rule implementation, extracted from interface.py.
The shared policy manifest validator still needs its own explicit hook wiring.
"""

CAMERA_NAMES = ("head_left", "head_right", "wrist_left", "wrist_right")


def validate_observation_options(options):
    if not isinstance(options, dict) or set(options) - {
        "camera_every_ticks",
        "cameras",
    }:
        raise ValueError("Unknown observation options")
    period = options.get("camera_every_ticks", 1)
    names = options.get("cameras", list(CAMERA_NAMES))
    if type(period) is not int or not 1 <= period <= 3000:
        raise ValueError("camera_every_ticks must be 1..3000")
    if (
        not isinstance(names, list)
        or any(
            not isinstance(n, str) or n not in list(CAMERA_NAMES)
            for n in names
        )
        or len(set(names)) != len(names)
    ):
        raise ValueError("Invalid camera names")
    return dict(camera_every_ticks=period, cameras=names)
