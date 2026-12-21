"""Model-free tests of the D1.4 person-geometry code patch (``tasks/c1_d14_person_patch.*``);
no cluster, no Blender. The frozen release is only read; scorer copies live under TMPDIR."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import c1_d14_person_patch as pp

sha = lambda b: hashlib.sha256(b).hexdigest()


def _published():
    from caesrbench.agentpod.tasks import d1
    return d1.ROWS['D1.4'].published


HAVE_RELEASE = (_published() / 'verified.json').is_file()


def _tmp():
    return tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))


def runtime_copy(dest: Path, *, patched: bool, patch: dict | None = None) -> dict:
    """COPY (never link) the python files of the D1.4 judge ``/stage/runtime/caesrbench`` tree into
    ``dest``; with ``patched`` apply the patch there. Returns the manifest."""
    from caesrbench.agentpod.tasks import d1
    pkg = _published() / 'package'
    manifest = {}
    for guest, rel in d1.stage_sources('D1.4', 'judge_score').items():
        if guest.startswith('/stage/runtime/caesrbench/'):
            r = guest[len('/stage/runtime/'):]
            (dest / r).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pkg / rel, dest / r)
            manifest[r] = sha((dest / r).read_bytes())
    if patched:
        pp.apply_patch(dest, manifest, patch)
    return manifest


class PatchListTests(unittest.TestCase):
    def test_shape(self):
        p = pp.load_patch()
        self.assertEqual(p['name'], 'd14-person-geometry-v1')
        self.assertIn('only the people are scored', p['note'])
        self.assertIn('neither scored nor penalised', p['note'])
        self.assertEqual(p['runtime_root'], '/stage/runtime')
        files = [e['file'] for e in p['files']]
        self.assertEqual(files, ['caesrbench/tasks/d1_common/evaluation.py',
                                 'caesrbench/tasks/d1_4_multi_human/scoring.py'])
        purposes = [e['purpose'] for e in p['files'][0]['edits']]
        self.assertEqual(sum(x.startswith('silhouette:') for x in purposes), 1)   # reviewable in isolation

    def test_load_patch_rejects_bad_shapes(self):
        good = json.loads(pp.PATCH_PATH.read_text())
        bad = [dict(good, name='other'), dict(good, files=[]), dict(good, runtime_root='/x')]
        for mutate in ('file', 'frozen_sha256', 'edits'):
            e = dict(good['files'][0])
            e[mutate] = '../x' if mutate == 'file' else ('zz' if mutate == 'frozen_sha256' else [])
            bad.append(dict(good, files=[e]))
        bad.append(dict(good, files=[good['files'][0], good['files'][0]]))
        with _tmp() as d:
            for i, data in enumerate(bad):
                path = Path(d) / f'{i}.json'
                path.write_text(json.dumps(data))
                with self.assertRaises(pp.PatchError, msg=i):
                    pp.load_patch(path)

    @unittest.skipUnless(HAVE_RELEASE, 'frozen D1.4 release not present')
    def test_frozen_release_and_copies(self):
        p = pp.load_patch()
        self.assertEqual(pp.verify_frozen(_published(), p), [e['package_path'] for e in p['files']])
        from caesrbench.agentpod.tasks import d1
        src = d1.stage_sources('D1.4', 'judge_score')
        with _tmp() as d:
            for e in p['files']:
                self.assertEqual(src['/stage/runtime/' + e['file']], e['package_path'])   # guest path mapping
                copy = Path(d) / Path(e['file']).name
                shutil.copyfile(_published() / 'package' / e['package_path'], copy)
                text = copy.read_text()
                for edit in e['edits']:
                    self.assertEqual(text.count(edit['old']), 1, edit['purpose'])
                    text = text.replace(edit['old'], edit['new'])
                self.assertEqual(sha(text.encode()), e['patched_sha256'])
                self.assertEqual(sha(copy.read_bytes()), e['frozen_sha256'])


def _toy_patch(frozen: dict, edits: dict) -> dict:
    files = []
    for rel, data in frozen.items():
        text = data.decode()
        for old, new in edits[rel]:
            text = text.replace(old, new)
        files.append(dict(file=rel, package_path='p/' + rel, frozen_sha256=sha(data),
                          patched_sha256=sha(text.encode()), edits=[dict(old=o, new=n) for o, n in edits[rel]]))
    return dict(name=pp.NAME, sha256='0' * 64, files=files)


class ApplyPatchTests(unittest.TestCase):
    FROZEN = {'a/one.py': b'x = 1\ny = 2\n', 'b/two.py': b'def f():\n    return 3\n'}
    EDITS = {'a/one.py': [('y = 2\n', 'y = 20\n')], 'b/two.py': [('return 3', 'return 30')]}

    def _setup(self, d):
        store, tree = Path(d) / 'frozen', Path(d) / 'tree'
        manifest = {}
        for rel, data in self.FROZEN.items():
            (store / rel).parent.mkdir(parents=True, exist_ok=True)
            (store / rel).write_bytes(data)
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            os.link(store / rel, tree / rel)          # as d1.guest_trees lays the runtime out
            manifest[rel] = sha(data)
        return store, tree, manifest

    def test_hard_links_untouched_and_manifest_updated(self):
        with _tmp() as d:
            store, tree, manifest = self._setup(d)
            inodes = {rel: os.stat(store / rel).st_ino for rel in self.FROZEN}
            patch = _toy_patch(self.FROZEN, self.EDITS)
            rec = pp.apply_patch(tree, manifest, patch)
            self.assertEqual(rec['name'], pp.NAME)
            for rel, data in self.FROZEN.items():
                self.assertEqual((store / rel).read_bytes(), data)                 # frozen file intact
                self.assertEqual(os.stat(store / rel).st_ino, inodes[rel])
                self.assertEqual(os.stat(store / rel).st_nlink, 1)                 # link replaced
                self.assertNotEqual(os.stat(tree / rel).st_ino, inodes[rel])
                self.assertEqual(sha((tree / rel).read_bytes()), manifest[rel])
            self.assertEqual((tree / 'a/one.py').read_text(), 'x = 1\ny = 20\n')
            self.assertEqual(rec['files'], [dict(file=e['file'], frozen_sha256=e['frozen_sha256'],
                                                 patched_sha256=e['patched_sha256']) for e in patch['files']])
            self.assertEqual(sorted(p.name for p in (tree / 'a').iterdir()), ['one.py'])   # no temp files left

    def _refused(self, patch, manifest=None):
        with _tmp() as d:
            store, tree, m = self._setup(d)
            m = manifest if manifest is not None else m
            before = {rel: ((tree / rel).read_bytes(), os.stat(tree / rel).st_ino) for rel in self.FROZEN}
            snapshot = dict(m)
            with self.assertRaises(pp.PatchError):
                pp.apply_patch(tree, m, patch)
            for rel in self.FROZEN:     # nothing replaced (also not the file before the bad one)
                self.assertEqual(((tree / rel).read_bytes(), os.stat(tree / rel).st_ino), before[rel])
                self.assertEqual((store / rel).read_bytes(), self.FROZEN[rel])
            self.assertEqual(m, snapshot)

    def test_wrong_frozen_hash(self):
        patch = _toy_patch(self.FROZEN, self.EDITS)
        patch['files'][1]['frozen_sha256'] = '1' * 64
        self._refused(patch)

    def test_manifest_mismatch(self):
        patch = _toy_patch(self.FROZEN, self.EDITS)
        self._refused(patch, manifest={'a/one.py': '2' * 64, 'b/two.py': sha(self.FROZEN['b/two.py'])})

    def test_missing_old(self):
        patch = _toy_patch(self.FROZEN, self.EDITS)
        patch['files'][1]['edits'][0]['old'] = 'not there'
        self._refused(patch)

    def test_duplicate_old(self):
        frozen = dict(self.FROZEN, **{'b/two.py': b'z = 3\nz = 3\n'})
        patch = _toy_patch(frozen, {'a/one.py': self.EDITS['a/one.py'], 'b/two.py': [('z = 3\n', 'z = 4\n')]})
        with _tmp() as d:
            store, tree, manifest = self._setup(d)
            (tree / 'b/two.py').unlink()
            (tree / 'b/two.py').write_bytes(frozen['b/two.py'])
            manifest['b/two.py'] = sha(frozen['b/two.py'])
            with self.assertRaises(pp.PatchError) as cm:
                pp.apply_patch(tree, manifest, patch)
            self.assertIn('occurs 2 times', str(cm.exception))
            self.assertEqual((tree / 'a/one.py').read_bytes(), self.FROZEN['a/one.py'])

    def test_wrong_patched_hash(self):
        patch = _toy_patch(self.FROZEN, self.EDITS)
        patch['files'][0]['patched_sha256'] = '3' * 64
        self._refused(patch)


# --------------------------------------------------------------------------- scorer behaviour
# Runs in a separate interpreter (-I: no PYTHONPATH, no user site) with ONLY the scorer copy on
# sys.path. Blender-only parts are replaced: the surface query by an exact brute-force query,
# capture validation, camera and body diagnostics by stubs, and for appearance() the renderer
# (bpy, load_scene, render_camera) by a fake that writes known silhouette/instance passes.
PROBE = r'''
import json, sys, types
rt, case, out = sys.argv[1:4]
sys.path.insert(0, rt)
import numpy as np
from PIL import Image
import caesrbench.tasks.d1_common.evaluation as ev


def closest_triangles(p, tri):
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]; ab = b - a; ac = c - a; ap = p - a
    d00 = np.einsum('ij,ij->i', ab, ab); d01 = np.einsum('ij,ij->i', ab, ac)
    d11 = np.einsum('ij,ij->i', ac, ac); d20 = np.einsum('ij,ij->i', ap, ab); d21 = np.einsum('ij,ij->i', ap, ac)
    denom = d00 * d11 - d01 * d01
    good = denom > 1e-30; safe = np.where(good, denom, 1)
    v = (d11 * d20 - d01 * d21) / safe; w = (d00 * d21 - d01 * d20) / safe
    inside = good & (v >= 0) & (w >= 0) & (v + w <= 1)
    cands = []
    for s, e in ((a, b), (b, c), (c, a)):
        edge = e - s; dd = np.einsum('ij,ij->i', edge, edge)
        t = np.clip(np.einsum('ij,ij->i', p - s, edge) / np.maximum(dd, 1e-300), 0, 1)
        cands.append(s + t[:, None] * edge)
    cands.append(a + v[:, None] * ab + w[:, None] * ac)
    pts = np.stack(cands, axis=1); dist = np.sum((pts - p[:, None, :]) ** 2, axis=2); dist[~inside, 3] = np.inf
    return pts[np.arange(len(tri)), np.argmin(dist, axis=1)]


class Brute:
    def __init__(self, vertices, faces):
        self.tri = np.asarray(vertices, float)[np.asarray(faces, np.int64)]
        if self.tri.ndim != 3 or not len(self.tri):
            raise ValueError('Invalid reference triangles')

    def query(self, points):
        p = np.asarray(points, float).reshape(-1, 3); k = len(self.tri)
        c = closest_triangles(np.repeat(p, k, 0), np.tile(self.tri, (len(p), 1, 1))).reshape(len(p), k, 3)
        j = np.argmin(np.sum((c - p[:, None]) ** 2, axis=2), axis=1)
        return c[np.arange(len(p)), j]

    def distance(self, points):
        return np.linalg.norm(np.asarray(points, float) - self.query(points), axis=1)


ev.Surface = Brute
ev.validate_capture = lambda *a, **k: None
ev.camera_diagnostics = lambda *a, **k: []
import caesrbench.tasks.d1_4_multi_human.evaluation as e14
e14.body_diagnostics = lambda *a, **k: dict(artifact_success=0, status='stubbed', matches=[])
result = {'patched': hasattr(ev, 'person_geometry_rule'), 'evaluate': {}, 'silhouette': {}, 'summarize': {}}
captures = json.load(open(case + '/captures.json'))
for name, capture in captures.items():
    r = ev.evaluate(capture, case, sample_count=2000)
    result['evaluate'][name] = dict(scale=r['alignment']['scale'], geometry=r['geometry_diagnostic'],
                                    recall=r['recall_distance_mean'], rule=r.get('person_geometry_rule'),
                                    has_rule_key='person_geometry_rule' in r)

# appearance(): fake renderer, real silhouette post-processing
sys.modules['bpy'] = types.ModuleType('bpy')
import caesrbench.domains.mesh_renderer as mr
import caesrbench.tasks.d1_common.perceptual as perceptual
perceptual.compare = lambda *a, **k: dict(status='stubbed')


def fake_render(scene, record, target, *, width, height, auxiliary_output=None, **kw):
    Image.fromarray(np.zeros((height, width, 3), np.uint8)).save(target)
    silhouette = np.zeros((height, width), bool); instance = np.zeros((height, width), np.int32)
    silhouette[:, :width // 2] = True                  # context geometry (pass index 0)
    silhouette[2:6, 9:13] = True; instance[2:6, 9:13] = 1   # person-bound geometry
    silhouette[2:4, 5:7] = True; instance[2:4, 5:7] = 2     # person in front of context
    np.savez(auxiliary_output, silhouette=silhouette, depth=silhouette.astype(np.float32), instance_index=instance)


mr.load_scene = lambda capture, texture_root=None: types.SimpleNamespace(cycles=types.SimpleNamespace())
mr.render_camera = fake_render
for name in ('people_and_context', 'no_person_binding'):
    a = ev.appearance(captures[name], case, dict(rotation=np.eye(3).tolist(), translation=[0, 0, 0], scale=1.0),
                      out + '/renders-' + name, samples=128)
    result['silhouette'][name] = a['views'][0]['silhouette']

# summarize(): the union-silhouette policy check
import caesrbench.tasks.d1_4_multi_human.scoring as scoring
for rule in ('none', 'person', 'fallback'):
    for policy in ('all_submitted_geometry_including_context', 'person_bound_geometry_only'):
        views = [dict(id=i, samples=128, silhouette=dict(silhouette_iou=.5, prediction_policy=policy),
                      reconstruction=dict(status='unavailable')) for i in ('h0', 'h1')]
        report = dict(task_id='D1.4', status='evaluated_engineering', appearance=dict(views=views),
                      body=dict(artifact_success=0), geometry_diagnostic=.5)
        if rule != 'none':
            report['person_geometry_rule'] = dict(patch='d14-person-geometry-v1', person_meshes=2, context_meshes=1,
                                                  fallback_all_meshes=rule == 'fallback')
        scoring.summarize(report, ['h0', 'h1'])
        result['summarize'][rule + '/' + policy] = report.get('primary_score_reason')
json.dump(result, open(out + '/result.json', 'w'), indent=1, default=float)
'''


def _box(center, size):
    import numpy as np
    c, s = np.asarray(center, float), np.asarray(size, float) / 2
    v = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float) * s + c
    t = [[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
         [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]]
    return v, np.asarray(t)


def _merge(parts):
    import numpy as np
    vs, ts, off = [], [], 0
    for v, t in parts:
        vs.append(v); ts.append(t + off); off += len(v)
    return np.concatenate(vs), np.concatenate(ts)


def synthetic_case(root: Path) -> None:
    """A synthetic two-person reference (boxes) and four synthetic captures."""
    import numpy as np
    from PIL import Image
    people = [_merge([_box((-.6, 0, .85), (.5, .3, 1.7)), _box((-.6, .05, 1.85), (.25, .25, .25))]),
              _merge([_box((.6, 0, .8), (.45, .35, 1.6)), _box((.62, 0, 1.75), (.22, .22, .22))])]
    rng = np.random.default_rng(5)
    points, labels = [], []
    for label, (v, t) in enumerate(people):
        tri = v[t]
        area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
        ids = rng.choice(len(tri), 3000, p=area / area.sum())
        u = np.sqrt(rng.random(3000)); w = rng.random(3000)
        points.append((1 - u[:, None]) * tri[ids, 0] + (u * (1 - w))[:, None] * tri[ids, 1] + (u * w)[:, None] * tri[ids, 2])
        labels.append(np.full(3000, label))
    points = np.concatenate(points); labels = np.concatenate(labels)
    rv, rt = _merge(people)
    (root / 'private').mkdir(parents=True); (root / 'public').mkdir()
    np.savez(root / 'private/reference.npz', points=points, labels=labels, vertices=rv, triangles=rt)
    scale = float(np.linalg.norm(np.ptp(points, axis=0)))
    hidden = [dict(id='h0', fx=10., fy=10., cx=8., cy=4., skew=0, distortion=[0] * 5, width=16, height=8,
                   world_from_camera=np.eye(4).tolist(), image='private/h0.png', silhouette_mask='private/h0_sil.png')]
    (root / 'private/reference.json').write_text(json.dumps(dict(
        task_id='D1.4', distance_bands=[.01, .02, .05], normalization_scale=scale, reference_kind='mesh',
        cameras=dict(inputs=[], hidden=hidden))))
    Image.fromarray(np.zeros((8, 16, 3), np.uint8)).save(root / 'private/h0.png')
    sil = np.zeros((8, 16), np.uint8); sil[2:6, 9:13] = 255; sil[2:4, 5:7] = 255
    Image.fromarray(sil).save(root / 'private/h0_sil.png')
    (root / 'public/observations.json').write_text(json.dumps([dict(id='v0')]))
    (root / 'public/task_profile.json').write_text(json.dumps(dict(task_id='D1.4', shared_intrinsics=True,
                                                                   image_sizes={})))
    # submission: the people under a similarity (scale 1 in the reference frame) + a large floor
    angle = np.radians(30)
    rot = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    move = lambda v: v @ rot.T + np.array([2., -1., 0.])
    sub_people = [dict(vertices=move(v).tolist(), triangles=t.tolist()) for v, t in people]
    centre = move(np.array([[0., 0., 0.]]))[0]
    floor = dict(vertices=(centre + np.array([[-20, -20, 0], [20, -20, 0], [20, 20, 0], [-20, 20, 0.]])).tolist(),
                 triangles=[[0, 1, 2], [0, 2, 3]])
    human = lambda links: dict(schema_version='x', mesh_person_ids=links, bodies_json='{}', bodies_sha256='',
                               artifact_error=None)
    captures = {
        'people_and_context': dict(meshes=[*sub_people, floor], cameras=[], human=human(['p0', 'p1', None])),
        'people_only': dict(meshes=sub_people, cameras=[], human=human(['p0', 'p1'])),
        'no_person_binding': dict(meshes=[*sub_people, floor], cameras=[], human=human([None, None, None])),
        'no_human': dict(meshes=[*sub_people, floor], cameras=[]),
    }
    (root / 'captures.json').write_text(json.dumps(captures))


@unittest.skipUnless(HAVE_RELEASE, 'frozen D1.4 release not present')
class PatchedScorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        root = Path(cls.tmp.name)
        synthetic_case(root / 'case')
        (root / 'probe.py').write_text(PROBE)
        cls.results = {}
        for patched in (False, True):
            rt = root / ('rt-patched' if patched else 'rt-frozen')
            runtime_copy(rt, patched=patched)
            out = root / ('out-patched' if patched else 'out-frozen')
            out.mkdir()
            env = {k: v for k, v in os.environ.items() if k in ('PATH', 'TMPDIR', 'LANG', 'HOME')}
            proc = subprocess.run([sys.executable, '-I', '-B', str(root / 'probe.py'), str(rt), str(root / 'case'),
                                   str(out)], cwd=root, env=env, capture_output=True, text=True, timeout=900)
            if proc.returncode:
                raise AssertionError(proc.stderr[-4000:])
            cls.results[patched] = json.loads((out / 'result.json').read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_copies_are_the_intended_versions(self):
        self.assertEqual((self.results[False]['patched'], self.results[True]['patched']), (False, True))

    def test_registration_with_context_mesh(self):
        frozen, patched = (self.results[p]['evaluate']['people_and_context'] for p in (False, True))
        self.assertLess(abs(patched['scale'] - 1), .05, patched)
        self.assertGreater(abs(frozen['scale'] - 1), .3, frozen)
        self.assertGreater(patched['geometry'], frozen['geometry'])
        self.assertEqual(patched['rule'], dict(patch='d14-person-geometry-v1', person_meshes=2, context_meshes=1,
                                               fallback_all_meshes=False))
        self.assertFalse(frozen['has_rule_key'])

    def test_people_only_capture_unchanged(self):
        frozen, patched = (self.results[p]['evaluate']['people_only'] for p in (False, True))
        for key in ('scale', 'geometry', 'recall'):
            self.assertEqual(frozen[key], patched[key], key)
        self.assertEqual(patched['rule']['fallback_all_meshes'], False)

    def test_no_person_binding_falls_back(self):
        for name in ('no_person_binding', 'no_human'):
            frozen, patched = (self.results[p]['evaluate'][name] for p in (False, True))
            for key in ('scale', 'geometry', 'recall'):
                self.assertEqual(frozen[key], patched[key], (name, key))
            self.assertEqual(patched['rule'], dict(patch='d14-person-geometry-v1', person_meshes=0, context_meshes=3,
                                                   fallback_all_meshes=True))
        # fallback = the frozen (collapsed) registration of the same geometry
        self.assertEqual(self.results[True]['evaluate']['no_person_binding']['scale'],
                         self.results[False]['evaluate']['people_and_context']['scale'])

    def test_union_silhouette(self):
        frozen = self.results[False]['silhouette']
        patched = self.results[True]['silhouette']
        # person-bound pixels exactly match the reference union: IoU 1 with the patch
        self.assertEqual(patched['people_and_context']['silhouette_iou'], 1.0)
        self.assertEqual(patched['people_and_context']['prediction_policy'], 'person_bound_geometry_only')
        self.assertLess(frozen['people_and_context']['silhouette_iou'], .5)
        self.assertEqual(frozen['people_and_context']['prediction_policy'], 'all_submitted_geometry_including_context')
        # no person binding: unchanged (all geometry)
        self.assertEqual(patched['no_person_binding'], frozen['no_person_binding'])
        self.assertEqual(frozen['people_and_context'], frozen['no_person_binding'])

    def test_summarize_policy(self):
        ok = 'Balanced reference-person color comparison is unavailable'   # first check after the policy
        frozen, patched = self.results[False]['summarize'], self.results[True]['summarize']
        allp, person = 'all_submitted_geometry_including_context', 'person_bound_geometry_only'
        for rule in ('none', 'person', 'fallback'):
            self.assertEqual(frozen[f'{rule}/{allp}'], ok)
            self.assertEqual(frozen[f'{rule}/{person}'], 'Union silhouette must include all submitted geometry')
        self.assertEqual(patched[f'none/{allp}'], ok)
        self.assertEqual(patched[f'fallback/{allp}'], ok)
        self.assertEqual(patched[f'person/{person}'], ok)
        self.assertEqual(patched[f'none/{person}'], 'Union silhouette must include all submitted geometry')
        self.assertEqual(patched[f'fallback/{person}'], 'Union silhouette must include all submitted geometry')
        self.assertIn('person-bound geometry', patched[f'person/{allp}'])


# --------------------------------------------------------------------------- patch v2 (half-turn tie)
V1_LIST_SHA256 = '4fa9df87244c44161870f5c1700764b36478653962b147cb1575312de213a876'
V2_HASHES = {   # file: (frozen_sha256, patched_sha256)
    'caesrbench/tasks/d1_common/evaluation.py': (
        '4ad0c25f48176d8b96016ea8786ea02ddca4a5db222abfc0ab64c227b8eb5f09',
        'c7ea186d1ca4def83ac48b2b3d9fef072bcaeb0348eb786bb638fdcdcb793cd0'),
    'caesrbench/tasks/d1_4_multi_human/scoring.py': (
        '661cb9569b714074e4f9031da254da6259ea919603289d0ca8257b1a2fe5c5bf',
        '185442d849211c90c0a2839ed09e76a2e9342588fa0a789a6b2d335019481f5e'),
    'caesrbench/tasks/d1_common/judge.py': (
        'c186453daafa4b671f10afffbbd345eafdf7e49ebf066cea360f2adb8104ab39',
        '3770e3939d43d21d62e086bec2e37fe6e7c5a2faae94ab5ccd3ea1d48a7ce60b'),
}
HELPER_ANCHOR = 'def appearance(capture,case_root,alignment,output_dir,'


def v2_helpers(person_rule=None) -> dict:
    """The helper functions the v2 list inserts into evaluation.py, executed in a namespace with
    numpy, ``apply`` and (a stub of) v1's ``person_geometry_rule``."""
    import numpy as np
    v2 = pp.load_patch(name=pp.NAME_V2)
    entry = next(e for e in v2['files'] if e['file'] == 'caesrbench/tasks/d1_common/evaluation.py')
    edit = next(e for e in entry['edits'] if e['old'] == HELPER_ANCHOR)
    ns = {'np': np, 'apply': lambda points, t: t['scale'] * (np.asarray(points) @ np.asarray(t['rotation']).T)
          + t['translation'], 'person_geometry_rule': person_rule or (lambda capture: ({}, []))}
    exec(compile(edit['new'][:-len(HELPER_ANCHOR)], 'v2-helpers', 'exec'), ns)
    return ns


