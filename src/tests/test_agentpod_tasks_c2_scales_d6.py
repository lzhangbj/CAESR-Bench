"""Model-free tests of the D6 per-group metric scales.

D6.1, D6.2, D6.3, D6.5: scale max(3 x p, 0.05 x m) with m = the memoryless baseline's error (no pixel equivalent:
0.05 x m alone; D6.1: m over the 9 valid baseline cases). D6.4: NAMED EXCEPTION, 0.05 x m per group.
No task is pending; the pending mechanism is tested with a synthetic (monkeypatched) entry.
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
D6 = ('D6.1', 'D6.2', 'D6.3', 'D6.5')
TAILS = [f'score_tail_{t}' for t in cs.TAILS]
MEASURED = AP / 'c2-d4hide/d6scale/scales.json'
MEASURED_D62 = AP / 'c2-d62cases/scales-d62-v2.json'
MEASURED_D61 = AP / 'c2-d61base/scales-d61.json'
MEASURED_D65 = AP / 'c2-d65cases/scales-d65-v3.json'      # D6.5 v3 cases (default)
MEASURED_D65_V2 = AP / 'c2-d65cases/scales-d65-v2.json'   # values kept for stored v2 evaluations

# Pinned numbers, written by c2-scale-d6's load_d6_scales.py from the two measured files and the stored judge
# reports (regenerate, do not edit by hand). Table unit: mm or deg.
# BEGIN D6 PINNED
PINNED_TABLE_VERSION = 'c2-scales-2026-11-12-d5r3-d4r1-d6r5'
PINNED_P = {'D6.1': 2.6597716918260423, 'D6.2': 0.3750000149011612, 'D6.3': 27.139955357142863, 'D6.4': 18.333333730697632, 'D6.5': 1.2341971198717754}
PINNED = {      # task -> group -> (old scale, m memoryless, m hold-still, measured scale) in table units
    'D6.1': {'points': (5.0, 93.76804302635794, 800.8301358020759, 7.979315075478127)},
    'D6.2': {'surface': (2.0, 13.818950049370534, 20.714804426318597, 1.1250000447034836)},
    'D6.3': {'path': (120.0, 4658.1041917401935, 6384.716302575182, 232.9052095870097), 'heading': (0.6, 24.25032903354371, 51.052638706423714, 1.2125164516771856)},
    'D6.5': {'mesh_nodes': (8.0, 271.0588259457323, 285.4622097252865, 13.552941297286615)},
}
PINNED_PENDING_OLD = {}
# (task, evaluation dir relative to .cache/harbor/agentpod, case) -> (old, new) tail-25 score, recomputed
# by load_d6_scales.py with c2_common.metric.summarize at the MEASURED scales (independent of
# c2_scales group recovery)
PINNED_CASES = {
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c01'): (11.820690295040592, 7.015271178647426),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c02'): (56.96172494554427, 42.89904907003414),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c03'): (16.526004214056165, 10.037511663976694),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c04'): (18.31144386579912, 11.217936250364179),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c05'): (62.52248159420013, 48.63465834099234),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c06'): (7.649399622960734, 4.453581511303129),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c07'): (15.222981794359427, 9.178366866360873),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c08'): (12.07925183970794, 7.177403995219903),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c09'): (8.507538686069662, 4.97232342202417),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c10'): (8.019127209462368, 4.678206145117358),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c11'): (14.996911976060915, 9.03416607896268),
    ('D6.2', 'c2-d62cases/runs/memoryless', 'c12'): (8.600608982744667, 5.028779945029431),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c01'): (9.349974384897347, 5.486288354698563),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c02'): (38.72964359974999, 26.34304615518036),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c03'): (12.33493193489897, 7.34473747930883),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c04'): (13.383825827713938, 8.008148945035723),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c05'): (41.891725178314275, 28.971468129730837),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c06'): (5.38299340479059, 3.1019933985727555),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c07'): (7.404897326750901, 4.306186822829824),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c08'): (9.482446233301907, 5.56739689439655),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c09'): (6.76512166443158, 3.922804286720264),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c10'): (5.597152617370448, 3.2290442825493946),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c11'): (7.451584931692925, 4.3340494976344335),
    ('D6.2', 'c2-d62cases/runs/hold/eval', 'c12'): (6.908596969247544, 4.008459170289575),
    ('D6.2', 'c2-d62/real-1-eval', 'test_H1_a'): (14.765809634771916, 8.883875427789555),
    ('D6.2', 'c2-d62/eval-1', 'test_H1_a'): (14.414901099834381, 8.657411543508543),
    ('D6.3', 'c2-d6a/d63-real-1-eval', 'T01'): (95.36090326668979, 97.55480345331904),
    ('D6.3', 'c2-d6a/d63-eval-1', 'T01'): (73.54017547793215, 84.36108868903241),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v1', 'T01'): (95.22393637851803, 97.48089921752764),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'T02'): (4.0947926077563235, 7.652654313066627),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'T03'): (1.4145272823599444, 2.817871605554169),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'T04'): (1.396230679201917, 2.781935269504129),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'T05'): (1.4486836794656972, 2.773907201946619),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'T06'): (0.8594505120845676, 1.6547069411280235),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'C01a'): (6.274027627000741, 11.498356382030908),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'C01b'): (5.989751488303673, 11.005160582377462),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'C02a'): (1.3626835309909822, 2.7160109624860396),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'C02b'): (0.8672948500096365, 1.7373002878354065),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'C03a'): (4.110465113708207, 7.680853669467948),
    ('D6.3', 'c2-d4hide/d6scale/runs/base-d63-v2', 'C03b'): (3.9612166514955205, 7.411987287734689),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v1', 'T01'): (0.7729236432560798, 1.5497428497107084),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'T02'): (1.2987100713886914, 2.590171661186175),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'T03'): (1.5293579508207815, 3.0431085769018904),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'T04'): (1.5409736056612195, 3.065863386756804),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'T05'): (1.15793447029468, 2.3126862952524347),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'T06'): (0.8068332027612376, 1.617177439455144),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'C01a'): (1.403341397001533, 2.7959029940038986),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'C01b'): (1.4004726371407334, 2.7902680724999787),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'C02a'): (1.3549090481750485, 2.7007267826849084),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'C02b'): (0.7827428350493798, 1.5692746493475387),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'C03a'): (1.4115293136270874, 2.8119842053648263),
    ('D6.3', 'c2-d4hide/d6scale/runs/hold-d63-v2', 'C03b'): (1.4080194742695227, 2.805091144061761),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'N1'): (4.2852329481213784, 7.0458863165498595),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'N2'): (3.6012959934486632, 5.946752583076422),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'N3'): (4.3763924676108985, 7.1865004877780345),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'N4'): (4.195051527893471, 6.897302706791255),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'N5'): (4.136449664235186, 6.8060002583447545),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'N6'): (3.3169247804684727, 5.490113438033934),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'C1'): (4.254571358802888, 6.993246324227131),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'C2'): (3.582884686133241, 5.917589674139286),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'C3'): (1.8041803042317528, 3.0184855118340064),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'C4'): (1.874437981469906, 3.1345502058847456),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'C5'): (2.003317142653983, 3.3471312436580924),
    ('D6.5', 'c2-d65cases/v3/merged/m-starter', 'C6'): (2.0904489195131326, 3.4906394001432917),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'N1'): (4.063278492893785, 6.690902266722942),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'N2'): (3.4370808766295307, 5.682013900545086),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'N3'): (4.159439208637181, 6.840451511485503),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'N4'): (3.9762487101829027, 6.54745513819813),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'N5'): (3.9222431766635184, 6.46299942010198),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'N6'): (3.0619972744044435, 5.0771960842232815),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'C1'): (4.040734584459567, 6.651614246461751),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'C2'): (3.42847401610448, 5.668615150539161),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'C3'): (1.7223271316327016, 2.883158573173618),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'C4'): (1.7857234591273703, 2.988010023371886),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'C5'): (1.9236315236972616, 3.215738465998885),
    ('D6.5', 'c2-d65cases/v3/merged/hold', 'C6'): (2.001877558491611, 3.3447582239402256),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'N1'): (4.2852329481213784, 7.0458863165498595),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'N2'): (3.6038810748423944, 5.9509109862603635),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'N3'): (4.3763924676108985, 7.1865004877780345),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'N4'): (4.195051527893471, 6.897302706791255),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'N5'): (4.136449664235186, 6.8060002583447545),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'N6'): (3.3169247804684727, 5.490113438033934),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'C1'): (4.254571358802888, 6.993246324227131),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'C2'): (3.585420964707608, 5.921672252639786),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'C3'): (1.8041803042317528, 3.0184855118340064),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'C4'): (1.873462243444037, 3.132939367231223),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'C5'): (2.003317142653983, 3.3471312436580924),
    ('D6.5', 'c2-d65cases/runs/j1/m-starter/eval', 'C6'): (2.0895514167731157, 3.4891619435211454),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'N1'): (4.063278492893785, 6.690902266722942),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'N2'): (3.4394230559437915, 5.68579019336678),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'N3'): (4.159439208637181, 6.840451511485503),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'N4'): (3.9762487101829027, 6.54745513819813),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'N5'): (3.9222431766635184, 6.46299942010198),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'N6'): (3.0619972744044435, 5.0771960842232815),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'C1'): (4.040734584459567, 6.651614246461751),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'C2'): (3.4307900807130305, 5.672351194673151),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'C3'): (1.7223271316327016, 2.883158573173618),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'C4'): (1.7848444079905077, 2.9865570664290235),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'C5'): (1.9236315236972616, 3.215738465998885),
    ('D6.5', 'c2-d65cases/runs/j2/hold-v2/eval', 'C6'): (2.0010576184618802, 3.343406918014309),
    ('D6.5', 'c2-d65/real-1-eval3', 'N1'): (11.940651669708892, 18.66409038377438),
    ('D6.5', 'c2-d65/eval-1', 'N1'): (16.781180988830425, 25.446225039434186),
    ('D6.5', 'c2-d65/eval-4-c3', 'C3'): (6.790365068776694, 10.980422036351275),
    ('D6.5', 'c2-d65/regress-1', 'N1'): (16.781180988830425, 25.446225039434186),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'N1'): (4.739867478238763, 7.76937985417411),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'N2'): (3.964644539177682, 6.530421848500531),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'N3'): (4.845743346143188, 7.931823540375695),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'N4'): (4.695571879229515, 7.693599201295083),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'N5'): (4.614489050728401, 7.567769701525381),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'N6'): (3.959508077452017, 6.524888023126678),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'C1'): (4.717436128328446, 7.729807875499144),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'C2'): (3.905837912600685, 6.4366896645416825),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'C3'): (2.1494064047458314, 3.5876193456718877),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'C4'): (2.2327232494633864, 3.724565101885342),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'C5'): (2.345245878096996, 3.909322069854657),
    ('D6.5', 'c2-d4hide/d6scale/runs/base-d65-v1', 'C6'): (2.4449729153552906, 4.072775504753831),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v1', 'N1'): (4.063278492893785, 6.690902266722942),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'N2'): (3.4394230559437915, 5.68579019336678),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'N3'): (4.159439208637181, 6.840451511485503),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'N4'): (3.9762487101829027, 6.54745513819813),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'N5'): (3.9222431766635184, 6.46299942010198),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'N6'): (3.0619972744044435, 5.0771960842232815),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'C1'): (4.043416920606572, 6.655997072115826),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'C2'): (3.428782414525574, 5.669055158992185),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v3', 'C3'): (1.7270267980817642, 2.89094588337334),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v3', 'C4'): (1.7803814735982244, 2.979168423809835),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v3', 'C5'): (1.9289472458022403, 3.2245163564817347),
    ('D6.5', 'c2-d4hide/d6scale/runs/hold-d65-v3', 'C6'): (1.9954952125701395, 3.3342343458128605),
    ('D6.1', 'c2-d61base/runs/base-d61-v1', 'challenge_01'): (3.8255558029864067, 5.967915132715289),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'challenge_04'): (0.0, 0.0),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'challenge_05'): (0.0, 0.0),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'challenge_07'): (2.9072370026368635, 4.559417421763477),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_01'): (11.799092757150913, 17.265446816092812),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_03'): (9.219994730071715, 13.66064747220442),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_04'): (6.828865590571748, 10.294806072402679),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_06'): (6.9390409131037885, 10.404786321517856),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_07'): (7.321449433325122, 11.156657700381428),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_08'): (8.523202837314988, 12.866865013318405),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_10'): (0.0, 0.0),
    ('D6.1', 'c2-d61base/runs/base-d61-v2', 'test_11'): (7.362573019570178, 11.248288587864842),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v1', 'challenge_01'): (1.8319997040998743, 2.8877620718100947),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'challenge_04'): (0.6553083130801486, 1.0403192948622884),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'challenge_05'): (0.6487188005823833, 1.0300061834486156),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'challenge_07'): (1.5453412791191277, 2.4423395375971197),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_01'): (6.296302853218778, 8.999786112440944),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_03'): (5.482665911684686, 7.851636077056929),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_04'): (0.8770542079106249, 1.3871962891861054),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_06'): (1.0062708309320891, 1.5900033984313),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_07'): (0.375741453050793, 0.5982868994749672),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_08'): (0.4299968007744864, 0.6844554064580554),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_10'): (0.3572636899131066, 0.5689307711319186),
    ('D6.1', 'c2-d4hide/d6scale/runs/hold-d61-v2', 'test_11'): (0.8201414236255058, 1.3004247769841129),
    ('D6.1', 'c2-d6a/d61-real-1-eval', 'challenge_01'): (2.9068511259834677, 4.559615284531282),
    ('D6.1', 'c2-d6a/d61-eval-2', 'challenge_01'): (4.820705957518085, 7.471647781233473),
}
PINNED_SETS = {'D6.2': {'memoryless': ['c2-d62cases/runs/memoryless'], 'hold_still': ['c2-d62cases/runs/hold/eval'], 'v1 real run (history)': ['c2-d62/real-1-eval'], 'v1 old submission (history)': ['c2-d62/eval-1']}, 'D6.3': {'real run': ['c2-d6a/d63-real-1-eval'], 'old submission': ['c2-d6a/d63-eval-1'], 'memoryless': ['c2-d4hide/d6scale/runs/base-d63-v1', 'c2-d4hide/d6scale/runs/base-d63-v2'], 'hold_still': ['c2-d4hide/d6scale/runs/hold-d63-v1', 'c2-d4hide/d6scale/runs/hold-d63-v2']}, 'D6.5': {'v3 memoryless': ['c2-d65cases/v3/merged/m-starter'], 'v3 hold_still': ['c2-d65cases/v3/merged/hold'], 'v2 memoryless': ['c2-d65cases/runs/j1/m-starter/eval'], 'v2 hold_still': ['c2-d65cases/runs/j2/hold-v2/eval'], 'real run': ['c2-d65/real-1-eval3'], 'old submission N1': ['c2-d65/eval-1'], 'old submission C3': ['c2-d65/eval-4-c3'], 'old accepted N1 regression': ['c2-d65/regress-1'], 'memoryless': ['c2-d4hide/d6scale/runs/base-d65-v1'], 'hold_still': ['c2-d4hide/d6scale/runs/hold-d65-v1', 'c2-d4hide/d6scale/runs/hold-d65-v2', 'c2-d4hide/d6scale/runs/hold-d65-v3']}, 'D6.1': {'memoryless': ['c2-d61base/runs/base-d61-v1', 'c2-d61base/runs/base-d61-v2'], 'hold_still': ['c2-d4hide/d6scale/runs/hold-d61-v1', 'c2-d4hide/d6scale/runs/hold-d61-v2'], 'real run': ['c2-d6a/d61-real-1-eval'], 'old submission': ['c2-d6a/d61-eval-2']}, 'D6.4': {'memoryless': ['c2-d4hide/d6scale/runs/base-d64-v1', 'c2-d4hide/d6scale/runs/base-d64-v2'], 'hold_still': ['c2-d4hide/d6scale/runs/hold-d64-v1', 'c2-d4hide/d6scale/runs/hold-d64-v2'], 'real run 2': ['c2-d64/real-2-eval'], 'real run 1': ['c2-d64/real-1-eval'], 'old submission': ['c2-d64/eval-2'], 'dry run 12 cases': ['c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval']}}
PINNED_MEANS = {      # (task, set) -> (cases, old, new) case means
    ('D6.2', 'memoryless'): (12, 20.101513752167165, 13.693937872336027),
    ('D6.2', 'hold_still'): (12, 13.723574506096703, 8.718635284745593),
    ('D6.2', 'v1 real run (history)'): (1, 14.765809634771916, 8.883875427789555),
    ('D6.2', 'v1 old submission (history)'): (1, 14.414901099834381, 8.657411543508543),
    ('D6.3', 'real run'): (1, 95.36090326668979, 97.55480345331904),
    ('D6.3', 'old submission'): (1, 73.54017547793215, 84.36108868903241),
    ('D6.3', 'memoryless'): (12, 10.58358836674127, 13.100970310054974),
    ('D6.3', 'hold_still'): (12, 1.2389789707871661, 2.470999838102172),
    ('D6.5', 'v3 memoryless'): (12, 3.2934323145485807, 5.4395165125384),
    ('D6.5', 'v3 hold_still'): (12, 3.1269213344103624, 5.171076083730203),
    ('D6.5', 'v2 memoryless'): (12, 3.293702991148765, 5.4399459030724655),
    ('D6.5', 'v2 hold_still'): (12, 3.1271679388067137, 5.171468423237445),
    ('D6.5', 'real run'): (1, 11.940651669708892, 18.66409038377438),
    ('D6.5', 'old submission N1'): (1, 16.781180988830425, 25.446225039434186),
    ('D6.5', 'old submission C3'): (1, 6.790365068776694, 10.980422036351275),
    ('D6.5', 'old accepted N1 regression'): (1, 16.781180988830425, 25.446225039434186),
    ('D6.5', 'memoryless'): (12, 3.71795390496335, 6.123221810933669),
    ('D6.5', 'hold_still'): (12, 3.127223331992511, 5.171559321223699),
    ('D6.1', 'memoryless'): (12, 5.39391767389431, 8.118735878188433),
    ('D6.1', 'hold_still'): (12, 1.6939004389993002, 2.531762234906871),
    ('D6.1', 'real run'): (1, 2.9068511259834677, 4.559615284531282),
    ('D6.1', 'old submission'): (1, 4.820705957518085, 7.471647781233473),
}
PINNED_D64 = {      # group -> (old scale, m memoryless, m hold-still, 3p formula scale) in mm
    'columns': (20.0, 116.74918569266488, 72.07956935226208, 55.000001192092896),
    'beams': (20.0, 125.68139193912934, 75.0874614727782, 55.000001192092896),
    'floors': (20.0, 126.18290445411328, 76.06745528591078, 55.000001192092896),
}
# D6.4: (task, dir, case) -> (old, 3p formula, exception 0.05 x m) tail-25 score; same independent recomputation
PINNED_D64_CASES = {
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v1', 'N01_x'): (19.081473840619463, 39.335775493192, 6.830375429588278),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'N02_x'): (16.491706809625597, 35.19329786985756, 5.785534903351432),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'N03_y'): (17.28537217311723, 36.4772673544544, 6.066409286177501),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'N04_y'): (14.89509531111051, 32.487370654237225, 5.138525242813126),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'V01_stagger'): (13.063062924769657, 29.238984593236978, 4.471947427954798),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'N06_yx'): (12.527461219998695, 28.253915917080317, 4.253286980655487),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'H01_low'): (18.379325703749153, 38.23670995696955, 6.526709886865856),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'H02_high'): (12.281023451161463, 27.79805728447199, 4.17628669450923),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'C03_xy'): (12.820699181290731, 28.794177728382508, 4.3662139042122226),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'C04_yx'): (12.757429274109999, 28.678472512553984, 4.347996363301691),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'C05_sweep_low'): (11.921216614796023, 27.12346157642395, 4.041174423535125),
    ('D6.4', 'c2-d4hide/d6scale/runs/base-d64-v2', 'C01_sweep'): (10.33822509800353, 24.073648949830318, 3.463676008678852),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v1', 'N01_x'): (21.713917358250566, 43.26844304721561, 7.9317483696046915),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'N02_x'): (21.57141493131653, 43.06325641417065, 7.86154304109284),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'N03_y'): (23.424875261516682, 45.6650985060357, 8.610729624708306),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'N04_y'): (19.217946779276595, 39.53811733390905, 6.820735538641815),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'V01_stagger'): (21.88981234518483, 43.521693573526065, 7.963261163955),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'N06_yx'): (19.492420129417145, 39.96252878339251, 6.940730585743436),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'H01_low'): (23.307719973556203, 45.51791222946004, 8.583910884450706),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'H02_high'): (20.268816645643895, 41.142693944726915, 7.2492485685868315),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'C03_xy'): (19.66497895744476, 40.22552941774215, 7.00106571665434),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'C04_yx'): (21.272614181422483, 42.626177467577435, 7.690465158239825),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'C05_sweep_low'): (21.32135165564506, 42.69880560089982, 7.744833928608538),
    ('D6.4', 'c2-d4hide/d6scale/runs/hold-d64-v2', 'C01_sweep'): (21.08164615118214, 42.34852112167786, 7.638824706188265),
    ('D6.4', 'c2-d64/real-2-eval', 'N01_x'): (37.410063366957075, 62.17187252493873, 15.635404452153514),
    ('D6.4', 'c2-d64/real-1-eval', 'N01_x'): (34.15864460748243, 58.78396330409029, 13.810963022698925),
    ('D6.4', 'c2-d64/real-1-eval', 'N02_x'): (30.674460614816432, 54.88458369685449, 12.002019643790675),
    ('D6.4', 'c2-d64/real-1-eval', 'N03_y'): (33.00670946593325, 57.51242875835482, 13.200473332548055),
    ('D6.4', 'c2-d64/eval-2', 'N01_x'): (43.20341795616949, 67.64749846754165, 19.01638063571029),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'N01_x'): (43.20341795616949, 67.64749846754165, 19.01638063571029),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'N02_x'): (38.5924790810693, 63.34588092564686, 16.30825972855404),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'N03_y'): (43.84656533378302, 68.20468129700808, 19.422457437178007),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'N04_y'): (28.849112101869988, 52.712064623815365, 11.100629242663855),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'V01_stagger'): (41.08208701499848, 65.71215332519031, 17.66610022351376),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'N06_yx'): (32.72193673113871, 57.19989574450418, 12.982499516002434),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'H01_low'): (46.965613975122665, 70.88300675638116, 21.488229750356986),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'H02_high'): (32.04490568566304, 56.45538303621143, 12.663756362088218),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'C03_xy'): (31.335181592361018, 55.635485418169566, 12.287098424873985),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'C04_yx'): (38.380199260965185, 63.12917868556673, 16.052708149256006),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'C05_sweep_low'): (39.535183658321905, 64.24690893076139, 16.769296908956424),
    ('D6.4', 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval', 'C01_sweep'): (39.021402671815366, 63.75358788769534, 16.476482175186895),
}
PINNED_D64_MEANS = {      # (task, set) -> (cases, old, 3p formula, exception) case means
    ('D6.4', 'memoryless'): (12, 14.320174300196006, 31.3075949908909, 4.955678045970299),
    ('D6.4', 'hold_still'): (12, 21.185626197488073, 42.46489812002782, 7.669758107206217),
    ('D6.4', 'real run 2'): (1, 37.410063366957075, 62.17187252493873, 15.635404452153514),
    ('D6.4', 'real run 1'): (3, 32.61327156274404, 57.06032525309987, 13.004485333012552),
    ('D6.4', 'old submission'): (1, 43.20341795616949, 67.64749846754165, 19.01638063571029),
    ('D6.4', 'dry run 12 cases'): (12, 37.96484042193985, 62.410477091541, 16.019491546195074),
}
# END D6 PINNED
GROUPS = {'D6.1': ['points'], 'D6.2': ['surface'], 'D6.3': ['path', 'heading'], 'D6.5': ['mesh_nodes']}
BINDING = {('D6.1', 'points'): 'pixel', ('D6.2', 'surface'): 'pixel', ('D6.3', 'path'): 'hold', ('D6.3', 'heading'): 'hold only',
           ('D6.5', 'mesh_nodes'): 'hold'}


def _native(rel: str, case: str) -> dict | None:
    f = AP / rel / 'cases' / case / 'native.json'
    return json.loads(f.read_text()) if f.is_file() else None


# --------------------------------------------------------------------------- the table
def test_d6_table_entries_and_version():
    assert cs.TABLE_VERSION == PINNED_TABLE_VERSION
    assert cs.D4_TABLE_VERSION == 'c2-scales-2026-11-12-d5r3-d4r1' and cs.D5_TABLE_VERSION == 'c2-d5-scales-2026-11-12-r3'
    assert {'D6.1', 'D6.2', 'D6.3', 'D6.4', 'D6.5'} <= set(cs.TABLE)
    for t, p in PINNED_P.items():
        assert cs.TABLE[t]['p_mm'] == p, t
    for t in D6:
        assert cs.applies(t) and cs.pending(t) is None
        assert list(cs.TABLE[t]['groups']) == GROUPS[t]
        for g, (old, m, m_hold, scale) in PINNED[t].items():
            e = cs.TABLE[t]['groups'][g]
            assert (e['old_scale'], e['m'], e['m_hold_still'], e['scale_measured']) == (old, m, m_hold, scale), (t, g)
            assert math.isclose(cs.group_scale(t, g)['scale'], scale, rel_tol=1e-12), (t, g)


def test_d6_scales_follow_the_formula():
    for (t, g), how in BINDING.items():
        e, s = cs.TABLE[t]['groups'][g], cs.group_scale(t, g)
        five = 0.05 * e['m']
        assert s['five_percent_m'] == five
        if how == 'pixel':
            assert s['scale'] == 3 * cs.TABLE[t]['p_mm'] > five and s['pixel_term_used']
        elif how == 'hold':
            assert s['scale'] == five > s['three_p'] == 3 * cs.TABLE[t]['p_mm']
        else:
            assert s['scale'] == five and s['three_p'] is None and not e['pixel']
    # the measured numbers: D6.2 surface 1.125 mm (3p), D6.3 path 232.9 mm and heading 1.2125 deg, D6.5 11.73 mm
    assert math.isclose(cs.scales('D6.2')['surface'], 1.125, rel_tol=1e-7)
    assert math.isclose(cs.scales('D6.3')['path'], 232.9, rel_tol=1e-4)
    assert math.isclose(cs.scales('D6.3')['heading'], 1.2125, rel_tol=1e-4)
    assert math.isclose(cs.scales('D6.5')['mesh_nodes'], 13.55, rel_tol=1e-3)      # v2 cases
    # D6.1: m = 93.77 mm over the 9 valid baseline cases, 0.05 m = 4.69 mm < 3p = 7.98 mm (p 2.660 mm)
    e = cs.TABLE['D6.1']['groups']['points']
    assert round(e['m'], 2) == 93.77 and round(0.05 * e['m'], 2) == 4.69 and round(cs.scales('D6.1')['points'], 2) == 7.98
    assert 'use_pixel_term' not in e and 'pixel_exception' not in e                  # not a pixel exception
    n = e['m_note']
    assert n['valid_cases'] == 9 and n['invalid_cases'] == ['challenge_04', 'challenge_05', 'test_10']
    assert n['note'] == ('memoryless baseline = pure elasticity with the three given reversible coefficients, no internal '
                         'state; it diverged on 3 of the 12 cases (challenge_04, challenge_05, test_10), m is the mean '
                         'over the 9 valid cases')
    assert not [t for t in cs.TABLE if cs.pending(t)] and all(cs.applies(t) for t in cs.TABLE)
    assert cs.TABLE['D6.3']['groups']['path']['to_report'] == 0.001
    assert cs.TABLE['D6.3']['groups']['heading']['unit'] == 'deg'


def test_table_equals_the_measured_files():
    if not (MEASURED.is_file() and MEASURED_D62.is_file()):
        pytest.skip('measured files not on this host')
    s, d62 = json.loads(MEASURED.read_text()), json.loads(MEASURED_D62.read_text())
    g = d62['groups']['surface']
    e = cs.TABLE['D6.2']['groups']['surface']
    assert (cs.TABLE['D6.2']['p_mm'], e['old_scale'], e['m'], e['m_hold_still'], e['scale_measured']) == \
        (g['p_mm'], g['current_scale_mm'], g['m_memoryless_mm'], g['m_hold_still_mm'], g['scale_mm'])
    assert s['tasks']['D6.2']['groups']['surface']['m'] == 'deferred'      # the first file's D6.2 row is not used
    if MEASURED_D65.is_file():                                     # D6.5: m and scale from the v2 case set
        x = json.loads(MEASURED_D65.read_text())['groups']['mesh_nodes']
        e = cs.TABLE['D6.5']['groups']['mesh_nodes']
        assert cs.TABLE['D6.5']['p_mm'] == x['p_mm'] == s['tasks']['D6.5']['p']['p_mm']
        assert (e['m'], e['m_hold_still'], e['scale_measured']) == (x['m_memoryless_mm'], x['m_hold_still_mm'], x['scale_mm'])
        assert x['scale_mm'] == max(3 * x['p_mm'], 0.05 * x['m_memoryless_mm']) and e['old_scale'] == 8.0
    if MEASURED_D65_V2.is_file():                                  # stored v2 evaluations: the v2 values
        x = json.loads(MEASURED_D65_V2.read_text())['groups']['mesh_nodes']
        e = cs.group_entry('D6.5', 'mesh_nodes', 'v2')
        assert (e['m'], e['m_hold_still'], e['scale_measured']) == (x['m_memoryless_mm'], x['m_hold_still_mm'], x['scale_mm'])
        assert cs.scales('D6.5', 'v2')['mesh_nodes'] == x['scale_mm'] != cs.scales('D6.5')['mesh_nodes']
        assert cs.scales('D6.5', 'v1') == cs.scales('D6.5', 'v3') == cs.scales('D6.5')
    for t in ('D6.3',):
        assert cs.TABLE[t]['p_mm'] == s['tasks'][t]['p']['p_mm']
        for gname, x in s['tasks'][t]['groups'].items():
            e = cs.TABLE[t]['groups'][gname]
            assert (e['old_scale'], e['m'], e['m_hold_still'], e['scale_measured']) == \
                (x['old_scale'], x['m'], x['m_hold_still'], x['scale']), (t, gname)
            assert math.isclose(cs.group_scale(t, gname)['scale'] * e['to_report'], x['scale_in_report_units'],
                                rel_tol=1e-12)
    for gname, x in s['tasks']['D6.4']['groups'].items():          # D6.4: m memoryless, formula scale 3p recorded
        e = cs.TABLE['D6.4']['groups'][gname]
        assert (e['old_scale'], e['m'], e['m_hold_still'], e['scale_measured']) == \
            (x['old_scale'], x['m'], x['m_hold_still'], x['scale']), gname
        assert cs.group_scale('D6.4', gname)['scale'] == 0.05 * x['m']
    if MEASURED_D61.is_file():                                     # D6.1: only from scales-d61.json (9 valid cases)
        x = json.loads(MEASURED_D61.read_text())['tasks']['D6.1']['groups']['points']
        v = x['provisional_valid_cases_only']
        e = cs.TABLE['D6.1']['groups']['points']
        assert (e['old_scale'], e['m'], e['m_hold_still'], e['scale_measured']) == \
            (x['old_scale'], v['m'], x['m_hold_still'], v['scale'])
        assert math.isclose(v['m'], np.mean(list(x['m_per_case'].values())), rel_tol=1e-12) and v['cases'] == 9
    for t in ('D6.1', 'D6.4'):
        assert cs.TABLE[t]['p_mm'] == s['tasks'][t]['p']['p_mm']
        assert {k: e['old_scale'] for k, e in cs.TABLE[t]['groups'].items()} == \
            {k: x['old_scale'] for k, x in s['tasks'][t]['groups'].items()}


# --------------------------------------------------------------------------- the pending mechanism (synthetic entry)
@pytest.mark.parametrize('task', ['D6.1', 'D6.4'])
def test_pending_tasks_keep_the_frozen_scales(task, tmp_path, monkeypatch):
    """No task is pending at present; a synthetic pending entry (monkeypatched) keeps the mechanism tested."""
    assert cs.applies(task) and cs.pending(task) is None
    table = copy.deepcopy(cs.TABLE)
    table[task]['pending'] = {'since': '2026-11-12 14:16 UTC', 'by': 'test: not decided',
                              'reason': 'synthetic: no runnable memoryless baseline'}
    for e in table[task]['groups'].values():
        e['m'], e['scale_measured'] = cs.PENDING, None
    monkeypatch.setattr(cs, 'TABLE', table)
    entry = cs.TABLE[task]
    assert not cs.applies(task) and cs.pending(task) is entry['pending']
    with pytest.raises(cs.PendingScale, match='pending'):
        cs.scales(task)
    with pytest.raises(cs.RescaleError):
        cs.unit_kinds(task, {}, np.zeros(3), np.ones(3) / 3)
    res = {'status': 'scored', 'score': 37.41, 'note': '12/12 cases'}
    out = co.rescaled_outcome(task, tmp_path, [], dict(res))
    assert out['status'] == 'scored' and out['score'] == 37.41                       # frozen-scale score kept
    assert out['note'].startswith('12/12 cases; score at the frozen metric scales')
    assert 'pending' in out['note'] and cs.TABLE_VERSION in out['note'] and entry['pending']['reason'] in out['note']
    assert not (tmp_path / cs.RESULT_FILE).exists()
    for st in ('infra_error', 'error', 'submitted_eval_pending', 'invalid_submission'):
        r = {'status': st, 'score': None, 'note': 'n'}
        assert co.rescaled_outcome(task, tmp_path, [], dict(r)) == r


# --------------------------------------------------------------------------- stored reports
@pytest.mark.parametrize('key', sorted(PINNED_CASES))
def test_pinned_cases_old_new(key):
    task, rel, case = key
    r = _native(rel, case)
    if r is None:
        pytest.skip(f'{rel}/{case} not on this host')
    old, new = PINNED_CASES[key]
    out = cs.rescale_report(task, r)
    assert out['max_abs_diff'] is not None and out['max_abs_diff'] <= cs.TOLERANCE
    assert out['old'] == {k: r[k] for k in TAILS} and out['old']['score_tail_25'] == old
    assert math.isclose(out['new']['score_tail_25'], new, abs_tol=1e-9), key
    assert sum(g['units'] for g in out['groups'].values()) == r['unit_count']
    assert set(out['groups']) == set(GROUPS[task])


def _set_reports(task: str, label: str) -> dict | None:
    per = {}
    for rel in PINNED_SETS[task][label]:
        if not (AP / rel / 'run.json').is_file():
            return None
        for c in json.loads((AP / rel / 'run.json').read_text())['cases']:
            r = _native(rel, c)
            if r.get('raw_unit_errors') is not None:          # D6.5 hold-v2 C3..C6 refused; v3 replaces them
                per[c] = (rel, r)
    return per


@pytest.mark.parametrize('key', sorted(PINNED_MEANS))
def test_pinned_set_means(key):
    per = _set_reports(*key)
    if per is None:
        pytest.skip(f'{key} not on this host')
    n, old, new = PINNED_MEANS[key]
    outs = [cs.rescale_report(key[0], r) for _, r in per.values()]
    assert len(outs) == n
    assert math.isclose(np.mean([o['old']['score_tail_25'] for o in outs]), old, abs_tol=1e-9)
    assert math.isclose(np.mean([o['new']['score_tail_25'] for o in outs]), new, abs_tol=1e-9)


def test_order_numbers():
    """The order's rounded numbers (recomputed above from the stored reports, pinned to 1e-9)."""
    want = {('D6.3', 'memoryless'): (10.58, 13.10), ('D6.3', 'hold_still'): (1.24, 2.47),
            ('D6.5', 'memoryless'): (3.72, 6.12), ('D6.5', 'hold_still'): (3.13, 5.17),      # v1 cases, d6r4 scale
            ('D6.5', 'v2 memoryless'): (3.29, 5.44), ('D6.5', 'v2 hold_still'): (3.13, 5.17),
            ('D6.2', 'memoryless'): (20.10, 13.69), ('D6.2', 'hold_still'): (13.72, 8.72),
            ('D6.3', 'real run'): (95.36, 97.55), ('D6.5', 'real run'): (11.94, 18.66),
            ('D6.1', 'memoryless'): (5.39, 8.12), ('D6.1', 'hold_still'): (1.69, 2.53),
            ('D6.1', 'real run'): (2.91, 4.56), ('D6.1', 'old submission'): (4.82, 7.47)}
    for k, (o, n) in want.items():
        assert (round(PINNED_MEANS[k][1], 2), round(PINNED_MEANS[k][2], 2)) == (o, n), k


