"""D11.1 adapter of the C4 source trial: interface, trial public form, package builders (model-free)."""
import ast
import json
import re
from pathlib import Path

import tempfile
import unittest

from caesrbench.agentpod.tasks import c4_source_trial as st
from caesrbench.agentpod.tasks import c4_source_trial_d111 as ad

PRIVATE_OK = (ad.private_dir() / ad.SEQUENCES_NAME).is_file()


def _release_or_skip(case):
    try:
        return ad.release()
    except Exception as exc:  # noqa: BLE001 - no release on this host
        case.skipTest(f'D11.1 release unavailable: {exc}')


GENERIC = ('ballast', 'NOMINAL', 'PRECISION', 'TICKET', 'record_count', 'field_contract', 'submission_template',
           'diagnosis', 'three public', 'three changed')


def _names(case):
    """Generic contract words plus the release's own public field names (read from its omitted field
    contract, so that no name of a changed quantity is written in this file)."""
    words = list(GENERIC)
    try:
        contract = json.loads((ad.release().public / 'field_contract.json').read_text())
        words += [f['field'] for f in contract['fields']]
        words += [w for f in contract['fields'] for w in f.get('aliases', [])]
    except Exception:  # noqa: BLE001 - no release here: generic words only
        pass
    return re.compile('|'.join(re.escape(w) for w in words), re.I)


def _strip_attributes(text):
    """MuJoCo's own attribute keyword of geoms and the <inertial> element is not a list or name entry."""
    return re.sub(r"\bmass=", "", text)


def _mini_public(root: Path) -> Path:
    pkg = root / ad.PACKAGE_DIR
    pkg.mkdir(parents=True)
    for n in ad.PACKAGE_FILES + ('inertia.py', 'field_api.py', 'submission.py', 'field_contract.json'):
        (pkg / n).write_text(f'# release {n}\n')
    return root



