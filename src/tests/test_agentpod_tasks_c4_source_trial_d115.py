"""D11.5 adapter of the C4 source trial: interface, public form, package builders (no Pods, no
simulator run, no private values printed)."""
from __future__ import annotations

import json
import re
import hashlib
from pathlib import Path

import tempfile
import types
import unittest

from caesrbench.agentpod.tasks import c4_source_trial as st
from caesrbench.agentpod.tasks import c4_source_trial_d115 as ad

PKG = ad.FORM / ad.PACKAGE_DIR


class _raises:
    def __init__(self, exc):
        self.exc = exc

    def __enter__(self):
        return self

    def __exit__(self, typ, val, tb):
        if typ is None:
            raise AssertionError(f'{self.exc.__name__} not raised')
        return issubclass(typ, self.exc)


def _release_public():
    try:
        return ad.release().public
    except Exception:  # noqa: BLE001 - the release tree exists only on the maintainer host
        return None


def test_adapter_constants():
    assert ad.TASK_ID == 'D11.5' and ad.TASK_ID in st.TASKS
    assert ad.SUBMISSION_DIR == f'/work/submission/{ad.SUBMISSION_REL}' == '/work/submission/sim'
    assert set(ad.REQUIRED_FILES) <= set(ad.PACKAGE_FILES)
    assert ad.MARKER_POINTS == len(ad.MARKERS) == 8
    assert ad.POSITION_FLOOR_M > 0 and ad.TOTAL_SECONDS_LIMIT >= 60
    assert re.fullmatch(r'[0-9a-f]{64}', ad.SEQUENCES_SHA256)
    assert {Path(n).suffix for n in ad.PACKAGE_FILES} == {'.py'}
    compile(ad.RUNNER, 'runner.py', 'exec')
    for need in ('--package', '--sequences', '--out', "'sim'", 'result.json', 'seq_%d.f64', "'<f8'"):
        assert need in ad.RUNNER


def test_interface_complete_on_host():
    if not ad.sequences_file().is_file():
        raise unittest.SkipTest('private sequences exist only on the maintainer host')
    assert st.interface_problems(ad) == []
    frames, wins, lim = ad.expected_frames(), ad.scored_windows(), ad.sequence_seconds_limits()
    assert len(frames) == len(wins) == len(lim) == 12
    assert all(60 <= x for x in lim)
    assert sum(lim) <= ad.TOTAL_SECONDS_LIMIT
    assert all(f * 0.05 <= 10.05 for f in frames)        # at most 10 s simulated per sequence


FORBIDDEN_KEY = re.compile(r'window|score|truth|onset|expected|reference|limit', re.I)


def test_delivered_sequences_hold_only_actions():
    """The bytes delivered to the Pods hold only the action programs (no truth-derived key)."""
    if not ad.sequences_file().is_file():
        raise unittest.SkipTest('private sequences exist only on the maintainer host')
    data = json.loads(ad.sequences_bytes())
    keys = set()

    def walk(x):
        if isinstance(x, dict):
            keys.update(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x[:3]:
                walk(v)
    walk(data)
    assert keys == {'version', 'sequences', 'actions'}
    assert not any(FORBIDDEN_KEY.search(k) for k in keys)
    assert all(set(s) == {'actions'} for s in data['sequences'])
    assert len(ad.scored_windows()) == len(data['sequences'])
    assert 'limit_s' not in ad.RUNNER and 'LIMIT = 60.0' in ad.RUNNER


def test_form_files_and_omissions():
    files = ad.form_files()
    overrides, omit = ad.public_form()
    assert overrides == files
    assert not set(overrides) & set(omit)
    for rel in ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'interface.json', 'instruction_config.json', 'manifest.json'):
        assert rel in overrides
    for n in ('parameters.py', 'contract.py', 'field_api.py', 'submission.py', 'field_contract.json'):
        assert f'{ad.PACKAGE_DIR}/{n}' in omit
    for n in ('field_contract.json', 'submission_template.json', 'check_submission.py'):
        assert n in omit
    assert all(not p.is_symlink() for p in files.values())


NAMES = re.compile(r'\b(mass|friction|inertia|inertia_z|izz|ballast|parameters?)\b', re.I)
COUNT = re.compile(r'\b(three|3)\s+(public\s+)?(fields?|parameters?|quantit|values|changes?)', re.I)
THIRD_PARTY = ('data/d11_5_rigid_object/franka_fr3/', 'data/d11_5_rigid_object/hand/')


def _delivered():
    public = _release_public()
    overrides, omit = ad.public_form()
    if public is None:
        return {k: Path(v) for k, v in overrides.items()}
    return st.delivered(public, overrides, omit)


