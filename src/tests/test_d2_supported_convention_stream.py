"""Approved public conventions stream only under their exact task/root names."""
import base64

import pytest

from caesrbench.runtime import public_stream as stream


CONVENTIONS = [('D2.3', 'object_fiducials.json'), ('D2.5', 'box_adapter.json')]


@pytest.mark.parametrize('task,name', CONVENTIONS)
def test_controller_and_worker_round_trip_public_conventions(tmp_path, task, name):
    public = tmp_path/'public'
    public.mkdir()
    payload = b'{"kind":"public measurement convention; no held-out samples"}\n'
    (public/name).write_bytes(payload)
    manifest = stream.inventory(public, task)
    base, guest, work = [tmp_path/part for part in ('base', 'guest', 'work')]
    for directory in (base, guest, work):
        directory.mkdir()
    call = lambda **request: stream.receive(base, guest, work, request)
    call(op='public-stream-begin', task_id=task)
    call(op='public-stream-file', name=name, **manifest[name])
    call(op='public-stream-chunk', offset=0, data=base64.b64encode(payload).decode())
    call(op='public-stream-end-file')
    result = call(op='public-stream-finish', inventory_sha256=stream.manifest_digest(manifest))
    assert result['status'] == 'public_ready'
    assert stream.inventory(guest/'public', task) == manifest
    assert (guest/'public'/name).read_bytes() == payload


@pytest.mark.parametrize('task,name', CONVENTIONS)
@pytest.mark.parametrize('other', [None, 'D1.1', 'D2.1', 'D2.2', 'D2.3', 'D2.4', 'D2.5', 'D3.3'])
def test_conventions_are_not_admitted_to_other_tasks(task, name, other):
    if other == task:
        assert stream.public_name(name, other) == name
    else:
        with pytest.raises(ValueError, match='allowlist'):
            stream.public_name(name, other)


@pytest.mark.parametrize('task,allowed', CONVENTIONS)
@pytest.mark.parametrize('pattern', [
    'private/{}', 'conventions/{}', '{}.py', '{}/samples.json', '../{}',
    'heldout_measurements.json', 'reference_capture.json', 'scoring.json',
])
def test_controller_and_worker_reject_expanded_convention_paths(tmp_path, task, allowed, pattern):
    name = pattern.format(allowed)
    with pytest.raises(ValueError):
        stream.public_name(name, task)
    base, guest, work = [tmp_path/part for part in ('base', 'guest', 'work')]
    for directory in (base, guest, work):
        directory.mkdir()
    stream.receive(base, guest, work, dict(op='public-stream-begin', task_id=task))
    with pytest.raises(ValueError):
        stream.receive(base, guest, work, dict(op='public-stream-file', name=name,
                                              bytes=0, sha256='0'*64))


@pytest.mark.parametrize('task,name', CONVENTIONS)
def test_approved_name_does_not_permit_symlinked_measurements(tmp_path, task, name):
    public = tmp_path/'public'
    public.mkdir()
    private = tmp_path/'private.json'
    private.write_text('{"heldout": true}')
    (public/name).symlink_to(private)
    with pytest.raises((ValueError, OSError)):
        stream.inventory(public, task)
