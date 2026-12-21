"""Recursive searches must not consume the command's live output stream."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from caesrbench.runtime.probes.session_worker import completed_log_view


def test_completed_output_is_readable_but_live_and_future_output_are_absent(tmp_path):
    logs=tmp_path/'logs';logs.mkdir()
    previous=logs/('a'*32);previous.mkdir()
    (previous/'stdout').write_text('needle from completed command\n')
    (previous/'stderr').write_text('')
    active=logs/('b'*32);active.mkdir()
    (active/'stdout').write_text('needle from active command\n')
    view=completed_log_view(logs,tmp_path,active.name)
    try:
        assert (view/previous.name/'stdout').read_text()=='needle from completed command\n'
        assert (view/previous.name/'stdout').stat().st_ino==(previous/'stdout').stat().st_ino
        assert not (view/active.name).exists()
        future=logs/('c'*32);future.mkdir();(future/'stdout').write_text('future needle')
        assert not (view/future.name).exists()
        # Pipe output back to the actual active log, as the trusted supervisor does.
        result=subprocess.run(['grep','-rn','needle',str(view)],capture_output=True,timeout=2,check=True)
        with (active/'stdout').open('ab') as sink:sink.write(result.stdout)
        repeated=subprocess.run(['grep','-rn','needle',str(view)],capture_output=True,timeout=2,check=True)
        assert repeated.stdout==result.stdout
        assert result.stdout.count(b'needle')==1
    finally:
        shutil.rmtree(view)
    assert (previous/'stdout').stat().st_nlink==1


@pytest.mark.parametrize('kind',['directory_symlink','file_symlink','fifo'])
def test_log_view_rejects_special_files_and_cleans_partial_snapshot(tmp_path,kind):
    logs=tmp_path/'logs';logs.mkdir();record=logs/('a'*32)
    if kind=='directory_symlink':
        record.symlink_to(tmp_path,target_is_directory=True)
    else:
        record.mkdir()
        if kind=='file_symlink':(record/'stdout').symlink_to(tmp_path/'secret')
        else:os.mkfifo(record/'stdout')
    with pytest.raises(ValueError,match='trusted log'):
        completed_log_view(logs,tmp_path,'b'*32)
    assert not list(tmp_path.glob('command-log-view-*'))