def _copy_eval(task: str, label: str, tmp_path) -> tuple[Path, list, float]:
    """A full 12-case evaluation directory (native.json per case, run.json) merged from the set's directories."""
    per = _set_reports(task, label)
    if per is None:
        pytest.skip(f'{task} {label} not on this host')
    corpus = cs.task_corpus(task, list(per))
    ev = tmp_path / 'eval'
    for c, (rel, _) in per.items():
        (ev / 'cases' / c).mkdir(parents=True)
        shutil.copyfile(AP / rel / 'cases' / c / 'native.json', ev / 'cases' / c / 'native.json')
    cases = [c for c in corpus['cases'] if c in per]
    old = float(np.mean([per[c][1]['score_percent'] for c in cases]))
    (ev / 'run.json').write_text(json.dumps({'cases': cases, 'results': {c: {'ok': True} for c in cases},
                                             'score': old}))
    return ev, cases, old


@pytest.mark.parametrize('task', D6)
def test_d6_rescale_evaluation_and_official_note(task, tmp_path):
    ev, cases, old = _copy_eval(task, 'memoryless', tmp_path)
    n, m_old, m_new = PINNED_MEANS[(task, 'memoryless')]
    assert len(cases) == n == 12 and math.isclose(old, m_old, abs_tol=1e-9)
    out = cs.rescale_evaluation(task, ev, cases, stored_total=old)
    assert math.isclose(out['total']['old'], m_old, abs_tol=1e-9)
    assert math.isclose(out['total']['new'], m_new, abs_tol=1e-9)
    assert out['table_version'] == cs.TABLE_VERSION and out['max_abs_diff'] <= cs.TOLERANCE
    assert set(out['scales']) == set(GROUPS[task])
    res = co.rescaled_outcome(task, ev, cases, {'status': 'scored', 'score': old, 'note': '12/12'})
    assert res['status'] == 'scored' and math.isclose(res['score'], m_new, abs_tol=1e-9)
    assert cs.TABLE_VERSION in res['note'] and repr(old) in res['note']
    assert json.loads((ev / cs.RESULT_FILE).read_text())['total']['new'] == res['score']
    bad = co.rescaled_outcome(task, ev, cases, {'status': 'scored', 'score': old + 1e-6, 'note': 'n'})
    assert bad['status'] == 'infra_error' and 'exactness check failed' in bad['note']


