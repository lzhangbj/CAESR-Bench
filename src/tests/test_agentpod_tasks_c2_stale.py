"""old-harness statements removed from the texts delivered to the C2 agents (D4.x, D5.x, D6.x).

Model-free, no cluster. For every edited delivered file (data block below, generated from the inventory
``.cache/harbor/agentpod/c2-stale/hits.json`` by the order's generator): the development ``/public`` of the task's
TaskSpec delivers the override, the stale sentence/value is gone and the new one is there, the frozen file the
override was made from is unchanged, and an edited JSON file parses and differs from the frozen file only at the
listed key paths (plus, for overrides that existed before this order, the key paths earlier orders changed).
Also: no delivered text names ``c2-public-test`` outside D6.2, except sentences saying that it does not exist.
Skips when the C2 sources are not on this host.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from caesrbench import site_config

import pytest

from caesrbench.agentpod.tasks import registry

TASK_IDS = tuple(f'D{f}.{n}' for f in (4, 5, 6) for n in range(1, 6))
LOOP = site_config.C2_LOOP
pytestmark = pytest.mark.skipif(not LOOP.is_dir(), reason='C2 sources not on this host')

# Third-party trees and binary-ish files are not task text (same rule as the inventory's scan).
THIRD = re.compile(r'(^|/)(geometry_library|vision_library|generic_library|toolchain|native|deps|include|licenses|'
                   r'LICENSES|__pycache__)(/|$)|\.dist-info/|\.libs/|^sdk/[^/]+/')
# Task text only: program files (.py) are code, not statements to the agent (as in the inventory; the D6.x
# c2_tools.py error string 'D6.1 uses c2-public-test native transport' is code and is reported, not edited).
TEXT_EXT = {'.md', '.txt', '.json', '.yaml', '.yml', '.toml', ''}
# True statements that the command does NOT exist (kept; they name it only to say so).
C2_PUBLIC_TEST_NEGATIVE = ('no `c2-public-test` command exists in this session',
                           '(`public_check` and `c2-public-test` are not available)',
                           'No `c2-public-test` executable exists in this session')

# --- BEGIN GENERATED (c2-stale) ---
# Written by .cache/harbor/agentpod/c2-stale/scripts/emit_test_table.py; do not edit by hand.
EDITS = [{'task': 'D4.1',
  'rel': 'TASK_DETAILS.md',
  'new_override': False,
  'frozen_sha256': 'a8dd35f0869b3e9e38749460ea88e140a994bbfa38d312fca6577a17c9c57f08',
  'json': [],
  'text': [('explicit\n`submit`.', 'explicit\n`caesrbench-submit`.', 'tool-names', (7,))],
  'prior': []},
 {'task': 'D4.1',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '1e22b0190ff8efa001b09cb3bd77dd2c3aa9de4bfa1515122840ef9f5d0eb957',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (13,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (15,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (16,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (14,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (17,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (18, 19)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (20,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (12,))],
  'text': [],
  'prior': []},
 {'task': 'D4.2',
  'rel': 'INPUT_CONTRACT.md',
  'new_override': True,
  'frozen_sha256': 'b9d2e530c0f9b41239412754004bbefdd8dc79ffcac9f67e83a3db1c12392cc0',
  'json': [],
  'text': [('DEVELOPMENT.md and budget.json freeze the 100-minute development and three-stage cluster budgets.',
            'DEVELOPMENT.md and budget.json freeze the three-stage cluster budgets; the development time budget is '
            'given by the instruction at the start of the session.',
            'budget',
            (26,))],
  'prior': []},
 {'task': 'D4.2',
  'rel': 'TASK_DETAILS.md',
  'new_override': False,
  'frozen_sha256': '3b20c547514d2e98d6ac8bfac967626c6e0853abe958c571982debaa6f4e9b52',
  'json': [],
  'text': [('Development is 100 active minutes.',
            'The development time budget is given by the instruction at the start of the session.',
            'budget',
            (32,)),
           ('Use explicit submit to end development.',
            'Submit with `caesrbench-submit`; the session continues, the last accepted submission is evaluated, and '
            '`caesrbench-finish` ends the session early.',
            'submit-ends',
            (31, 33))],
  'prior': []},
 {'task': 'D4.2',
  'rel': 'budget.json',
  'new_override': False,
  'frozen_sha256': 'a23685b0f2005b68508c457747407260cb5bf60b93aeb19dc87b10dcfcc52662',
  'json': [('stages.development.seconds', 6000, 'given by the instruction', 'budget', (35,))],
  'text': [],
  'prior': ['agent_time_policy', 'reminder_interval_seconds']},
 {'task': 'D4.2',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '310f161b84960f9922a6085ae0528e01c0fc25d6d004c601009c1186f5fb5368',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (40,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (42,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (43,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (41,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (44,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (45, 46)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (47,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (39,))],
  'text': [],
  'prior': []},
 {'task': 'D4.3',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '1303b93c54d0dfb4de66d0e9b7233dc7d5ed007c3ce4d62940793bad54febe1f',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (63,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (65,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (66,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (64,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (67,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (68, 69)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (70,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (62,))],
  'text': [],
  'prior': []},
 {'task': 'D4.4',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '0d4680fb822705662dedadf4dca8d31b826a1f062c6936a8911c9d297bfb39a7',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (87,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (89,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (90,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (88,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (91,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (92, 93)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (94,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (86,))],
  'text': [],
  'prior': []},
 {'task': 'D4.5',
  'rel': 'budget.json',
  'new_override': False,
  'frozen_sha256': 'c815fec2a9ec0d4a86927e584e66752436e81789b929d30de52d18ae57e2bcbf',
  'json': [('stages.development.seconds', 6000, 'given by the instruction', 'budget', (105,))],
  'text': [],
  'prior': ['agent_time_policy', 'reminder_interval_seconds']},
 {'task': 'D4.5',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '905b72a8a328eea0a01b804262ccfd9985dc790fc8203aa4298e1653489e043a',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (110,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (112,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (113,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (111,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (114,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (115, 116)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (117,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public runner command exists in this session: run your own program on the public demo inputs under '
            '/public',
            'tool-names',
            (109,))],
  'text': [],
  'prior': []},
 {'task': 'D5.1',
  'rel': 'PROMPT.md',
  'new_override': False,
  'frozen_sha256': '66daee23c8d27b05dc209ad77eff648bdd72c62a815a565d0df03d9b3f418e9d',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (123,)),
           ('Persistent work survives calls; background survival and /tmp behavior follow the declared native '
            'controller, not a new generic guarantee.',
            'Files under `/work` persist for the whole session; background processes keep running between commands '
            'until the deadline; temporary files go to `/work/tmp`.',
            'process-lifetime',
            ())],
  'prior': []},
 {'task': 'D5.1',
  'rel': 'TASK.md',
  'new_override': False,
  'frozen_sha256': '66daee23c8d27b05dc209ad77eff648bdd72c62a815a565d0df03d9b3f418e9d',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (129,)),
           ('Persistent work survives calls; background survival and /tmp behavior follow the declared native '
            'controller, not a new generic guarantee.',
            'Files under `/work` persist for the whole session; background processes keep running between commands '
            'until the deadline; temporary files go to `/work/tmp`.',
            'process-lifetime',
            ())],
  'prior': []},
 {'task': 'D5.1',
  'rel': 'budget.json',
  'new_override': False,
  'frozen_sha256': 'e1d7d395d75643e2aad3fe71c613154f3156664b2baf81afcb7fb62abefc59a9',
  'json': [('stages.development.seconds', 6000, 'given by the instruction', 'budget', (134,))],
  'text': [],
  'prior': ['agent_time_policy', 'reminder_interval_seconds']},
 {'task': 'D5.1',
  'rel': 'contract.json',
  'new_override': False,
  'frozen_sha256': 'b676c585708e013161b3e9e21090694572f95acc936c05aa98536a440e0164e4',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (140,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (142,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (143,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public demo runner exists in this session: run your simulator on the public demos '
            '(/public/demos/DEMO_ID, /public/initial_conditions/demo_DEMO_ID.json) yourself',
            'tool-names',
            (141,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (144,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (145, 146)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (147,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public demo runner exists in this session: run your simulator on the public demos '
            '(/public/demos/DEMO_ID, /public/initial_conditions/demo_DEMO_ID.json) yourself',
            'tool-names',
            (138,)),
           ('tools.capabilities',
            'Isolated terminal, files and image tools; c2-public-test DEMO_ID executes your simulator with public '
            'inputs. Public accuracy is unavailable.',
            'Ordinary terminal and files, and your own image viewing; you execute your simulator with public inputs '
            'yourself. Public accuracy is unavailable.',
            'tool-names',
            (137,))],
  'text': [],
  'prior': ['metric.scales']},
 {'task': 'D5.2',
  'rel': 'COMPLETE_CONTACT_INTERFACE.md',
  'new_override': False,
  'frozen_sha256': '14bd7f6a3bdfb7f2bbef96e6c1828810b7144dbc3f6969233266919cf1aff438',
  'json': [],
  'text': [('被有意隐藏的 mu 在表中为哨兵值 WB_WITHHELD = -1.0e30',
            '布料—桌面、物体—桌面和布料自接触的 mu 在表中为哨兵值 WB_WITHHELD = -1.0e30',
            'withheld-mu',
            ()),
           ('布料—物体 mu 为候选传给驱动的 friction）',
            '布料—物体（布料—body）一项是你自己 params.json 中的 `friction` 数值，是你的估计，不是真实值）',
            'withheld-mu',
            ())],
  'prior': []},
 {'task': 'D5.2',
  'rel': 'DEVELOPMENT.md',
  'new_override': False,
  'frozen_sha256': 'dcea36ab6d6150808e4c5b7251b2a10653d4f73797054539cd6a0b691c7c76ce',
  'json': [],
  'text': [('in `contact_tabular` exactly -1.0e30 arrives as mu for every withheld material pair (the table holds '
            'one entry per material pair; nothing is summed, multiplied or averaged).',
            'in `contact_tabular` exactly -1.0e30 arrives as mu for the cloth–table, object–table and cloth '
            'self-contact pairs, and the cloth–object (cloth–body) entry carries the `friction` number from your own '
            'params.json — your estimate, not the true value (the table holds one entry per material pair; nothing '
            'is summed, multiplied or averaged).',
            'withheld-mu',
            ())],
  'prior': []},
 {'task': 'D5.2',
  'rel': 'PROMPT.md',
  'new_override': False,
  'frozen_sha256': 'd91b6cd7b81f5a50d8cce47d5f9160c28ec929a770602a69a40f301acf9c86ee',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (153,)),
           ('in `contact_tabular` exactly -1.0e30 arrives as mu for every withheld material pair (the table holds '
            'one entry per material pair; nothing is summed, multiplied or averaged).',
            'in `contact_tabular` exactly -1.0e30 arrives as mu for the cloth–table, object–table and cloth '
            'self-contact pairs, and the cloth–object (cloth–body) entry carries the `friction` number from your own '
            'params.json — your estimate, not the true value (the table holds one entry per material pair; nothing '
            'is summed, multiplied or averaged).',
            'withheld-mu',
            ())],
  'prior': []},
 {'task': 'D5.2',
  'rel': 'PUBLIC_IO_CONTRACT.md',
  'new_override': False,
  'frozen_sha256': '805054b4c5589ed06a0b2a1151e34a2118a4d9f0b54380bd2d6139de40c17c11',
  'json': [],
  'text': [('接口必须向插件传数值处（`contact_tabular` 的 mu）传哨兵值 WB_WITHHELD = -1.0e30（绝对值不小于 1e29 '
            '的值均表示被隐藏，`WB_IS_WITHHELD(x)`）（布料—物体 mu 为候选自己传给驱动的 friction）。',
            '接口必须向插件传数值处传哨兵值 WB_WITHHELD = -1.0e30（绝对值不小于 1e29 的值均表示被隐藏，`WB_IS_WITHHELD(x)`）：`contact_tabular` '
            '中布料—桌面、物体—桌面和布料自接触三个材料对的 mu 恰为 -1.0e30，布料—物体（布料—body）一项则是你自己 params.json 中的 `friction` '
            '数值——是你的估计，不是真实值（表中每个材料对一项，不求和、乘积或平均）。',
            'withheld-mu',
            ())],
  'prior': []},
 {'task': 'D5.2',
  'rel': 'TASK.md',
  'new_override': False,
  'frozen_sha256': 'd91b6cd7b81f5a50d8cce47d5f9160c28ec929a770602a69a40f301acf9c86ee',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (159,)),
           ('in `contact_tabular` exactly -1.0e30 arrives as mu for every withheld material pair (the table holds '
            'one entry per material pair; nothing is summed, multiplied or averaged).',
            'in `contact_tabular` exactly -1.0e30 arrives as mu for the cloth–table, object–table and cloth '
            'self-contact pairs, and the cloth–object (cloth–body) entry carries the `friction` number from your own '
            'params.json — your estimate, not the true value (the table holds one entry per material pair; nothing '
            'is summed, multiplied or averaged).',
            'withheld-mu',
            ())],
  'prior': []},
 {'task': 'D5.2',
  'rel': 'TASK_DETAILS.md',
  'new_override': False,
  'frozen_sha256': '85abe578d9ed769b3d2eb1a337372599f210ed15a1af8e7021a746636daee262',
  'json': [],
  'text': [('in `contact_tabular` exactly -1.0e30 arrives as mu for every withheld material pair (the table holds '
            'one entry per material pair; nothing is summed, multiplied or averaged).',
            'in `contact_tabular` exactly -1.0e30 arrives as mu for the cloth–table, object–table and cloth '
            'self-contact pairs, and the cloth–object (cloth–body) entry carries the `friction` number from your own '
            'params.json — your estimate, not the true value (the table holds one entry per material pair; nothing '
            'is summed, multiplied or averaged).',
            'withheld-mu',
            ())],
  'prior': []},
 {'task': 'D5.2',
  'rel': 'contract.json',
  'new_override': False,
  'frozen_sha256': '6898cb18433af5f2a3c442cfbf545fe717a9e0d6505632c0871344a9ee438ef1',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (167,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (169,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (170,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (171,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (172, 173)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (174,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python /public/sdk/compile_plugin.py /work/submission/contact.cu /work/build`, then `sdk/simulate.py` '
            'as in DEVELOPMENT.md',
            'tool-names',
            (168,))],
  'text': [],
  'prior': ['metric.scales', 'responsibilities.agent']},
 {'task': 'D5.3',
  'rel': 'PROMPT.md',
  'new_override': False,
  'frozen_sha256': 'd13f1fc736a074c091f3e1df93cd05fa19017b4b61fb6051f2c568f12463bb13',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (179,)),
           ('Persistent work survives calls; background survival and /tmp behavior follow the declared native '
            'controller, not a new generic guarantee.',
            'Files under `/work` persist for the whole session; background processes keep running between commands '
            'until the deadline; temporary files go to `/work/tmp`.',
            'process-lifetime',
            ())],
  'prior': []},
 {'task': 'D5.3',
  'rel': 'TASK.md',
  'new_override': False,
  'frozen_sha256': 'd13f1fc736a074c091f3e1df93cd05fa19017b4b61fb6051f2c568f12463bb13',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (185,)),
           ('Persistent work survives calls; background survival and /tmp behavior follow the declared native '
            'controller, not a new generic guarantee.',
            'Files under `/work` persist for the whole session; background processes keep running between commands '
            'until the deadline; temporary files go to `/work/tmp`.',
            'process-lifetime',
            ())],
  'prior': []},
 {'task': 'D5.3',
  'rel': 'contract.json',
  'new_override': False,
  'frozen_sha256': '0eed91768a5a36304dd61c93db9b4b6a5f986265073a80d8c6666a94edad26ad',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (194,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (196,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (197,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (198,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (199, 200)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (201,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public runner command: run `python3 /work/submission/main.py --initial INITIAL_NPZ --controls '
            'CONTROLS_JSON --output /work/prediction.npz` yourself',
            'tool-names',
            (195,))],
  'text': [],
  'prior': ['metric.scales', 'tools.capabilities']},
 {'task': 'D5.4',
  'rel': 'contract.json',
  'new_override': False,
  'frozen_sha256': '0b225d5c698019d6089bd0145a098fd0114a3b4cfb90c4c4b204a0267c791554',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (220,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (221,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (222,))],
  'text': [],
  'prior': ['common_metric.within_case',
            'common_operations.finish',
            'common_operations.get_time',
            'common_operations.run_demo',
            'common_operations.submit',
            'feedback_policy.description',
            'feedback_policy.public_numeric_feedback',
            'metric.scales',
            'responsibilities.agent',
            'responsibilities.provided',
            'state_lifecycle',
            'tools.capabilities',
            'tools.public_run',
            'units_and_coordinates.origin']},
 {'task': 'D5.5',
  'rel': 'PROMPT.md',
  'new_override': False,
  'frozen_sha256': '3926cf6bdbc57ae5cd6ca42e8e7847e820cbf80557b77e2aa670c993d625df85',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (227,)),
           ('Persistent work survives calls; background survival and /tmp behavior follow the declared native '
            'controller, not a new generic guarantee.',
            'Files under `/work` persist for the whole session; background processes keep running between commands '
            'until the deadline; temporary files go to `/work/tmp`.',
            'process-lifetime',
            ())],
  'prior': []},
 {'task': 'D5.5',
  'rel': 'TASK.md',
  'new_override': False,
  'frozen_sha256': '3926cf6bdbc57ae5cd6ca42e8e7847e820cbf80557b77e2aa670c993d625df85',
  'json': [],
  'text': [('Acceptance ends development and does not imply accuracy.',
            'Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, '
            'and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.',
            'submit-ends',
            (233,)),
           ('Persistent work survives calls; background survival and /tmp behavior follow the declared native '
            'controller, not a new generic guarantee.',
            'Files under `/work` persist for the whole session; background processes keep running between commands '
            'until the deadline; temporary files go to `/work/tmp`.',
            'process-lifetime',
            ())],
  'prior': []},
 {'task': 'D5.5',
  'rel': 'TASK_DETAILS.md',
  'new_override': False,
  'frozen_sha256': '5e1102d643ad87e9ed0808178a86e7585cd2790008e68067191f4a11fdca057f',
  'json': [],
  'text': [('资源与 100 分钟总预算见 [SDK](SDK.md)。', '资源见 [SDK](SDK.md)；开发时间预算由会话开始时的说明给出。', 'budget', (237,))],
  'prior': []},
 {'task': 'D5.5',
  'rel': 'contract.json',
  'new_override': False,
  'frozen_sha256': '6fcd4b1fb0b407c13ef7830e9b3f3e9002c8e068fe493dd7ab346f574e712c0a',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            '`python3 /public/c2_tools.py inspect` prints contract.json; the public demonstration index is in '
            '/public',
            'tool-names',
            (243,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check /work/submission`: checked/not_checked; no submission '
            'implied',
            'tool-names',
            (245,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (246,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (247,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (248, 249)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (250,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`run_demo DEMO_ID [DURATION]` (public script /public/run_demo; validity and summary, no score)',
            'tool-names',
            (244,))],
  'text': [],
  'prior': ['harbor_budget_policy.case_chain_slots',
            'harbor_budget_policy.compiler_subprocess_seconds',
            'harbor_budget_policy.execution_seconds',
            'harbor_budget_policy.interface_validity',
            'harbor_budget_policy.judge_seconds',
            'harbor_budget_policy.resource_time',
            'harbor_budget_policy.revision',
            'harbor_budget_policy.rollout_uses_remaining_scope',
            'harbor_budget_policy.scoring',
            'harbor_budget_policy.shared_scope',
            'harbor_budget_policy.shared_scope_limit_seconds',
            'harbor_stages.compile.active_seconds',
            'harbor_stages.compile.compiler_subprocess_seconds',
            'harbor_stages.compile.concurrency',
            'harbor_stages.execution.active_seconds',
            'harbor_stages.execution.concurrency',
            'harbor_stages.judge.concurrency',
            'metric.scales',
            'stages.simulation.seconds',
            'tools.capabilities',
            'tools.public_run']},
 {'task': 'D6.1',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '417711ed0da908bd551a62374507db1747726020b8d438ff801cc3018aa03f84',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (264,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (266,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check POINTS.npz` validates your own output; reference accuracy is '
            'not implied',
            'tool-names',
            (267,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public demo runner exists in this session: start your command yourself (cd /work/submission && '
            'python3 main.py) and drive it over stdin/stdout JSONL with a public demo from /public/demos/ (see '
            'SDK.md)',
            'tool-names',
            (265,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (268,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (269, 270)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (271,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public demo runner exists in this session: start your command yourself (cd /work/submission && '
            'python3 main.py) and drive it over stdin/stdout JSONL with a public demo from /public/demos/ (see '
            'SDK.md)',
            'tool-names',
            (274,)),
           ('tools.interface_check',
            'Native JSONL startup via check_submission',
            'Native JSONL startup: no startup checker exists in this session; start your command yourself and drive '
            'it over stdin/stdout JSONL (see SDK.md)',
            'tool-names',
            (275,))],
  'text': [],
  'prior': []},
 {'task': 'D6.1',
  'rel': 'task_contract.json',
  'new_override': True,
  'frozen_sha256': '1277c89f5f02540e66907b71cdead4aaf3aa9ecfaec9848e0c6605375be79890',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (278,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (280,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check POINTS.npz` validates your own output; reference accuracy is '
            'not implied',
            'tool-names',
            (281,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            'No public demo runner exists in this session: start your command yourself (cd /work/submission && '
            'python3 main.py) and drive it over stdin/stdout JSONL with a public demo from /public/demos/ (see '
            'SDK.md)',
            'tool-names',
            (279,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (282,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (283, 284)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (285,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            'No public demo runner exists in this session: start your command yourself (cd /work/submission && '
            'python3 main.py) and drive it over stdin/stdout JSONL with a public demo from /public/demos/ (see '
            'SDK.md)',
            'tool-names',
            (288,)),
           ('tools.interface_check',
            'Native JSONL startup via check_submission',
            'Native JSONL startup: no startup checker exists in this session; start your command yourself and drive '
            'it over stdin/stdout JSONL (see SDK.md)',
            'tool-names',
            (289,)),
           ('common_time_policy.formal_seconds', 6000, 'given by the instruction', 'budget', (286,)),
           ('stages.development.seconds', 6000, 'given by the instruction', 'budget', (290,))],
  'text': [],
  'prior': []},
 {'task': 'D6.2',
  'rel': 'TASK_DETAILS.md',
  'new_override': False,
  'frozen_sha256': 'f28f50751f4a01311412f6129218e2b3c0365a28fdec3ce655c8f8f658a849d6',
  'json': [],
  'text': [('Each command has an isolated process namespace; background processes do not\nsurvive tool calls.',
            'Commands run in an ordinary terminal; background processes keep running\n'
            'between commands until the deadline.',
            'process-lifetime',
            (298, 299)),
           ('Save checkpoints under `/work`. `/proc` is unavailable;\n'
            'Torch cpuinfo warnings do not prevent numerical computation.',
            'Save checkpoints under `/work`.',
            'guest-limits',
            ())],
  'prior': []},
 {'task': 'D6.2',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': 'a0db61ec947d4fc66b67f9293a1a8f5993533a84d2b84608beef8c620a739be9',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (304,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (306,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (307,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (305,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (308,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (309, 310)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (311,))],
  'text': [],
  'prior': []},
 {'task': 'D6.2',
  'rel': 'task_contract.json',
  'new_override': True,
  'frozen_sha256': '699501f4b314e5afdbd74394e6801537e3b65ebd815a081849b8f494686d2fa1',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (316,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (318,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (319,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (317,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (320,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (321, 322)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (323,)),
           ('common_time_policy.formal_seconds', 6000, 'given by the instruction', 'budget', (324,))],
  'text': [],
  'prior': []},
 {'task': 'D6.3',
  'rel': 'TASK_DETAILS.md',
  'new_override': False,
  'frozen_sha256': '17273a8ea6769014904ce357336d130cc2e55bb30f08ebe28572c630cff8a5bc',
  'json': [],
  'text': [('Each tool call has its own isolated process lifetime. Files in `/work` and `/tmp`\n'
            'persist between calls within this trial; background processes do not. Do not start\n'
            'an optimizer with `&` expecting it to continue after a tool call returns. Keep\n'
            'optimization in the foreground, finish each chunk within its requested timeout and\n'
            'original remaining total budget,',
            'Commands run in an ordinary terminal; all time counts against the one deadline. Files in `/work` and '
            '`/tmp`\n'
            'persist between commands within this trial, and background processes keep running until the deadline.\n'
            'An optimizer started with `&` continues after the command returns; stop it before `caesrbench-submit` '
            'if it\n'
            'could still write to /work/submission. Finish each chunk within the\n'
            'original remaining total budget,',
            'process-lifetime',
            (332, 333, 334)),
           ('`run_demo` to explicitly execute a complete public rollout.',
            '`python3 /public/c2_tools.py run-demo DEMO_ID` to explicitly execute a complete public rollout.',
            'tool-names',
            (335,)),
           ('3600 seconds total development including model calls, tools and finalization;\n'
            '16 CPUs, CPU-only; 32 GiB memory; `/work` (with home and temporary files) is a\n'
            '64 GiB volume, and writes fail when it is full. Each private case is capped at\n'
            '1200 seconds. No network, host repository/private source, previous trials or\n'
            "other trial's workspace. Python includes NumPy, SciPy, Numba and Pillow. Do not\n"
            'change CPU allocation.',
            '3600 seconds total development including model calls, tools and finalization;\n'
            '16 CPUs and one H100 GPU during development (the submitted program is later\n'
            'executed with 16 CPUs and no GPU); 32 GiB memory; `/work` (with home and\n'
            'temporary files) is a 64 GiB volume, and writes fail when it is full. Each\n'
            'private case is capped at 1200 seconds. No network, host repository/private\n'
            "source, previous trials or other trial's workspace. Python includes NumPy,\n"
            'SciPy, Numba and Pillow. Do not change CPU allocation.',
            'guest-limits',
            ()),
           ('3600 seconds total development including model calls, tools and finalization;\n'
            '16 CPU affinity, CPU-only; 16 GiB aggregate tool-process RSS, 8 GiB writable work,\n'
            '128 processes, 20000 workspace entries, 1 GiB per file. Each tool call is capped\n'
            'by the original remaining deadline; each private case at 1200 seconds. No network,\n'
            "host repository/private source, previous trials or other trial's workspace.\n"
            'Python includes NumPy, SciPy, Numba and Pillow. Do not change CPU allocation.',
            '3600 seconds total development including model calls, tools and finalization;\n'
            '16 CPUs and one H100 GPU during development (the submitted program is later\n'
            'executed with 16 CPUs and no GPU); 32 GiB memory; `/work` (with home and\n'
            'temporary files) is a 64 GiB volume, and writes fail when it is full. Each\n'
            'private case is capped at 1200 seconds. No network, host repository/private\n'
            "source, previous trials or other trial's workspace. Python includes NumPy,\n"
            'SciPy, Numba and Pillow. Do not change CPU allocation.',
            'guest-limits',
            ())],
  'prior': []},
 {'task': 'D6.3',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': 'cef49416c8b8e9f3b680b82429625bb8de579c5882b2c12a7a10483784ad7115',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (341,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (343,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (344,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (342,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (345,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (346, 347)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (348,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (351,)),
           ('self_check',
            'Package, finite response/advance/reset ABI and state startup only. Full public trajectory is a separate '
            'run_demo or contract_check --full-rollout operation; checks are not accuracy.',
            'Package, finite response/advance/reset ABI and state startup only. Full public trajectory is a separate '
            '`python3 /public/c2_tools.py run-demo DEMO_ID` or contract_check --full-rollout operation; checks are '
            'not accuracy.',
            'tool-names',
            (340,))],
  'text': [],
  'prior': []},
 {'task': 'D6.3',
  'rel': 'task_contract.json',
  'new_override': True,
  'frozen_sha256': '287a153124a9032adca960a22f8cec62f4ac7666c953fb3be79c09ec9959bd09',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (355,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (357,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (358,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (356,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (359,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (360, 361)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (362,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (365,)),
           ('self_check',
            'Package, finite response/advance/reset ABI and state startup only. Full public trajectory is a separate '
            'run_demo or contract_check --full-rollout operation; checks are not accuracy.',
            'Package, finite response/advance/reset ABI and state startup only. Full public trajectory is a separate '
            '`python3 /public/c2_tools.py run-demo DEMO_ID` or contract_check --full-rollout operation; checks are '
            'not accuracy.',
            'tool-names',
            (354,)),
           ('common_time_policy.formal_seconds', 6000, 'given by the instruction', 'budget', (363,))],
  'text': [],
  'prior': []},
 {'task': 'D6.4',
  'rel': 'TASK_DETAILS.md',
  'new_override': True,
  'frozen_sha256': 'b905f31469f7bdd7bee2de0a6ca5d944b56d017f4dc67e83295f4a67b0a5dbd9',
  'json': [],
  'text': [('Each development tool may request a positive timeout_seconds within the remaining development deadline.',
            'Commands run in an ordinary terminal; all time counts against the one deadline.',
            'timeout-seconds',
            (373,)),
           ('The trusted controller provides the fixed deadline and elapsed 20/40/50-minute notices.',
            'The deadline is fixed when the session starts; one reminder appears about 10 minutes before it.',
            'reminders',
            ())],
  'prior': []},
 {'task': 'D6.4',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '082e80c101a0783435615ec4cb66148761cf190ed6faaa8fd6b9c071d9aa60c8',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (379,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (381,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (382,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (380,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (383,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (384, 385)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (386,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (389,))],
  'text': [],
  'prior': []},
 {'task': 'D6.4',
  'rel': 'task_contract.json',
  'new_override': True,
  'frozen_sha256': '86223b075c6af782e2ccbb8d5c718b278c3122d71f0a577a7bff67f3cdbdffc4',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (392,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (394,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (395,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (393,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (396,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (397, 398)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (399,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (402,)),
           ('common_time_policy.formal_seconds', 6000, 'given by the instruction', 'budget', (400,))],
  'text': [],
  'prior': []},
 {'task': 'D6.5',
  'rel': 'SDK.md',
  'new_override': False,
  'frozen_sha256': 'd0e18ce08e2d62ff6146ab0d1de860ce9805dedc196e921935ce2c54ab145d2c',
  'json': [],
  'text': [('`checkpoint.json` contains your own state, current solved geometry, last target/force and boundary '
            'indices; it does not contain reference state.',
            '`checkpoint.json` contains your own state, current solved geometry, last target/force, boundary indices '
            'and the control quantities the runner derived for the current stage; it does not contain reference '
            'state.',
            'controls-v2',
            ()),
           ('# D6.5 material SDK — d6.5-permanent-pilot-v1',
            '# D6.5 material SDK — d6.5-permanent-pilot-v2',
            'controls-v2',
            ())],
  'prior': []},
 {'task': 'D6.5',
  'rel': 'TASK_DETAILS.md',
  'new_override': False,
  'frozen_sha256': '46c4f70e187d4df215bebc05f315245144b2f1b4773c5daf72ccacba3527d0dd',
  'json': [],
  'text': [('All cases include initial mesh and the full prescribed control sequence.',
            'All cases include the initial mesh and the full public control program.',
            'controls-v2',
            ()),
           ("The case files contain no quantity computed from the true material's response;",
            "The control programs contain no quantity computed from the true material's response;",
            'controls-v2',
            ()),
           ('Controls include boundary displacement, specified force release and finite-area springs. Spring '
            'commands specify anchor positions and stiffness; their realized forces depend on your predicted '
            'geometry.',
            'Controls include boundary displacement, force release and finite-area springs. Each case file '
            "prescribes the designer's program: the gripped nodes; for each displacement round its affine map, warp "
            'or shear parameters and number of steps; the number of release steps; for each spring probe its map and '
            'bump height; the spring stiffness; and the timing. The runner computes the rest at run time from the '
            'current state of the plugged-in material law: a displacement round starts from the current shape; '
            "release applies the law's own grip-band reaction, ramped linearly to zero; a spring probe starts from "
            'the current shape and pulls it toward that shape mapped and raised by the bump. With a different law '
            'the applied forces and re-grip positions are therefore different, and realized spring forces depend on '
            "your predicted geometry. The control programs contain no quantity computed from the true material's "
            'response; the material law has to be identified from the demonstration videos. The programs of the '
            'evaluation cases are public as well.',
            'controls-v2',
            ()),
           ('not statistically unseen holdouts. Known controls encode some preprocessing shape information; fixed '
            'review camera calibration',
            'not statistically unseen holdouts. Fixed review camera calibration',
            'controls-v2',
            ()),
           ('committed material state to the last complete frame.\n\n## Scoring and corpus',
            'committed material state to the last complete frame.\n'
            '\n'
            'If the runner cannot find equilibrium with your material law at a control frame, it stops with an error '
            'and the run of that case is incomplete; at evaluation an incomplete case is invalid and scores zero. '
            "You can run every public case, including the evaluation cases' programs, with the public runner to "
            'check this.\n'
            '\n'
            '## Scoring and corpus',
            'equilibrium-failure',
            ())],
  'prior': []},
 {'task': 'D6.5',
  'rel': 'contract.json',
  'new_override': True,
  'frozen_sha256': '2fe2e637295d3666933a56f59be09533e2314e1e84b6d2984571046a9126e2af',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (415,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (417,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (418,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (416,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (419,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (420, 421)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (422,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (425,))],
  'text': [],
  'prior': []},
 {'task': 'D6.5',
  'rel': 'task_contract.json',
  'new_override': True,
  'frozen_sha256': 'f0f01ce4262140d2e642fd0e8171ea60cdfaaed692bc11a0be09d2f66cfebb5f',
  'json': [('common_operations.inspect_task',
            'Read contract.json and the public demonstration index',
            'Read /public/contract.json and the public demonstration index directly (no separate command)',
            'tool-names',
            (428,)),
           ('common_operations.check_submission.result',
            'checked/not_checked; no submission implied',
            '`python3 /public/c2_tools.py package-check`: checked/not_checked; no submission implied',
            'tool-names',
            (430,)),
           ('common_operations.check_output',
            'Validate own output; reference accuracy is not implied',
            '`python3 /public/c2_tools.py output-check OUTPUT [--input PUBLIC_CONTROL]` validates your own output; '
            'reference accuracy is not implied',
            'tool-names',
            (431,)),
           ('common_operations.run_demo',
            'Use the declared task-specific public runner and demo ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (429,)),
           ('common_operations.get_time',
            'Read the original fixed development deadline',
            '`caesrbench-time` shows the fixed deadline and the time remaining',
            'tool-names',
            (432,)),
           ('common_operations.submit',
            'Explicit check, freeze and acceptance; ends development',
            '`caesrbench-submit` hands in the current content of /work/submission; the session continues, the last '
            'accepted submission is evaluated, and `caesrbench-finish` ends the session early',
            'submit-ends',
            (433, 434)),
           ('common_operations.finish',
            'Compatibility alias for explicit submit',
            '`caesrbench-finish` ends the session before the deadline; it works only after a submission has been '
            'accepted',
            'tool-names',
            (435,)),
           ('tools.public_run',
            'c2-public-test DEMO_ID',
            '`python3 /public/c2_tools.py run-demo DEMO_ID`',
            'tool-names',
            (438,)),
           ('common_time_policy.formal_seconds', 6000, 'given by the instruction', 'budget', (436,))],
  'text': [],
  'prior': []}]
# the D4 contract.json overrides also state the metric scale (tasks/c2_scales.py D4 entries;
# test_agentpod_tasks_c2_scales_d4.py pins the values), so those keys differ from the frozen file as well.
_D4_SCALE_KEYS = ['metric', 'tail_metric.units']
for _r in EDITS:
    if _r['task'] in ('D4.1', 'D4.2', 'D4.3', 'D4.4', 'D4.5') and _r['rel'] == 'contract.json':
        _n = 9 if _r['task'] == 'D4.2' else 1
        _r['prior'] = _r['prior'] + _D4_SCALE_KEYS + [f'tail_metric.observable_policy.scales[{i}]' for i in range(_n)]
        _r['new_override'] = False
# --- END GENERATED ---


def _leaves(obj, prefix=''):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, f'{prefix}.{k}' if prefix else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _leaves(v, f'{prefix}[{i}]')
    else:
        yield prefix, obj


def _get(obj, keypath):
    for k in keypath.split('.'):
        obj = obj[k]
    return obj


_SPECS: dict = {}


def _public(task: str):
    """(frozen source dir, {rel: override host file}) of the development ``/public`` material."""
    if task not in _SPECS:
        _SPECS[task] = registry.get_task(task)
    pub = [m for m in _SPECS[task].materials if m.target == '/public']
    assert len(pub) == 1, task
    m = pub[0]
    assert len(m.sources) == 1 and m.sources[0].kind in ('dir', 'tree'), task
    return Path(m.sources[0].path), {str(k): Path(v) for k, v in m.overrides.items()}


@pytest.mark.parametrize('row', EDITS, ids=[f'{r["task"]}/{r["rel"]}' for r in EDITS])
def test_stale_statement_gone_and_override_delivered(row):
    root, overrides = _public(row['task'])
    frozen = root / row['rel']
    assert hashlib.sha256(frozen.read_bytes()).hexdigest() == row['frozen_sha256'], 'frozen base changed'
    assert row['rel'] in overrides, 'override not in the development /public delivery list'
    text = overrides[row['rel']].read_text(encoding='utf-8')
    for old, new, kind, hits in row['text']:
        assert old not in text, (kind, hits, old)
        assert new in text, (kind, hits, new)
    if row['json']:
        data = json.loads(text)
        for keypath, old, new, kind, hits in row['json']:
            assert _get(data, keypath) == new, (keypath, kind, hits)
            last = keypath.split('.')[-1]
            assert f'"{last}": {json.dumps(old, ensure_ascii=False)}' not in text, (keypath, hits)


# Keys a hiding change set in the same override file (its own tests pin them); allowed besides this module's keys.
HIDE_KEYS = {'D4.4/contract.json': {'responsibilities.provided'},   # D4.4 hiding (test_agentpod_tasks_d4_dev_b.py)
             # demonstrations are videos only (test_agentpod_tasks_d4_truth.py)
             'D4.2/contract.json': {'responsibilities.provided', 'units_and_coordinates'}}


@pytest.mark.parametrize('row', [r for r in EDITS if r['json']], ids=[f'{r["task"]}/{r["rel"]}' for r in EDITS
                                                                       if r['json']])
def test_json_differs_from_frozen_only_at_listed_keys(row):
    root, overrides = _public(row['task'])
    frozen = dict(_leaves(json.loads((root / row['rel']).read_text(encoding='utf-8'))))
    mine = {k for k, *_ in row['json']}
    delivered = dict(_leaves(json.loads(overrides[row['rel']].read_text(encoding='utf-8'))))
    missing = object()
    diff = {k for k in set(frozen) | set(delivered) if frozen.get(k, missing) != delivered.get(k, missing)}
    if overrides[row['rel']].parent.name == 'cases-v2':
        # D5.4 evaluation cases v2 (default since c2-cases-d54): the delivered contract.json is the cases-v2 variant,
        # which differs from the plain override only in what names the cases (test_v2_text_overrides pins that).
        diff = {k for k in diff if k != 'corpus_version' and not k.startswith(('case_groups.', 'case_weights.'))}
    hide = HIDE_KEYS.get(f'{row["task"]}/{row["rel"]}', set())
    assert hide <= diff
    assert mine <= diff
    assert diff <= mine | set(row['prior']) | hide, sorted(diff - mine - set(row['prior']) - hide)
    if row['new_override']:
        assert diff - hide == mine and set(frozen) == set(delivered)


def _delivered_texts(task):
    root, overrides = _public(task)
    files = {}
    for dp, dn, fn in os.walk(root):
        for f in fn:
            p = Path(dp, f)
            files[str(p.relative_to(root))] = p
    files.update(overrides)
    for rel, p in sorted(files.items()):
        if THIRD.search(rel) or p.suffix not in TEXT_EXT or p.is_symlink() or p.stat().st_size > 3_000_000:
            continue
        try:
            yield rel, p.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue


@pytest.mark.parametrize('task', [t for t in TASK_IDS if t != 'D6.2'])
def test_no_c2_public_test_outside_d62(task):
    bad = []
    for rel, text in _delivered_texts(task):
        for n, line in enumerate(text.splitlines(), 1):
            if 'c2-public-test' in line:
                rest = line
                for ok in C2_PUBLIC_TEST_NEGATIVE:
                    rest = rest.replace(ok, '')
                if 'c2-public-test' in rest:
                    bad.append(f'{rel}:{n}: {line.strip()[:160]}')
    assert not bad, bad