class PatchListV2Tests(unittest.TestCase):
    def test_v1_list_bytes_unchanged(self):
        self.assertEqual(sha(pp.PATCH_PATH.read_bytes()), V1_LIST_SHA256)
        self.assertEqual(pp.load_patch()['sha256'], V1_LIST_SHA256)          # default is still v1
        self.assertEqual(pp.load_patch(name=pp.NAME)['sha256'], V1_LIST_SHA256)

    def test_registry_and_names(self):
        self.assertEqual(pp.PATCHES, {'d14-person-geometry-v1': pp.PATCH_PATH,
                                      'd14-person-geometry-v2': pp.PATCH_PATH_V2})
        self.assertEqual(pp.PATCH_PATH_V2.name, 'c1_d14_person_patch_v2.json')
        self.assertEqual(pp.load_patch(name=pp.NAME_V2)['name'], 'd14-person-geometry-v2')
        with self.assertRaises(pp.PatchError):
            pp.load_patch(name='d14-person-geometry-v3')
        with self.assertRaises(pp.PatchError):
            pp.load_patch(pp.PATCH_PATH_V2)                    # the default name is v1
        with self.assertRaises(pp.PatchError):
            pp.load_patch(pp.PATCH_PATH, name=pp.NAME_V2)

    def test_v2_shape_and_note(self):
        v1, v2 = pp.load_patch(), pp.load_patch(name=pp.NAME_V2)
        self.assertEqual(v2['runtime_root'], '/stage/runtime')
        self.assertEqual({e['file']: (e['frozen_sha256'], e['patched_sha256']) for e in v2['files']}, V2_HASHES)
        by_file = {e['file']: e for e in v2['files']}
        for e in v1['files']:                         # v1's edits come first, unchanged
            self.assertEqual(by_file[e['file']]['edits'][:len(e['edits'])], e['edits'])
            self.assertEqual(by_file[e['file']]['frozen_sha256'], e['frozen_sha256'])
        self.assertEqual(by_file['caesrbench/tasks/d1_4_multi_human/scoring.py']['patched_sha256'],
                         v1['files'][1]['patched_sha256'])
        self.assertEqual(len(by_file['caesrbench/tasks/d1_common/judge.py']['edits']), 2)
        note = ' '.join(v2['note'].split())
        for text in ('only the people are scored', 'rotated by 180 degrees',
                     'reference vertical axis', 'centre of the reference people', 'at least two people',
                     'objective(two) <= 1.10 x objective(one), inclusive', 'at least 150 degrees',
                     'both solutions are evaluated completely', 'higher total score counts',
                     'equal totals select solution one', 'exactly those of d14-person-geometry-v1',
                     'alignment.half_turn_tie', 'the cameras (and the rendered views) decide indirectly',
                     'camera credit under either orientation of its camera rig'):
            self.assertIn(text, note)

    @unittest.skipUnless(HAVE_RELEASE, 'frozen D1.4 release not present')
    def test_v2_applies_to_the_frozen_release(self):
        v2 = pp.load_patch(name=pp.NAME_V2)
        self.assertEqual(pp.verify_frozen(_published(), v2), [e['package_path'] for e in v2['files']])
        with _tmp() as d:
            manifest = runtime_copy(Path(d), patched=True, patch=v2)
            for rel, (_frozen, patched) in V2_HASHES.items():
                self.assertEqual(manifest[rel], patched)
                self.assertEqual(sha((Path(d) / rel).read_bytes()), patched)
                compile((Path(d) / rel).read_text(), rel, 'exec')       # syntax only, nothing executed


