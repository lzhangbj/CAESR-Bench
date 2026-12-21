"""Model-free tests of the D4.1-D4.5 per-group metric scales.

Stored judge reports of earlier runs (read-only evidence under ``.cache/harbor/agentpod``) are used where present;
tests needing them are skipped when they are missing. No cluster, no Pod, no model.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
from pathlib import Path
from caesrbench import site_config

import numpy as np
import pytest

from caesrbench.agentpod.tasks import c2_official as co
from caesrbench.agentpod.tasks import c2_scales as cs

AP = site_config.WORKSPACE / '.cache/harbor/agentpod'
D4 = ('D4.1', 'D4.2', 'D4.3', 'D4.4', 'D4.5')
TAILS = [f'score_tail_{t}' for t in cs.TAILS]
HOLD = {t: f'c2-d4hide/scale/runs/{t.replace(".", "").lower()}-hold-v2' for t in D4}   # 11 cases each (v1: 1)
DRYRUN41 = 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval'

# Pinned numbers, written by load_d4_scales.py from the measured scales.json and
# rescore_rulings.json (regenerate, do not edit by hand). Table unit: mm, kPa, relative L1 or pose units.
# BEGIN D4 PINNED
PINNED_TABLE_VERSION = 'c2-scales-2026-11-12-d5r3-d4r1'
PINNED_P = {'D4.1': 2.8320313431322575, 'D4.2': 1.9791666666666663, 'D4.3': 4.04098704457283, 'D4.4': 5.763783848580019, 'D4.5': 5.138888955116272}
PINNED = {      # task -> group -> (old scale, m, formula scale max(3p, 0.05m) or 0.05m) in table units
    'D4.1': {'material_points': (1.0, 10.81511401733414, 8.496094029396772)},
    'D4.2': {'mount_points': (5.0, 26.370898001818645, 5.937499999999999), 'pressure': (5.0, 6.843467475281398, 0.3421733737640699)},
    'D4.3': {'material_points': (20.0, 106.5441943961959, 12.12296113371849)},
    'D4.4': {'volume_regions': (0.1, 0.31987744231646786, 0.015993872115823395)},
    'D4.5': {'bodies': (1.0, 62.816664932943674, 3.1408332466471838)},
}
# (evaluation dir relative to .cache/harbor/agentpod, case) -> (old, table formula, final scale) tail-25 score,
# recomputed by rescore_rulings.py from the measured data (independent of c2_scales)
PINNED_CASES = {
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v1', 'test_stem_bend_r2_01'): (11.632122060419945, 52.69751619877992, 6.64794660119637),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'test_stem_bend_r2_02'): (7.9976095577638695, 42.42639448573833, 4.490626947168809),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'test_local_bend_r2_01'): (14.388256629035116, 57.74331981109213, 8.373968734266999),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'test_local_bend_r2_02'): (11.24358525501491, 51.75436665099681, 6.413455215968692),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'test_torsion_r2_01'): (9.002661411357757, 44.92322712965273, 5.094449649170502),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'test_torsion_r2_02'): (11.381601849306989, 51.836558097909304, 6.50391708563848),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'challenge_fast_reversal_01'): (15.791536462175696, 60.646225197371216, 9.245781134969775),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'challenge_fast_reversal_03'): (12.579027756641732, 54.607344304409985, 7.2322267973782015),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'challenge_direction_combination_02'): (3.4415159995725735, 23.169576142529696, 1.8915027149205899),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'challenge_direction_combination_03'): (10.306622397071422, 49.186613494656235, 5.855522357402781),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'challenge_timing_coupling_01'): (7.091549083817631, 39.11816432862324, 3.96718265633785),
    ('D4.1', 'c2-d4hide/scale/runs/d41-hold-v2', 'challenge_timing_coupling_03'): (7.101012783696616, 39.2711215412542, 3.9709060465641057),
    ('D4.1', 'c2-d41e/run-1', 'test_stem_bend_r2_01'): (39.79969270575131, 84.80707431135595, 26.368655238977205),
    ('D4.1', 'c2-d4da/d41-eval-1', 'test_stem_bend_r2_01'): (39.79969270575131, 84.80707431135595, 26.368655238977205),
    ('D4.1', 'c2-d4da/d41-real-1-eval', 'test_stem_bend_r2_01'): (11.632122060419945, 52.69751619877992, 6.64794660119637),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'test_stem_bend_r2_01'): (39.79969270575131, 84.80707431135595, 26.368655238977205),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'test_stem_bend_r2_02'): (33.21747991865358, 80.82708423595332, 21.20565040629279),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'test_local_bend_r2_01'): (36.681255867199795, 82.03922296777611, 24.2096238916305),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'test_local_bend_r2_02'): (40.33460785003551, 85.13091653427934, 26.788449822543107),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'test_torsion_r2_01'): (23.971866155155496, 71.82659213533809, 14.69404149038936),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'test_torsion_r2_02'): (29.50258386383686, 77.73083577469308, 18.517027310765997),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'challenge_fast_reversal_01'): (41.856855423471515, 85.44896611177901, 28.264170031907604),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'challenge_fast_reversal_03'): (30.458233382704627, 78.34355893312525, 19.248200538053254),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'challenge_direction_combination_02'): (9.642544297230916, 47.19206174272355, 5.4639497061949145),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'challenge_direction_combination_03'): (32.42229408406264, 80.06468951806696, 20.656930578022244),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'challenge_timing_coupling_01'): (24.386357405349933, 72.44118650503756, 14.950322786903845),
    ('D4.1', 'c2-official/runs/1800/D4.1/dryrun-fake/attempt-1/eval', 'challenge_timing_coupling_03'): (25.397979956323738, 74.01582699157308, 15.583896232156155),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v1', 'common_0'): (20.03619064686888, 3.32942650943163, 3.32942650943163),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'common_1'): (23.707712530632904, 4.3992991695138555, 4.3992991695138555),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'mixed_0'): (13.863602786467265, 10.703797687426164, 10.703797687426164),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'mixed_1'): (12.389804588063239, 9.07131723941053, 9.07131723941053),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'shared_0'): (22.22106483765954, 9.80357096564268, 9.80357096564268),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'shared_1'): (24.396657399163534, 11.054307534470365, 11.054307534470365),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'yaw_0'): (11.398157598854446, 4.663755355294028, 4.663755355294028),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'yaw_1'): (12.255351661128284, 5.175808484630095, 5.175808484630095),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'common_2'): (23.297718042689503, 3.899448674121388, 3.899448674121388),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'shared_2'): (25.841173364405265, 11.256960389185004, 11.256960389185004),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'yaw_2'): (13.203896190490653, 5.413657717277277, 5.413657717277277),
    ('D4.2', 'c2-d4hide/scale/runs/d42-hold-v2', 'mixed_2'): (16.124557369038108, 12.262386688546435, 12.262386688546435),
    ('D4.2', 'c2-d4e/D4.2-run1', 'common_0'): (0.8406308985828297, 0.9966782448259619, 0.9966782448259619),
    ('D4.2', 'c2-d4da/d42-eval-1', 'common_0'): (0.8406308985828297, 0.9966782448259619, 0.9966782448259619),
    ('D4.2', 'c2-d4da/d42-real-1-eval', 'common_0'): (0.8685713051607014, 1.0297514010770865, 1.0297514010770865),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v1', 'core_common_01'): (15.928254201307709, 10.3126226305095, 10.3126226305095),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'core_common_02'): (15.249332773121626, 9.844804045221602, 9.844804045221602),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'core_stretch_01'): (38.23508792234, 27.313668817591456, 27.313668817591456),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'core_stretch_02'): (25.717838389719205, 17.37230642864895, 17.37230642864895),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'core_shear_01'): (21.632540634947606, 14.35090273052033, 14.35090273052033),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'core_shear_02'): (16.51381584529623, 10.721126015808547, 10.721126015808547),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'challenge_02'): (16.084358063421835, 10.431235562481191, 10.431235562481191),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'challenge_04'): (12.138046345340538, 7.735637375495395, 7.735637375495395),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'challenge_05'): (15.964774820105491, 10.339727945271445, 10.339727945271445),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'challenge_07'): (11.084496784415073, 7.033351332113741, 7.033351332113741),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'challenge_08'): (12.609959252768821, 8.048537623556443, 8.048537623556443),
    ('D4.3', 'c2-d4hide/scale/runs/d43-hold-v2', 'challenge_11'): (15.081753628097067, 9.731176895237853, 9.731176895237853),
    ('D4.3', 'c2-d4e/D4.3-run1', 'core_common_01'): (30.86420181906042, 21.47557811577964, 21.47557811577964),
    ('D4.3', 'c2-d4da/d43-eval-1', 'core_common_01'): (30.86420181906042, 21.47557811577964, 21.47557811577964),
    ('D4.3', 'c2-d4da/d43-real-1-eval', 'core_common_01'): (16.15287168312763, 10.477234762608942, 10.477234762608942),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v1', 'core_left_01'): (30.640947807978677, 6.624973681295508, 6.624973681295508),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'core_left_02'): (29.690786316651867, 6.352576572081515, 6.352576572081515),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'core_right_01'): (30.634231793050322, 6.622769070460803, 6.622769070460803),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'core_right_02'): (29.680111015542128, 6.349322190322026, 6.349322190322026),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'core_symmetric_01'): (24.230019875353072, 4.872069583855471, 4.872069583855471),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'core_symmetric_02'): (24.191908326749527, 4.863779143490233, 4.863779143490233),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'H1b'): (27.47867547381573, 5.839803342741717, 5.839803342741717),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'H2'): (20.748915535247527, 4.063019277779704, 4.063019277779704),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'H3'): (17.990788707740894, 3.4088476471984093, 3.4088476471984093),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'H4'): (17.896053645262118, 3.4030331271123258, 3.4030331271123258),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'core_recovery_01'): (23.934995521130645, 4.833583210677517, 4.833583210677517),
    ('D4.4', 'c2-d4hide/scale/runs/d44-hold-v2', 'core_recovery_02'): (27.08998163019691, 5.683549315365569, 5.683549315365569),
    ('D4.4', 'c2-d4e/D4.4-run1', 'core_left_01'): (84.9066822933585, 47.65860425736157, 47.65860425736157),
    ('D4.4', 'c2-d4db/D4.4-eval-1', 'core_left_01'): (85.04306773233327, 47.91594644493097, 47.91594644493097),
    ('D4.4', 'c2-d4db/D4.4-real-1-eval', 'core_left_01'): (50.646986198001656, 14.199440252573009, 14.199440252573009),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v1', 'core_regular_01'): (1.5283801913966693, 4.648251724910603, 4.648251724910603),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'core_regular_02'): (1.6044992493192312, 4.871797864338695, 4.871797864338695),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'core_regular_03'): (1.5799433940868588, 4.799907096594483, 4.799907096594483),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'core_regular_04'): (1.4811251828320888, 4.508930670463995, 4.508930670463995),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'core_regular_05'): (1.4641756722807302, 4.458955425018404, 4.458955425018404),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'core_regular_06'): (1.5212298838189091, 4.627149835468641, 4.627149835468641),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'heldout_01'): (1.4973622721175817, 4.556837868477487, 4.556837868477487),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'heldout_04'): (1.4526700297713588, 4.424979931997255, 4.424979931997255),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'heldout_07'): (1.6230569418146912, 4.926544620442755, 4.926544620442755),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'heldout_08'): (1.6076924233927978, 4.881470191238302, 4.881470191238302),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'heldout_10'): (1.7376657730043368, 5.26163300752723, 5.26163300752723),
    ('D4.5', 'c2-d4hide/scale/runs/d45-hold-v2', 'heldout_11'): (1.7918841266777874, 5.4200421272598245, 5.4200421272598245),
    ('D4.5', 'c2-d4e/D4.5-run1', 'core_regular_01'): (2.252902119862728, 6.750394387016209, 6.750394387016209),
    ('D4.5', 'c2-d4db/D4.5-eval-1', 'core_regular_01'): (2.252902119862728, 6.750394387016209, 6.750394387016209),
    ('D4.5', 'c2-d4db/D4.5-real-1-eval', 'core_regular_01'): (1.415664033484541, 4.315559275318506, 4.315559275318506),
}
PINNED_MEANS = {      # (task, set) -> (cases, old, formula, final scale) case means
    ('D4.1', 'hold_still'): (12, 10.16309177048952, 47.28170228191781, 5.80729049508193),
    ('D4.1', 'old_harness_accepted'): (1, 39.79969270575131, 84.80707431135595, 26.368655238977205),
    ('D4.1', 'c2-d41e/run-1 (old accepted, new harness)'): (1, 39.79969270575131, 84.80707431135595, 26.368655238977205),
    ('D4.1', 'c2-d4da/d41-eval-1 (old accepted, STATUS baseline 39.80)'): (1, 39.79969270575131, 84.80707431135595, 26.368655238977205),
    ('D4.1', 'c2-d4da/d41-real-1-eval (real run, STATUS 11.63)'): (1, 11.632122060419945, 52.69751619877992, 6.64794660119637),
    ('D4.1', 'dryrun 1800 D4.1 (old accepted, 12 cases)'): (12, 30.63931257581466, 76.65566798014179, 19.662576502819746),
    ('D4.2', 'hold_still'): (12, 18.2279905846218, 7.5861447012457885, 7.5861447012457885),
    ('D4.2', 'old_harness_accepted'): (1, 0.8406308985828297, 0.9966782448259619, 0.9966782448259619),
    ('D4.2', 'c2-d4e/D4.2-run1 (old accepted)'): (1, 0.8406308985828297, 0.9966782448259619, 0.9966782448259619),
    ('D4.2', 'c2-d4da/d42-eval-1 (old accepted, STATUS 0.84)'): (1, 0.8406308985828297, 0.9966782448259619, 0.9966782448259619),
    ('D4.2', 'c2-d4da/d42-real-1-eval (real run, STATUS 0.87)'): (1, 0.8685713051607014, 1.0297514010770865, 1.0297514010770865),
    ('D4.3', 'hold_still'): (12, 18.020021555073434, 11.936258116871372, 11.936258116871372),
    ('D4.3', 'old_harness_accepted'): (1, 30.86420181906042, 21.47557811577964, 21.47557811577964),
    ('D4.3', 'c2-d4e/D4.3-run1 (old accepted)'): (1, 30.86420181906042, 21.47557811577964, 21.47557811577964),
    ('D4.3', 'c2-d4da/d43-eval-1 (old accepted, STATUS 30.86)'): (1, 30.86420181906042, 21.47557811577964, 21.47557811577964),
    ('D4.3', 'c2-d4da/d43-real-1-eval (real run, STATUS 16.15)'): (1, 16.15287168312763, 10.477234762608942, 10.477234762608942),
    ('D4.4', 'hold_still'): (12, 25.35061797072662, 5.243110513531732, 5.243110513531732),
    ('D4.4', 'old_harness_accepted'): (1, 84.84459639509599, 47.56109496101498, 47.56109496101498),
    ('D4.4', 'c2-d4e/D4.4-run1 (old accepted)'): (1, 84.9066822933585, 47.65860425736157, 47.65860425736157),
    ('D4.4', 'c2-d4db/D4.4-eval-1 (old accepted, STATUS 84.84 old)'): (1, 85.04306773233327, 47.91594644493097, 47.91594644493097),
    ('D4.4', 'c2-d4db/D4.4-real-1-eval (real run, STATUS 50.65)'): (1, 50.646986198001656, 14.199440252573009, 14.199440252573009),
    ('D4.5', 'hold_still'): (12, 1.5741404283760867, 4.7822083636448065, 4.7822083636448065),
    ('D4.5', 'old_harness_accepted'): (1, 2.252902119862728, 6.750394387016209, 6.750394387016209),
    ('D4.5', 'c2-d4e/D4.5-run1 (old accepted)'): (1, 2.252902119862728, 6.750394387016209, 6.750394387016209),
    ('D4.5', 'c2-d4db/D4.5-eval-1 (old accepted, STATUS 2.25)'): (1, 2.252902119862728, 6.750394387016209, 6.750394387016209),
    ('D4.5', 'c2-d4db/D4.5-real-1-eval (real run, STATUS 1.42)'): (1, 1.415664033484541, 4.315559275318506, 4.315559275318506),
}
# END D4 PINNED
GROUPS = {'D4.1': ['material_points'], 'D4.2': ['mount_points', 'pressure'], 'D4.3': ['material_points'],
          'D4.4': ['volume_regions'], 'D4.5': ['bodies']}
RULED = {'D4.1': {'material_points': 'hold'}, 'D4.2': {'mount_points': 'pixel', 'pressure': 'hold'},
         'D4.3': {'material_points': 'pixel'}, 'D4.4': {'volume_regions': 'hold'}, 'D4.5': {'bodies': 'hold'}}


def _report(rel: str, case: str) -> dict | None:
    f = AP / rel / 'cases' / case / 'report.json'
    return json.loads(f.read_text()) if f.is_file() else None


# --------------------------------------------------------------------------- the final scale table
def test_d4_table_entries_and_version():
    assert set(GROUPS) <= set(cs.TABLE) and all(cs.applies(t) for t in D4)
    assert cs.D4_TABLE_VERSION == PINNED_TABLE_VERSION and cs.D5_TABLE_VERSION.endswith('-r3')      # D6 bumped
    assert cs.TABLE_VERSION.startswith(PINNED_TABLE_VERSION)                                       # TABLE_VERSION
    for t in D4:
        assert list(cs.TABLE[t]['groups']) == GROUPS[t]
        assert cs.TABLE[t]['p_mm'] == PINNED_P[t]
        for g, (old, m, formula) in PINNED[t].items():
            e = cs.TABLE[t]['groups'][g]
            assert (e['old_scale'], e['m'], e['scale_measured']) == (old, m, formula), (t, g)


def test_d4_scales_follow_the_rulings():
    for t in D4:
        for g, how in RULED[t].items():
            e, s = cs.TABLE[t]['groups'][g], cs.group_scale(t, g)
            five = 0.05 * e['m']
            assert s['five_percent_m'] == five
            if how == 'hold':
                assert s['scale'] == five
            else:
                assert s['scale'] == 3 * cs.TABLE[t]['p_mm'] * e['pixel_to_unit'] > five
            if g != 'material_points' or t != 'D4.1':        # everything but the exception equals the measure table
                assert math.isclose(s['scale'], e['scale_measured'], rel_tol=1e-12), (t, g)
    # no pixel equivalent: D4.2 pressure, D4.4 volume
    assert {(t, g) for t in D4 for g, e in cs.TABLE[t]['groups'].items() if not e['pixel']} == \
        {('D4.2', 'pressure'), ('D4.4', 'volume_regions')}
    # D4.5: 3p converted into pose units as a pure 5 mm position error
    e = cs.TABLE['D4.5']['groups']['bodies']
    assert e['pixel_to_unit'] == 0.2 and e['unit'] == 'pose_units'
    assert cs.group_scale('D4.5', 'bodies')['three_p'] == 3 * cs.TABLE['D4.5']['p_mm'] / 5
    # D4.3 report unit is m
    assert cs.TABLE['D4.3']['groups']['material_points']['to_report'] == 0.001


def test_d41_named_exception(monkeypatch):
    e = cs.TABLE['D4.1']['groups']['material_points']
    s = cs.group_scale('D4.1', 'material_points')
    assert e['pixel'] is True and e['use_pixel_term'] is False            # has a pixel equivalent, not used
    assert e['pixel_exception']['decided'] == '2026-11-12' and '3.8 pixels' in e['pixel_exception']['reason']
    assert s['pixel_term_used'] is False and s['scale'] == 0.05 * e['m'] < s['three_p'] == 3 * cs.TABLE['D4.1']['p_mm']
    assert math.isclose(s['scale'], 0.5407555, rel_tol=1e-6)
    # the formula without the exception would give the measured 3p value
    assert math.isclose(e['scale_measured'], s['three_p'], rel_tol=1e-12)
    # the exception is data, not code: removing the flag restores the formula
    table = copy.deepcopy(cs.TABLE)
    del table['D4.1']['groups']['material_points']['use_pixel_term']
    monkeypatch.setattr(cs, 'TABLE', table)
    assert cs.group_scale('D4.1', 'material_points')['scale'] == s['three_p']


def test_d5_entries_untouched():
    for t in ('D5.1', 'D5.2', 'D5.3', 'D5.4', 'D5.5'):
        for g, e in cs.TABLE[t]['groups'].items():
            assert 'use_pixel_term' not in e and e.get('pixel_to_unit', 1.0) == 1.0
            assert math.isclose(cs.group_scale(t, g)['scale'], e['scale_measured'], rel_tol=1e-12)


# --------------------------------------------------------------------------- stored reports
@pytest.mark.parametrize('key', sorted(PINNED_CASES))
def test_pinned_cases_old_formula_ruling(key, monkeypatch):
    task, rel, case = key
    r = _report(rel, case)
    if r is None:
        pytest.skip(f'{rel}/{case} not on this host')
    old, formula, ruling = PINNED_CASES[key]
    out = cs.rescale_report(task, r)
    assert out['max_abs_diff'] is not None and out['max_abs_diff'] <= cs.TOLERANCE
    assert math.isclose(out['old']['score_tail_25'], old, abs_tol=1e-9)
    assert math.isclose(out['new']['score_tail_25'], ruling, abs_tol=1e-9), key
    row = cs.report_row(task, r)
    assert out['old'] == {k: row[k] for k in TAILS}
    assert sum(g['units'] for g in out['groups'].values()) == row['unit_count']
    if task == 'D4.1':          # the table formula without the exception (3p) gives the measure order's value
        table = copy.deepcopy(cs.TABLE)
        del table['D4.1']['groups']['material_points']['use_pixel_term']
        monkeypatch.setattr(cs, 'TABLE', table)
        assert math.isclose(cs.rescale_report(task, r)['new']['score_tail_25'], formula, abs_tol=1e-9)
    else:
        assert formula == ruling


@pytest.mark.parametrize('task', D4)
def test_hold_still_total(task):
    """12 hold-still cases (v1: the validation case, v2: the other 11) through rescale_evaluation's aggregation."""
    v1, v2 = AP / HOLD[task].replace('-v2', '-v1'), AP / HOLD[task]
    if not ((v1 / 'run.json').is_file() and (v2 / 'run.json').is_file()):
        pytest.skip('hold-still runs not on this host')
    n, old, formula, ruling = PINNED_MEANS[(task, 'hold_still')]
    assert n == 12
    per = {}
    for d in (v1, v2):
        for c in json.loads((d / 'run.json').read_text())['cases']:
            per[c] = cs.rescale_report(task, json.loads((d / 'cases' / c / 'report.json').read_text()))
    assert len(per) == 12
    assert math.isclose(np.mean([o['old']['score_tail_25'] for o in per.values()]), old, abs_tol=1e-9)
    assert math.isclose(np.mean([o['new']['score_tail_25'] for o in per.values()]), ruling, abs_tol=1e-9)