def test_d62_the_real_memoryless_evaluation_directory():
    """The c2-d62cases memoryless evaluation as stored (run.json total 20.10, v2 cases), read in place."""
    ev = AP / 'c2-d62cases/runs/memoryless'
    if not (ev / 'run.json').is_file():
        pytest.skip('D6.2 memoryless evaluation not on this host')
    ov = json.loads((ev / 'run.json').read_text())
    out = cs.rescale_evaluation('D6.2', ev, ov['cases'], stored_total=ov['score'])
    assert math.isclose(out['total']['new'], PINNED_MEANS[('D6.2', 'memoryless')][2], abs_tol=1e-9)


def test_d62_case_sets_one_table(tmp_path):
    """One table for both D6.2 case sets (as D5.4): v1 evaluations are rescaled at the same (v2-measured) scale;
    the corpus is the case set the evaluated cases belong to."""
    v2 = cs.task_corpus('D6.2', ['c01'])
    v1 = cs.task_corpus('D6.2', ['test_H1_a'])
    assert v2['case_set'] == 'v2' and v1['case_set'] == 'v1' and len(v1['cases']) == len(v2['cases']) == 12
    with pytest.raises(cs.RescaleError, match='case sets'):
        cs.task_corpus('D6.2', ['c01', 'test_H1_a'])
    rel = 'c2-d62/real-1-eval'
    if _native(rel, 'test_H1_a') is None:
        pytest.skip('D6.2 v1 real run not on this host')
    ev = tmp_path / 'eval'
    (ev / 'cases/test_H1_a').mkdir(parents=True)
    shutil.copyfile(AP / rel / 'cases/test_H1_a/native.json', ev / 'cases/test_H1_a/native.json')
    (ev / 'run.json').write_text(json.dumps({'cases': ['test_H1_a'], 'results': {'test_H1_a': {'ok': True}}}))
    out = cs.rescale_evaluation('D6.2', ev, ['test_H1_a'], stored_total=None)
    assert out['total']['old'] is None and out['total']['new'] is None          # one case: no corpus total
    assert out['cases']['test_H1_a']['new']['score_tail_25'] == PINNED_CASES[('D6.2', rel, 'test_H1_a')][1]


