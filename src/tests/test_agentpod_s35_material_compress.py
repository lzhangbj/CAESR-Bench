"""large material trees as cached compressed archives (``material_cache``), behind
``CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS`` (off by default). Model-free: a fake kube whose
``exec_stream_in`` runs the loader command under the host's ``/bin/sh`` with ``/m`` replaced by a
temporary directory, small trees and a lowered size threshold. No cluster."""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import load_slots
from caesrbench.agentpod import material_cache as mc
from caesrbench.agentpod import materials as mat
from caesrbench.agentpod.backend_common import ExecOutput
from caesrbench.agentpod.runtime_layout import Mount, Source

TMP = os.environ.get('TMPDIR') or None
HAVE_ZSTD = shutil.which('zstd') is not None


def _tmpdir(tc) -> Path:
    d = Path(tempfile.mkdtemp(dir=TMP, prefix='s35-'))
    tc.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
    return d


def make_tree(root: Path, n: int = 40) -> Path:
    """A tree with what the writers treat specially: executables, __pycache__, symlinks to files
    and directories, a dangling symlink, nested directories, an empty file."""
    root.mkdir(parents=True)
    for i in range(n):
        sub = root / f'pkg{i % 5}' / f'mod{i % 3}'
        sub.mkdir(parents=True, exist_ok=True)
        (sub / f'f{i}.py').write_bytes(hashlib.sha256(str(i).encode()).digest() * (200 + i))
    (root / 'bin').mkdir()
    (root / 'bin' / 'tool').write_text('#!/bin/sh\necho hi\n')
    os.chmod(root / 'bin' / 'tool', 0o750)
    (root / 'pkg0' / '__pycache__').mkdir()
    (root / 'pkg0' / '__pycache__' / 'x.cpython-311.pyc').write_bytes(b'pyc' * 100)
    (root / 'empty.txt').write_bytes(b'')
    os.symlink('tool', root / 'bin' / 'tool-link')
    os.symlink('pkg1', root / 'pkg-link')
    os.symlink('missing-target', root / 'dangling')
    return root


def tree_state(root: Path) -> dict:
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            st = os.lstat(p)
            rel = p.relative_to(root).as_posix()
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ('link', os.readlink(p))
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = ('dir',)
            else:
                out[rel] = ('file', stat.S_IMODE(st.st_mode), hashlib.sha256(p.read_bytes()).hexdigest())
    return out


class FakeKube:
    """``exec_stream_in`` runs the loader command locally (``/m`` -> ``mroot``) and keeps the bytes."""

    def __init__(self, mroot: Path):
        self.mroot = mroot
        self.calls: list = []
        self.streams: list = []

    def exec_stream_in(self, pod, argv, writer, *, timeout, container=None):
        buf = io.BytesIO()
        writer(buf)
        data = buf.getvalue()
        self.calls.append(list(argv))
        self.streams.append(data)
        script = argv[2].replace('"/m/', f'"{self.mroot}/')
        p = subprocess.run(['/bin/sh', '-c', script], input=data, capture_output=True, timeout=120)
        return ExecOutput(p.returncode, p.stdout, p.stderr)

    def exec(self, pod, argv, *, container=None, timeout=None):
        if 'LOADING' in argv[-1]:
            return ExecOutput(0, b'LOADING\n', b'')
        return ExecOutput(0, b'1\tbig\nMARKED\n', b'')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = _tmpdir(self)
        self.cache = self.tmp / 'cache'
        env = {load_slots.ENV_DIR: str(self.tmp / 'slots'), mc.ENV_DIR: str(self.cache),
               mc.ENV_MIN_MIB: '0.05', mc.ENV_FLOOR_GIB: '0'}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in (mc.ENV_COMPRESS, mc.ENV_LEVEL, mc.ENV_CAP_GIB):
            os.environ.pop(k, None)
        mc._BUILT.clear()
        self.big = make_tree(self.tmp / 'src' / 'big')
        self.small = self.tmp / 'src' / 'small'
        self.small.mkdir()
        (self.small / 'a.txt').write_text('small')
        self.wheel = self.tmp / 'src' / 'blob.bin'
        self.wheel.write_bytes(b'x' * 1000)

    def mounts(self, kind='tree'):
        return [Mount('big', '/opt/big', True, (Source(kind, self.big),)),
                Mount('small', '/opt/small', True, (Source('dir', self.small),))]

    def load(self, mounts, name='m'):
        mroot = self.tmp / name
        mroot.mkdir()
        kube = FakeKube(mroot)
        events = []
        steps = mat.load(kube, 'pod-x', mounts, log=events.append, slot_timeout_sec=30)
        return kube, steps, events, mroot

    @staticmethod
    def strip(events):
        return [{k: v for k, v in e.items() if k not in ('seconds', 'load_slot')} for e in events]