def _merged_hold_eval(task, tmp_path) -> tuple[Path, list]:
    v1, v2 = AP / HOLD[task].replace('-v2', '-v1'), AP / HOLD[task]
    if not ((v1 / 'run.json').is_file() and (v2 / 'run.json').is_file()):
        pytest.skip('hold-still runs not on this host')
    ev = tmp_path / 'eval'
    cases = []
    for d in (v1, v2):
        for c in json.loads((d / 'run.json').read_text())['cases']:
            (ev / 'cases' / c).mkdir(parents=True)
            shutil.copyfile(d / 'cases' / c / 'report.json', ev / 'cases' / c / 'report.json')
            cases.append(c)
    (ev / 'run.json').write_text(json.dumps({'cases': cases, 'results': {c: {'ok': True} for c in cases}}))
    return ev, cases


def test_d4_rescale_evaluation_and_official_note(tmp_path):
    ev, cases = _merged_hold_eval('D4.1', tmp_path)
    corpus = cs.task_corpus('D4.1')
    cases = [c for c in corpus['cases'] if c in cases]
    n, old, formula, ruling = PINNED_MEANS[('D4.1', 'hold_still')]
    out = cs.rescale_evaluation('D4.1', ev, cases, stored_total=None, corpus=corpus)
    assert math.isclose(out['total']['old'], old, abs_tol=1e-9)        # 6+6 partition: mean of group means = mean
    assert math.isclose(out['total']['new'], ruling, abs_tol=1e-9)
    assert out['scales']['material_points']['pixel_term_used'] is False
    assert 'pixel_exception' in out['scales']['material_points']
    res = co.rescaled_outcome('D4.1', ev, cases, {'status': 'scored', 'score': out['total']['old'], 'note': '12/12'})
    assert res['status'] == 'scored' and math.isclose(res['score'], ruling, abs_tol=1e-9)
    assert cs.TABLE_VERSION in res['note'] and repr(out['total']['old']) in res['note']
    bad = co.rescaled_outcome('D4.1', ev, cases, {'status': 'scored', 'score': out['total']['old'] + 1e-6,
                                                  'note': 'n'})
    assert bad['status'] == 'infra_error' and 'exactness check failed' in bad['note']


