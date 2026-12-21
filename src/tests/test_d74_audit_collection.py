"""Long episodes retain their complete private audit during collection."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from caesrbench.tasks.c3_common.session import PairedSession


class SimulatorFiles:
    async def get_file(self, remote, destination, *, max_bytes):
        name = Path(remote).name
        if name == 'world-audit.json':
            # A real file larger than the former limit, without a huge allocation.
            size = 65 * 1024**2
            if size > max_bytes:
                raise ValueError('download exceeds byte bound')
            with Path(destination).open('wb') as stream:
                stream.write(b'[')
                stream.seek(size - 2)
                stream.write(b'\n]')
        else:
            Path(destination).write_text(json.dumps({'success': True} if name == 'world-result.json' else {}))


def session(directory, profile):
    value = PairedSession.__new__(PairedSession)
    value.directory = directory
    value.profile = profile
    value.wave1 = True
    value.simulator = SimulatorFiles()
    value.agent = SimpleNamespace(closed=True)
    value.report = {}
    return value


@pytest.mark.parametrize('profile', ['d71-mixer-quick-service-dev-v1','d74-fetch-recovery-online-dev-v1','d74-fetch-recovery-online-dev-v2'])
def test_complete_d74_audit_above_old_limit_is_collected(tmp_path,profile):
    value = session(tmp_path,profile)
    assert asyncio.run(value.collect()) == {'success': True}
    audit = tmp_path / 'world-audit.json'
    assert audit.stat().st_size == 65 * 1024**2
    with audit.open('rb') as stream:
        assert stream.read(1) == b'['
        stream.seek(-2, 2)
        assert stream.read() == b'\n]'
    assert json.loads((tmp_path / 'session.json').read_text())['result']['success']
    assert len(list((tmp_path / 'result-history').glob('*.json'))) == 1


def test_other_profiles_keep_existing_bound(tmp_path):
    with pytest.raises(ValueError, match='download exceeds byte bound'):
        asyncio.run(session(tmp_path, 'unrelated-online-profile').collect())
    assert not (tmp_path / 'world-audit.json').exists()