@pytest.mark.parametrize('task', D6)
def test_d6_layout_checks_refuse_tampering(task):
    per = _set_reports(task, 'memoryless')
    if not per:
        pytest.skip('memoryless reports not on this host')
    r = next(iter(per.values()))[1]
    bad = dict(r, score_tail_25=r['score_tail_25'] + 1e-6)
    with pytest.raises(cs.RescaleMismatch, match='score_tail_25'):
        cs.rescale_report(task, bad)
    k = len(r['raw_unit_errors']) - 1
    bad = dict(r, raw_unit_errors=r['raw_unit_errors'][:k], unit_weights=[1 / k] * k, unit_scales=r['unit_scales'][:k],
               unit_count=k)
    with pytest.raises(cs.RescaleError):
        cs.rescale_report(task, bad)
    units = r['raw_error_units']
    bad = dict(r, raw_error_units=list(reversed(units)) if isinstance(units, list) else ('mm' if units == 'm' else 'm'))
    with pytest.raises(cs.RescaleError, match='raw_error_units'):
        cs.rescale_report(task, bad)
    e = list(r['raw_unit_errors'])
    e[0] = e[0] + 1.0
    bad = copy.deepcopy(r)
    bad['raw_unit_errors'] = e
    own = cs._summarize(bad, np.array(e, float), np.array(r['unit_scales'], float), None)
    bad.update({k2: float(own[k2]) for k2 in TAILS}, score=float(own['score']), score_percent=float(own['score']))
    with pytest.raises(cs.RescaleError, match='not recoverable'):     # the scorer's own summary fields disagree
        cs.rescale_report(task, bad)