@pytest.mark.parametrize('task', D4)
def test_d4_layout_checks_refuse_tampering(task):
    rel = HOLD[task]
    files = sorted((AP / rel).glob('cases/*/report.json'))
    if not files:
        pytest.skip('hold-still reports not on this host')
    r = json.loads(files[0].read_text())
    row = cs.report_row(task, r)
    bad = dict(row, score_tail_25=row['score_tail_25'] + 1e-6)
    with pytest.raises(cs.RescaleMismatch, match='score_tail_25'):
        cs.rescale_report(task, bad)
    k = len(row['raw_unit_errors']) - 1
    bad = dict(row, raw_unit_errors=row['raw_unit_errors'][:k], unit_weights=[1 / k] * k,
               unit_scales=row['unit_scales'][:k], unit_names=(row.get('unit_names') or [None] * (k + 1))[:k])
    with pytest.raises(cs.RescaleError):
        cs.rescale_report(task, bad)
    two = dict(r)
    key = 'results' if task == 'D4.4' else 'cases'
    two[key] = [row, row]
    with pytest.raises(cs.RescaleError, match='exactly one case row'):
        cs.rescale_report(task, two)


# --------------------------------------------------------------------------- texts the agent reads (separate commit)
OVERRIDES = Path(cs.__file__).resolve().parent / 'overrides'
SCALE_TEXTS = {      # task -> {file: (fragment carrying the new value, count)}; JSON "scales" arrays checked below
    'D4.1': lambda f, s: {n: ('e_mm/' + f(s['material_points']) + ')', c) for n, c in
                          (('EVALUATION.md', 1), ('TAIL_METRIC.md', 1), ('TASK.md', 1), ('contract.json', 2),
                           ('tail_metric.json', 1))} | {'TASK_DETAILS.md': (f'τ = {f(s["material_points"])} mm', 2),
                                                        'evaluation.json': (f'error_mm / {f(s["material_points"])})', 1)},
    'D4.2': lambda f, s: {n: (f'Scales: {f(s["mount_points"])} mm (mount points) and {f(s["pressure"])} kPa '
                              '(pressures)', c) for n, c in (('TAIL_METRIC.md', 1), ('TASK.md', 1),
                                                             ('TASK_DETAILS.md', 1), ('contract.json', 2),
                                                             ('tail_metric.json', 1))},
    'D4.3': lambda f, s: {n: (f'e_m/{f(s["material_points"] / 1000)}', c) for n, c in
                          (('TAIL_METRIC.md', 1), ('TASK.md', 1), ('TASK_DETAILS.md', 1), ('budget.json', 1),
                           ('contract.json', 2), ('tail_metric.json', 1))},
    'D4.4': lambda f, s: {n: (f'E_band/{f(s["volume_regions"])}', c) for n, c in
                          (('TAIL_METRIC.md', 1), ('TASK.md', 1), ('TASK_DETAILS.md', 1), ('budget.json', 1),
                           ('contract.json', 2), ('tail_metric.json', 1))},
    'D4.5': lambda f, s: {n: (f'body score=100/(1+e/{f(s["bodies"])})', c) for n, c in
                          (('METRIC_SPEC.md', 1), ('TAIL_METRIC.md', 1), ('TASK.md', 1), ('contract.json', 2),
                           ('tail_metric.json', 1))},
}
OLD_FRAGMENTS = {'D4.1': ('e_mm/1)', 'τ = 1 mm', 'error_mm / 1.0)'), 'D4.2': ('Scales: 5 mm and 5 kPa',),
                 'D4.3': ('e_m/0.02',), 'D4.4': ('E_band/0.10',), 'D4.5': ('body score=100/(1+e)',)}


