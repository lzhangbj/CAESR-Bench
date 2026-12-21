"""c4_adopt_trial: adopt the submit-source trial records of D10.1-D11.5 as the official records. Works only
in a temporary fake repository under TMPDIR; standard library only; unittest."""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_adopt_trial as at

SLUG = 'claude-opus-5.5'
COMMIT = '0123456789abcdef0123456789abcdef01234567'
SENTENCE = 'run as the submit-source trial on commit 012345678, adopted as the official record'


def record(task, slug=SLUG, status='scored', note='form note; trial: submit source (sequences abababababab)',
           score=50.0):
    return {'schema': 'caesrbench-agentpod/score-record/1', 'task': task, 'model_slug': slug, 'status': status,
            'score': score, 'commit': COMMIT, 'note': note, 'budget_seconds': 3600,
            'run_dir': f'.cache/harbor/agentpod/c4-official/runs-20261113-submit-source/3600/{task}/{slug}/attempt-1/dev',
            'eval_dir': f'.cache/harbor/agentpod/c4-official/runs-20261113-submit-source/3600/{task}/{slug}/attempt-1/eval'}


def write(path: Path, obj) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, indent=2, sort_keys=True) + '\n'          # c4_official's writer
    path.write_text(text)
    return text


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='c4adopt-'))
        self.repo = self.tmp / 'repo'
        (self.repo / 'results').mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)         # this test's fake repository only

    def src(self, task, slug=SLUG, budget=3600):
        return self.repo / at.TRIAL_RECORDS / str(budget) / task / f'{slug}.json'

    def tgt(self, task, slug=SLUG, budget=3600):
        return self.repo / 'results/records' / str(budget) / task / f'{slug}.json'

    def sup(self, task, slug=SLUG, budget=3600):
        return self.repo / at.SUPERSEDED_DEFAULT / str(budget) / task / f'{slug}.json'

    def run_tool(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = at.main(['--repo', str(self.repo), '--model-slug', SLUG, *argv])
        self.out, self.err = out.getvalue(), err.getvalue()
        return rc

    def line(self, task):
        return next(l for l in self.out.splitlines() if l.startswith(f'{task} '))

    def all_sources(self):
        return {t: write(self.src(t), record(t)) for t in at.TASKS}

    def snapshot(self):
        return {p.relative_to(self.repo).as_posix(): p.read_bytes() for p in sorted(self.repo.rglob('*')) if p.is_file()}


class Apply(Repo):
    def test_apply_moves_old_target_and_writes_adopted(self):
        self.all_sources()
        old = write(self.tgt('D10.3'), record('D10.3', note='old form', score=10.0))
        self.assertEqual(self.run_tool('--apply'), 0, self.out + self.err)
        self.assertEqual(self.sup('D10.3').read_text(), old)
        for t in at.TASKS:
            src = json.loads(self.src(t).read_text())
            text = self.tgt(t).read_text()
            tgt = json.loads(text)
            self.assertEqual(tgt, dict(src, note=src['note'] + '; ' + SENTENCE))
            self.assertEqual(text, json.dumps(tgt, indent=2, sort_keys=True) + '\n')
        self.assertIn('previous record moved', self.line('D10.3'))
        self.assertEqual(len(list((self.repo / at.SUPERSEDED_DEFAULT).rglob('*.json'))), 1)
        # check passes after apply, and says whether the evidence is here
        self.assertEqual(self.run_tool('--check'), 0, self.out)
        self.assertIn('adopted; evidence here: run_dir absent, eval_dir absent', self.line('D11.5'))
        ev = self.repo / json.loads(self.tgt('D11.5').read_text())['eval_dir']
        ev.mkdir(parents=True)
        self.run_tool('--check')
        self.assertIn('eval_dir present', self.line('D11.5'))

    def test_idempotent(self):
        self.all_sources()
        write(self.tgt('D11.1'), record('D11.1', note='old'))
        self.assertEqual(self.run_tool('--apply'), 0)
        before = self.snapshot()
        self.assertEqual(self.run_tool('--apply'), 0)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(all('already' in self.line(t) for t in at.TASKS), self.out)

    def test_empty_note_gets_the_sentence_alone_and_layout_is_kept(self):
        self.all_sources()
        src = record('D10.2', note='')
        self.src('D10.2').write_text(json.dumps(src, indent=4) + '\n')
        self.assertEqual(self.run_tool('--apply'), 0)
        self.assertEqual(self.tgt('D10.2').read_text(), json.dumps(dict(src, note=SENTENCE), indent=4) + '\n')

    def test_missing_or_unscored_source_is_skipped_and_reported(self):
        self.all_sources()
        self.src('D10.1').unlink()
        write(self.src('D10.2'), record('D10.2', status='invalid_submission'))
        old = write(self.tgt('D10.2'), record('D10.2', note='old'))
        self.assertEqual(self.run_tool('--apply'), 1)
        self.assertIn('not adopted: no source record', self.line('D10.1'))
        self.assertIn("source status 'invalid_submission', not scored", self.line('D10.2'))
        self.assertFalse(self.tgt('D10.1').exists())
        self.assertEqual(self.tgt('D10.2').read_text(), old)
        self.assertFalse(self.sup('D10.2').exists())
        self.assertTrue(self.tgt('D10.3').is_file())                 # the others are adopted
        self.assertEqual(self.run_tool('--check'), 1)
        self.assertIn('not adopted yet', self.line('D10.1'))
        self.assertIn('adopted;', self.line('D10.3'))

    def test_existing_superseded_file_is_never_overwritten(self):
        self.all_sources()
        old = write(self.tgt('D11.2'), record('D11.2', note='old'))
        kept = write(self.sup('D11.2'), record('D11.2', note='earlier superseded'))
        self.assertEqual(self.run_tool('--apply'), 1)
        self.assertIn('refused', self.line('D11.2'))
        self.assertEqual(self.sup('D11.2').read_text(), kept)
        self.assertEqual(self.tgt('D11.2').read_text(), old)
        # an explicit --superseded-dir is used instead
        other = self.tmp / 'repo/results/other-superseded'
        self.assertEqual(self.run_tool('--apply', '--superseded-dir', str(other)), 0, self.out)
        self.assertEqual((other / f'3600/D11.2/{SLUG}.json').read_text(), old)

    def test_d12_and_other_slugs_untouched(self):
        self.all_sources()
        others = [self.src('D12.1'), self.tgt('D12.1'), self.src('D10.1', slug='gpt-6-astra'),
                  self.tgt('D10.1', slug='gpt-6-astra'), self.src('D10.1', budget=1800),
                  self.tgt('D10.1', budget=1800)]
        for p in others:
            write(p, record('D12.1', note=str(p)))
        before = {str(p): p.read_bytes() for p in others}
        self.assertEqual(self.run_tool('--apply'), 0)
        self.assertEqual({str(p): p.read_bytes() for p in others}, before)
        self.assertNotIn('D12', self.out)
        self.assertFalse((self.repo / at.SUPERSEDED_DEFAULT).exists())   # nothing of theirs was moved


class Check(Repo):
    def test_check_before_apply(self):
        self.all_sources()
        write(self.tgt('D10.4'), record('D10.4', note='old'))
        self.assertEqual(self.run_tool('--check'), 1)
        self.assertIn('not adopted yet: another record is in place', self.line('D10.4'))
        self.assertIn('not adopted yet: no official record', self.line('D10.5'))
        self.assertFalse((self.repo / at.SUPERSEDED_DEFAULT).exists())
        self.assertFalse(self.tgt('D10.5').exists())                 # check writes nothing

    def test_mismatch_when_a_field_is_edited(self):
        self.all_sources()
        self.assertEqual(self.run_tool('--apply'), 0)
        p = self.tgt('D11.3')
        rec = json.loads(p.read_text())
        rec['score'] = 99.0
        write(p, rec)
        self.assertEqual(self.run_tool('--check'), 1)
        self.assertIn('mismatch: score', self.line('D11.3'))
        rec['score'] = 50.0
        rec['run_dir'] = ''
        write(p, rec)
        self.run_tool('--check')
        self.assertIn('mismatch: run_dir', self.line('D11.3'))
        src = json.loads(self.src('D11.4').read_text())
        src['run_dir'] = ''
        write(self.src('D11.4'), src)
        write(self.tgt('D11.4'), dict(src, note=src['note'] + '; ' + SENTENCE))
        self.run_tool('--check')
        self.assertIn('mismatch: run_dir not recorded', self.line('D11.4'))

    def test_refusals(self):
        self.assertEqual(self.run_tool('--check', '--superseded-dir', 'x'), 2)
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(at.main(['--repo', str(self.repo), '--model-slug', '../x', '--check']), 2)
            self.assertEqual(at.main(['--repo', str(self.tmp / 'nowhere'), '--model-slug', SLUG, '--check']), 2)


if __name__ == '__main__':
    unittest.main()