class D111SourceTrial(unittest.TestCase):
    def test_constants(self):
        assert ad.SUBMISSION_DIR == f'/work/submission/{ad.SUBMISSION_REL}'
        assert set(ad.REQUIRED_FILES) <= set(ad.PACKAGE_FILES)
        assert ad.MARKER_POINTS == 8 and ad.POSITION_FLOOR_M > 0
        assert len(ad.WINDOWS) == len(ad.SEQUENCE_SECONDS_LIMITS) == len(ad.ORIGINAL_SECONDS)
        assert all(lim >= 60 and lim >= 5 * t for lim, t in zip(ad.SEQUENCE_SECONDS_LIMITS, ad.ORIGINAL_SECONDS))
        assert ad.TOTAL_SECONDS_LIMIT >= sum(ad.SEQUENCE_SECONDS_LIMITS)
        assert ad.EVALUATION_PUBLIC_DIRS == ('data/d11_1_inspection_lamp/panda',)


    def test_runner_text(self):
        tree = ast.parse(ad.RUNNER)
        assert tree is not None and '@LIMITS@' not in ad.RUNNER
        assert repr(list(ad.SEQUENCE_SECONDS_LIMITS)) in ad.RUNNER
        for word in ('result.json', 'seq_{k}.f64', "'<f8'", '--child', 'World(render=False)'):
            assert word in ad.RUNNER


    def test_form_has_no_names_or_lists(self):
        files, omit = ad.public_form()
        assert 'manifest.json' in files and f'{ad.PACKAGE_DIR}/inertia.py' in omit
        names = _names(self)
        for rel, path in files.items():
            if path.suffix in ('.md', '.json', '.py'):
                text = _strip_attributes(path.read_text())
                assert not names.search(text), (rel, names.search(text).group(0))
        model = files[f'{ad.PACKAGE_DIR}/model.py'].read_text()
        assert model.count(ad.ANCHOR) == 1 and 'parameters' not in model
        world = files[f'{ad.PACKAGE_DIR}/world.py'].read_text()
        assert 'def __init__(self, *, render=True' in world


    def test_delivered_tree_and_manifest(self):
        rel = _release_or_skip(self)
        files, omit = ad.public_form()
        assert st.check_delivery('D11.1', rel.public, files, omit) > 50
        delivered = st.delivered(rel.public, files, omit)
        names = _names(self)
        for relpath, path in delivered.items():
            if path.suffix in ('.md', '.json', '.py', '.txt') and relpath != 'manifest.json':
                assert not names.search(_strip_attributes(path.read_text(errors="ignore"))), relpath


    def test_builders_on_mini_package(self):
        tmp_path = Path(tempfile.mkdtemp(prefix='d111-test-'))
        pub = _mini_public(tmp_path / 'pub')
        orig = ad.original_package(tmp_path / 'o', public_root=pub)
        assert sorted(p.name for p in orig.iterdir()) == sorted(ad.PACKAGE_FILES)
        assert (orig / 'model.py').read_text().count(ad.ANCHOR) == 1      # the form's model.py, not the release's
        texts = {'pos': '0.051 -0.0021 0.0013', 'mass': '0.7123456789012345',
                 'diaginertia': '5.3e-05 0.0101 0.010112345678901', 'quat': '0.99999 -0 0.0012 -0.0045'}
        v = ad.variant_package(tmp_path / 'v', texts, public_root=pub)
        model = (v / 'model.py').read_text()
        assert ad.ANCHOR not in model
        assert "pos='0.051 -0.0021 0.0013',mass='0.7123456789012345'" in model
        assert "diaginertia='5.3e-05 0.0101 0.010112345678901'" in model
        assert "quat='0.99999 -0 0.0012 -0.0045'" in model
        ast.parse(model)
        for bad in ({**texts, 'mass': '0.7'+'0'}, {**texts, 'pos': '0.04 0'}, {**texts, 'quat': '1 0 0 nan'},
                    {**texts, 'diaginertia': '5.30e-05 0.0101 0.0101'}):
            with self.assertRaises(ValueError):
                ad.render_model(ad.FORM.joinpath(ad.PACKAGE_DIR, 'model.py').read_text(), bad)


    def test_private_dir_from_workspace(self):
        from caesrbench.agentpod.tasks import c4_d10_cases
        private = ad.private_dir()
        assert private == c4_d10_cases.workspace() / ad.PRIVATE_REL
        assert 'c4-private' in private.parts and private.name == 'src-d111'
        assert 'environ' not in ast.unparse(ast.parse(Path(ad.__file__).read_text().split("RUNNER = r'''")[0]))


    def test_delivered_number_forms_and_imports(self):
        rel = _release_or_skip(self)
        files, omit = ad.public_form()
        assert st.delivered_literal_problems(ad, files) == []
        assert st.missing_import_problems(rel.public, files, omit) == []
        assert not hasattr(ad, 'LITERAL_DIGITS_LIMIT')
        assert 'c4_metric.json' in omit


    def test_number_form_copies_differ_from_release_only_in_number_form(self):
        """style.py and gateway.py are release files delivered as normalised copies: normalising a
        fresh copy of the release file gives exactly the tracked file."""
        rel = _release_or_skip(self)
        files, _ = ad.public_form()
        tmp = Path(tempfile.mkdtemp(prefix='d111-norm-'))
        for name in ad.NORMALISED_RELEASE_FILES:
            relpath = f'{ad.PACKAGE_DIR}/{name}'
            copy = tmp / name
            copy.write_bytes((rel.public / relpath).read_bytes())
            st.normalize_literals(copy)
            assert copy.read_bytes() == files[relpath].read_bytes(), name
        assert st.delivered_literal_problems(ad, files, rel.public, ad.public_form()[1]) == []


    def test_sequences_private_file(self):
        if not PRIVATE_OK:
            self.skipTest('private sequences unavailable')
        data = ad.sequences_bytes()
        assert st.sequence_key_problems(data) == []
        seqs = json.loads(data)['sequences']
        assert len(seqs) == len(ad.WINDOWS)
        frames = ad.expected_frames()
        for s, f, (a, b) in zip(seqs, frames, ad.scored_windows()):
            assert set(s) == {'id', 'actions'} and all(len(x) == 8 for x in s['actions'])
            assert 0 <= a < b <= f and f - 1 <= 500                       # at most 10 s of actions


    def test_interface_complete(self):
        _release_or_skip(self)
        if not PRIVATE_OK:
            self.skipTest('private sequences unavailable')
        assert st.interface_problems(ad) == []


if __name__ == '__main__':
    unittest.main()