@pytest.mark.parametrize('task', D4)
def test_override_texts_state_the_table(task):
    from caesrbench.agentpod.tasks import d4_dev_a, d4_dev_b
    delivered = {**d4_dev_a.OVERRIDE_FILES, **d4_dev_b.OVERRIDE_FILES}[task]
    s = cs.scales(task)
    for name, (frag, count) in SCALE_TEXTS[task](cs.fmt, s).items():
        text = (OVERRIDES / task / name).read_text()
        assert text.count(frag) == count, (task, name, frag)
        assert not any(o in text for o in OLD_FRAGMENTS[task]), (task, name)
        assert name in delivered, (task, name)
    to_report = {g: e['to_report'] for g, e in cs.TABLE[task]['groups'].items()}
    want = ([s['mount_points']] * 6 + [s['pressure']] * 3 if task == 'D4.2'
            else [v * to_report[g] for g, v in s.items()])
    for name in ('contract.json', 'tail_metric.json'):
        data = json.loads((OVERRIDES / task / name).read_text())
        tm = data['tail_metric'] if name == 'contract.json' else data
        assert tm['observable_policy']['scales'] == want, (task, name)
    if task == 'D4.1':
        assert json.loads((OVERRIDES / 'D4.1/evaluation.json').read_text())['tau_mm'] == s['material_points']
    if task in ('D4.3', 'D4.4'):
        b = json.loads((OVERRIDES / task / 'budget.json').read_text())
        key = 'tau_m' if task == 'D4.3' else 'tau'
        vals = [v for v in json.dumps(b).split(f'"{key}": ')[1:]]
        assert len(vals) == 1 and float(vals[0].split(',')[0].split('}')[0]) == want[0]


