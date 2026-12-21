"""Model-free checks of the agent-visible D1.4 text (only the people and
the input cameras are scored; context geometry is optional, neither scored nor penalised).

Checks the override files, the effective /public text files (override where one exists, else the
frozen release file) and the instruction exactly as the harness renders it: the old whole-scene
wording is gone and the new key sentences sit in the right files. No cluster, no Blender.
"""
from __future__ import annotations

import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import registry

TASK = 'D1.4'
OVERRIDES = Path(registry.__file__).resolve().parent / 'overrides' / TASK
TEXT_SUFFIXES = ('.md', '.json', '.py', '.txt')
OVERRIDE_FILES = {'TASK.md', 'budget.json', 'interface/README.md', 'interface/SCENE.md',
                  'interface/BLEND_SUBMISSION.md', 'interface/HUMANS.md'}

# Wording that says or implies that the whole scene must be reconstructed, or that is wrong.
OLD = (
    'scene reconstruction from images',
    'to reconstruct geometry, materials and lighting',
    'Keep one static scene across viewpoints',
    'Include bodies.json and person/context bindings in scene.json',
    "replace its geometry, materials and camera guesses",
    'Reconstruct visible clothed geometry',
    'forgotten labels fail body/group validation',
    # wrong (seen in a real Blender dry run): hand-written scene.json bindings are not an
    # alternative to the SDK marks stored on the mesh objects
    'in scene.json `context` or mark it with',
    'In scene.json, `people` binds each person ID',
    'Bind every person to mesh object names in the `people` field of scene.json.',
    '`context` lists every other mesh (an empty list when there is none)',
)
# New key sentences, per file (whitespace-normalised).
NEW = {
    'TASK.md': (
        '# D1.4: reconstruct the people in the photos',
        "Reconstruct the people seen in the supplied multiview RGB photos: each person's clothed "
        'surface and its appearance, and where the people stand relative to each other. '
        'Fit a SMPL-X body to each person. Estimate the camera of every input image.',
        "What is scored: each person's reconstructed clothed surface, the SMPL-X body fits, the "
        "people's silhouettes and the people's appearance in held-out views, and the position, "
        'orientation and intrinsics of the camera of every input image. Nothing else is scored.',
        'The rest of the scene (floor, walls, backdrop, furniture) does not need to be reconstructed.',
        'they are neither scored nor penalised, but they are rendered together with the people, '
        'so they must not hide or shade the people.',
        "Materials and lighting matter only through the people's appearance",
        'Estimate one camera for every input image ID, with independent intrinsics for each input camera.',
        'Submit scene.blend, scene.json, bodies.json, summary.md, submission.json',
        'Bind each person\'s meshes to that person\'s ID of bodies.json with `scene_sdk.register_person`, '
        'mark any other mesh with `scene_sdk.register_context`, and save with `scene_sdk.save_submission`',
        'Do not edit these lists in scene.json by hand; the two must agree (interface/HUMANS.md).',
        '`validate` rejects an unbound mesh and a binding found in only one of the two files',
        '`caesrbench-submit` does not open scene.blend, so run `validate` before submitting.',
    ),
    'interface/README.md': (
        'Only the people and the input cameras are scored; other geometry is optional context.',
        'one placeholder person (a cube bound to `example_person`)',
        'including that every mesh is bound to a person or to context',
        'how to bind meshes to people or context with the SDK (never by editing scene.json)',
        '`caesrbench-submit` does not open scene.blend, so run `validate` before submitting.',
    ),
    'interface/HUMANS.md': (
        'Only the people (and the input cameras) are scored; other geometry is optional context and is not scored.',
        '`scene_sdk.register_person(person_id, mesh_objects)` for each person and '
        '`scene_sdk.register_context(mesh_objects)` for any other mesh',
        'then save with `scene_sdk.save_submission(directory)`.',
        'The two must agree, so do not edit the bindings in scene.json by hand',
        '`Invalid mesh person ID`',
        '`D1.4 requires an explicit person or context binding for every mesh`',
        'An unbound mesh also fails scene preparation.',
        'after re-opening a saved scene.blend, register every input camera again',
    ),
    'interface/BLEND_SUBMISSION.md': (
        'context meshes are optional and not scored',
        '`validate` and scene preparation reject any other mesh.',
        'never by editing scene.json',
    ),
    'interface/SCENE.md': (
        'In D1.4 the scene needs only the people, the lighting of their appearance and the input cameras;',
    ),
}
# Generic harness paragraphs stay as they were.
GENERIC = (
    'The container has no network access: it reaches only the proxy that the agent CLI uses for its model service.',
    'The submission limit is 512 MiB. The last accepted submission is the one evaluated;',
    'Use the whole development time: keep improving and resubmit whenever a candidate is better, until the deadline.',
)


