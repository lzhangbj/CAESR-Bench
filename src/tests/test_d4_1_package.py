"""Receipts, case selection and mutable-source isolation, without simulation."""
import hashlib
from pathlib import Path

import pytest
from caesrbench.tasks.d4_1_rigid_collision.package import (IntegrityError, case_ids, snapshot,
                                                         validate_receipt, inventory)
from caesrbench.tasks.d4_1_rigid_collision.state import write_json


def small_package(root):
    for f in ('initial_state.json', 'actions.json', 'output_times_s.json', 'reference_states.json'):
        write_json(root / 'private/cases/000' / f, [])
    write_json(root / 'public/scene.json', {})
    write_json(root / 'manifest.json', dict(files=inventory(root), tests=1, case_ids=['000']))
    return root


def test_snapshot_is_independent_and_allowlisted(tmp_path):
    source = small_package(tmp_path / 'source')
    manifest = snapshot(source, tmp_path / 'snapshot')
    assert case_ids(manifest) == ['000']
    write_json(source / 'public/scene.json', {'changed': True})
    assert validate_receipt(tmp_path / 'snapshot') == manifest
    with pytest.raises(IntegrityError):
        validate_receipt(source)


def test_unreceipted_case_or_file_fails_closed(tmp_path):
    source = small_package(tmp_path / 'source')
    write_json(source / 'private/cases/999/initial_state.json', {})
    with pytest.raises(IntegrityError):
        snapshot(source, tmp_path / 'snapshot')


def test_symlink_rejected_even_if_content_matches(tmp_path):
    source = small_package(tmp_path / 'source')
    (source / 'public/link').symlink_to('scene.json')
    with pytest.raises(IntegrityError):
        inventory(source)


def test_case_denominator_requires_complete_exact_inventory(tmp_path):
    manifest = validate_receipt(small_package(tmp_path / 'source'))
    manifest['tests'] = 2
    with pytest.raises(IntegrityError):
        case_ids(manifest)
    manifest['tests'] = 1
    manifest['case_ids'] = ['999']
    with pytest.raises(IntegrityError):
        case_ids(manifest)
