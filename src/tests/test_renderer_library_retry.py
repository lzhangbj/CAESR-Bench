import hashlib
import io
import urllib.error

import pytest

from caesrbench.runtime.probes import blender_runtime as runtime


def test_pinned_library_retries_transient_mirrors(tmp_path, monkeypatch):
    data = b'verified package'
    monkeypatch.setattr(runtime, 'SYSTEM_PACKAGES', (
        ('pool/library.deb', hashlib.sha256(data).hexdigest(), 'libTest.so.1'),))
    calls = []
    def fetch(request, timeout):
        calls.append(request.full_url)
        if len(calls) < 3:
            raise urllib.error.URLError('TLS handshake timed out')
        return io.BytesIO(data)
    monkeypatch.setattr(runtime.urllib.request, 'urlopen', fetch)
    monkeypatch.setattr(runtime, 'deb_library', lambda package, soname: b'ELF fixture')
    runtime.install_system_libraries(tmp_path)
    assert len(calls) == 3
    assert (tmp_path/'usr/lib/x86_64-linux-gnu/libTest.so.1').read_bytes() == b'ELF fixture'


def test_unavailable_library_has_bounded_retries_and_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, 'SYSTEM_PACKAGES', (('pool/library.deb', 'unused', 'libTest.so.1'),))
    calls = []
    def fetch(request, timeout):
        calls.append(request.full_url)
        raise TimeoutError('handshake timeout')
    monkeypatch.setattr(runtime.urllib.request, 'urlopen', fetch)
    with pytest.raises(RuntimeError, match='pool/library.deb.*handshake timeout'):
        runtime.install_system_libraries(tmp_path)
    assert len(calls) == 4


def test_retry_does_not_weaken_package_hash_check(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, 'SYSTEM_PACKAGES', (('pool/library.deb', 'wrong', 'libTest.so.1'),))
    monkeypatch.setattr(runtime.urllib.request, 'urlopen', lambda *args, **kwargs: io.BytesIO(b'corrupt'))
    with pytest.raises(ValueError, match='hash mismatch'):
        runtime.install_system_libraries(tmp_path)
    assert not (tmp_path/'usr/lib/x86_64-linux-gnu/libTest.so.1').exists()