class SwitchOff(Base):
    def test_off_values_change_nothing(self):
        kube0, steps0, ev0, root0 = self.load(self.mounts(), 'a')
        for value in ('', '0', 'off', 'OFF'):
            with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: value}):
                self.assertIsNone(mc.mode())
                self.assertEqual(mc.prepare(self.mounts()), [])
                kube, steps, ev, root = self.load(self.mounts(), 'b' + str(len(value)) + value)
            self.assertEqual(kube.calls, kube0.calls)
            self.assertEqual(self.strip(ev), self.strip(ev0))
            self.assertEqual(tree_state(root), tree_state(root0))
        # today's commands and streams, byte for byte (the tree writer of sim_pod)
        self.assertIn(' && tar -xf - -C "/m/big" --no-same-owner', kube0.calls[0][2])
        buf = io.BytesIO()
        mc.writer_for('tree', self.big)(buf)
        self.assertEqual(kube0.streams[0], buf.getvalue())
        for e in ev0:
            self.assertNotIn('compressed', e)
        self.assertFalse(self.cache.exists())          # nothing written to the cache

    def test_unknown_value_refused(self):
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'xz'}):
            with self.assertRaises(mc.MaterialCacheError):
                mc.mode()
            with self.assertRaises(mc.MaterialCacheError):
                self.load(self.mounts())

    def test_forbidden_cache_dirs(self):
        for d in ('/tmp/x', '/root/x', '/var/tmp/x', 'relative/x', '/opt/x'):
            with mock.patch.dict(os.environ, {mc.ENV_DIR: d}):
                with self.assertRaises(mc.MaterialCacheError, msg=d):
                    mc.cache_dir()


