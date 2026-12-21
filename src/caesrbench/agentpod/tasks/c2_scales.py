"""Per-group metric scales of D5.1-D5.5 and D4.1-D4.5 for the official C2 score.

Rule: every scored group of D5.1-D5.5 and D4.1-D4.5 gets the metric scale ``max(COEF_PIXEL * p, COEF_HOLD * m)``:

- ``p`` = millimetres per pixel of the finest public demonstration view at the initial position of the scored
  objects (one number per task);
- ``m``: per case, the weighted mean raw error over the worst 25 % of
  the group's weight under a STRICT hold-still prediction (every output frame equals the initial state), under the
  task's own error operator; then averaged over the 12 evaluation cases;
- groups without a pixel equivalent (D5.5 volume and velocity regions, D4.2 pressure, D4.4 volume bands) use
  ``COEF_HOLD * m`` alone;
- ``pixel_to_unit`` converts the pixel term (mm) into the group's table unit where that is not mm (D4.5 pose units:
  3p / 5 mm, a pure position error);
- a NAMED EXCEPTION is a table entry ``use_pixel_term: False`` with ``pixel_exception`` (who, when, why): the group
  keeps its pixel equivalent but its scale is ``COEF_HOLD * m`` alone (D4.1).

This module is the ONE place of these numbers (:data:`TABLE`; literals, never read from ``.cache`` at run time).
The block between ``# BEGIN TABLE`` and ``# END TABLE`` is generated from the measured ``scales.json`` by
``update_scales.sh`` (which also regenerates the override texts
and the pinned numbers of ``src/tests/test_agentpod_tasks_c2_scales.py``).
The D4 entries are a separate generated block (``# BEGIN D4 TABLE`` .. ``# END D4 TABLE``,
``scripts/load_d4_scales.py --wt <tree> --scales <D4 scales.json>``); it leaves the D5 block unchanged.
The frozen judges keep writing their reports at the old scales; :func:`rescale_evaluation` recomputes the score
from each stored ``report.json`` (``raw_unit_errors``, ``unit_weights``, the unit's group recovered by
:func:`unit_groups`) with the unchanged ``c2_common.metric.summarize`` and the unchanged D5 case aggregation
(``c2_d5.aggregate_d5`` -> ``c2_common.reporting.aggregate``). Before a report is used, its own stored score is
recomputed at its own ``unit_scales`` with the same code and must agree within :data:`TOLERANCE` (an offline check
on D5.4 found differences of at most 1.4e-14 from summation order: equal, not bit-identical).

Group recovery (from the trusted scorers' unit ordering; each rule is checked against the report's own fields):

- D5.1 (``tasks/d5_0_v3/point_score.py`` ``score_case``): ``errors.ravel()`` over the scored bodies, 256 points
  per body; one group ``scored_body_points`` (unit kind ``bodies``). Checks: unit count = 256 x len(scored_body_ids); per-body mean = ``per_body``.
- D5.2 (``scripts/d5_2/metric.py`` ``score``): ``np.r_[cloth, body]``; weights 0.5/N_cloth then 0.5/N_body, so
  N_cloth = round(0.5 / w[0]). Checks: the two weight levels exactly; group means = ``cloth.mean_m`` /
  ``object_surface.mean_m``.
- D5.3 (``tasks/d5_3_chain/scoring.py`` ``score_trajectory``): ``np.r_[chain nodes, input_shaft, output_shaft,
  idler_center]``. Checks: weights 0.25/N_nodes then 0.25 x 3; the three single units = ``normalized_error x
  threshold_m`` of their ``groups`` entries.
- D5.4 (``tasks/d5_4_towing/scoring.py`` ``make_atlas``; frozen ``assets/scoring/D5.4-atlas/atlas.npz``): the
  atlas group of each unit, run-length encoded in :data:`D54_ATLAS_GROUPS`. Checks: 0.25 weight per group;
  per-group RMS = ``groups[g].rms_m``.
- D5.5 (``tasks/d5_5_coupling/unified_metric.py`` ``frame_units``/``score_stream``): body surface points first,
  then for each grid (0.08 m, 0.16 m) 20 volume regions and 20 velocity regions. Checks: body weight 0.5, every
  region 0.25/40.

D4 judge reports hold one native case row (``cases[0]``; D4.4 ``results[0]``, :func:`report_row`), aggregated by
``c2_common.reporting.aggregate`` over the frozen corpus (= ``c2_stages.aggregate_d4``'s primary score):

- D4.1 (``stage_code/score.py``): 4 observation regions x 256 material points, mm, equal weights (ceil rule); one
  group. Checks: 1024 units, 256 per region, equal weights, mean = ``mean_point_error_mm``.
- D4.2 (``stage_code/evaluate.py``): ``unit_names`` mount_0..5_mm then pressure_0..2_kPa, weights 1/12 and 1/6
  (exact weight mass). Checks: the names and both weight levels.
- D4.3 (``stage_code/protocol.py`` ``metrics``): 289 cloth material points, m, equal weights. Checks: count,
  weights, mean = ``mean_error_m``.
- D4.4 (release ``scripts/d4_4_pilot_v1/evaluate.py``): 20 x-bands, relative L1, equal weights. Checks: count,
  weights, errors = ``region_mean_l1``.
- D4.5 (``stage_code/pose_metric.py``): 7 bodies, pose units, equal weights. Checks: count, weights, body scores =
  100/(1+e).

D6: ``m`` is the error of the MEMORYLESS BASELINE (a
prediction that uses only the reversible/nominal model the task gives), same tail and case mean; the hold-still m
is recorded for comparison only. D6 judge reports are the per-case ``native.json`` (:data:`REPORT_NAMES`); the
D6 total is the plain mean of the cases' tail-25 scores (``tasks/d6*.py``: "score = mean of the cases run").

- D6.2 (``d6_common/metrics.py`` sheet): 2673 surface points, one group; six equal-mass regions of 432 or 459
  points (weights 1/6/432, 1/6/459). Checks: count, the two weight levels, total weight 1, weighted mean =
  mean of ``region_mean_errors_mm``, ``raw_error_units`` mm. One table per task: the scale was measured on the
  c2-core12-v2 cases and applies to both case sets (``CAESRBENCH_D62_CASES=v1|v2``); :func:`task_corpus` picks
  the case set the evaluated cases belong to.
- D6.3 (``d6_common/metrics.py`` vehicle): unit 0 = planar chassis distance (m), unit 1 = wrapped heading (deg),
  weights 0.5/0.5. Checks: ``raw_error_units`` ['m', 'deg'], the weights, each error = phase mean of its column
  of ``phase_mean_errors``.
- D6.5 (``d6_5_permanent/score.py``, d6_common membrane): 289 mesh nodes, rest-area weights, one group. Checks:
  count, total weight 1, ``raw_error_units`` mm, weighted mean = equal mean of ``phase_mean_errors_mm``.
  m and the scale are measured on the v2 case set (control programs; same case ids);
  one table for both sets (``CAESRBENCH_D65_CASES=v1|v2``), as D6.2.
- D6.4 (``d6_common/metrics.py`` structure): 876 units, groups
  columns, beams, floors in that order (``groups.<g>.unit_count``, weight 1/3 each, equal within). ONE global
  exact-weight tail over all 876 units, as the scorer does: each unit's score from its error and its group's
  scale, then the same tail. Checks: group order and counts, weights, each group's stored ``raw_unit_errors`` =
  its slice, ``raw_error_units`` m. NAMED EXCEPTION (``use_pixel_term: False`` + ``pixel_exception``): scale =
  0.05 x m (memoryless) per group; 3 x p would be 55 mm.
- D6.1 (``d6_1_process/point_metric.py``):
  ONE pooled tail of all points (1024 material points + 256 per active tool), one scale, equal weights, ceil
  rule; one group ``points``. Validity is per unit ("invalid units retain zero credit"): the stored tails are
  those of the unit mask alone, the report's ``valid`` flag does not zero them (a case with diverged material
  points scores 0 at the 25% tail anyway). Its percent score is ``score_percent`` (``score`` is a fraction).
  Checks: unit count = 1024 + 256 x tools by ``point_labels``, equal weights, ``raw_error_units`` m,
  ``raw_unit_errors`` = ``point_errors_mm`` / 1000, ``invalid_units`` = invalid count. m: memoryless baseline
  over its 9 valid cases (``m_note``).
- Pending mechanism (no task is pending at present): a table entry with ``pending`` (who, when, why) and
  ``m = PENDING`` makes :func:`applies` False, so the task's official score stays at the frozen scale, and
  ``c2_official.rescaled_outcome`` adds to the record note that the new scale is pending (:func:`pending`).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from caesrbench import site_config

import numpy as np

COEF_PIXEL = 3.0           # x p (mm per pixel of the finest demo view)
COEF_HOLD = 0.05           # x m (hold-the-initial-state error)
TOLERANCE = 1e-9           # stored score vs recomputation at the report's own scales; old total vs record total
TAILS = (10, 25, 50, 100)
SCHEMA = 'caesrbench-agentpod/c2-rescale/1'
RESULT_FILE = 'rescale.json'
REPORT_MAX_BYTES = 256 << 20
PENDING = None             # a number still to be measured
FORMULA = 'scale = max(3 x p, 0.05 x m) per group; quantities without a pixel equivalent: 0.05 x m'

# D5.4 atlas groups in unit order (atlas.npz sha256 28768d81..., 41 geoms x 128 points).
D54_ATLAS_SHA256 = '28768d8153871b4dc1b25c120235ad3ba441180a9469dcf0b60a744758bf8ed1'
D54_ATLAS_GROUPS = (('robot_body', 1408), ('robot_feet', 128), ('robot_body', 768), ('robot_feet', 128),
                    ('robot_body', 768), ('robot_feet', 128), ('robot_body', 768), ('robot_feet', 128),
                    ('robot_body', 128), ('cart_chassis', 128), ('cart_wheels', 768))

# The one table (numbers written by load_scales.py from the measured scales.json; literals).
# Per task: p (mm per pixel, finest demo view) and its source. Per group: kinds (unit kinds of :func:`unit_kinds`),
# unit of the table numbers, factor table unit -> the report's raw unit, pixel (whether 3p applies), old scale
# (table unit; must equal the report's unit_scales), m (table unit), the scale the measurement computed
# (``scale_measured``; the scale used is always recomputed from p, m and the coefficients: :func:`group_scale`),
# the measurement's units rule.
# BEGIN TABLE
MEASURE_REVISION = 3          # revision of c2-scale-measure scales.json
TABLE_VERSION = 'c2-d5-scales-2026-11-12-r3'
TABLE = {
    'D5.1': {
        'p_mm': 5.731836875943356, 'p_view': 'side',
        'p_source': 'side view, mean over the public demos 000, 001, 002, 004, 006, 007 (.cache/harbor/agentpod/c2-scale/measure/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: raw_unit_errors (mm, 256 per scored body), equal weights (tail_rule ceil_N_fraction_stable_ties), unit_scales; one group',
        'groups': {
            'scored_body_points': {
                'kinds': ('bodies',), 'unit': 'mm', 'to_report': 1.0, 'pixel': True, 'old_scale': 5.0,
                'm': 548.9012497219918, 'scale_measured': 27.44506248609959,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d51-hold-v1/cases/*/report.json; .cache/harbor/agentpod/c2-scale/measure/runs/d51-hold-v2/cases/*/report.json)',
                'units_rule': 'all units (256 surface points per scored body, bodies in sorted id order); raw_unit_errors in mm; one scale (tau_mm 5.0) in point_score.py'},
        },
    },
    'D5.2': {
        'p_mm': 2.322690318163672, 'p_view': 'top',
        'p_source': 'top view, mean over the public demos D2_box_diagonal, D2_box_diagonal_second, D3_cylinder_arc, D3_cylinder_arc_second, D4_ellipsoid_zigzag, D4_ellipsoid_zigzag_second (.cache/harbor/agentpod/c2-scale/measure/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: raw_unit_errors (m), unit_weights (cloth 0.5/N, surface 0.5/N gives the cloth/surface split), unit_scales',
        'groups': {
            'cloth': {
                'kinds': ('cloth',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 10.0,
                'm': 325.3913679380294, 'scale_measured': 16.269568396901473,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d52-hold-v*/cases/*/report.json)',
                'units_rule': 'leading units whose cumulative unit_weights stay <= 0.5 (each 0.5/N_cloth; cloth points minus grip, scripts/d5_2/metric.py errors = r_[cloth, body])'},
            'object_surface': {
                'kinds': ('object_surface',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 10.0,
                'm': 230.9084097968683, 'scale_measured': 11.545420489843416,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d52-hold-v*/cases/*/report.json)',
                'units_rule': 'the remaining units (each 0.5/N_surface; object surface vertices)'},
        },
    },
    'D5.3': {
        'p_mm': 1.8124999832548203, 'p_view': 'front',
        'p_source': 'front view, mean over the public demos D1_startup, D2_backlash, D3_tensioner, D4_reengage, D5_reverse_tension, D6_switch_reengage (.cache/harbor/agentpod/c2-scale/measure/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: raw_unit_errors (m; chain nodes then input shaft, output shaft, idler), unit_weights, unit_scales; valid=false (physical gate) stays 0',
        'groups': {
            'chain': {
                'kinds': ('chain',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 5.0,
                'm': 1152.613654119401, 'scale_measured': 57.63068270597005,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d53-hold/cases/*/report.json)',
                'units_rule': 'units 0..n-4 (one per chain node, weight .25/nodes; d5_3_chain/scoring.py)'},
            'shafts': {
                'kinds': ('input_shaft', 'output_shaft'), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 4.0,
                'm': 254.2559324925373, 'scale_measured': 12.712796624626867,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d53-hold/cases/*/report.json)',
                'units_rule': 'units n-3 (input_shaft) and n-2 (output_shaft), weight .25 each'},
            'idler': {
                'kinds': ('idler_center',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 2.0,
                'm': 2.4293241877444847, 'scale_measured': 5.437499949764461,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d53-hold/cases/*/report.json)',
                'units_rule': 'unit n-1 (idler_center), weight .25'},
        },
    },
    'D5.4': {
        'p_mm': 2.901785714285715, 'p_view': 'side',
        'p_source': 'side view, mean over the public demos B0_matched, D2_pitch, D3_sway, D5_twist, T1_combo, T2_replant (.cache/harbor/agentpod/c2-scale/measure/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: raw_unit_errors (m), unit_weights; group labels not in the report: from the frozen atlas.npz "groups" (same unit order)',
        'groups': {
            'robot_body': {
                'kinds': ('robot_body',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 10.0,
                'm': 175.145177757361, 'scale_measured': 8.757258887868051,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d54cases/runs/hold-v2/cases/*/report.json)',
                'units_rule': 'units whose atlas group (assets/scoring/D5.4-atlas/atlas.npz "groups", same order as raw_unit_errors; unit_weights = 0.25*atlas weights) is robot_body'},
            'robot_feet': {
                'kinds': ('robot_feet',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 10.0,
                'm': 158.48937908936534, 'scale_measured': 8.705357142857144,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d54cases/runs/hold-v2/cases/*/report.json)',
                'units_rule': 'units whose atlas group (assets/scoring/D5.4-atlas/atlas.npz "groups", same order as raw_unit_errors; unit_weights = 0.25*atlas weights) is robot_feet'},
            'cart_chassis': {
                'kinds': ('cart_chassis',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 10.0,
                'm': 78.1866131468076, 'scale_measured': 8.705357142857144,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d54cases/runs/hold-v2/cases/*/report.json)',
                'units_rule': 'units whose atlas group (assets/scoring/D5.4-atlas/atlas.npz "groups", same order as raw_unit_errors; unit_weights = 0.25*atlas weights) is cart_chassis'},
            'cart_wheels': {
                'kinds': ('cart_wheels',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 10.0,
                'm': 78.94983156210594, 'scale_measured': 8.705357142857144,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d54cases/runs/hold-v2/cases/*/report.json)',
                'units_rule': 'units whose atlas group (assets/scoring/D5.4-atlas/atlas.npz "groups", same order as raw_unit_errors; unit_weights = 0.25*atlas weights) is cart_wheels'},
        },
    },
    'D5.5': {
        'p_mm': 4.322916666666667, 'p_view': 'top',
        'p_source': 'top view, mean over the public demos demo_cross, demo_left, demo_mixed, demo_phase, demo_stop, demo_surge (.cache/harbor/agentpod/c2-scale/measure/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: raw_unit_errors (body m, volume relative L1, velocity m/s), unit_weights, unit_scales; fixed layout of 80 region units at the end',
        'groups': {
            'body_points': {
                'kinds': ('body',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'old_scale': 100.0,
                'm': 544.0283531877067, 'scale_measured': 27.201417659385335,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d55-hold-v*/cases/*/report.json)',
                'units_rule': 'units 0..n-81 (surface points of the three bodies; weight .5/(3*N_body_i))'},
            'volume_regions': {
                'kinds': ('volume',), 'unit': 'relative_L1', 'to_report': 1.0, 'pixel': False, 'old_scale': 1.0,
                'm': 0.18108329451922064, 'scale_measured': 0.009054164725961033,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d55-hold-v*/cases/*/report.json)',
                'units_rule': 'units n-80..n-61 and n-40..n-21 (20 x-regions at h=.08 and h=.16; weight .25/40)'},
            'velocity_regions': {
                'kinds': ('velocity',), 'unit': 'm/s', 'to_report': 1.0, 'pixel': False, 'old_scale': 1.0,
                'm': 0.6431022316551064, 'scale_measured': 0.03215511158275532,
                'm_source': 'hold-the-initial-state prediction, 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-scale/measure/runs/d55-hold-v*/cases/*/report.json)',
                'units_rule': 'units n-60..n-41 and n-20..n-1 (20 x-regions at h=.08 and h=.16; weight .25/40)'},
        },
    },
}
# END TABLE
# BEGIN D4 TABLE
# D4.1-D4.5 (measured scales). The D5
# entries above stay revision r3; TABLE_VERSION names both.
D5_TABLE_VERSION = TABLE_VERSION
D4_MEASURE = {'source': '.cache/harbor/agentpod/c2-d4hide/scale/scales.json', 'written_utc': '2026-11-12T12:14:52Z'}
TABLE_VERSION = 'c2-scales-2026-11-12-d5r3-d4r1'
TABLE.update({
    'D4.1': {
        'p_mm': 2.8320313431322575, 'p_view': 'oblique=rear=side',
        'p_source': 'oblique=rear=side view (orthographic), mean over the public demos demo_coupled_rate_02, demo_local_bend_01, demo_local_bend_02, demo_stem_bend_01, demo_stem_bend_02, demo_torsion_02 (.cache/harbor/agentpod/c2-d4hide/scale/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: cases[0] raw_unit_errors (mm, 1024 = 4 regions x 256 points), equal weights (ceil rule), unit_scales; one group',
        'groups': {
            'material_points': {
                'kinds': ('material_points',), 'unit': 'mm', 'to_report': 1.0, 'pixel': True, 'pixel_to_unit': 1.0,
                'use_pixel_term': False,      # NAMED EXCEPTION:the whole motion is only about 3.8 pixels (m about 10.8 mm, p about 2.83 mm), so under 3 x p a hold-still prediction would score 47; the scale is 0.05 x m alone (hold-still then scores about 5.8)
                'pixel_exception': {'decided': '2026-11-12', 'by': 'benchmark maintainers', 'reason': 'the whole motion is only about 3.8 pixels (m about 10.8 mm, p about 2.83 mm), so under 3 x p a hold-still prediction would score 47; the scale is 0.05 x m alone (hold-still then scores about 5.8)'},
                'old_scale': 1.0, 'm': 10.81511401733414, 'scale_measured': 8.496094029396772,
                'm_source': 'strict hold-still prediction (reference frame 0 repeated), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/scale/runs/d41-hold-v*/cases/*/report.json)',
                'units_rule': 'all 1024 units: 4 observation regions x 256 barycentric material samples (metric.npz), region order 0..3; raw_unit_errors = point_errors_mm (mm); one scale TAU_MM=1.0 (stage_code/score.py); equal weights, tail_rule ceil (256 units)'},
        },
    },
    'D4.2': {
        'p_mm': 1.9791666666666663, 'p_view': 'oblique=side',
        'p_source': 'oblique=side view (orthographic), mean over the public demos demo_01, demo_02, demo_03, demo_04, demo_05, demo_06 (.cache/harbor/agentpod/c2-d4hide/scale/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: cases[0] raw_unit_errors (6 mounts mm, 3 pressures kPa; unit_names), unit_weights 1/12 and 1/6 (exact weight mass), unit_scales',
        'groups': {
            'mount_points': {
                'kinds': ('mount_points',), 'unit': 'mm', 'to_report': 1.0, 'pixel': True, 'pixel_to_unit': 1.0,
                'old_scale': 5.0, 'm': 26.370898001818645, 'scale_measured': 5.937499999999999,
                'm_source': 'strict hold-still prediction (reference frame 0 repeated), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/scale/runs/d42-hold-v*/cases/*/report.json)',
                'units_rule': 'units 0..5 (unit_names mount_<i>_mm; weight 1/12 each; error mm; scale 5.0)'},
            'pressure': {
                'kinds': ('pressure',), 'unit': 'kPa', 'to_report': 1.0, 'pixel': False, 'pixel_to_unit': None,
                'old_scale': 5.0, 'm': 6.843467475281398, 'scale_measured': 0.3421733737640699,
                'm_source': 'strict hold-still prediction (reference frame 0 repeated), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/scale/runs/d42-hold-v*/cases/*/report.json)',
                'units_rule': 'units 6..8 (unit_names pressure_<i>_kPa; weight 1/6 each; |error| kPa; scale 5.0); tail_rule exact weight mass (PNEUMATIC_WEIGHTS)'},
        },
    },
    'D4.3': {
        'p_mm': 4.04098704457283, 'p_view': 'side',
        'p_source': 'side view (orthographic), mean over the public demos D1_common, D2_stretch, D3_shear, D4_bend, D5_combined, D6_recovery (.cache/harbor/agentpod/c2-d4hide/scale/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: cases[0] raw_unit_errors (m, 289 cloth points), equal weights (ceil rule), unit_scales; one group',
        'groups': {
            'material_points': {
                'kinds': ('cloth_points',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'pixel_to_unit': 1.0,
                'old_scale': 20.0, 'm': 106.5441943961959, 'scale_measured': 12.12296113371849,
                'm_source': 'strict hold-still prediction (reference frame 0 repeated), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/scale/runs/d43-hold-v*/cases/*/report.json)',
                'units_rule': 'all 289 cloth material points (raw error in m; one scale 0.02 m; equal weights, tail_rule ceil = 73 units; stage_code/protocol.py metrics)'},
        },
    },
    'D4.4': {
        'p_mm': 5.763783848580019, 'p_view': 'side',
        'p_source': 'side view (orthographic), mean over the public demos D1_left, D2_right, D3_compression, D4_translation, D5_phase, D6_recovery (.cache/harbor/agentpod/c2-d4hide/scale/p.json (scripts/pixel.py)); recorded only, no group has a pixel equivalent',
        'exact_recomputation': 'exact: results[0] raw_unit_errors (= region_mean_l1, 20 bands, relative L1), equal weights (ceil rule), unit_scales; one group',
        'groups': {
            'volume_regions': {
                'kinds': ('volume_bands',), 'unit': 'relative_L1', 'to_report': 1.0, 'pixel': False, 'pixel_to_unit': None,
                'old_scale': 0.1, 'm': 0.31987744231646786, 'scale_measured': 0.015993872115823395,
                'm_source': 'strict hold-still prediction (reference frame 0 repeated), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/scale/runs/d44-hold-v*/cases/*/report.json)',
                'units_rule': 'all 20 fixed x bands (region_mean_l1: |deposited volume difference| per band / (V0/20), dimensionless relative L1; one scale 0.10; equal weights, ceil = 5 units; scripts/d4_4_pilot_v1/evaluate.py + tail_metrics.liquid_region_errors)'},
        },
    },
    'D4.5': {
        'p_mm': 5.138888955116272, 'p_view': 'front=oblique',
        'p_source': 'front=oblique view (orthographic), mean over the public demos demo_01_rotor_a, demo_02_rotor_b, demo_03_rotor_c, demo_04_gimbal, demo_05_counterspin, demo_06_combined (.cache/harbor/agentpod/c2-d4hide/scale/p.json (scripts/pixel.py))',
        'exact_recomputation': 'exact: cases[0] raw_unit_errors (7 bodies, pose units), equal weights (ceil rule), unit_scales; one group',
        'groups': {
            'bodies': {
                'kinds': ('bodies',), 'unit': 'pose_units', 'to_report': 1.0, 'pixel': True, 'pixel_to_unit': 0.2,
                'pixel_note': 'pose unit = hypot(position/5 mm, angle/3 deg); 3p is converted as a pure position error, 3p/5 mm (approved 2026-11-12)',
                'old_scale': 1.0, 'm': 62.816664932943674, 'scale_measured': 3.1408332466471838,
                'm_source': 'strict hold-still prediction (reference frame 0 repeated), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/scale/runs/d45-hold-v*/cases/*/report.json)',
                'units_rule': 'all 7 bodies (carrier, then gimbal/rotor pairs); raw error = phase mean of hypot(position/5 mm, angle/3 deg), dimensionless; one scale 1.0; equal weights, ceil = 2 units (stage_code/pose_metric.py)'},
        },
    },
})
# END D4 TABLE
# BEGIN D6 TABLE
# D6: m = error of the MEMORYLESS BASELINE
# (hold-still m recorded for comparison only). D6.4 is a NAMED EXCEPTION (0.05 x m alone).
# D6.1: m over the 9 valid memoryless cases (m_note). No task is pending at present.
# The D5 and D4 entries above are unchanged; TABLE_VERSION names all three.
D4_TABLE_VERSION = TABLE_VERSION
D6_PREVIOUS_TABLE_VERSIONS = ('c2-scales-2026-11-12-d5r3-d4r1-d6r1', 'c2-scales-2026-11-12-d5r3-d4r1-d6r2', 'c2-scales-2026-11-12-d5r3-d4r1-d6r3', 'c2-scales-2026-11-12-d5r3-d4r1-d6r4')
D6_MEASURE = {'source': '.cache/harbor/agentpod/c2-d4hide/d6scale/scales.json', 'written_utc': '2026-11-12T14:07:38Z',
              'd62_source': '.cache/harbor/agentpod/c2-d62cases/scales-d62-v2.json', 'd62_case_set': 'c2-core12-v2',
              'd61_source': '.cache/harbor/agentpod/c2-d61base/scales-d61.json', 'd61_written_utc': '2026-11-12T20:35:37Z',
              'd65_source': '.cache/harbor/agentpod/c2-d65cases/scales-d65-v3.json', 'd65_case_set': 'c2-core12-v3-d65: N1-N6, C1-C6, control programs v2 with rounded load-2 maps'}
TABLE_VERSION = 'c2-scales-2026-11-12-d5r3-d4r1-d6r5'
TABLE.update({
    'D6.1': {
        'p_mm': 2.6597716918260423, 'p_view': 'view_03',
        'p_source': f'view_03 view, perspective (public cameras of {site_config.C2_LOOP}/r25/D6/d61-prepared-v5/publication/package/harbor_public/D6.1; .cache/harbor/agentpod/c2-d4hide/d6scale/p.json)',
        'exact_recomputation': 'exact: native.json raw_unit_errors (m; 1024 material points + 256 per active tool, point_labels), equal weights (ceil rule), unit_scales, unit_valid (invalid units keep zero credit; the case flag zeroes nothing); one pooled group',
        'groups': {
            'points': {
                'kinds': ('points',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'pixel_to_unit': 1.0,
                'old_scale': 5.0, 'm': 93.76804302635794, 'scale_measured': 7.979315075478127,
                'm_hold_still': 800.8301358020759,      # comparison only
                'm_note': {'decided': '2026-11-12', 'by': 'benchmark maintainers (simplest history-free model as the baseline)', 'note': "memoryless baseline = pure elasticity with the three given reversible coefficients, no internal state; it diverged on 3 of the 12 cases (challenge_04, challenge_05, test_10), m is the mean over the 9 valid cases", 'valid_cases': 9, 'invalid_cases': ['challenge_04', 'challenge_05', 'test_10']},      # NOT a pixel exception: the formula applies as is
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge), 9 valid of 12 evaluation cases (.cache/harbor/agentpod/c2-d61base/scales-d61.json; runs under .cache/harbor/agentpod/c2-d61base/runs/base-d61-v*)',
                'units_rule': 'all units: 1024 material points + 256 points per active tool (S/B/W), one pooled tail, equal weights, ceil(N/4) (d6_1_process/point_metric.py trajectory_score); raw m'},
        },
    },
    'D6.2': {
        'p_mm': 0.3750000149011612, 'p_view': 'detail',
        'p_source': 'detail view, orthographic (public cameras; .cache/harbor/agentpod/c2-d4hide/d6scale/p.json (D6.2 entry; from public cameras, independent of the case set))',
        'exact_recomputation': 'exact: native.json raw_unit_errors (mm, 2673 surface points), unit_weights (six equal regions, exact weight mass), unit_scales; one group',
        'groups': {
            'surface': {
                'kinds': ('surface_points',), 'unit': 'mm', 'to_report': 1.0, 'pixel': True, 'pixel_to_unit': 1.0,
                'old_scale': 2.0, 'm': 13.818950049370534, 'scale_measured': 1.1250000447034836,
                'm_hold_still': 20.714804426318597,      # comparison only
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge) (public example_material.py), 12 of 12 evaluation cases of c2-core12-v2 (.cache/harbor/agentpod/c2-d62cases/scales-d62-v2.json; .cache/harbor/agentpod/c2-d62cases/runs/memoryless)',
                'units_rule': 'all 2673 material-coordinate surface points; six equal-weight regions (judge unit_weights)'},
        },
    },
    'D6.3': {
        'p_mm': 27.139955357142863, 'p_view': 'fixed_high',
        'p_source': f'fixed_high view, perspective (public cameras of {site_config.C2_LOOP}/r24/D6/d63-prepared/publication/package/harbor_public/D6.3; .cache/harbor/agentpod/c2-d4hide/d6scale/p.json)',
        'exact_recomputation': 'exact: native.json raw_unit_errors (unit 0 path m, unit 1 heading deg), unit_weights 0.5/0.5 (exact weight mass), unit_scales',
        'groups': {
            'path': {
                'kinds': ('path',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'pixel_to_unit': 1.0,
                'old_scale': 120.0, 'm': 4658.1041917401935, 'scale_measured': 232.9052095870097,
                'm_hold_still': 6384.716302575182,      # comparison only
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/d6scale/scales.json; runs under .cache/harbor/agentpod/c2-d4hide/d6scale/runs/base-d63-v*)',
                'units_rule': 'unit 0: planar chassis distance (weight .5; d6_common/metrics.py vehicle); raw m'},
            'heading': {
                'kinds': ('heading',), 'unit': 'deg', 'to_report': 1.0, 'pixel': False, 'pixel_to_unit': None,
                'old_scale': 0.6, 'm': 24.25032903354371, 'scale_measured': 1.2125164516771856,
                'm_hold_still': 51.052638706423714,      # comparison only
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/d6scale/scales.json; runs under .cache/harbor/agentpod/c2-d4hide/d6scale/runs/base-d63-v*)',
                'units_rule': 'unit 1: wrapped heading distance (weight .5); raw deg; no pixel equivalent'},
        },
    },
    'D6.4': {
        'p_mm': 18.333333730697632, 'p_view': 'front',
        'p_source': f'front view, orthographic (public cameras of {site_config.C2_LOOP}/r22/D6/d64-prepared/publication/package/harbor_public/D6.4; .cache/harbor/agentpod/c2-d4hide/d6scale/p.json)',
        'exact_recomputation': 'exact: native.json raw_unit_errors (m; groups columns, beams, floors by groups.<g>.unit_count, 432/432/12), unit_weights (1/3 per group, equal within), unit_scales; ONE global exact-weight tail over all 876 units',
        'groups': {
            'columns': {
                'kinds': ('columns',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'pixel_to_unit': 1.0,
                'use_pixel_term': False,      # NAMED EXCEPTION:the front view is orthographic at 18.3 mm per pixel, so 3*p = 55 mm, larger than the hold-still error (72-76 mm, about 4 pixels); under 3*p a hold-still prediction would score 42; the scale is 0.05 x m (memoryless baseline) per group
                'pixel_exception': {'decided': '2026-11-12', 'by': 'benchmark maintainers', 'reason': 'the front view is orthographic at 18.3 mm per pixel, so 3*p = 55 mm, larger than the hold-still error (72-76 mm, about 4 pixels); under 3*p a hold-still prediction would score 42; the scale is 0.05 x m (memoryless baseline) per group'},
                'old_scale': 20.0, 'm': 116.74918569266488, 'scale_measured': 55.000001192092896,
                'm_hold_still': 72.07956935226208,      # comparison only
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/d6scale/scales.json; runs under .cache/harbor/agentpod/c2-d4hide/d6scale/runs/base-d64-v*)',
                'units_rule': 'units 0..431 (12 columns x 9 stations x 4 offsets), group weight 1/3 equal within; d6_common/metrics.py structure; raw m'},
            'beams': {
                'kinds': ('beams',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'pixel_to_unit': 1.0,
                'use_pixel_term': False,      # NAMED EXCEPTION:the front view is orthographic at 18.3 mm per pixel, so 3*p = 55 mm, larger than the hold-still error (72-76 mm, about 4 pixels); under 3*p a hold-still prediction would score 42; the scale is 0.05 x m (memoryless baseline) per group
                'pixel_exception': {'decided': '2026-11-12', 'by': 'benchmark maintainers', 'reason': 'the front view is orthographic at 18.3 mm per pixel, so 3*p = 55 mm, larger than the hold-still error (72-76 mm, about 4 pixels); under 3*p a hold-still prediction would score 42; the scale is 0.05 x m (memoryless baseline) per group'},
                'old_scale': 20.0, 'm': 125.68139193912934, 'scale_measured': 55.000001192092896,
                'm_hold_still': 75.0874614727782,      # comparison only
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/d6scale/scales.json; runs under .cache/harbor/agentpod/c2-d4hide/d6scale/runs/base-d64-v*)',
                'units_rule': 'units 432..863 (beams x 9 x 4), group weight 1/3; raw m'},
            'floors': {
                'kinds': ('floors',), 'unit': 'mm', 'to_report': 0.001, 'pixel': True, 'pixel_to_unit': 1.0,
                'use_pixel_term': False,      # NAMED EXCEPTION:the front view is orthographic at 18.3 mm per pixel, so 3*p = 55 mm, larger than the hold-still error (72-76 mm, about 4 pixels); under 3*p a hold-still prediction would score 42; the scale is 0.05 x m (memoryless baseline) per group
                'pixel_exception': {'decided': '2026-11-12', 'by': 'benchmark maintainers', 'reason': 'the front view is orthographic at 18.3 mm per pixel, so 3*p = 55 mm, larger than the hold-still error (72-76 mm, about 4 pixels); under 3*p a hold-still prediction would score 42; the scale is 0.05 x m (memoryless baseline) per group'},
                'old_scale': 20.0, 'm': 126.18290445411328, 'scale_measured': 55.000001192092896,
                'm_hold_still': 76.06745528591078,      # comparison only
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge), 12 of 12 evaluation cases (.cache/harbor/agentpod/c2-d4hide/d6scale/scales.json; runs under .cache/harbor/agentpod/c2-d4hide/d6scale/runs/base-d64-v*)',
                'units_rule': 'units 864..875 (floor corners), group weight 1/3; raw m'},
        },
    },
    'D6.5': {
        'p_mm': 1.2341971198717754, 'p_view': 'side',
        'p_source': f'side view, orthographic (public cameras of {site_config.C2_LOOP}/r4/D6/D6.5/inputs/package/harbor_public/D6.5; .cache/harbor/agentpod/c2-d4hide/d6scale/p.json)',
        'exact_recomputation': 'exact: native.json raw_unit_errors (mm, 289 mesh nodes), unit_weights (rest-area lumped, exact weight mass), unit_scales; one group',
        'case_sets': {'v2': {'mesh_nodes': {'m': 271.0646145150799, 'm_hold_still': 285.46785056556064, 'scale_measured': 13.553230725753995, 'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge) (public starter.py), 12 of 12 evaluation cases of c2-core12-v2-d65: N1-N6, C1-C6, control programs v2 (.cache/harbor/agentpod/c2-d65cases/scales-d65-v2.json; .cache/harbor/agentpod/c2-d65cases/runs/j1/m-starter)'}}},
        'groups': {
            'mesh_nodes': {
                'kinds': ('mesh_nodes',), 'unit': 'mm', 'to_report': 1.0, 'pixel': True, 'pixel_to_unit': 1.0,
                'old_scale': 8.0, 'm': 271.0588259457323, 'scale_measured': 13.552941297286615,
                'm_hold_still': 285.4622097252865,      # comparison only
                'm_source': 'memoryless baseline (public reversible/nominal model run as a submission, unchanged judge) (public starter.py), 12 of 12 evaluation cases of c2-core12-v3-d65: N1-N6, C1-C6, control programs v2 with rounded load-2 maps (.cache/harbor/agentpod/c2-d65cases/scales-d65-v3.json; .cache/harbor/agentpod/c2-d65cases/v3/merged/m-starter)',
                'units_rule': 'all 289 reference mesh nodes, fixed rest-area lumped weights (d6_5_permanent/score.py weights, d6_common/metrics.py membrane); raw mm'},
        },
    },
})
# END D6 TABLE


class RescaleError(ValueError):
    """A report cannot be rescaled (groups not recoverable, unexpected layout)."""


class PendingScale(RescaleError):
    """A number of the table is not measured yet."""


class RescaleMismatch(RescaleError):
    """A stored score is not reproduced at the report's own scales (or the old total differs)."""


