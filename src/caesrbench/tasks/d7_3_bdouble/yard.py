"""Fixed public paint layout; no vehicle state or solution information."""
import math

BAY_BOUNDS = (-1.4, 12., -1.75, 1.75)
LANE_BOUNDS = (-1.4, 21.5, -2., 2.)
TARGET_XY = (10.4, 0.)
TARGET_TOLERANCE = (.30, .20)
YAW_TOLERANCE = math.radians(2)
APRON_BOUNDS = (-1.75, 44.0, -16.0, 16.0)
# Rectangle records use full sizes, unlike MuJoCo box half-sizes.
PAINT = [
    ('boundary_front', (44., 0.), (.15, 32.)),
    ('boundary_south', (21.125, -16.), (45.75, .15)),
    ('boundary_north', (21.125, 16.), (45.75, .15)),
    ('parking_stop_line', (-.8, 0.), (.10, 3.5)),
]
# Bay lines are centered exactly on the published geometric boundary.
_x0, _x1, _y0, _y1 = BAY_BOUNDS
PAINT.extend([
    ('bay_side_south', ((_x0+_x1)/2, _y0), (_x1-_x0, .05)),
    ('bay_side_north', ((_x0+_x1)/2, _y1), (_x1-_x0, .05)),
    ('bay_back', (_x0, 0.), (.05, _y1-_y0)),
    ('bay_entry', (_x1, 0.), (.05, _y1-_y0)),
])
LANDMARKS = []
for side, y in [('S', -9.), ('N', 9.)]:
    for i, x in enumerate((16., 24., 32., 40.), 1):
        name = side + str(i)
        LANDMARKS.append({'id': name, 'center_xy_m': [x, y],
                          'label_center_xy_m': [x, y-1.8], 'label_size_m': 1.2,
                          'label_baseline_axis': '+x', 'label_up_axis': '+y'})
        PAINT.extend([(f'marker_{name}_x', (x, y), (1.6, .12)),
                      (f'marker_{name}_y', (x, y), (.12, 1.6))])


def public_layout():
    return {'apron_xy_limits_m': list(APRON_BOUNDS),
            'bay_xy_limits_m': list(BAY_BOUNDS), 'lane_xy_limits_m': list(LANE_BOUNDS),
            'boundary_rule': 'Apron boundary lines are landmarks only. Crossing has no penalty or termination; paint has no collision response. Bay and lane rectangles remain task goals.',
            'boundary_envelopes': {'tractor': {'x': [-1.6, 4.25], 'y': [-1.25, 1.25], 'z': [-.5, 3.05]},
                                   'lead': {'x': [-8.8, 1.], 'y': [-1.25, 1.25], 'z': [-.32, 2.75]},
                                   'rear': {'x': [-11.2, 1.], 'y': [-1.25, 1.25], 'z': [-.07, 2.75]}},
            'paint_rectangles': [{'name': n, 'center_xy_m': list(p), 'size_xy_m': list(s)} for n,p,s in PAINT],
            'landmarks': LANDMARKS,
            'landmark_note': 'Fixed painted crosses and unique IDs; no live vehicle pose, optimal path, or target steering is encoded.'}
