import json

import pytest

from caesrbench.tasks.d8_1_cable_assembly import submission as s


def package(path):
    row=[(lo+hi)/2 for field in s.SPEC.actions for lo,hi in zip(field.low,field.high)]
    meta=dict(schema_version=s.SCHEMA,profile=s.PROFILE,actions='actions.json')
    plan=dict(control_dt_s=s.SPEC.control_dt_s,columns=s.SPEC.action_columns,actions=[row])
    (path/'submission.json').write_text(json.dumps(meta))
    (path/'actions.json').write_text(json.dumps(plan))
    return row,meta,plan


@pytest.mark.parametrize('bad',[float('nan'),float('inf'),True,'0',1e6])
def test_invalid_tail_rejected_before_world(tmp_path,monkeypatch,bad):
    row,_,_=package(tmp_path)
    invalid=row.copy();invalid[-1]=bad
    def forbidden(**kwargs):
        raise AssertionError('World constructed before validating all rows')
    monkeypatch.setattr(s,'World',forbidden)
    with pytest.raises(ValueError):s.replay([row,invalid])


def test_freeze_integrity_and_allowlist(tmp_path,monkeypatch):
    source=tmp_path/'source';source.mkdir()
    _,_,plan=package(source)
    (source/'summary.md').write_text('A candidate submission.')
    (source/'unrelated.py').write_text('raise RuntimeError()')
    dest=tmp_path/'frozen';receipt=s.freeze(source,dest)
    assert set(receipt['files'])=={'submission.json','actions.json','summary.md'}
    assert not (dest/'unrelated.py').exists()
    plan['actions'][0][0]+=.001
    (dest/'actions.json').write_text(json.dumps(plan))
    monkeypatch.setattr(s,'World',lambda **kw:pytest.fail('Tampered submission was executed'))
    with pytest.raises(ValueError,match='integrity'):s.replay_directory(dest,twice=False)


@pytest.mark.parametrize('filename',['../outside.json','/outside.json','freeze.json','submission.json','summary.md'])
def test_action_filename_boundary(tmp_path,filename):
    _,meta,_=package(tmp_path)
    meta['actions']=filename
    (tmp_path/'submission.json').write_text(json.dumps(meta))
    with pytest.raises(ValueError):s.validate(tmp_path)


def test_symlink_and_oversized_metadata(tmp_path):
    package(tmp_path)
    (tmp_path/'actions.json').rename(tmp_path/'target.json')
    (tmp_path/'actions.json').symlink_to('target.json')
    with pytest.raises(ValueError):s.validate(tmp_path)
    (tmp_path/'submission.json').write_text(' '*65537)
    with pytest.raises(ValueError):s.validate(tmp_path)