# --------------------------------------------------------------------------- texts the agent reads (separate commit)
OVERRIDES = Path(cs.__file__).resolve().parent / 'overrides'
SCALE_TEXTS = {      # task -> [(file, old fragment, new fragment)]: the scale-stating sentence fragments
    'D6.2': lambda f, s: [('METRIC.md', 'at a 2 mm scale', f'at a {f(s["surface"])} mm scale')],
    'D6.3': lambda f, s: [('METRIC.md', 'planar chassis distance at 0.12 m scale, and wrapped heading distance at 0.6 '
                           'degree scale', f'planar chassis distance at {f(s["path"] / 1000)} m scale, and wrapped '
                           f'heading distance at {f(s["heading"])} degree scale')],
    'D6.5': lambda f, s: [('METRIC.md', 'Apply the rational curve at 8 mm and',
                           f'Apply the rational curve at {f(s["mesh_nodes"])} mm and'),
                          ('SDK.md', 'The current rational curve uses a frozen 8 mm scale;',
                           f'The current rational curve uses a {f(s["mesh_nodes"])} mm scale;')],
}


def _delivered(task: str) -> tuple:
    from caesrbench.agentpod.tasks import d6, d6_2, d6_5
    return {'D6.2': d6_2.OVERRIDE_FILES, 'D6.3': d6.OVERRIDE_FILES_BY_TASK['D6.3'], 'D6.5': d6_5.OVERRIDE_FILES}[task]