class SwitchOn(Base):
    def roundtrip(self, fmt, kind):
        ref_kube, _, _, ref_root = self.load(self.mounts(kind), 'ref')
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: fmt}):
            recs = mc.prepare(self.mounts(kind))
            self.assertEqual([r['result'] for r in recs], ['built'])     # the small mount is left alone
            self.assertEqual(recs[0]['kind'], {'tree': 'tree', 'dir': 'tar'}[kind])
            kube, steps, ev, root = self.load(self.mounts(kind), 'on')
        self.assertEqual(tree_state(root), tree_state(ref_root))
        flags = mc.FORMATS[fmt]['tar_flags']
        self.assertEqual(kube.calls[0], ['sh', '-c', f'mkdir -p "/m/big" && tar {flags} -C "/m/big" --no-same-owner'])
        self.assertEqual(kube.calls[1:], ref_kube.calls[1:])            # small mount: today's path
        self.assertEqual(kube.streams[1:], ref_kube.streams[1:])
        big = [e for e in ev if e.get('source') == str(self.big)][0]
        self.assertEqual(big['dest'], ref_kube.calls[0][2][:120])        # existing fields unchanged
        c = big['compressed']
        self.assertEqual((c['used'], c['format'], c['cache']), (True, fmt, 'built'))
        self.assertEqual(c['compressed_bytes'], len(kube.streams[0]))
        self.assertIsInstance(c['build_seconds'], float)
        self.assertNotIn('compressed', [e for e in ev if e.get('source') == str(self.small)][0])
        # the archive is today's stream, compressed
        dec = subprocess.run(mc.FORMATS[fmt]['decompress'], input=kube.streams[0], capture_output=True).stdout
        self.assertEqual(dec, ref_kube.streams[0])
        return kube

    def test_gzip_tree(self):
        self.roundtrip('gzip', 'tree')

    def test_gzip_dir_kind_leaves_out_pycache_and_symlinks(self):
        self.roundtrip('gzip', 'dir')
        state = tree_state(self.tmp / 'on' / 'big')
        self.assertFalse([k for k in state if '__pycache__' in k or state[k][0] == 'link'])

    @unittest.skipUnless(HAVE_ZSTD, 'zstd not on this host')
    def test_zstd_tree(self):
        self.roundtrip('zstd', 'tree')

    def test_second_load_is_a_hit_without_rebuild(self):
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}):
            first = mc.prepare(self.mounts())
            archive = Path(first[0]['archive'])
            ino = archive.stat().st_ino
            with mock.patch.object(mc, '_build', side_effect=AssertionError('rebuilt')):
                again = mc.prepare(self.mounts())
                self.load(self.mounts(), 'one')
                kube, _, ev, _ = self.load(self.mounts(), 'two')
        self.assertEqual(again[0]['result'], 'hit')
        self.assertEqual(archive.stat().st_ino, ino)
        self.assertEqual(ev[1]['compressed']['cache'], 'hit')
        self.assertIsNone(ev[1]['compressed']['build_seconds'])

    def test_load_never_builds(self):
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}):
            kube, _, ev, root = self.load(self.mounts(), 'nobuild')
        self.assertIn(' && tar -xf - ', kube.calls[0][2])
        big = [e for e in ev if e.get('source') == str(self.big)][0]
        self.assertEqual(big['compressed'], {'used': False, 'format': 'gzip', 'level': 1,
                                             'reason': 'no archive for the current tree',
                                             'key': big['compressed']['key']})
        self.assertFalse(list(self.cache.glob('*.tar.gz')) if self.cache.exists() else [])

    def test_concurrent_builders_make_one_archive(self):
        results, real = [], mc._build
        calls = []

        def slow_build(*a, **k):
            calls.append(1)
            threading.Event().wait(0.5)
            return real(*a, **k)
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}), mock.patch.object(mc, '_build', slow_build):
            ts = [threading.Thread(target=lambda: results.append(mc.ensure('tree', self.big))) for _ in range(3)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(r['result'] for r in results), ['built', 'waited', 'waited'])
        self.assertEqual(len(list(self.cache.glob('*.tar.gz'))), 1)
        self.assertFalse([p for p in self.cache.iterdir() if p.name.startswith(mc._TMP_PREFIX)])

    def test_changed_source_builds_a_new_archive(self):
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}):
            a = mc.ensure('tree', self.big)
            (self.big / 'pkg1' / 'new.txt').write_text('new file')
            b = mc.ensure('tree', self.big)
            kube, _, ev, root = self.load(self.mounts(), 'changed')
        self.assertEqual((a['result'], b['result']), ('built', 'built'))
        self.assertNotEqual(a['key'], b['key'])
        self.assertEqual(ev[1]['compressed']['key'], b['key'])
        self.assertEqual((root / 'big' / 'pkg1' / 'new.txt').read_text(), 'new file')
        # a different format or level is a different archive too
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip', mc.ENV_LEVEL: '6'}):
            self.assertNotEqual(mc.ensure('tree', self.big)['key'], b['key'])

    def test_eviction_respects_cap_and_archives_in_use(self):
        trees = [make_tree(self.tmp / 'src' / f't{i}', n=20 + i) for i in range(4)]
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}):
            recs = [mc.ensure('tree', t) for t in trees]
            paths = [Path(r['archive']) for r in recs]
            for i, p in enumerate(paths):                 # t0 oldest ... t3 newest
                os.utime(p, (1000 + i, 1000 + i))
            held, why = mc.plan('tree', trees[0], 'gzip')   # a load is streaming the oldest
            self.assertIsNone(why)
            os.utime(paths[0], (1000, 1000))
            sizes = [p.stat().st_size for p in paths]
            cap = sizes[0] + sizes[3]
            removed = mc.evict(self.cache, cap)
            held.close()
        self.assertTrue(paths[0].exists())                # in use: kept although oldest
        self.assertTrue(paths[3].exists())
        self.assertFalse(paths[1].exists())
        self.assertFalse(paths[2].exists())
        self.assertEqual([r['archive'] for r in removed], [paths[1].name, paths[2].name])
        # once released it can go
        self.assertEqual([r['archive'] for r in mc.evict(self.cache, sizes[3])], [paths[0].name])

    def test_abandoned_temp_removed_only_without_a_builder(self):
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}):
            rec = mc.ensure('tree', self.big)
        key = rec['key']
        tmp = self.cache / f'{mc._TMP_PREFIX}{key}.tar.gz.1.2'
        tmp.write_bytes(b'partial')
        fd = mc._locked(self.cache / 'locks' / f'{key}.lock', mc.fcntl.LOCK_EX)    # a live builder
        try:
            mc.evict(self.cache, 1 << 40)
            self.assertTrue(tmp.exists())
        finally:
            os.close(fd)
        removed = mc.evict(self.cache, 1 << 40)
        self.assertFalse(tmp.exists())
        self.assertEqual(removed, [{'archive': tmp.name, 'bytes': 7, 'abandoned_temp': True}])
        self.assertTrue(Path(rec['archive']).exists())

    def test_build_evicts_down_to_cap(self):
        trees = [make_tree(self.tmp / 'src' / f'u{i}', n=20 + i) for i in range(3)]
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip', mc.ENV_CAP_GIB: str(1e-9)}):
            recs = [mc.ensure('tree', t) for t in trees]
        self.assertEqual([p.name for p in self.cache.glob('*.tar.gz')], [Path(recs[-1]['archive']).name])
        self.assertEqual(recs[-1]['evicted'][0]['archive'], Path(recs[-2]['archive']).name)

    def test_low_free_space_falls_back(self):
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip', mc.ENV_FLOOR_GIB: str(1 << 30)}):
            recs = mc.prepare(self.mounts())
            kube, _, ev, root = self.load(self.mounts(), 'low')
        self.assertEqual(recs[0]['result'], 'refused_low_space')
        self.assertIn(' && tar -xf - ', kube.calls[0][2])
        self.assertFalse(ev[1]['compressed']['used'])
        self.assertEqual(tree_state(root / 'big'), tree_state(self._ref_root()))

    def _ref_root(self):
        _, _, _, r = self.load(self.mounts(), 'ref2')
        return r / 'big'

    def test_evicted_between_prepare_and_load_falls_back(self):
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}):
            rec = mc.prepare(self.mounts())[0]
            os.unlink(rec['archive'])
            kube, _, ev, _ = self.load(self.mounts(), 'gone')
        self.assertIn(' && tar -xf - ', kube.calls[0][2])
        self.assertFalse(ev[1]['compressed']['used'])

    def test_failed_load_releases_the_shared_lock(self):
        class Failing(FakeKube):
            def exec_stream_in(self, *a, **k):
                return ExecOutput(2, b'', b'tar: boom')
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}):
            rec = mc.prepare(self.mounts())[0]
            (self.tmp / 'f').mkdir()
            with self.assertRaises(Exception):
                mat.load(Failing(self.tmp / 'f'), 'pod-y', self.mounts(), slot_timeout_sec=30)
            removed = mc.evict(self.cache, 0)
        self.assertEqual([r['archive'] for r in removed], [Path(rec['archive']).name])


