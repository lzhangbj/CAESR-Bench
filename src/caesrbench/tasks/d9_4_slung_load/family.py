"""Maintainer scene-review set: 3 dev + 3 test; not sealed pilot qualification."""

from .scene import Config


def case(
    xs, ys, widths, bottoms, headrooms, mass, length, wind, start, yaw, platform_y, seed
):
    return Config(
        gate_x=xs,
        gate_y=ys,
        gate_width=widths,
        gate_bottom=bottoms,
        gate_height=tuple(length + h for h in headrooms),
        mass=mass,
        length=length,
        wind=wind,
        start_position=start,
        start_yaw=yaw,
        platform_x=xs[-1] + 2,
        platform_y=platform_y,
        settle_seconds=3,
        seed=seed,
    )


CASES = {
    "dev_1": case(
        (6, 8.875, 12.1562),
        (0.0, 1.24, -0.92),
        (1.65, 1.35, 1.5),
        (0.65, 1.65, 0.85),
        (1.05, 0.95, 1.0),
        0.5,
        1.0,
        (0, 2.0, 0),
        (4, -0.35, 2.8),
        0.2,
        -0.3,
        2026102901,
    ),
    "dev_2": case(
        (5.8, 9.175, 11.675),
        (0.16, -1.28, 0.96),
        (1.3, 1.8, 1.45),
        (1.5, 0.55, 1.7),
        (0.95, 1.1, 1.0),
        0.65,
        1.15,
        (1.0, -1.5, 0),
        (3.8, 0.56, 3.35),
        -0.3,
        0.25,
        2026102902,
    ),
    "dev_3": case(
        (6.3, 8.8, 12.3),
        (-0.2, 1.0, -1.32),
        (1.55, 1.3, 1.75),
        (0.8, 1.8, 0.65),
        (0.9, 1.05, 0.95),
        0.3,
        0.8,
        (0, -2.0, 0),
        (4.3, -0.6, 2.5),
        0.35,
        -0.4,
        2026102903,
    ),
    "test_1": case(
        (5.9, 9.1187, 11.7125),
        (0.08, -1.12, 1.2),
        (1.5, 1.3, 1.7),
        (1.6, 0.7, 1.35),
        (1.0, 0.95, 1.05),
        0.8,
        1.4,
        (1.0, 1.5, 0),
        (3.9, 0.43, 3.7),
        -0.25,
        0.35,
        2026102904,
    ),
    "test_2": case(
        (6.1, 8.725, 12.1312),
        (-0.16, 1.36, -1.08),
        (1.35, 1.7, 1.4),
        (0.6, 1.85, 0.9),
        (1.0, 0.9, 1.05),
        0.4,
        1.2,
        (-1.0, 2.0, 0),
        (4.1, -0.51, 2.9),
        0.4,
        -0.25,
        2026102905,
    ),
    "test_3": case(
        (6.4, 9.8375, 12.3687),
        (0.2, -1.36, 1.12),
        (1.75, 1.4, 1.3),
        (1.7, 0.65, 1.5),
        (0.95, 1.05, 0.9),
        0.7,
        0.9,
        (1.0, -1.0, 0),
        (4.4, 0.6, 3.25),
        -0.35,
        0.4,
        2026102906,
    ),
}
DEV_CASES = ("dev_1", "dev_2", "dev_3")
TEST_CASES = ("test_1", "test_2", "test_3")