def _frozen_public(task: str) -> Path:
    from caesrbench.agentpod.tasks import d6, d6_2, d6_5
    ev = {'D6.2': d6_2.d62_evaluation, 'D6.3': d6.d63_evaluation, 'D6.5': d6_5.d65_evaluation}[task]()
    return ev.path('package') / 'harbor_public' / task


@pytest.mark.parametrize('task', ('D6.2', 'D6.3', 'D6.5'))
def test_override_texts_state_the_table(task):
    s = cs.scales(task)
    for name, old, new in SCALE_TEXTS[task](cs.fmt, s):
        text = (OVERRIDES / task / name).read_text(encoding='utf-8')
        assert text.count(new) == 1 and old not in text, (task, name)
        assert name in _delivered(task), (task, name)
    assert {'METRIC.md', 'metric_config.json'} <= set(_delivered(task))
    cfg = json.loads((OVERRIDES / task / 'metric_config.json').read_text())
    to = {g: e['to_report'] for g, e in cs.TABLE[task]['groups'].items()}
    if task == 'D6.3':
        assert cfg['scales'] == [s['path'] * to['path'], s['heading'] * to['heading']]
    else:
        (g, v), = s.items()
        assert cfg['scale_mm'] == v * to[g]
    pub = _frozen_public(task)
    if not pub.is_dir():
        pytest.skip('frozen public tree not on this host')
    frozen = json.loads((pub / 'metric_config.json').read_text())
    key = 'scales' if task == 'D6.3' else 'scale_mm'
    # only the scale value and the sentence saying what the scale is based on
    assert {k for k in set(frozen) | set(cfg) if frozen.get(k) != cfg.get(k)} == {key, 'scale_basis'}
    assert cfg['scale_basis'].startswith('max(3 x p, 0.05 x m) per scored group')
    for name, old, new in SCALE_TEXTS[task](cs.fmt, s):
        if name == 'METRIC.md':                       # new override: frozen text with exactly the fragment replaced
            assert (pub / name).read_text(encoding='utf-8').replace(old, new) == \
                (OVERRIDES / task / name).read_text(encoding='utf-8')


# --------------------------------------------------------------------------- D6.4: named exception 0.05 x m
D64 = ('columns', 'beams', 'floors')


def test_d64_named_exception(monkeypatch):
    entry = cs.TABLE['D6.4']
    assert cs.applies('D6.4') and cs.pending('D6.4') is None and 'pending' not in entry
    assert list(entry['groups']) == list(D64) == list(cs.D64_GROUPS)
    assert cs.TABLE_VERSION == PINNED_TABLE_VERSION and 'c2-scales-2026-11-12-d5r3-d4r1-d6r1' in cs.D6_PREVIOUS_TABLE_VERSIONS
    s = cs.scales('D6.4')
    for g in D64:
        e = entry['groups'][g]
        old, m, m_hold, formula = PINNED_D64[g]
        assert (e['old_scale'], e['m'], e['m_hold_still'], e['scale_measured']) == (old, m, m_hold, formula)
        assert e['pixel'] is True and e['use_pixel_term'] is False and e['to_report'] == 0.001
        x = e['pixel_exception']
        assert x['decided'] == '2026-11-12' and x['by'] and '18.3 mm per pixel' in x['reason'] \
            and 'score 42' in x['reason']
        gs = cs.group_scale('D6.4', g)
        assert gs['pixel_term_used'] is False and s[g] == gs['scale'] == 0.05 * m < gs['three_p']
        assert math.isclose(gs['three_p'], 55.0, rel_tol=1e-7) and math.isclose(formula, gs['three_p'], rel_tol=1e-12)
    assert [round(s[g], 4) for g in D64] == [5.8375, 6.2841, 6.3091]
    # the exception is data: removing the flag gives the formula's 55 mm back
    table = copy.deepcopy(cs.TABLE)
    for g in D64:
        del table['D6.4']['groups'][g]['use_pixel_term']
    monkeypatch.setattr(cs, 'TABLE', table)
    assert all(math.isclose(v, 55.0, rel_tol=1e-7) for v in cs.scales('D6.4').values())