class HalfTurnRuleTests(unittest.TestCase):
    """The trigger and selection functions of the v2 patch (as inserted into evaluation.py)."""

    @classmethod
    def setUpClass(cls):
        cls.h = v2_helpers()

    def test_constants(self):
        self.assertEqual((self.h['HALF_TURN_PATCH'], self.h['HALF_TURN_RATIO'], self.h['HALF_TURN_ANGLE_DEGREES']),
                         ('d14-person-geometry-v2', 1.10, 150.0))

    def test_trigger(self):
        t = self.h['half_turn_triggered']
        self.assertTrue(t(2, 1.0, 1.08, 180.0))
        self.assertTrue(t(2, 1.0, 1.10, 180.0))            # inclusive
        self.assertTrue(t(2, 0.0507, 0.0507 * 1.10, 180.0))
        self.assertFalse(t(2, 1.0, 1.12, 180.0))
        self.assertFalse(t(2, 1.0, 1.0, 149.0))
        self.assertTrue(t(2, 1.0, 1.0, 150.0))
        self.assertFalse(t(1, 1.0, 1.0, 180.0))             # one person bound
        self.assertFalse(t(0, 1.0, 1.0, 180.0))
        self.assertTrue(t(3, 1.0, 1.0, 180.0))
        self.assertTrue(t(2, 1.0, 0.9, 179.0))              # objective two lower than one

    def test_choice(self):
        c = self.h['half_turn_choice']
        self.assertEqual(c(10.0, 12.0), 'two')
        self.assertEqual(c(12.0, 10.0), 'one')
        self.assertEqual(c(10.0, 10.0), 'one')              # equal -> one
        self.assertEqual(c(None, 5.0), 'two')
        self.assertEqual(c(5.0, None), 'one')
        self.assertEqual(c(None, None), 'one')

    def _report(self, triggered, total):
        block = dict(patch='d14-person-geometry-v2', checked=True, triggered=triggered, reason=None if triggered else 'x',
                     objective_one=.05, objective_two=.051, ratio=1.02, angle_degrees=179.0, people_bound=2)
        if triggered:
            block['solution_two'] = dict(rotation=[[1, 0, 0], [0, 1, 0], [0, 0, 1]], translation=[0, 0, 0], scale=1.0)
        return dict(task_id='D1.4', total=total, alignment=dict(half_turn_tie=block))

    def _select(self, one, total_two):
        calls = []

        def evaluate_two(solution):
            calls.append(solution)
            return dict(task_id='D1.4', total=total_two, alignment=dict(half_turn_solution='two'))

        def total_of(report):
            report['candidate_primary_score'] = report['total']
            report['category_scoring'] = dict(leaves=dict(camera_position=dict(quality=report['total'] / 100)))
            return report
        return self.h['half_turn_select'](one, evaluate_two, total_of), calls

    def test_select_higher_total(self):
        for total_two, selected in ((30.0, 'two'), (10.0, 'one'), (20.0, 'one')):
            with self.subTest(total_two):
                one = self._report(True, 20.0)
                final, calls = self._select(one, total_two)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]['scale'], 1.0)
                block = final['alignment']['half_turn_tie']
                self.assertEqual((block['selected'], block['total_one'], block['total_two']), (selected, 20.0, total_two))
                self.assertEqual(final['total'], 20.0 if selected == 'one' else total_two)
                self.assertNotIn('solution_two', block)
                self.assertEqual((block['leaves_one'], block['leaves_two']),
                                 ({'camera_position': .2}, {'camera_position': total_two / 100}))
                self.assertNotIn('candidate_primary_score', final)          # totals computed on copies

    def test_not_triggered_is_unchanged(self):
        one = self._report(False, 20.0)
        before = json.loads(json.dumps(one))
        final, calls = self._select(one, 99.0)
        self.assertIs(final, one)
        self.assertEqual((final, calls), (before, []))
        no_block = dict(task_id='D1.4', alignment={})
        self.assertIs(self._select(no_block, 99.0)[0], no_block)

    def test_people_count(self):
        rule = lambda capture: ({}, [i for i, x in enumerate(capture['human']['mesh_person_ids']) if x is not None])
        h = v2_helpers(rule)
        cap = lambda links: dict(human=dict(mesh_person_ids=links))
        self.assertEqual(h['half_turn_people'](cap(['a', 'b', None])), 2)
        self.assertEqual(h['half_turn_people'](cap(['a', 'a', None])), 1)
        self.assertEqual(h['half_turn_people'](cap([None, None])), 0)

    def test_axis_and_angle(self):
        import numpy as np
        joints = np.zeros((2, 22, 3)); joints[:, 0, 2] = .9; joints[:, 12, 2] = 1.5
        joints[0, :, 0] = -.6; joints[1, :, 0] = .6
        ref = dict(smplx_reference_joints=joints, points=np.array([[-1, 0, 1], [-.2, 0, 1], [.2, 0, 1], [1, 0, 1.]]),
                   labels=np.array([0, 0, 1, 1]))
        up, centre = self.h['half_turn_axis'](ref)
        self.assertTrue(np.allclose(up, [0, 0, 1]) and np.allclose(centre, [0, 0, 1]))
        with self.assertRaises(KeyError):
            self.h['half_turn_axis'](dict(points=ref['points'], labels=ref['labels']))
        turn = np.diag([-1., -1, 1])
        self.assertAlmostEqual(self.h['half_turn_angle'](turn, np.eye(3)), 180.0)
        self.assertAlmostEqual(self.h['half_turn_angle'](np.eye(3), np.eye(3)), 0.0)


