"""Real D2 generic shape inputs stream without admitting private subtrees."""
import base64

import pytest

from caesrbench.runtime import public_stream as stream


@pytest.mark.parametrize('task', ['D2.3', 'D2.4'])
def test_shape_basis_public_inputs_round_trip(task, tmp_path):
    source = tmp_path / 'source'
    payload = {'template_provenance.json': b'{"kind":"generic_model_space"}',
               'shape_bases/README.md': b'Generic shape basis, without fitted coefficients.\n',
               'shape_bases/a_right.npz': b'opaque right basis transport fixture',
               'shape_bases/a_left.npz': b'opaque left basis transport fixture',
               'shape_bases/actor-1.npz': b'opaque body basis transport fixture'}
    for name, data in payload.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    manifest = stream.inventory(source, task)
    base, guest, work = [tmp_path / name for name in ('base', 'guest', 'work')]
    for directory in (base, guest, work):
        directory.mkdir()
    call = lambda **request: stream.receive(base, guest, work, request)
    call(op='public-stream-begin', task_id=task)
    for name, record in manifest.items():
        call(op='public-stream-file', name=name, **record)
        call(op='public-stream-chunk', offset=0, data=base64.b64encode(payload[name]).decode())
        call(op='public-stream-end-file')
    result = call(op='public-stream-finish', inventory_sha256=stream.manifest_digest(manifest))
    assert result['status'] == 'public_ready'
    assert stream.inventory(guest / 'public', task) == manifest
    assert all((guest / 'public' / name).read_bytes() == data for name, data in payload.items())


@pytest.mark.parametrize('name', [
    'private/template_provenance.json', 'private/a_right.npz',
    'shape_bases/private/a_right.npz', 'shape_bases/nested/a_right.npz',
    'shape_bases/a_right.py', 'shape_bases/a_right.npy', 'shape_bases/a_right.npz.py',
    'shape_bases/fitted_coefficients.json', 'shape_bases/README.txt',
    'shape_bases/README.md/private', 'shape_bases/.npz', 'shape_bases/.hidden.npz',
    'shape_bases/../private/reference.npz', 'template_provenance.json/secret',
    'reference_assets.json',
])
def test_controller_and_worker_reject_unexpected_shape_paths(name, tmp_path):
    with pytest.raises(ValueError):
        stream.public_name(name)
    base, guest, work = [tmp_path / part for part in ('base', 'guest', 'work')]
    for directory in (base, guest, work):
        directory.mkdir()
    stream.receive(base, guest, work, {'op': 'public-stream-begin', 'task_id': 'D2.3'})
    with pytest.raises(ValueError):
        stream.receive(base, guest, work, {'op': 'public-stream-file', 'name': name,
                                         'bytes': 0, 'sha256': '0'*64})


def test_allowed_shape_filename_cannot_hide_a_symlink(tmp_path):
    source = tmp_path / 'source'
    (source / 'shape_bases').mkdir(parents=True)
    private = tmp_path / 'private_reference'
    private.write_bytes(b'not public')
    (source / 'shape_bases/a_right.npz').symlink_to(private)
    with pytest.raises((ValueError, OSError)):
        stream.inventory(source, 'D2.3')
