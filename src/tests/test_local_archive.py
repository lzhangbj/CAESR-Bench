import json
import hashlib
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from caesrbench.runtime.local_archive import LocalArchive


class LocalArchiveTests(unittest.TestCase):
    def test_unbounded_result_and_audit_options_do_not_limit_trace_window(self):
        with tempfile.TemporaryDirectory() as root:
            archive=LocalArchive(Path(root),max_trace_bytes=256,max_files=None,
                max_agent_audit_bytes=None,bound_results_to_trace=False)
            self.assertTrue(archive.append_event({'long':'x'*1024})['truncated'])
            archive.freeze()
            path=archive.write_results({'long':'x'*4096,'agent_audit':{'messages':['x'*4096]}})
            self.assertEqual(len(json.loads(path.read_text())['long']),4096)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_unique_runs_config_and_existing_refused(self):
        first = LocalArchive(self.root, config={"model": "mock"})
        second = LocalArchive(self.root)
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(json.loads((first.path / "config.json").read_text()), {"model": "mock"})
        with self.assertRaises(FileExistsError):
            LocalArchive(self.root, run_id=first.run_id)
        for bad in ("../escape", "", "/tmp", "a/b"):
            with self.assertRaises(ValueError):
                LocalArchive(self.root, run_id=bad)

    def test_redaction_and_incremental_fsync(self):
        archive = LocalArchive(self.root, secrets=("token123",), config={"key": "token123"})
        with mock.patch("caesrbench.runtime.local_archive.os.fsync", wraps=os.fsync) as sync:
            archive.append_event({"token123": ["before token123 after", {"nested": "token123"}]})
            self.assertTrue(sync.called)
        archive.append_event({"event": "next"})
        raw = (archive.path / "traces/events.jsonl").read_text()
        self.assertNotIn("token123", raw)
        self.assertEqual(len(raw.splitlines()), 2)
        self.assertIn("[REDACTED]", raw)
        self.assertNotIn("token123", (archive.path / "config.json").read_text())

    def test_trace_bounds_and_invalid_json(self):
        archive = LocalArchive(self.root, max_trace_bytes=256, secrets=("secret",))
        result = archive.append_event({"output": "secret λ" * 1000})
        self.assertTrue(result["truncated"])
        data = (archive.path / "traces/events.jsonl").read_bytes()
        self.assertLessEqual(len(data), 256)
        self.assertNotIn(b"secret", data)
        with self.assertRaises(ValueError):
            archive.append_event({"bad": float("nan")})

    def test_snapshot_freeze_and_persistent_results(self):
        archive = LocalArchive(self.root)
        first = archive.publish_submission({"lib/main.py": b"hello", "submission.json": b"{}"})
        self.assertEqual((Path(first["path"]) / "files/lib/main.py").read_bytes(), b"hello")
        first["files"].clear()
        with self.assertRaises(FileExistsError):
            archive.publish_submission({"lib/main.py": b"hello", "submission.json": b"{}"})
        final = archive.freeze()
        self.assertEqual(len(final["files"]), 2)
        self.assertEqual(archive.freeze(), final)
        self.assertEqual(json.loads((archive.path / "submission/frozen.json").read_text()), final)
        with self.assertRaises(ValueError):
            archive.publish_submission({"main.py": b"changed"})
        result_path = archive.write_results({"score": 1})
        self.assertEqual(json.loads(result_path.read_text()), {"score": 1})
        with self.assertRaises(FileExistsError):
            archive.write_results({"score": 0})

    def test_empty_freeze(self):
        archive = LocalArchive(self.root)
        with self.assertRaises(ValueError):
            archive.write_results({})
        self.assertIsNone(archive.freeze())

    def test_publication_deadline_before_work(self):
        archive = LocalArchive(self.root)
        for now in (10.0, 11.0):
            with self.assertRaises(TimeoutError):
                archive.publish_submission({"main.py": b"late"}, deadline=10.0,
                                           clock=lambda: now)
        self.assertEqual(list((archive.path / "submission").iterdir()), [])
        for deadline in (float("nan"), float("inf"), True, "10"):
            with self.assertRaises(ValueError):
                archive.publish_submission({"main.py": b"bad"}, deadline=deadline)
        with self.assertRaises(ValueError):
            archive.publish_submission({"main.py": b"bad"}, deadline=10,
                                       clock=lambda: float("nan"))

    def test_late_publication_preserves_prior_selection(self):
        archive = LocalArchive(self.root)
        prior = archive.publish_submission({"main.py": b"valid"}, deadline=10,
                                           clock=lambda: 1.0)
        with self.assertRaises(TimeoutError):
            archive.publish_submission({"main.py": b"late"}, deadline=10,
                                       clock=mock.Mock(side_effect=[1.0, 2.0, 10.0]))
        # Filesystem writes completed, but the orphan must never be selected.
        self.assertEqual(len(list((archive.path / "submission").iterdir())), 2)
        self.assertEqual(archive.freeze(), prior)
        self.assertEqual((Path(prior["path"]) / "files/main.py").read_bytes(), b"valid")

    def test_bad_submission_inputs(self):
        archive = LocalArchive(self.root, max_submission_bytes=5, max_files=2)
        for files in ({}, {"../out": b"x"}, {"/out": b"x"}, {"a//b": b"x"},
                      {"a/./b": b"x"}, {"a\\b": b"x"}, {"a": "text"},
                      {"a": b"123456"}, {"a": b"", "b": b"", "c": b""},
                      {"a": b"", "a/b": b""}):
            with self.subTest(files=files), self.assertRaises(ValueError):
                archive.publish_submission(files)

    def test_symlink_directories_and_trace_hardlinks_rejected(self):
        target = self.root / "real"
        target.mkdir()
        (self.root / "alias").symlink_to(target, target_is_directory=True)
        with self.assertRaises(OSError):
            LocalArchive(self.root / "alias")
        archive = LocalArchive(self.root)
        trace = archive.path / "traces/events.jsonl"
        os.link(trace, self.root / "trace-link")
        with self.assertRaises(ValueError):
            archive.append_event({"event": "do not write"})
        self.assertEqual(trace.read_bytes(), b"")

    def test_symlink_trace_and_results_rejected(self):
        archive = LocalArchive(self.root)
        victim = self.root / "victim"
        victim.write_text("untouched")
        trace = archive.path / "traces/events.jsonl"
        trace.unlink()
        trace.symlink_to(victim)
        with self.assertRaises(OSError):
            archive.append_event({"event": "no"})
        archive.freeze()
        (archive.path / "results/results.json").symlink_to(victim)
        with self.assertRaises(OSError):
            archive.write_results({})
        self.assertEqual(victim.read_text(), "untouched")

    def test_constructor_limits_and_redaction_collisions(self):
        for options in ({"max_trace_bytes": 1}, {"max_files": True},
                        {"max_submission_bytes": -1}, {"max_agent_audit_bytes": 0},
                        {"max_agent_audit_bytes": True}, {"secrets": ("",)},
                        {"config": {"huge": "x" * 1000}, "max_trace_bytes": 256}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                LocalArchive(self.root, **options)
        archive = LocalArchive(self.root, secrets=("one", "two"))
        with self.assertRaises(ValueError):
            archive.append_event({"one": 1, "two": 2})

    def test_large_visual_audit_is_private_hashed_and_not_truncated(self):
        archive = LocalArchive(self.root, secrets=('credential',))
        original = {'score': 1, 'agent_audit': {'images': ['a'*100000],
                    'compactions': [{'summary': 'credential'}]}}
        snapshot = copy.deepcopy(original)
        with self.assertRaisesRegex(ValueError, 'freeze'):
            archive.write_results(original)
        self.assertEqual(list((archive.path/'results').iterdir()), [])
        archive.freeze()
        result_path = archive.write_results(original)
        record = json.loads(result_path.read_text())
        ref = record['agent_audit']
        self.assertEqual(ref['kind'], 'private_json_reference')
        audit_path = archive.path/ref['path']
        data = audit_path.read_bytes()
        self.assertGreater(len(data), archive.max_trace_bytes)
        self.assertEqual(ref['size_bytes'], len(data))
        self.assertEqual(ref['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(json.loads(data)['images'], original['agent_audit']['images'])
        self.assertNotIn(b'credential', data)
        self.assertEqual(original, snapshot)
        self.assertEqual(audit_path.stat().st_mode & 0o777, 0o400)
        self.assertEqual(result_path.stat().st_mode & 0o777, 0o400)
        self.assertEqual((archive.path/'results').stat().st_mode & 0o777, 0o700)
        with self.assertRaises(FileExistsError):
            archive.write_results(original)

    def test_audit_or_other_result_limits_leave_no_partial_publication(self):
        for result in ({'agent_audit': {'image': 'x'*2048}},
                       {'agent_audit': {}, 'oversize': 'x'*65536},
                       {'agent_audit': {'invalid': float('nan')}}):
            archive = LocalArchive(self.root, max_agent_audit_bytes=1024)
            archive.freeze()
            with self.subTest(result_keys=list(result)), self.assertRaises(ValueError):
                archive.write_results(result)
            self.assertEqual(list((archive.path/'results').iterdir()), [])

    def test_audit_symlink_rejected_without_results_or_target_modification(self):
        archive = LocalArchive(self.root)
        archive.freeze()
        victim = self.root/'audit-victim'
        victim.write_text('untouched')
        (archive.path/'results/agent_audit.json').symlink_to(victim)
        with self.assertRaises(OSError):
            archive.write_results({'agent_audit': {'image': 'x'*100000}})
        self.assertFalse((archive.path/'results/results.json').exists())
        self.assertEqual(victim.read_text(), 'untouched')


if __name__ == "__main__":
    unittest.main()