PROBE_V2 = PROBE.split("result = {'patched'")[0] + r'''
result = {'v2': hasattr(ev, 'half_turn_check'), 'captures': {}}
captures = json.load(open(case + '/captures.json'))
for name, capture in captures.items():
    r = ev.evaluate(capture, case, sample_count=2000)
    tie = r['alignment'].pop('half_turn_tie', None)
    solution = tie.pop('solution_two', None) if tie else None
    row = dict(report=r, tie=tie, has_solution=solution is not None)
    if solution is not None:
        forced = ev.evaluate(capture, case, sample_count=2000, half_turn_solution=solution)
        row['forced'] = dict(solution=forced['alignment'].get('half_turn_solution'),
                             rotation=forced['alignment']['rotation'], solution_rotation=solution['rotation'],
                             objective=forced['alignment']['objective'], solution_objective=solution['objective'],
                             has_tie='half_turn_tie' in forced['alignment'], geometry=forced['geometry_diagnostic'])
        one = ev.evaluate(capture, case, sample_count=2000)
        final = ev.half_turn_select(one, lambda s: ev.evaluate(capture, case, sample_count=2000, half_turn_solution=s),
                                    lambda rep: dict(rep, candidate_primary_score=rep['geometry_diagnostic']))
        row['selected'] = dict(block=final['alignment']['half_turn_tie'], geometry=final['geometry_diagnostic'],
                               solution=final['alignment'].get('half_turn_solution'))
    result['captures'][name] = row
json.dump(result, open(out + '/result.json', 'w'), indent=1, default=float)
'''


