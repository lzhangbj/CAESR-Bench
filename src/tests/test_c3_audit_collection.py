"""Long online runs must retain their audit without expanding other transfers."""
import asyncio
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from caesrbench.tasks.c3_common.session import PairedSession
from caesrbench.tasks.c3_common.wave1_profiles import TASK_PROFILES


@pytest.mark.parametrize('task,accepted', [('D7.1', True), ('D7.4', True), ('D7.2', False)])
def test_collect_audit_over_legacy_transfer_limit(tmp_path, task, accepted):
    remote = tmp_path / 'simulator'
    remote.mkdir()
    result = {'status': 'finished', 'success': False}
    (remote / 'world-result.json').write_text(json.dumps(result))
    (remote / 'world-timing.json').write_text('{}')
    (remote / 'world-diagnostics.json').write_text('{}')
    # A valid JSON document larger than the old 64 MiB transport cap.
    with (remote / 'world-audit.json').open('wb') as stream:
        stream.write(b'{"ticks":"')
        for _ in range(65):
            stream.write(b' ' * 1024**2)
        stream.write(b'"}')

    class BoundedTransport:
        async def get_file(self, source, destination, *, max_bytes):
            source = remote / Path(source).name
            if source.stat().st_size > max_bytes:
                raise ValueError('transfer exceeds byte bound')
            shutil.copyfile(source, destination)

    output = tmp_path / 'session'
    output.mkdir()
    session = SimpleNamespace(directory=output, simulator=BoundedTransport(),
                              profile=TASK_PROFILES[task], wave1=True,
                              report={}, agent=None, _record=lambda: None)
    if not accepted:
        with pytest.raises(ValueError, match='byte bound'):
            asyncio.run(PairedSession.collect(session))
        assert not (output / 'world-audit.json').exists()
        return
    assert asyncio.run(PairedSession.collect(session)) == result
    assert (output / 'world-audit.json').stat().st_size == (remote / 'world-audit.json').stat().st_size
    assert session.report['result'] == result
    assert len(list((output / 'result-history').glob('*.json'))) == 1