def test_delivered_texts_name_nothing():
    """Texts and data of the delivered /public (form + remainder) name no quantity, give no list and
    no count; third-party robot asset documentation is not about the specimen and is excluded."""
    hits = []
    for rel, path in _delivered().items():
        if Path(rel).suffix.lower() not in ('.md', '.json', '.txt') or rel == 'manifest.json' or rel.startswith(THIRD_PARTY):
            continue
        for k, line in enumerate(path.read_text(errors='ignore').splitlines(), 1):
            if NAMES.search(line) or COUNT.search(line) or any(w in line for w in st.FORBIDDEN_TEXT):
                hits.append((rel, k, line.strip()[:100]))
    # 'parameterless' is the frozen-call wording, not a parameter entry
    hits = [h for h in hits if not re.fullmatch(r'.*parameterless.*', h[2], re.I) or NAMES.search(h[2].replace('parameterless', ''))]
    assert hits == []


def test_delivered_package_has_no_parameter_entry():
    for rel, path in _delivered().items():
        if not rel.endswith('.py'):
            continue
        text = path.read_text()
        for bad in ('NOMINAL', 'mass_properties', 'properties(', 'inertia_z', 'ballast', 'from .parameters',
                    'from_construction', 'PRECISION', 'TICKET', 'field_contract'):
            assert bad not in text, (rel, bad)
    model = (PKG / 'model.py').read_text()
    assert model.count(ad.ANCHOR_INERTIAL) == 1 and model.count(ad.ANCHOR_FRICTION) == 1
    assert 'INITIAL=dict(' in model and 'range(500)' not in model


def test_manifest_lists_exactly_the_delivered_files():
    public = _release_public()
    if public is None:
        raise unittest.SkipTest('release tree exists only on the maintainer host')
    overrides, omit = ad.public_form()
    assert st.check_delivery('D11.5', public, overrides, omit) > 50


def test_delivered_number_literals_one_form():
    """Addenda 3 C.4 and 5 P: every float of the delivered Python files of the package (tracked
    overrides and release files delivered unchanged; also numbers inside strings) in the one form and
    at most 9 significant digits, except inside the published initial-state table ``INITIAL`` of
    model.py (``LITERAL_DIGITS_EXEMPT``)."""
    overrides, omit = ad.public_form()
    assert st.delivered_literal_problems(ad, overrides) == []
    public = _release_public()
    if public is None:
        raise unittest.SkipTest('release tree exists only on the maintainer host')
    assert st.delivered_literal_problems(ad, overrides, public, omit) == []


def test_digit_exemption_covers_only_the_initial_table():
    model_rel = f'{ad.PACKAGE_DIR}/model.py'
    assert ad.LITERAL_DIGITS_EXEMPT == {model_rel: 'INITIAL'}
    assert not hasattr(ad, 'LITERAL_DIGITS_LIMIT')
    model = (PKG / 'model.py').read_text()
    first = model.count('\n', 0, model.index('INITIAL=dict(')) + 1
    last = model.count('\n', 0, model.index('class World'))
    lines = st._exempt_lines(PKG / 'model.py', 'INITIAL')
    assert first == lines.start and lines.stop - 1 <= last and len(lines) < 15
    # Without the exemption every remaining problem is a long literal inside that table.
    overrides, _ = ad.public_form()
    plain = st.delivered_literal_problems(types.SimpleNamespace(PACKAGE_DIR=ad.PACKAGE_DIR), overrides)
    assert plain and all(rel == model_rel and line in lines and 'significant digits' in why
                         for rel, line, _, why in plain)


def test_normalised_release_copies_differ_only_in_number_form():
    """Addendum 5 P: normalising a fresh copy of the release file gives exactly the tracked copy."""
    public = _release_public()
    if public is None:
        raise unittest.SkipTest('release tree exists only on the maintainer host')
    assert set(ad.PACKAGE_NORMALISED) <= set(ad.PACKAGE_OURS)
    with tempfile.TemporaryDirectory() as d:
        for n in ad.PACKAGE_NORMALISED:
            copy = Path(d) / n
            copy.write_bytes((public / ad.PACKAGE_DIR / n).read_bytes())
            assert st.normalize_literals(copy) > 0
            assert copy.read_bytes() == (PKG / n).read_bytes(), n


def test_score_binding_points_to_the_trial_text():
    for rel in ('interface.json', 'instruction_config.json', 'manifest.json'):
        data = json.loads((ad.FORM / rel).read_text())
        assert data['score_binding'] == ad.TRIAL_SCORE_BINDING, rel
    assert 'c4-score' not in json.dumps(ad.TRIAL_SCORE_BINDING)