def symmetric_case(root: Path) -> None:
    """A synthetic two-person reference exactly symmetric under the half turn about the z axis through
    the origin (person 1 = person 0 turned), with reference joints; three captures."""
    import numpy as np
    turn = lambda v: np.asarray(v, float) * np.array([-1., -1., 1.])
    a = _merge([_box((-.6, 0, .85), (.5, .3, 1.7)), _box((-.6, .08, 1.85), (.25, .25, .25)),
                _box((-.35, .1, 1.2), (.1, .5, .1))])
    people = [a, (turn(a[0]), a[1])]
    rng = np.random.default_rng(5)
    v, t = a
    tri = v[t]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    ids = rng.choice(len(tri), 3000, p=area / area.sum())
    u = np.sqrt(rng.random(3000)); w = rng.random(3000)
    pa = (1 - u[:, None]) * tri[ids, 0] + (u * (1 - w))[:, None] * tri[ids, 1] + (u * w)[:, None] * tri[ids, 2]
    points = np.concatenate([pa, turn(pa)]); labels = np.repeat([0, 1], 3000)
    joints = np.zeros((2, 22, 3)); joints[0, 0] = (-.6, 0, .9); joints[0, 12] = (-.6, .02, 1.5)
    joints[1] = turn(joints[0])
    rv, rt = _merge(people)
    (root / 'private').mkdir(parents=True); (root / 'public').mkdir()
    np.savez(root / 'private/reference.npz', points=points, labels=labels, vertices=rv, triangles=rt,
             smplx_reference_joints=joints)
    scale = float(np.linalg.norm(np.ptp(points, axis=0)))
    (root / 'private/reference.json').write_text(json.dumps(dict(
        task_id='D1.4', distance_bands=[.01, .02, .05], normalization_scale=scale, reference_kind='mesh',
        cameras=dict(inputs=[], hidden=[]))))
    (root / 'public/observations.json').write_text(json.dumps([dict(id='v0')]))
    (root / 'public/task_profile.json').write_text(json.dumps(dict(task_id='D1.4', shared_intrinsics=True,
                                                                   image_sizes={})))
    angle = np.radians(30)
    rot = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    move = lambda v: v @ rot.T + np.array([2., -1., 0.])
    sub = [dict(vertices=move(v).tolist(), triangles=t.tolist()) for v, t in people]
    human = lambda links: dict(schema_version='x', mesh_person_ids=links, bodies_json='{}', bodies_sha256='',
                               artifact_error=None)
    (root / 'captures.json').write_text(json.dumps({
        'sym_two_people': dict(meshes=sub, cameras=[], human=human(['p0', 'p1'])),
        'sym_one_person': dict(meshes=sub, cameras=[], human=human(['p0', 'p0'])),
        'no_binding': dict(meshes=sub, cameras=[], human=human([None, None])),
    }))