def pending(task: str) -> dict | None:
    """The task-level ``pending`` record (decided, by, reason) of a task whose new scale is not decided, else None."""
    return (TABLE.get(task) or {}).get('pending')


def applies(task: str) -> bool:
    """The official score of ``task`` is recomputed at the table's scales (False for a task-level pending entry:
    its score stays at the frozen scales)."""
    return task in TABLE and pending(task) is None


def group_entry(task: str, group: str, case_set: str | None = None) -> dict:
    """The table entry of one group; for a task with per-case-set values (``case_sets``, D6.5 from
    case set v3 on) the named set's m/scale replace the default (current set's) ones."""
    g = TABLE[task]['groups'][group]
    over = ((TABLE[task].get('case_sets') or {}).get(case_set) or {}).get(group) if case_set else None
    return {**g, **over} if over else g


def group_scale(task: str, group: str, case_set: str | None = None) -> dict:
    """``{scale, three_p, five_percent_m, unit}`` of one group (table unit). Raises :class:`PendingScale`."""
    entry = TABLE[task]
    g = group_entry(task, group, case_set)
    if entry.get('pending') is not None:
        raise PendingScale(f'{task} metric scale of group {group!r} is pending (not decided: '
                           f'{entry["pending"]["reason"]}; table {TABLE_VERSION})')
    if g['m'] is PENDING or (g['pixel'] and entry['p_mm'] is PENDING):
        raise PendingScale(f'{task} metric scale of group {group!r} is pending (p or m not measured yet; '
                           f'table {TABLE_VERSION})')
    five = COEF_HOLD * g['m']
    three = COEF_PIXEL * entry['p_mm'] * g.get('pixel_to_unit', 1.0) if g['pixel'] else None
    used = three is not None and g.get('use_pixel_term', True)       # False only for a named exception
    return {'scale': max(three, five) if used else five, 'three_p': three, 'five_percent_m': five,
            'unit': g['unit'], 'pixel_term_used': used}


