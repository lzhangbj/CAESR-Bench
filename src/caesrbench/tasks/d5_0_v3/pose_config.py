"""Frozen geometric metric identifier; public samples and symmetries are hash-bound."""
METRIC_VERSION = 'temporal_surface_rms_v1'

# Current metric. METRIC_VERSION above is retained for the historical RMS scorer.
POINT_METRIC_VERSION = 'd5.0-absolute-point-tail25-tau5mm-k1-1'
POINTS_PER_BODY = 256
POINT_TAU_MM = 5.0
POINT_EXPONENT = 1.0
POINT_TAIL_FRACTION = .25
POINT_SAMPLE_SEED = 20261021


def point_metric_id(fraction=POINT_TAIL_FRACTION):
    return f'd5.0-absolute-point-tail{100*fraction:g}-tau{POINT_TAU_MM:g}mm-k{POINT_EXPONENT:g}-1'