@pytest.mark.parametrize('key', sorted(PINNED_D64_CASES))
def test_d64_pinned_cases_old_formula_exception(key, monkeypatch):
    task, rel, case = key
    r = _native(rel, case)
    if r is None:
        pytest.skip(f'{rel}/{case} not on this host')
    old, formula, new = PINNED_D64_CASES[key]
    out = cs.rescale_report('D6.4', r)
    assert out['max_abs_diff'] is not None and out['max_abs_diff'] <= cs.TOLERANCE
    assert out['old']['score_tail_25'] == old and math.isclose(out['new']['score_tail_25'], new, abs_tol=1e-9), key
    assert {g: v['units'] for g, v in out['groups'].items()} == {'columns': 432, 'beams': 432, 'floors': 12}
    table = copy.deepcopy(cs.TABLE)
    for g in D64:
        del table['D6.4']['groups'][g]['use_pixel_term']
    monkeypatch.setattr(cs, 'TABLE', table)
    assert math.isclose(cs.rescale_report('D6.4', r)['new']['score_tail_25'], formula, abs_tol=1e-9)


def _d64_set(label):
    per = {}
    for rel in PINNED_SETS['D6.4'][label]:
        if not (AP / rel / 'run.json').is_file():
            return None
        for c in json.loads((AP / rel / 'run.json').read_text())['cases']:
            per[c] = (rel, _native(rel, c))
    return per


@pytest.mark.parametrize('key', sorted(PINNED_D64_MEANS))
def test_d64_pinned_set_means(key):
    per = _d64_set(key[1])
    if per is None:
        pytest.skip(f'{key} not on this host')
    n, old, formula, new = PINNED_D64_MEANS[key]
    outs = [cs.rescale_report('D6.4', r) for _, r in per.values()]
    assert len(outs) == n
    assert math.isclose(np.mean([o['old']['score_tail_25'] for o in outs]), old, abs_tol=1e-9)
    assert math.isclose(np.mean([o['new']['score_tail_25'] for o in outs]), new, abs_tol=1e-9)


def test_d64_order_numbers():
    want = {'memoryless': 14.32, 'hold_still': 21.19, 'real run 2': 37.41, 'real run 1': 32.61, 'old submission': 43.20,
            'dry run 12 cases': 37.96}
    for label, o in want.items():
        assert round(PINNED_D64_MEANS[('D6.4', label)][1], 2) == o, label
    assert PINNED_D64_MEANS[('D6.4', 'real run 1')][0] == 3


def test_d64_dryrun_evaluation_rescaled_and_note(tmp_path):
    """The 12-case D6.4 dry run of the old artifact (run.json without a total: mean of score_percent), copied."""
    src = AP / 'c2-official/runs/1800/D6.4/dryrun-fake/attempt-1/eval'
    if not (src / 'run.json').is_file():
        pytest.skip('D6.4 dry run not on this host')
    ov = json.loads((src / 'run.json').read_text())
    cases = [c for c in cs.task_corpus('D6.4')['cases'] if c in ov['results']]
    ev = tmp_path / 'eval'
    for c in cases:
        (ev / 'cases' / c).mkdir(parents=True)
        shutil.copyfile(src / 'cases' / c / 'native.json', ev / 'cases' / c / 'native.json')
    (ev / 'run.json').write_text(json.dumps({'cases': cases, 'results': {c: {'ok': True} for c in cases}}))
    total = float(np.mean([ov['results'][c]['score_percent'] for c in cases]))
    n, old, formula, new = PINNED_D64_MEANS[('D6.4', 'dry run 12 cases')]
    assert len(cases) == n == 12 and math.isclose(total, old, abs_tol=1e-9)
    res = co.rescaled_outcome('D6.4', ev, cases, {'status': 'scored', 'score': total, 'note': '12/12'})
    assert res['status'] == 'scored' and math.isclose(res['score'], new, abs_tol=1e-9)
    assert cs.TABLE_VERSION in res['note'] and repr(total) in res['note'] and 'pending' not in res['note']
    out = json.loads((ev / cs.RESULT_FILE).read_text())
    assert all(out['scales'][g]['pixel_term_used'] is False and 'pixel_exception' in out['scales'][g] for g in D64)
    bad = co.rescaled_outcome('D6.4', ev, cases, {'status': 'scored', 'score': total + 1e-6, 'note': 'n'})
    assert bad['status'] == 'infra_error' and 'exactness check failed' in bad['note']


def test_d64_layout_checks_refuse_tampering():
    per = _d64_set('real run 2')
    if not per:
        pytest.skip('D6.4 real run 2 not on this host')
    r = next(iter(per.values()))[1]
    with pytest.raises(cs.RescaleMismatch, match='score_tail_25'):
        cs.rescale_report('D6.4', dict(r, score_tail_25=r['score_tail_25'] + 1e-6))
    g = copy.deepcopy(r['groups'])
    g['beams']['unit_count'] = 431
    with pytest.raises(cs.RescaleError, match='not recoverable'):
        cs.rescale_report('D6.4', dict(r, groups=g))
    g = {k: r['groups'][k] for k in ('beams', 'columns', 'floors')}
    with pytest.raises(cs.RescaleError, match='not recoverable'):
        cs.rescale_report('D6.4', dict(r, groups=g))
    g = copy.deepcopy(r['groups'])
    g['floors']['raw_unit_errors'] = [x + 1e-3 for x in g['floors']['raw_unit_errors']]
    with pytest.raises(cs.RescaleError, match='not recoverable'):
        cs.rescale_report('D6.4', dict(r, groups=g))


def test_d64_override_texts_state_the_exception():
    from caesrbench.agentpod.tasks import d6
    s = cs.scales('D6.4')
    text = (OVERRIDES / 'D6.4/METRIC.md').read_text(encoding='utf-8')
    new = ('then average phases equally; the scales are ' + ', '.join(f'{cs.fmt(s[g])} mm ({g})' for g in D64) + '.')
    assert text.count(new) == 1 and 'the scale remains 20 mm' not in text
    assert {'METRIC.md', 'metric_config.json'} <= set(d6.OVERRIDE_FILES)               # development /public
    assert set(d6.EXECUTION_PUBLIC_OVERRIDES['D6.4']) == {'demos/README.txt'}          # execution Pod untouched
    cfg = json.loads((OVERRIDES / 'D6.4/metric_config.json').read_text())
    assert cfg['scale_m'] == {g: s[g] * 0.001 for g in D64}
    assert cfg['scale_basis'].startswith('0.05 x m per scored group (m: error of the memoryless baseline); the pixel '
                                         'term is not used for this task') and 'not fitted to agent scores' in cfg['scale_basis']
    pub = d6.LOOP / 'r22/D6/d64-prepared/publication/package/harbor_public/D6.4'
    if not pub.is_dir():
        pytest.skip('frozen D6.4 public tree not on this host')
    frozen = json.loads((pub / 'metric_config.json').read_text())
    assert {k for k in set(frozen) | set(cfg) if frozen.get(k) != cfg.get(k)} == {'scale_m', 'scale_basis'}
    assert (pub / 'METRIC.md').read_text(encoding='utf-8').replace(
        'then average phases equally; the scale remains 20 mm.', new) == text