def scales(task: str, case_set: str | None = None) -> dict:
    """``{group: scale in table units}`` of one task (``case_set``: see :func:`group_entry`)."""
    return {g: group_scale(task, g, case_set)['scale'] for g in TABLE[task]['groups']}


# --------------------------------------------------------------------------- texts the agent reads
def fmt(x: float) -> str:
    """Four significant digits, trailing zeros kept (``8.700``, ``188.7``, ``0.01234``)."""
    return f'{x:#.4g}'.rstrip('.')


def _label(group: str) -> str:
    return group.replace('_', ' ')


def describe(task: str) -> dict:
    """The sentences the override texts carry (``scales``: the per-group scales; ``rule``: what p and m are, with
    their values). Raises :class:`PendingScale` while a number is pending."""
    entry = TABLE[task]
    s = {g: group_scale(task, g) for g in entry['groups']}
    unit = lambda g: {'relative_L1': ' (relative L1)'}.get(entry['groups'][g]['unit'], ' ' + entry['groups'][g]['unit'])
    scales_text = ', '.join(f'{_label(g)} {fmt(v["scale"])}{unit(g)}' for g, v in s.items())
    pix = [g for g, e in entry['groups'].items() if e['pixel']]
    nopix = [g for g, e in entry['groups'].items() if not e['pixel']]
    ms = ', '.join(f'{_label(g)} {fmt(e["m"])}{unit(g)}' for g, e in entry['groups'].items())
    rule = (f'Each scored group has the metric scale max(3 x p, 0.05 x m): p = {fmt(entry["p_mm"])} mm is the size '
            f'of one pixel of the finest public demonstration view at the scored objects, and m is the error of the '
            f'prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the '
            f'group, averaged over the 12 evaluation cases): {ms}.')
    if nopix:
        rule += (f' {" and ".join(_label(g) for g in nopix).capitalize()} have no pixel equivalent and use 0.05 x m '
                 f'only.')
    assert pix, task
    return {'scales': scales_text, 'rule': rule,
            'old': ', '.join(f'{_label(g)} {e["old_scale"]:g}{unit(g)}' for g, e in entry['groups'].items())}


