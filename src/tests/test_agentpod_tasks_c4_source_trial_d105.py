"""D10.5 adapter of the source trial: interface, public form, package builders (no simulator is run)."""
import ast
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import c4_source_trial_d105 as ad
from caesrbench.agentpod.tasks import c4_source_trial as st

# names of the former quantity list (all 18 candidates) and of the removed contract/entry files
FORMER_NAMES = ('pump_gain', 'shutoff_gauge', 'bending_rigidity', 'retardation_s', 'inlet_area', 'outlet_area',
                'valve_lag', 'finger_friction', 'branch_', 'finger_0.', 'finger_1.', 'finger_2.')
REMOVED = ('field_contract', 'schema_contract', 'schema.json', 'schema.py', 'field_api', 'original.json',
           'diagnosis.json', 'check_submission', 'submission_template', 'FIELDS', 'ORIGINAL', 'parameters(',
           'record_count', 'precision_scale', '.edit(')
# Tracked release copies with one docstring-only edit besides the number form.
DOCSTRING_EDITS = {'hardware.py': ('check_hardware.py verifies clearance before admission.',
                                   'their clearance was verified before admission.')}
TEXT = ('.md', '.json', '.py', '.cpp', '.txt', '.toml', '.cfg', '.yaml', '.yml', '.xml', '.csv')


def _release_available() -> bool:
    try:
        return ad.release().public.is_dir()
    except Exception:
        return False


HAVE_RELEASE = _release_available()


class InterfaceTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(ad.TASK_ID, 'D10.5')
        self.assertEqual(ad.SUBMISSION_DIR, '/work/submission/sim')
        self.assertEqual(ad.PACKAGE_DIR, 'caesrbench/tasks/d10_5_softgripper_v5')
        self.assertTrue(4 <= ad.MARKER_POINTS <= 12)
        self.assertGreater(ad.POSITION_FLOOR_M, 0)
        self.assertEqual(len(ad.KEYS), 18)
        self.assertEqual(len(ad.SEQUENCE_SECONDS_LIMITS), len(ad.ORIGINAL_SECONDS))
        for t, lim in zip(ad.ORIGINAL_SECONDS, ad.SEQUENCE_SECONDS_LIMITS):
            self.assertEqual(lim, max(60, round(5 * t)))
            self.assertLessEqual(t, 120)
        self.assertLessEqual(sum(ad.ORIGINAL_SECONDS), 1800)
        self.assertGreaterEqual(ad.TOTAL_SECONDS_LIMIT, max(ad.SEQUENCE_SECONDS_LIMITS))
        self.assertGreaterEqual(ad.TOTAL_SECONDS_LIMIT, st.runner_seconds_needed(ad.SEQUENCE_SECONDS_LIMITS, ad.MAX_PARALLEL))
        self.assertEqual(ad.PROGRAM_SECONDS_LIMIT, ad.TOTAL_SECONDS_LIMIT)
        self.assertTrue(set(ad.REQUIRED_FILES) <= set(ad.PACKAGE_FILES))
        self.assertEqual({Path(n).suffix for n in ad.PACKAGE_FILES}, {'.py', '.cpp'})

    def test_runner_text(self):
        self.assertNotIn('@LIMITS@', ad.RUNNER)
        self.assertNotIn('@TOTAL@', ad.RUNNER)
        tree = ast.parse(ad.RUNNER)                 # syntax only; nothing is written or run
        names = {n.targets[0].id: n.value for n in tree.body
                 if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
        self.assertEqual(ast.literal_eval(names['LIMITS']), list(ad.SEQUENCE_SECONDS_LIMITS))
        self.assertEqual(ast.literal_eval(names['TOTAL']), ad.TOTAL_SECONDS_LIMIT)
        self.assertEqual(ast.literal_eval(names['OFFSETS']), ad.OBJECT_OFFSETS)
        self.assertEqual(ast.literal_eval(names['STRIDE']), ad.STRIDE)
        for call in ("model.World(fingers=3, fixture='object', dt=DT", 'native.rollout(w, u, STRIDE)',
                     "joint('object_free')", "r['tips']", "r['qpos']"):
            self.assertIn(call, ad.RUNNER)

    def test_build_step(self):
        cmd = ad.BUILD['cmd']
        self.assertTrue(cmd.startswith(f'mkdir -p {ad.BUILD_TMP} && TMPDIR="$PWD/{ad.BUILD_TMP}" {ad.RUNTIME_PYTHON} -I -B -c '))
        self.assertGreater(ad.BUILD['seconds'], 0)
        ast.parse(ad._BUILD_PY)
        self.assertIn('.library()', ad._BUILD_PY)
        self.assertIn("os.path.join(os.path.abspath(a.package), '.wbtmp')", ad.RUNNER)
        self.assertEqual(ad.BUILD_TMP, '.wbtmp')

    @unittest.skipUnless(HAVE_RELEASE, 'release tree not on this machine')
    def test_skeleton_interface(self):
        from caesrbench.agentpod.tasks import c4_source_trial as st
        self.assertEqual(st.interface_problems(ad), [])
        self.assertIs(st.adapter('D10.5'), ad)

    def test_render_rejects(self):
        vals = {k: 1.0 for k in ad.KEYS}
        for bad in (float('nan'), float('inf'), 0.0, -1.0):
            with self.assertRaises(ValueError):
                ad.render('model.py', dict(vals, **{ad.KEYS[0]: bad}))
        with self.assertRaises(ValueError):
            ad.render('model.py', {k: 1.0 for k in ad.KEYS[1:]})

    def test_render_per_finger_groups_and_unit_multiplier(self):
        vals = {k: 1.0 + (i + 1) / 64 for i, k in enumerate(ad.KEYS)}
        same = dict(vals)
        for k in ad.KEYS:
            if k.startswith(('finger_', 'branch_')):
                same[k] = vals[k.replace(k.split('.')[0], k.split('.')[0][:-1] + '0')]
        self.assertNotIn('if i == 0 else', ad.render('model.py', same))
        self.assertNotIn('f==0?', ad.render('rollout.cpp', same))
        self.assertIn('if i == 0 else', ad.render('model.py', vals))
        self.assertIn('f==0?', ad.render('rollout.cpp', vals))
        unit = dict(vals, **{'supply.pump_gain': 1.0})
        self.assertNotIn('*1.0*', ad.render('rollout.cpp', unit))
        self.assertIn('*' + repr(vals['supply.pump_gain']) + '*', ad.render('rollout.cpp', vals))

    def test_render_places_every_quantity(self):
        # distinct synthetic values: each key must appear in exactly one of the two templates' renderings
        vals = {k: 1.0 + (i + 1) / 64 for i, k in enumerate(ad.KEYS)}
        text = ad.render('model.py', vals) + ad.render('rollout.cpp', vals)
        self.assertNotIn('@', text)
        for k in ad.KEYS:
            self.assertIn(repr(vals[k]), text, k)
        compile(ad.render('model.py', vals), 'model.py', 'exec', dont_inherit=True)

    def test_build_package_on_synthetic_tree(self):
        vals = {k: 2.0 + (i + 1) / 32 for i, k in enumerate(ad.KEYS)}
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / 'tree'
            tree.mkdir()
            for n in ad.PACKAGE_FROM_TREE:
                (tree / n).write_text(f'# synthetic {n}\n')
            (tree / 'schema.py').write_text('# must not be copied\n')
            out = ad.build_package(Path(tmp) / 'pkg', vals, tree)
            self.assertEqual(sorted(p.name for p in out.iterdir()), sorted(ad.PACKAGE_FILES))
            for n in ad.PACKAGE_FROM_TREE:
                self.assertEqual((out / n).read_text(), f'# synthetic {n}\n')
            for n in ad.PACKAGE_OURS:
                self.assertEqual((out / n).read_bytes(), (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_bytes())
            for n in ad.PACKAGE_RENDERED:
                self.assertEqual((out / n).read_text(), ad.render(n, vals))
            # rebuilding replaces the directory
            (out / 'stray.py').write_text('')
            out = ad.build_package(out, vals, tree)
            self.assertFalse((out / 'stray.py').exists())

    def test_templates_only_differ_by_literals(self):
        # the delivered package files are the templates rendered with the release's original values
        if not HAVE_RELEASE:
            self.skipTest('release tree not on this machine')
        orig = ad.original_values()
        for n in ad.PACKAGE_RENDERED:
            self.assertEqual(ad.render(n, orig), (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_text())


@unittest.skipUnless(HAVE_RELEASE, 'release tree not on this machine')
class PublicFormTest(unittest.TestCase):
    def test_overrides_and_omit(self):
        overrides, omit = ad.public_form()
        public = ad.release().public
        for rel, p in overrides.items():
            self.assertTrue(Path(p).is_file(), rel)
            self.assertNotIn(rel, omit)
        for rel in omit:
            self.assertTrue((public / rel).is_file(), rel)
        for rel in ad.OMIT_FILES:
            self.assertIn(rel, omit)
        self.assertTrue(any(r.startswith('caesrbench/tasks/c4_common/') for r in omit))
        files = ad.delivered_files()
        for n in ad.PACKAGE_FILES:
            self.assertIn(f'{ad.PACKAGE_DIR}/{n}', files)
        for n in ('schema.py', 'field_api.py', 'field_contract.json'):
            self.assertNotIn(f'{ad.PACKAGE_DIR}/{n}', files)

    def test_no_parameter_list_names_or_count(self):
        from caesrbench.agentpod.tasks import c4_delivery_check as dc
        hits = []
        for rel, p in ad.delivered_files().items():
            if Path(p).suffix.lower() not in TEXT or rel == ad.MANIFEST:
                continue
            for k, line in enumerate(Path(p).read_text(errors='ignore').splitlines(), 1):
                if any(w in line for w in FORMER_NAMES + REMOVED) or dc.D10_COUNT.search(line):
                    hits.append((rel, k, line.strip()[:100]))
        self.assertEqual(hits, [])

    def test_manifest_lists_delivered_files(self):
        self.assertEqual(json.loads((ad.OVERRIDE_DIR / ad.MANIFEST).read_text()), ad.manifest())
        m = ad.manifest()
        self.assertNotIn('field_contract_sha256', m)
        self.assertNotIn(ad.MANIFEST, m['files'])

    def test_texts(self):
        task = (ad.OVERRIDE_DIR / 'TASK.md').read_text()
        self.assertIn('/work/submission/sim', task)
        self.assertIn('about 5 times', task)
        self.assertIn('which and how many is not given', task)
        cfg = json.loads((ad.OVERRIDE_DIR / 'instruction_config.json').read_text())
        self.assertEqual(cfg['submission_path'], '/work/submission/sim/')
        self.assertNotIn('contract_sha256', cfg)
        self.assertEqual(cfg['evidence_sources'], ['initialization.json'])
        iface = (ad.OVERRIDE_DIR / 'INTERFACE.md').read_text()
        self.assertIn('Calls the evaluation uses', iface)
        self.assertIn("native.rollout(w, controls, 400)", iface)
        ev = json.loads((ad.OVERRIDE_DIR / 'evidence_manifest.json').read_text())
        self.assertEqual([s['path'] for s in ev['instruction_index']['sources']], ['initialization.json'])

    def test_no_bare_quantity_table_in_package(self):
        # no named container; per-finger quantities with equal values are single literals (no
        # per-finger expression of equal numbers), and no multiplier of 1 is written
        text = (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / 'model.py').read_text()
        cpp = (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / 'rollout.cpp').read_text()
        self.assertIsNone(re.search(r'\bp\[', text))
        self.assertNotIn('const double* p', cpp)
        self.assertNotIn('if i == 0 else', text)
        self.assertNotIn('f==0?', cpp)
        self.assertIsNone(re.search(r'\*1\.0\b', cpp))

    def test_normalized_release_files_differ_only_in_number_form(self):
        import shutil
        for n in ad.PACKAGE_NORMALIZED:
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / n
                shutil.copyfile(ad.release().public / ad.PACKAGE_DIR / n, f)
                self.assertGreater(st.normalize_literals(f), 0, n)
                want = f.read_text()
                if n in DOCSTRING_EDITS:      # plus one docstring-only edit (names no undelivered file)
                    old, new = DOCSTRING_EDITS[n]
                    self.assertEqual(want.count(old), 1)
                    want = want.replace(old, new)
                tracked = (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_text()
                self.assertEqual(tracked, want, n)

    def test_docstring_edits_change_no_code(self):
        def code(text):
            tree = ast.parse(text)
            body = tree.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                body = body[1:]
            return ast.dump(ast.Module(body=body, type_ignores=[]))
        for n, (old, new) in DOCSTRING_EDITS.items():
            tracked = (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / n).read_text()
            self.assertIn(new, ast.get_docstring(ast.parse(tracked), clean=False))
            self.assertEqual(code(tracked), code(tracked.replace(new, old)))
            self.assertNotIn('check_hardware', tracked)

    def test_delivered_literals_one_form_and_no_imports_of_omitted_modules(self):
        overrides, omit = ad.public_form()
        self.assertEqual(st.delivered_literal_problems(ad, overrides), [])
        self.assertEqual(st.missing_import_problems(ad.release().public, overrides, omit), [])
        self.assertIn('c4_metric.json', omit)
        self.assertFalse(hasattr(ad, 'LITERAL_DIGITS_LIMIT'))

    def test_cpp_literals_one_form(self):
        # the machine check reads Python only: every floating-point literal of rollout.cpp (outside
        # comments) is written as the repr of its value, with at most 9 significant digits
        cpp = (ad.OVERRIDE_DIR / ad.PACKAGE_DIR / 'rollout.cpp').read_text()
        code = '\n'.join(line.split('//')[0] for line in cpp.splitlines())
        for lit in re.findall(r'(?<![\w.])(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?(?![\w.])|(?<![\w.])\d+[eE][+-]?\d+', code):
            self.assertEqual(lit, repr(float(lit)))
            self.assertLessEqual(len(lit.split('e')[0].replace('.', '').strip('0')), 9)


class SequencesTest(unittest.TestCase):
    def setUp(self):
        if not ad.sequences_file().is_file():
            self.skipTest('private sequence file not on this machine')

    def test_delivered_bytes_hold_only_controls(self):
        import re as _re
        bad = _re.compile(r'window|score|truth|onset|expected|reference|limit', _re.I)
        keys = set()

        def walk(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    keys.add(k)
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(json.loads(ad.sequences_bytes()))
        self.assertEqual(sorted(k for k in keys if bad.search(k)), [])
        self.assertEqual(keys, {'version', 'sequences', 'name', 'object', 'kind', 'mass', 'yaw', 'duration_s',
                                'channels', 't', 'v', 'hold'})

    def test_pin_and_shapes(self):
        data = json.loads(ad.sequences_bytes())
        seqs = data['sequences']
        self.assertEqual(hashlib.sha256(ad.sequences_file().read_bytes()).hexdigest(), ad.SEQUENCES_SHA256)
        self.assertEqual(len(seqs), len(ad.SEQUENCE_SECONDS_LIMITS))
        self.assertTrue(4 <= len(seqs) <= 6)
        for s, f, w in zip(seqs, ad.expected_frames(), ad.scored_windows()):
            self.assertLessEqual(s['duration_s'], 8.0)
            self.assertEqual(len(s['channels']), 9)
            self.assertEqual(f, round(s['duration_s'] / ad.DT) // ad.STRIDE + 1)
            self.assertIsNone(w)
            self.assertIn(s['object']['kind'], ('teapot', 'figurine'))


if __name__ == '__main__':
    unittest.main()