def test_d4_one_case_evaluation_is_rescaled_per_case_without_total(tmp_path):
    """A partial (one-case) D4 evaluation: each case is rescaled and checked at its own scales; the corpus total stays
    None and the evaluation's partial mean is not compared. c2_official never rescales
    such a run: it is submitted_eval_pending, and rescaled_outcome passes every non-scored outcome through."""
    ev, cases = _merged_hold_eval('D4.1', tmp_path)
    one = cases[:1]
    rep = json.loads((ev / 'cases' / one[0] / 'report.json').read_text())
    partial_mean = cs.report_row('D4.1', rep)['score_percent']
    out = cs.rescale_evaluation('D4.1', ev, one, stored_total=partial_mean)
    assert out['total']['old'] is None and out['total']['new'] is None and out['total']['stored_old'] == partial_mean
    assert set(out['cases']) == set(one) and out['max_abs_diff'] <= cs.TOLERANCE
    single = cs.rescale_report('D4.1', rep)
    assert out['cases'][one[0]]['new'] == single['new'] and single['new']['score_tail_25'] != partial_mean
    pending = {'status': 'submitted_eval_pending', 'score': None, 'note': 'partial: 1/12 cases'}
    assert co.rescaled_outcome('D4.1', ev, one, dict(pending)) == pending and not (ev / cs.RESULT_FILE).exists()
    with pytest.raises(cs.RescaleMismatch):                       # the per-case check still applies
        bad = dict(cs.report_row('D4.1', rep), score_tail_25=cs.report_row('D4.1', rep)['score_tail_25'] + 1e-6)
        cs.rescale_report('D4.1', bad)