# --------------------------------------------------------------------------- group recovery
def _close(a, b, rel=1e-9, abs_=1e-15) -> bool:
    return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_)


def _require(cond: bool, task: str, what: str) -> None:
    if not cond:
        raise RescaleError(f'{task}: unit groups not recoverable from the report: {what}')


def unit_kinds(task: str, report: dict, errors: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """The kind of every unit of ``report`` (rules in the module doc), each rule checked against the report."""
    n = len(errors)
    if task == 'D5.1':
        bodies = report.get('scored_body_ids') or []
        per = int(report.get('points_per_body') or 256)
        _require(n == per * len(bodies), task, f'{n} units for {len(bodies)} bodies x {per}')
        kinds = np.array(['bodies'] * n)
        if report.get('valid') and isinstance(report.get('per_body'), dict):
            for j, b in enumerate(bodies):
                want = (report['per_body'].get(b) or {}).get('mean_error_mm')
                _require(want is not None and _close(errors[j * per:(j + 1) * per].mean(), want), task,
                         f'per-body mean of {b}')
        return kinds
    if task == 'D5.2':
        nc = int(round(0.5 / weights[0]))
        nb = n - nc
        _require(0 < nc < n, task, 'cloth unit count')
        _require(np.allclose(weights[:nc], 0.5 / nc, rtol=1e-12, atol=0)
                 and np.allclose(weights[nc:], 0.5 / nb, rtol=1e-12, atol=0), task, 'two weight levels')
        for name, sl in (('cloth', slice(0, nc)), ('object_surface', slice(nc, n))):
            want = (report.get(name) or {}).get('mean_m')
            _require(want is not None and _close(errors[sl].mean(), want), task, f'{name} mean')
        return np.array(['cloth'] * nc + ['object_surface'] * nb)
    if task == 'D5.3':
        nodes = n - 3
        _require(nodes > 0 and np.allclose(weights[:nodes], 0.25 / nodes, rtol=1e-12, atol=0)
                 and np.allclose(weights[nodes:], 0.25, rtol=1e-12, atol=0), task, 'weights 0.25/N, 0.25 x 3')
        groups = report.get('groups') or {}
        for i, name in enumerate(('input_shaft', 'output_shaft', 'idler_center')):
            g = groups.get(name) or {}
            _require('normalized_error' in g and 'threshold_m' in g
                     and _close(errors[nodes + i], g['normalized_error'] * g['threshold_m'], rel=1e-12), task,
                     f'{name} unit error')
        return np.array(['chain'] * nodes + ['input_shaft', 'output_shaft', 'idler_center'])
    if task == 'D5.4':
        kinds = np.array([g for g, k in D54_ATLAS_GROUPS for _ in range(k)])
        _require(n == len(kinds), task, f'{n} units, atlas has {len(kinds)}')
        groups = report.get('groups') or {}
        for name in dict(D54_ATLAS_GROUPS):
            m = kinds == name
            _require(_close(weights[m].sum(), 0.25, rel=1e-10), task, f'weight of {name}')
            want = (groups.get(name) or {}).get('rms_m')
            if report.get('valid'):
                _require(want is not None and _close(np.sqrt((4 * weights[m] * errors[m] ** 2).sum()), want),
                         task, f'RMS of {name}')
        return kinds
    if task == 'D5.5':
        regions = int(report.get('regions_per_grid') or 20)
        nbody = n - 4 * regions
        _require(nbody > 0, task, 'unit count')
        _require(_close(weights[:nbody].sum(), 0.5, rel=1e-10)
                 and np.allclose(weights[nbody:], 0.25 / (2 * regions), rtol=1e-12, atol=0), task,
                 'body weight 0.5, regions 0.25/40')
        grid = ['volume'] * regions + ['velocity'] * regions
        return np.array(['body'] * nbody + grid + grid)
    if task in D4_LAYOUT:
        count, kind = D4_LAYOUT[task]
        _require(n == count, task, f'{n} units, expected {count}')
        if task == 'D4.2':
            names = report.get('unit_names')
            _require(names == [f'mount_{i}_mm' for i in range(6)] + [f'pressure_{i}_kPa' for i in range(3)], task,
                     'unit_names mount_0..5_mm, pressure_0..2_kPa')
            _require(np.allclose(weights[:6], 1 / 12, rtol=1e-12, atol=0)
                     and np.allclose(weights[6:], 1 / 6, rtol=1e-12, atol=0), task, 'weights 1/12 and 1/6')
            return np.array(['mount_points'] * 6 + ['pressure'] * 3)
        _require(np.allclose(weights, 1 / n, rtol=1e-12, atol=0), task, 'equal weights')
        if report.get('valid'):
            if task == 'D4.1':
                _require(int(report.get('points_per_region') or 0) * 4 == n
                         and _close(errors.mean(), report.get('mean_point_error_mm', math.nan)), task,
                         '4 regions x 256 points, mean_point_error_mm')
            elif task == 'D4.3':
                _require(_close(errors.mean(), report.get('mean_error_m', math.nan)), task, 'mean_error_m')
            elif task == 'D4.4':
                _require(np.allclose(errors, report.get('region_mean_l1') or [math.nan] * n, rtol=1e-12, atol=0),
                         task, 'region_mean_l1')
            elif task == 'D4.5':
                _require(np.allclose(100 / (1 + errors), report.get('body_scores') or [math.nan] * n, rtol=1e-9,
                                     atol=0), task, 'body_scores = 100/(1+e)')
        return np.array([kind] * n)
    if task in D6_LAYOUT:
        _require(pending(task) is None, task, 'the task\'s scale is pending (no D6 group recovery)')
        count, kinds = D6_LAYOUT[task]
        _require(count is None or n == count, task, f'{n} units, expected {count}')
        valid = report.get('valid') is True
        if task == 'D6.1':
            labels = [str(x).split(':')[0] for x in report.get('point_labels') or []]
            tools = {x for x in labels if x != 'material'}
            _require(len(labels) == n and labels.count('material') == 1024 and tools <= {'S', 'B', 'W'}
                     and all(labels.count(x) == 256 for x in tools) and n == 1024 + 256 * len(tools), task,
                     'point_labels: 1024 material points + 256 per active tool')
            _require(np.allclose(weights, 1 / n, rtol=1e-12, atol=0), task, 'equal weights')
            _require(report.get('raw_error_units') == 'm', task, 'raw_error_units m')
            uv = np.asarray(report.get('unit_valid') if report.get('unit_valid') is not None else [True] * n, bool)
            _require(int((~uv).sum()) == int(report.get('invalid_units', 0)), task, 'invalid_units = invalid count')
            mm = report.get('point_errors_mm') or []
            _require(len(mm) == n and all((a is None) == (not v) for a, v in zip(mm, uv.tolist()))
                     and np.allclose(np.array([a or 0.0 for a in mm]) / 1000, errors, rtol=1e-12, atol=1e-15), task,
                     'raw_unit_errors = point_errors_mm / 1000')
        if task == 'D6.2':
            n_r = (432, 459)
            _require(_close(weights.sum(), 1.0, rel=1e-12)
                     and all(any(_close(w, 1 / 6 / k, rel=1e-12) for k in n_r) for w in weights.tolist()), task,
                     'weights 1/6/432 or 1/6/459 (six equal-mass regions), total 1')
            _require(report.get('raw_error_units') == 'mm', task, 'raw_error_units mm')
            if valid:
                want = report.get('region_mean_errors_mm') or []
                _require(len(want) == 6 and _close((weights * errors).sum(), float(np.mean(want)), rel=1e-9), task,
                         'weighted mean = mean of region_mean_errors_mm')
        elif task == 'D6.3':
            _require(np.array_equal(weights, [0.5, 0.5]), task, 'weights 0.5, 0.5')
            _require(report.get('raw_error_units') == ['m', 'deg'], task, "raw_error_units ['m', 'deg']")
            if valid:
                ph = np.asarray(report.get('phase_mean_errors') or [], dtype=float)
                _require(ph.ndim == 2 and ph.shape[1] == 2 and np.allclose(ph.mean(axis=0), errors, rtol=1e-12,
                                                                         atol=0), task,
                         'unit errors = phase means of phase_mean_errors columns')
        elif task == 'D6.5':
            _require(_close(weights.sum(), 1.0, rel=1e-12) and bool((weights > 0).all()), task,
                     'positive rest-area weights, total 1')
            _require(report.get('raw_error_units') == 'mm', task, 'raw_error_units mm')
            if valid:
                want = list((report.get('phase_mean_errors_mm') or {}).values())
                _require(len(want) == 3 and _close((weights * errors).sum(), float(np.mean(want)), rel=1e-9), task,
                         'weighted mean = equal mean of phase_mean_errors_mm (loaded, unloading, unloaded)')
        elif task == 'D6.4':
            groups = report.get('groups') or {}
            _require(list(groups) == list(D64_GROUPS), task, f'report groups {list(groups)}, expected {list(D64_GROUPS)}')
            _require(report.get('raw_error_units') == 'm', task, 'raw_error_units m')
            out, start = [], 0
            for name in D64_GROUPS:
                g = groups[name]
                k = int(g.get('unit_count') or 0)
                sl = slice(start, start + k)
                _require(k > 0 and _close(weights[sl].sum(), 1 / 3, rel=1e-10)
                         and np.allclose(weights[sl], weights[sl][0], rtol=1e-12, atol=0), task,
                         f'group {name}: {k} units of equal weight, total 1/3')
                if g.get('raw_unit_errors') is not None:
                    _require(np.array_equal(np.array([0.0 if x is None else x for x in g['raw_unit_errors']], float),
                                            errors[sl]), task, f'group {name}: its raw_unit_errors = units {sl.start}..{sl.stop - 1}')
                out += [name] * k
                start += k
            _require(start == n, task, f'group unit counts sum to {start}, not {n}')
            return np.array(out)
        return np.array(list(kinds) if len(kinds) == n else [kinds[0]] * n)
    raise RescaleError(f'{task} has no metric-scale entry')


# D6 unit layout: task -> (unit count, unit kinds in order; one kind = every unit). D6.1 is pending. D6.4: the
# report's groups (columns, beams, floors; unit_count each, in this order) give the kinds; ONE global exact-weight
# tail over all units (the scorer's rule), each unit scored at its group's scale.
D64_GROUPS = ('columns', 'beams', 'floors')
D6_LAYOUT = {'D6.2': (2673, ('surface_points',)), 'D6.3': (2, ('path', 'heading')), 'D6.5': (289, ('mesh_nodes',)),
             'D6.4': (876, D64_GROUPS), 'D6.1': (None, ('points',))}       # D6.1: 1024 + 256 x active tools
# Per-case judge report file name under <eval dir>/cases/<case>/ (D6: the judge's native.json; others report.json).
REPORT_NAMES = {'D6.1': 'native.json', 'D6.2': 'native.json', 'D6.3': 'native.json', 'D6.4': 'native.json',
                'D6.5': 'native.json'}

# D4 unit layout: task -> (unit count, unit kind) (D4.2: two kinds, see unit_kinds)
D4_LAYOUT = {'D4.1': (1024, 'material_points'), 'D4.2': (9, None), 'D4.3': (289, 'cloth_points'),
             'D4.4': (20, 'volume_bands'), 'D4.5': (7, 'bodies')}


def report_row(task: str, report: dict) -> dict:
    """The scored row of one stored judge report: D5 = the report itself; D4 = its one native case row
    (``cases[0]``; D4.4 ``results[0]``), checked to be the report's only case."""
    if task not in D4_LAYOUT:
        return report
    if 'raw_unit_errors' in report and 'cases' not in report and 'results' not in report:
        return report                                  # already a row
    rows = report.get('results') if task == 'D4.4' else report.get('cases')
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise RescaleError(f'{task}: a per-case judge report must hold exactly one case row')
    return rows[0]


def unit_groups(task: str, report: dict, errors: np.ndarray, weights: np.ndarray) -> np.ndarray:
    kinds = unit_kinds(task, report, errors, weights)
    of = {k: g for g, e in TABLE[task]['groups'].items() for k in e['kinds']}
    missing = set(kinds.tolist()) - set(of)
    if missing:
        raise RescaleError(f'{task}: unit kinds {sorted(missing)} belong to no group of the table')
    return np.array([of[k] for k in kinds.tolist()])


# --------------------------------------------------------------------------- one report
def _tails(result: dict) -> dict:
    return {f'score_tail_{t}': float(result[f'score_tail_{t}']) for t in TAILS}


def _summarize(report: dict, errors, unit_scales, unit_valid):
    from caesrbench.tasks.c2_common.metric import summarize
    rule = report.get('tail_rule')
    if rule == 'ceil_N_fraction_stable_ties':
        weights = None
    elif rule == 'exact_weight_mass_fractional_boundary_stable_ties':
        weights = report['unit_weights']
    else:
        raise RescaleError(f'unknown tail rule {rule!r}')
    try:
        return summarize(errors, unit_scales, weights=weights, valid=bool(report['valid']),
                         tail_fraction=report.get('tail_fraction', .25), unit_valid=unit_valid)
    except ValueError as exc:
        raise RescaleError(f'report {report.get("case")!r}: summarize refused it: {exc}') from None


def rescale_report(task: str, report: dict, case_set: str | None = None) -> dict:
    """Old (stored) and new tails of one stored judge report, the exactness check and the scales used. D4: the
    report's one case row (:func:`report_row`); its percent score is ``score_percent``."""
    report = report_row(task, report)
    score_key = 'score_percent' if task in D4_LAYOUT or task == 'D6.1' else 'score'
    stored = {f'score_tail_{t}': report.get(f'score_tail_{t}') for t in TAILS}
    if report.get('raw_unit_errors') is None:
        if report.get('valid') is False:      # no per-unit errors (e.g. a failed gate): zero by the task's rule
            return {'valid': False, 'old': stored, 'new': {k: 0.0 for k in stored}, 'max_abs_diff': None,
                    'note': 'invalid prediction without per-unit errors: zero at every scale'}
        raise RescaleError(f'{task} report {report.get("case")!r}: valid, but no raw_unit_errors')
    if type(report.get('valid')) is not bool:
        raise RescaleError(f'{task} report {report.get("case")!r} does not state validity')
    raw = report['raw_unit_errors']
    unit_valid = report.get('unit_valid')
    if unit_valid is not None:
        unit_valid = np.asarray(unit_valid, dtype=bool)
    errors = np.array([0.0 if e is None else e for e in raw], dtype=float)
    weights = np.asarray(report['unit_weights'], dtype=float)
    stated_valid = report['valid']
    if task == 'D6.1':                  # per-unit validity: invalid units keep zero credit, the flag zeroes nothing
        _require(str(report.get('validity_granularity', '')).startswith('fixed observation unit'), task,
                 'validity_granularity per observation unit')
        report = dict(report, valid=True)
    own_scales = np.asarray(report['unit_scales'], dtype=float)
    if not (errors.shape == weights.shape == own_scales.shape) or errors.ndim != 1:
        raise RescaleError(f'{task} report {report.get("case")!r}: unit arrays differ in length')
    # 1. exactness: the stored tails at the report's own scales, same code
    own = _summarize(report, errors, own_scales, unit_valid)
    diffs = {k: abs(float(own[k]) - float(stored[k])) if type(stored[k]) in (int, float) else math.inf
             for k in stored}
    diffs['score'] = abs(float(own['score']) - float(report.get(score_key, math.nan)))
    worst = max(diffs.values())
    if not worst <= TOLERANCE:
        k = max(diffs, key=diffs.get)
        raise RescaleMismatch(f'{task} report {report.get("case")!r}: stored {k} {report.get(k)!r} vs recomputed '
                              f'{float(own[k] if k in own else own["score"])!r} at its own scales '
                              f'(difference {worst:.3g} > {TOLERANCE})')
    # 2. groups, old scales as the table states them, new scales
    groups = unit_groups(task, report, errors, weights)
    new_scales = np.empty_like(errors)
    used = {}
    for g, e in TABLE[task]['groups'].items():
        mask = groups == g
        if not mask.any():
            continue
        old = e['old_scale'] * e['to_report']
        if not np.allclose(own_scales[mask], old, rtol=1e-12, atol=0):
            raise RescaleError(f'{task} report {report.get("case")!r}: group {g} has scales '
                               f'{sorted(set(own_scales[mask].tolist()))}, the table says {old}')
        s = group_scale(task, g, case_set)
        new_scales[mask] = s['scale'] * e['to_report']
        used[g] = {'units': int(mask.sum()), 'old_scale': e['old_scale'], 'scale': s['scale'], 'unit': e['unit'],
                   'scale_report_units': s['scale'] * e['to_report'], 'pixel_term_used': s['pixel_term_used']}
    new = _summarize(report, errors, new_scales, unit_valid)
    return {'valid': stated_valid, 'old': {k: float(v) for k, v in stored.items()}, 'new': _tails(new),
            'max_abs_diff': worst, 'groups': used}


# --------------------------------------------------------------------------- one evaluation
def task_corpus(task: str, cases: list | None = None) -> dict:
    """The task's frozen corpus (case list and the ordinary/challenging partition), loaded and verified by the
    task module exactly as its evaluation loads it. D6: ``{'cases': corpus order of the evaluation's binding}``;
    for D6.2 and D5.4 the case set (v2 or v1) that contains every one of ``cases`` (default: the selected case set)."""
    if task in D6_LAYOUT:
        from caesrbench.agentpod import evaluate_c2 as ec

        def order(ev) -> list:
            loaded = ev.load()
            return list(ec.corpus_order(loaded['static_input']['binding'], loaded['invocations']))
        if task == 'D6.2':
            from caesrbench.agentpod.tasks import d6_2
            if not cases:
                return {'cases': order(d6_2.d62_evaluation()), 'case_set': d6_2.case_set()}
            hits = []
            for s in d6_2.CASE_SETS:
                try:                # the public materials hold only the v2 case set (no v1 provider.json)
                    c = order(d6_2.d62_evaluation(cases=s))
                except FileNotFoundError:
                    continue
                if set(cases) <= set(c):
                    hits.append((s, c))
            if len(hits) != 1:
                raise RescaleError(f'D6.2: cases {sorted(cases)} belong to {len(hits)} case sets, not exactly one')
            return {'cases': hits[0][1], 'case_set': hits[0][0]}
        if task == 'D6.3':
            from caesrbench.agentpod.tasks import d6
            return {'cases': order(d6.d63_evaluation())}
        if task == 'D6.1':
            from caesrbench.agentpod.tasks import d6
            return {'cases': order(d6.d61_evaluation())}
        if task == 'D6.4':                       # the D6.4 evaluation reads the frozen task's binding (tasks/d6.py)
            t = ec.TASKS['D6.4']
            return {'cases': list(ec.corpus_order(json.loads(t.path('static_input').read_bytes())['binding'],
                                                  json.loads(t.path('invocations').read_bytes())))}
        from caesrbench.agentpod.tasks import d6_5
        # two case sets with the SAME case ids (CAESRBENCH_D65_CASES=v1|v2): one table per task
        # (scale measured on v2), as D6.2/D5.4; the corpus (ids, order) is identical, the set is recorded
        return {'cases': order(d6_5.d65_evaluation()), 'case_set': d6_5.case_set()}
    if task == 'D5.1':
        from caesrbench.agentpod.tasks import d5
        return d5._corpus(d5.BASE / 'd51/publication/package', d5.BASE / 'd51/static-input.json')
    if task == 'D5.2':
        from caesrbench.agentpod.tasks import d5_2
        return d5_2.D52Evaluation().corpus()
    if task == 'D5.3':
        from caesrbench.agentpod.tasks import d5_3
        return d5_3._corpus(d5_3._publication(d5_3.BASE) / 'package', Path(d5_3.BASE) / 'static-input.json')
    if task == 'D5.4':
        # two case sets (d5_4.CASES_ENV): v1 = the frozen package's corpus, v2 = the private case set (default).
        # With ``cases`` the set that contains every one of them; without, the selected one (as D6.2).
        from caesrbench.agentpod.tasks import d5_4
        v1_path = d5_4.PUB / 'package/tasks/D5.4/corpus.json'
        if cases:
            v1 = json.loads(v1_path.read_bytes()) if v1_path.is_file() else {'cases': []}   # a set not shipped: skip
            if v1['cases'] and set(cases) <= set(v1['cases']):
                return v1
            v2 = d5_4.load_cases_v2()['corpus']
            if set(cases) <= set(v2['cases']):
                return v2
            raise RescaleError(f'D5.4: cases {sorted(cases)} belong to neither case set (v1, v2) as a whole')
        return json.loads(v1_path.read_bytes()) if d5_4.case_source() == 'v1' else d5_4.load_cases_v2()['corpus']
    if task == 'D5.5':
        from caesrbench.agentpod.tasks import d5_5
        return json.loads((d5_5.REC / d5_5.PACKAGE_REL / 'tasks/D5.5/corpus.json').read_bytes())
    if task in D4_LAYOUT:
        from caesrbench.agentpod.tasks import d4
        return d4._corpus(d4.EVALUATIONS[task]().path('package'))
    raise RescaleError(f'{task} has no metric-scale entry')


def _read_report(path: Path) -> dict:
    from caesrbench.agentpod.evaluate_common import load_report
    return load_report(path, REPORT_MAX_BYTES)


def _row(report: dict, tails: dict) -> dict:
    row = dict(report)
    row.update(tails)
    row['score'] = row['score_percent'] = tails['score_tail_25']
    return row


def aggregate_d6(corpus: dict):
    """The D6 total as the D6 evaluations form it (``tasks/d6.py``, ``d6_2.py``, ``d6_5.py``: score = mean of the
    cases' ``score_percent`` = tail 25): the plain mean over the corpus, None unless every corpus case is there."""
    def aggregate(task_id: str, rows: dict) -> dict:
        full = set(rows) == set(corpus['cases']) and len(rows) == len(corpus['cases'])
        scores = {f'tail_{t}': (float(np.mean([float(r[f'score_tail_{t}']) for r, _ in rows.values()]))
                                if full else None) for t in TAILS}
        return {'score': scores['tail_25'],
                'result': {'primary_metric': 'mean of the case score_tail_25 (D6 evaluation total)',
                           'scores': scores}}
    return aggregate


def evaluation_case_set(task: str, eval_dir: Path) -> str | None:
    """D6.5 (same case ids in v1/v2/v3): the case set the evaluation recorded in its ``inputs.json`` (``case_set``;
    older evaluations record none = v1). Other tasks: None."""
    if task != 'D6.5':
        return None
    p = Path(eval_dir) / 'inputs.json'
    if not p.is_file():
        return None
    return json.loads(p.read_bytes()).get('case_set') or 'v1'


def rescale_evaluation(task: str, eval_dir: Path, cases: list, *, stored_total: float | None,
                       corpus: dict | None = None) -> dict:
    """Old and new scores of one finished full evaluation (``<eval_dir>/cases/<case>/report.json``), per case and in
    total (``c2_d5.aggregate_d5`` = ``c2_common.reporting.aggregate`` over the corpus; for D4 on the native case
    rows, as ``c2_stages.aggregate_d4``). A case without a report counts only when the evaluation recorded it as an
    invalid candidate (e.g. a failed D5.2 gate): zero at every scale. Raises :class:`RescaleError`."""
    from caesrbench.agentpod.tasks.c2_d5 import aggregate_d5
    eval_dir = Path(eval_dir)
    if corpus is None:      # D6.2 and D5.4 have two case sets: the one the evaluated cases belong to
        corpus = task_corpus(task, list(cases)) if task in D6_LAYOUT or task == 'D5.4' else task_corpus(task)
    ov = json.loads((eval_dir / 'run.json').read_bytes())
    results = ov.get('results') or {}
    case_set = evaluation_case_set(task, eval_dir)
    per, old_rows, new_rows = {}, {}, {}
    for c in cases:
        path = eval_dir / 'cases' / c / REPORT_NAMES.get(task, 'report.json')
        if path.is_file():
            report = report_row(task, _read_report(path))
            if report.get('case', c) != c:
                raise RescaleError(f'{path}: report of case {report.get("case")!r}')
        else:
            r = results.get(c) or {}
            if r.get('valid') is not False or r.get('status') != 'task_failed':
                raise RescaleError(f'{task} case {c}: no report.json and not recorded as an invalid candidate')
            report = {'case': c, 'valid': False, **{f'score_tail_{t}': 0.0 for t in TAILS}}
        out = rescale_report(task, report, case_set)
        per[c] = out
        old_rows[c] = (_row(report, out['old']), None)
        new_rows[c] = (_row(report, out['new']), None)
    agg = aggregate_d6(corpus) if task in D6_LAYOUT else aggregate_d5(corpus)
    old_total, new_total = agg(task, old_rows), agg(task, new_rows)
    # A partial evaluation (not every corpus case) has no corpus total: the aggregate's score is None, at the old
    # and the new scales alike. Each case is still rescaled and checked at its own scales above; the total stays
    # None (as the unrescaled path reports a partial run) and is not compared with the evaluation's partial mean.
    # (c2_official never gets here with a partial run: evaluation_outcome makes it submitted_eval_pending, and
    # rescaled_outcome rescales only 'scored' outcomes, which require the full corpus.)
    if old_total['score'] is None or new_total['score'] is None:
        if not (old_total['score'] is None and new_total['score'] is None and set(cases) != set(corpus['cases'])):
            raise RescaleError(f'{task}: no corpus total although the evaluation covers '
                               f'{len(set(cases) & set(corpus["cases"]))}/{len(corpus["cases"])} corpus cases')
    elif stored_total is not None and not abs(old_total['score'] - stored_total) <= TOLERANCE:
        raise RescaleMismatch(f'{task}: old-scale total {old_total["score"]!r} recomputed from the reports differs '
                              f'from the evaluation total {stored_total!r}')
    diffs = [o['max_abs_diff'] for o in per.values() if o['max_abs_diff'] is not None]
    return {'schema': SCHEMA, 'task': task, 'table_version': TABLE_VERSION, 'formula': FORMULA,
            'coefficients': {'pixel': COEF_PIXEL, 'hold': COEF_HOLD},
            'case_set': case_set,
            'scales': {g: {**group_scale(task, g, case_set), 'old_scale': e['old_scale'],
                           'm': group_entry(task, g, case_set)['m'],
                           'p_mm': TABLE[task]['p_mm'] if e['pixel'] else None,
                           **({'pixel_exception': e['pixel_exception']} if 'pixel_exception' in e else {}),
                           'sources': {'p': TABLE[task]['p_source'] if e['pixel'] else None, 'm': group_entry(task, g, case_set)['m_source']}}
                       for g, e in TABLE[task]['groups'].items()},
            'tolerance': TOLERANCE, 'max_abs_diff': max(diffs) if diffs else None,
            'exactness': ('every stored case score recomputed at its own scales with the same summarize; equal '
                          f'within {TOLERANCE} (not necessarily bit-identical: summation order)'),
            'cases': per,
            'total': {'old': old_total['score'], 'new': new_total['score'], 'stored_old': stored_total,
                      'primary_metric': old_total['result']['primary_metric']},
            'aggregate_new': new_total['result']['scores']}