def test_no_imports_of_omitted_modules():
    public = _release_public()
    if public is None:
        raise unittest.SkipTest('release tree exists only on the maintainer host')
    overrides, omit = ad.public_form()
    assert st.missing_import_problems(public, overrides, omit) == []
    assert 'c4_metric.json' in omit and 'c4_metric.json' not in overrides


def test_render_model_substitutes_exactly():
    text = (PKG / 'model.py').read_text()
    out = ad.render_model(text, 0.5, [1e-4, 2e-4, 3e-4], 0.45)
    assert out.count("    ET.SubElement(body,'inertial',pos='0 0 0',mass='0.5',diaginertia='0.0001 0.0002 0.0003')\n") == 1
    assert out.count("friction='0.45 0.001 0.0001',condim='4'") == 1
    nblock = ad.ANCHOR_INERTIAL.count('\n')
    assert len(out.splitlines()) == len(text.splitlines()) - nblock + 1
    head, _, _ = text.partition(ad.ANCHOR_INERTIAL)
    assert out.startswith(head) and 'parts' not in out
    compile(out, 'model.py', 'exec')
    with _raises(ValueError):
        ad.render_model(text, float('nan'), [1, 2, 3], .3)
    with _raises(ValueError):
        ad.render_model(text, 1., [1, 2], .3)
    with _raises(ValueError):
        ad.render_model(out, 1., [1, 2, 3], .3)          # anchors gone


def _mini_public(root: Path) -> Path:
    d = root / ad.PACKAGE_DIR
    d.mkdir(parents=True)
    for n in ad.PACKAGE_FROM_TREE:
        (d / n).write_text(f'# {n}\n')
    (d / 'parameters.py').write_text('X = 1\n')
    return root


def test_package_builders_on_mini_tree():
    with tempfile.TemporaryDirectory() as d:
        _builders(Path(d))


def _builders(tmp_path):
    pub = _mini_public(tmp_path / 'pub')
    orig = ad.original_package(tmp_path / 'o', public_root=pub)
    assert sorted(p.name for p in orig.iterdir()) == sorted(ad.PACKAGE_FILES)
    assert (orig / 'model.py').read_bytes() == (PKG / 'model.py').read_bytes()
    priv = tmp_path / 'priv'
    (priv / 'truth').mkdir(parents=True)
    case = tmp_path / 'case.json'
    case.write_text('{"cases": []}')
    (priv / 'truth' / 'literals.json').write_text(json.dumps(dict(
        private_sha256=hashlib.sha256(case.read_bytes()).hexdigest(),
        hidden=dict(mass='0.7', inertia=['1e-4', '2e-4', '3e-4'], friction='0.5'))))
    truth = ad.truth_package(tmp_path / 't', public_root=pub, private_root=priv, private_case=case)
    assert sorted(p.name for p in truth.iterdir()) == sorted(ad.PACKAGE_FILES)
    m = (truth / 'model.py').read_text()
    assert "mass='0.7',diaginertia='0.0001 0.0002 0.0003'" in m and "friction='0.5 0.001 0.0001'" in m
    case.write_text('{"cases": [1]}')
    with _raises(ValueError):
        ad.truth_package(tmp_path / 't2', public_root=pub, private_root=priv, private_case=case)


class D115SourceTrialTest(unittest.TestCase):
    def test_adapter_constants(self):
        test_adapter_constants()

    def test_interface_complete_on_host(self):
        test_interface_complete_on_host()

    def test_delivered_sequences_hold_only_actions(self):
        test_delivered_sequences_hold_only_actions()

    def test_form_files_and_omissions(self):
        test_form_files_and_omissions()

    def test_delivered_texts_name_nothing(self):
        test_delivered_texts_name_nothing()

    def test_delivered_package_has_no_parameter_entry(self):
        test_delivered_package_has_no_parameter_entry()

    def test_manifest_lists_exactly_the_delivered_files(self):
        test_manifest_lists_exactly_the_delivered_files()

    def test_delivered_number_literals_one_form(self):
        test_delivered_number_literals_one_form()

    def test_digit_exemption_covers_only_the_initial_table(self):
        test_digit_exemption_covers_only_the_initial_table()

    def test_normalised_release_copies_differ_only_in_number_form(self):
        test_normalised_release_copies_differ_only_in_number_form()

    def test_score_binding_points_to_the_trial_text(self):
        test_score_binding_points_to_the_trial_text()

    def test_no_imports_of_omitted_modules(self):
        test_no_imports_of_omitted_modules()

    def test_render_model_substitutes_exactly(self):
        test_render_model_substitutes_exactly()

    def test_package_builders_on_mini_tree(self):
        test_package_builders_on_mini_tree()


if __name__ == '__main__':
    unittest.main()