@unittest.skipUnless(HAVE_RELEASE, 'frozen D1.4 release not present')
class PatchedScorerV2Tests(unittest.TestCase):
    """The v2-patched scorer copy (separate interpreter, stubs as in PatchedScorerTests): solution one and
    every reported value are those of v1; the half-turn block; the forced solution two."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        root = Path(cls.tmp.name)
        cls.results = {}
        for case_name, make in (('asym', synthetic_case), ('sym', symmetric_case)):
            make(root / case_name)
            (root / 'probe.py').write_text(PROBE_V2)
            for version in ('v1', 'v2'):
                rt = root / f'rt-{case_name}-{version}'
                runtime_copy(rt, patched=True, patch=pp.load_patch(name=pp.NAME if version == 'v1' else pp.NAME_V2))
                out = root / f'out-{case_name}-{version}'
                out.mkdir()
                env = {k: v for k, v in os.environ.items() if k in ('PATH', 'TMPDIR', 'LANG', 'HOME')}
                proc = subprocess.run([sys.executable, '-I', '-B', str(root / 'probe.py'), str(rt), str(root / case_name),
                                       str(out)], cwd=root, env=env, capture_output=True, text=True, timeout=900)
                if proc.returncode:
                    raise AssertionError(proc.stderr[-4000:])
                cls.results[case_name, version] = json.loads((out / 'result.json').read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_versions(self):
        for case_name in ('asym', 'sym'):
            self.assertEqual((self.results[case_name, 'v1']['v2'], self.results[case_name, 'v2']['v2']), (False, True))

    def test_solution_one_report_identical_to_v1(self):
        for case_name in ('asym', 'sym'):
            v1, v2 = self.results[case_name, 'v1']['captures'], self.results[case_name, 'v2']['captures']
            self.assertEqual(sorted(v1), sorted(v2))
            for name in v1:
                with self.subTest((case_name, name)):
                    self.assertIsNone(v1[name]['tie'])
                    self.assertIsNotNone(v2[name]['tie'])
                    self.assertEqual(v1[name]['report'], v2[name]['report'])    # bit-identical apart from the block

    def test_no_reference_joints_is_not_checked(self):
        for name, row in self.results['asym', 'v2']['captures'].items():
            tie = row['tie']
            if name in ('people_and_context', 'people_only'):          # two people bound, no joints in this case
                self.assertEqual((tie['checked'], tie['triggered']), (False, False), name)
                self.assertTrue(tie['reason'].startswith('solution two not computed: KeyError'), tie['reason'])
            else:
                self.assertEqual((tie['checked'], tie['triggered'], tie['reason']),
                                 (False, False, 'fewer than two people bound'), name)
            self.assertFalse(row['has_solution'])

    def test_symmetric_two_people_trigger(self):
        row = self.results['sym', 'v2']['captures']['sym_two_people']
        tie = row['tie']
        self.assertEqual((tie['checked'], tie['triggered'], tie['reason'], tie['people_bound']), (True, True, None, 2))
        self.assertEqual((tie['ratio_threshold'], tie['angle_threshold_degrees'], tie['patch']),
                         (1.10, 150.0, 'd14-person-geometry-v2'))
        # exact synthetic fit: both solutions fit the geometry perfectly (the geometry cannot tell them apart)
        self.assertLess(max(tie['objective_one'], tie['objective_two']), 1e-9, tie)
        self.assertAlmostEqual(tie['ratio'], tie['objective_two'] / tie['objective_one'])
        self.assertEqual(tie['objective_one'], row['report']['alignment']['objective'])
        self.assertGreater(tie['angle_degrees'], 175)
        self.assertTrue(row['has_solution'])
        forced = row['forced']
        self.assertEqual((forced['solution'], forced['has_tie']), ('two', False))
        self.assertEqual(forced['rotation'], forced['solution_rotation'])
        self.assertEqual(forced['objective'], forced['solution_objective'])
        self.assertEqual(forced['solution_objective'], tie['objective_two'])
        sel = row['selected']
        g_one, g_two = row['report']['geometry_diagnostic'], forced['geometry']
        self.assertEqual(sel['block']['selected'], 'two' if g_two > g_one else 'one')
        self.assertEqual((sel['block']['total_one'], sel['block']['total_two']), (g_one, g_two))
        self.assertEqual(sel['geometry'], max(g_one, g_two))
        self.assertEqual(sel['solution'], 'two' if g_two > g_one else None)
        self.assertNotIn('solution_two', sel['block'])

    def test_symmetric_one_person_not_triggered(self):
        for name in ('sym_one_person', 'no_binding'):
            tie = self.results['sym', 'v2']['captures'][name]['tie']
            self.assertEqual((tie['checked'], tie['triggered'], tie['reason']),
                             (False, False, 'fewer than two people bound'), name)
            self.assertEqual(tie['people_bound'], 1 if name == 'sym_one_person' else 0)


if __name__ == '__main__':
    unittest.main()