# --------------------------------------------------------------------------- D6.1: invalid cases
def test_d61_evaluation_with_invalid_cases(tmp_path):
    """The 12-case memoryless baseline evaluation: 3 diverged cases (valid false, 1024 invalid units each) stay 0 at
    the new scale; total 5.39 -> 8.12 through rescale_evaluation and rescaled_outcome."""
    per = {}
    for rel in PINNED_SETS['D6.1']['memoryless']:
        if not (AP / rel / 'run.json').is_file():
            pytest.skip('D6.1 baseline runs not on this host')
        for c in json.loads((AP / rel / 'run.json').read_text())['cases']:
            per[c] = rel
    cases = [c for c in cs.task_corpus('D6.1')['cases'] if c in per]
    assert len(cases) == 12
    ev = tmp_path / 'eval'
    for c in cases:
        (ev / 'cases' / c).mkdir(parents=True)
        shutil.copyfile(AP / per[c] / 'cases' / c / 'native.json', ev / 'cases' / c / 'native.json')
    (ev / 'run.json').write_text(json.dumps({'cases': cases, 'results': {c: {'ok': True} for c in cases}}))
    n, old, new = PINNED_MEANS[('D6.1', 'memoryless')]
    out = cs.rescale_evaluation('D6.1', ev, cases, stored_total=old)
    invalid = {c for c, o in out['cases'].items() if not o['valid']}
    assert invalid == {'challenge_04', 'challenge_05', 'test_10'}
    assert all(out['cases'][c]['old']['score_tail_25'] == out['cases'][c]['new']['score_tail_25'] == 0.0 for c in invalid)
    assert math.isclose(out['total']['old'], old, abs_tol=1e-9) and math.isclose(out['total']['new'], new, abs_tol=1e-9)
    res = co.rescaled_outcome('D6.1', ev, cases, {'status': 'scored', 'score': old, 'note': '12/12'})
    assert res['status'] == 'scored' and math.isclose(res['score'], new, abs_tol=1e-9) and 'pending' not in res['note']


def test_d61_per_unit_validity_rule():
    """An invalid D6.1 report keeps its unit-mask tails (score_tail_100 > 0 although valid is false); the case flag
    does not zero them, and the stored tails are reproduced exactly."""
    r = _native('c2-d61base/runs/base-d61-v2', 'test_10')
    if r is None:
        pytest.skip('D6.1 baseline report not on this host')
    assert r['valid'] is False and r['score_tail_100'] > 0 and r['invalid_units'] == 1024
    out = cs.rescale_report('D6.1', r)
    assert out['valid'] is False and out['max_abs_diff'] <= cs.TOLERANCE
    assert out['new']['score_tail_25'] == 0.0 and out['new']['score_tail_100'] > r['score_tail_100']
    bad = dict(r, invalid_units=1023)
    with pytest.raises(cs.RescaleError, match='invalid_units'):
        cs.rescale_report('D6.1', bad)
    bad = dict(r, validity_granularity='whole case')
    with pytest.raises(cs.RescaleError, match='validity_granularity'):
        cs.rescale_report('D6.1', bad)


def test_d61_override_texts_state_the_scale():
    from caesrbench.agentpod.tasks import d6
    s = cs.scales('D6.1')['points']                      # mm
    m = s * cs.TABLE['D6.1']['groups']['points']['to_report']
    delivered = d6.OVERRIDE_FILES_BY_TASK['D6.1']
    texts = {'METRIC.md': ('The existing 5 mm, H/Q-balanced material/tool point metric is mathematically unchanged.',
                           'The existing H/Q-balanced material/tool point metric is mathematically unchanged except '
                           f'for its scale, now {cs.fmt(s)} mm.'),
             'EVALUATION.md': ('s(i) = 1 / (1 + e(i) / 0.005 m)', f's(i) = 1 / (1 + e(i) / {cs.fmt(m)} m)')}
    for name, (old, new) in texts.items():
        text = (OVERRIDES / 'D6.1' / name).read_text(encoding='utf-8')
        assert text.count(new) == 1 and old not in text and name in delivered, name
    for name in ('metric_config.json', 'evaluation.json', 'public_manifest.json'):
        assert name in delivered
    cfg = json.loads((OVERRIDES / 'D6.1/metric_config.json').read_text())
    assert cfg['scale_m'] == m and cfg['scale_basis'].startswith('max(3 x p, 0.05 x m) per scored group')
    assert json.loads((OVERRIDES / 'D6.1/evaluation.json').read_text())['tau_m'] == m
    from caesrbench.agentpod.evaluate_common import sha256_file
    man = json.loads((OVERRIDES / 'D6.1/public_manifest.json').read_text())
    for name in ('METRIC.md', 'metric_config.json', 'EVALUATION.md', 'evaluation.json'):
        assert man[name] == sha256_file(OVERRIDES / 'D6.1' / name), name     # the manifest lists the delivered bytes
    pub = d6.LOOP / 'r25/D6/d61-prepared-v5/publication/package/harbor_public/D6.1'
    if not pub.is_dir():
        pytest.skip('frozen D6.1 public tree not on this host')
    for name, keys in (('metric_config.json', {'scale_m', 'scale_basis'}), ('evaluation.json', {'tau_m'})):
        frozen, new = json.loads((pub / name).read_text()), json.loads((OVERRIDES / 'D6.1' / name).read_text())
        assert {k for k in set(frozen) | set(new) if frozen.get(k) != new.get(k)} == keys, name
    for name, (old, new) in texts.items():
        assert (pub / name).read_text(encoding='utf-8').replace(old, new) == \
            (OVERRIDES / 'D6.1' / name).read_text(encoding='utf-8')


def test_d65_evaluation_case_set(tmp_path):
    """D6.5 rescaling uses the case set the evaluation recorded."""
    assert cs.evaluation_case_set('D6.5', tmp_path) is None
    (tmp_path / 'inputs.json').write_text(json.dumps({'task': 'D6.5'}))
    assert cs.evaluation_case_set('D6.5', tmp_path) == 'v1'
    for v in ('v2', 'v3'):
        (tmp_path / 'inputs.json').write_text(json.dumps({'case_set': v}))
        assert cs.evaluation_case_set('D6.5', tmp_path) == v
    assert cs.evaluation_case_set('D6.2', tmp_path) is None


def _d65_eval_dir(tmp_path, reports: Path, case_set: str) -> Path:
    ev = tmp_path / f'eval-{case_set}'
    cases = [*(f'N{i}' for i in range(1, 7)), *(f'C{i}' for i in range(1, 7))]
    old = []
    for c in cases:
        (ev / 'cases' / c).mkdir(parents=True)
        shutil.copyfile(reports / 'cases' / c / 'native.json', ev / 'cases' / c / 'native.json')
        old.append(json.loads((reports / 'cases' / c / 'native.json').read_text())['score_tail_25'])
    (ev / 'run.json').write_text(json.dumps({'cases': cases, 'results': {c: {'ok': True} for c in cases}}))
    (ev / 'inputs.json').write_text(json.dumps({'case_set': case_set}))
    return ev, cases, float(np.mean(old))


def test_d65_record_composition_v3_and_v2(tmp_path):
    """D6.5 v3 cases: the official record's rescale of a full 12-case D6.5 evaluation, without Pods -- the
    real v3 judge reports of the memoryless starter give the measured v3 baseline at the table scale; the stored
    official v2 evaluation (attempt-2) still rescales to its recorded total at the v2 values."""
    mem = AP / 'c2-d65cases/v3/merged/m-starter'
    off = AP / 'c2-official/runs/3600/D6.5/gpt-6.1-sol/attempt-2/eval'
    if not (mem.is_dir() and MEASURED_D65.is_file() and off.is_dir()):
        pytest.skip('D6.5 v3 measurement or the official v2 evaluation not on this host')
    ev, cases, old = _d65_eval_dir(tmp_path, mem, 'v3')
    out = cs.rescale_evaluation('D6.5', ev, cases, stored_total=old)
    want = json.loads(MEASURED_D65.read_text())['memoryless_score_tail_25']['at_proposed_scale_numpy']
    assert out['case_set'] == 'v3' and out['table_version'] == cs.TABLE_VERSION
    assert math.isclose(out['total']['new'], want, rel_tol=1e-12)
    stored = json.loads((off / 'rescale.json').read_text())
    out2 = cs.rescale_evaluation('D6.5', off, list(stored['cases']), stored_total=stored['total']['stored_old'])
    assert out2['case_set'] == 'v2'
    assert abs(out2['total']['new'] - stored['total']['new']) <= 1e-9
    assert out2['scales']['mesh_nodes']['scale'] == cs.scales('D6.5', 'v2')['mesh_nodes']