def _norm(text: str) -> str:
    return ' '.join(text.split())


class D14TextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.spec = registry.get_task(TASK)
        except FileNotFoundError as exc:                 # package cache absent on this host
            raise unittest.SkipTest(f'{TASK}: {exc}')
        [cls.public] = [m for m in cls.spec.materials if m.target == '/public']
        cls.frozen = Path(cls.public.sources[0].path)

    def _effective(self) -> dict:
        """{relative path: text} of every text file the agent reads on /public."""
        out = {rel: Path(p).read_text() for rel, p in self.public.overrides.items()}
        if self.frozen.is_dir():
            for p in sorted(self.frozen.rglob('*')):
                rel = p.relative_to(self.frozen).as_posix()
                if p.is_file() and p.suffix in TEXT_SUFFIXES and rel not in out:
                    out[rel] = p.read_text()
        return out

    def _instruction(self) -> str:
        from caesrbench.agentpod.instruction import instruction_for
        return instruction_for(self.spec, 3600, 600)

    def test_override_set_and_delivery(self):
        files = {p.relative_to(OVERRIDES).as_posix() for p in OVERRIDES.rglob('*') if p.is_file()}
        self.assertEqual(files, OVERRIDE_FILES)
        self.assertEqual({rel: Path(p).resolve() for rel, p in self.public.overrides.items()},
                         {rel: (OVERRIDES / rel).resolve() for rel in OVERRIDE_FILES})
        self.assertEqual(self.spec.instruction_paths, [OVERRIDES / 'TASK.md'])
        if self.frozen.is_dir():                         # every override replaces a release file
            for rel in OVERRIDE_FILES:
                self.assertTrue((self.frozen / rel).is_file(), rel)

    def test_old_wording_gone(self):
        texts = dict(self._effective(), instruction=self._instruction())
        for name, text in texts.items():
            flat = _norm(text)
            for phrase in OLD:
                self.assertNotIn(phrase, flat, f'{name}: {phrase!r}')

    def test_new_sentences_in_their_files(self):
        effective = self._effective()
        for rel, sentences in NEW.items():
            flat = _norm(effective[rel])
            for s in sentences:
                self.assertIn(_norm(s), flat, f'{rel}: {s!r}')
        instruction = _norm(self._instruction())
        for s in NEW['TASK.md']:
            self.assertIn(_norm(s), instruction, s)
        self.assertIn(_norm((OVERRIDES / 'TASK.md').read_text()), instruction)
        for s in GENERIC:
            self.assertIn(s, instruction, s)

    def test_scoring_statement_once_and_without_numbers(self):
        task = (OVERRIDES / 'TASK.md').read_text()
        self.assertEqual(_norm(task).count('What is scored:'), 1)
        head = _norm(task.split('Use one static reconstruction')[0])
        import re
        for word in ('weight', 'tolerance', '%', 'points', 'percent'):
            self.assertIsNone(re.search(r'(?<![a-z])' + re.escape(word), head.lower()), word)
        self.assertFalse(any(c.isdigit() for c in head.replace('D1.4', '').replace('SMPL-X', '')), head)

    def test_humans_md_keeps_the_rest_of_the_release_file(self):
        if not self.frozen.is_dir():
            self.skipTest('release not on this machine')
        frozen = (self.frozen / 'interface/HUMANS.md').read_text()
        new = (OVERRIDES / 'interface/HUMANS.md').read_text()
        tail = frozen[frozen.index('Submit `bodies.json`'):]
        self.assertTrue(new.endswith(tail))
        self.assertTrue(new.startswith('# D1.4 body and person interface (engineering v1)\n'))
        self.assertIn('Multiple meshes can belong to one person; one mesh cannot belong to two people', _norm(new))


if __name__ == '__main__':
    unittest.main()