class Launchers(Base):
    def test_prepare_runs_before_the_pod_is_created(self):
        """start_offline_pod calls prepare before building the spec / creating the Pod."""
        import asyncio

        from caesrbench.agentpod import evaluate_common as ec
        order = []

        class Stop(Exception):
            pass

        def fake_prepare(mounts, log=None):
            order.append('prepare')
            return []

        def fake_build(**kw):
            order.append('spec')
            raise Stop()
        ph = mock.MagicMock()
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip'}), \
                mock.patch.object(mc, 'prepare', fake_prepare), \
                mock.patch.object(ec.podspec, 'build_agent_pod', fake_build):
            with self.assertRaises(Stop):
                asyncio.run(ec.start_offline_pod(name='wb-ap-x', order_id='o', run_id='r', mounts=self.mounts(),
                                                 materials_size='1Gi', kube=None, ph=ph, uids={}))
        self.assertEqual(order, ['prepare', 'spec'])
        order.clear()
        with mock.patch.object(mc, 'prepare', fake_prepare), \
                mock.patch.object(ec.podspec, 'build_agent_pod', fake_build):
            os.environ.pop(mc.ENV_COMPRESS, None)
            with self.assertRaises(Stop):
                asyncio.run(ec.start_offline_pod(name='wb-ap-x', order_id='o', run_id='r', mounts=self.mounts(),
                                                 materials_size='1Gi', kube=None, ph=ph, uids={}))
        self.assertEqual(order, ['spec'])                  # off: not even called

    def test_c4_passes_the_switch(self):
        from caesrbench.agentpod.tasks import c4_official as co
        self.assertIn(mc.ENV_COMPRESS, co.PASSED_NAMES)
        with mock.patch.dict(os.environ, {mc.ENV_COMPRESS: 'gzip', mc.ENV_DIR: '/elsewhere'}):
            env, stripped = co.child_env(self.tmp / 'snap', self.tmp / 'ctmp')
        self.assertEqual(env[mc.ENV_COMPRESS], 'gzip')
        self.assertNotIn(mc.ENV_DIR, env)
        self.assertIn(mc.ENV_DIR, stripped)


if __name__ == '__main__':
    unittest.main()
