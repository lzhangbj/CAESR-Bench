"""Pure OCI/launcher tests: no GPU access, subprocess launch or process signals."""

import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from caesrbench.runtime import gpu_compatibility as gpu


def character_device(path, major, minor):
    return {"path": path, "type": "c", "major": major, "minor": minor,
            "fileMode": 0o666, "uid": 0, "gid": 0}


def one_gpu_devices():
    return [character_device("/dev/nvidia0", 195, 0),
            character_device("/dev/nvidiactl", 195, 255),
            character_device("/dev/nvidia-uvm", 511, 0)]


class DeviceRecordTests(unittest.TestCase):
    def test_character_device_fields_from_lstat(self):
        info = SimpleNamespace(st_mode=stat.S_IFCHR | 0o660, st_rdev=os.makedev(195, 7))
        with patch.object(Path, "lstat", return_value=info) as inspect:
            actual = gpu.device_record("/dev/nvidia7")
        self.assertEqual(actual, character_device("/dev/nvidia7", 195, 7))
        inspect.assert_called_once_with()

    def test_reject_unlisted_device_paths_before_inspection(self):
        with patch.object(Path, "lstat") as inspect:
            for path in ("/dev/null", "/dev/nvidia-modeset", "/dev/nvidia-uvm-tools",
                         "/dev/nvidia-caps/nvidia-cap1", "/dev/nvidia0/../nvidia1",
                         "nvidia0", "/dev/nvidia0\n", "/dev/nvidia"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    gpu.device_record(path)
            inspect.assert_not_called()

    def test_reject_symlink_regular_file_and_block_device(self):
        for kind in (stat.S_IFLNK, stat.S_IFREG, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFDIR):
            info = SimpleNamespace(st_mode=kind | 0o777, st_rdev=os.makedev(195, 0))
            with self.subTest(kind=kind), patch.object(Path, "lstat", return_value=info):
                with self.assertRaises(ValueError):
                    gpu.device_record("/dev/nvidia0")


class MockedOciEnvironment(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(Path, "resolve", autospec=True, side_effect=lambda path, strict=False: path))
        self.enterContext(patch.object(Path, "is_dir", return_value=True))
        self.enterContext(patch.object(gpu, "device_record", side_effect=lambda path: next(
            dict(record) for record in one_gpu_devices() if record["path"] == path)))


class OciSpecificationTests(MockedOciEnvironment):
    def test_explicit_root_and_readonly_mount(self):
        spec = gpu.oci_spec(Path("/approved/curated-root"), ["--enumerate"], [])
        self.assertEqual(spec["root"], {"path": "/approved/curated-root", "readonly": True})
        self.assertEqual(spec["process"]["args"], ["/probe", "--enumerate"])
        for root in (Path("/"), Path("relative/root")):
            with self.subTest(root=root), self.assertRaises(ValueError):
                gpu.oci_spec(root, [], [])

    def test_reject_noncanonical_missing_or_nondirectory_root(self):
        with patch.object(Path, "resolve", return_value=Path("/different/canonical-root")):
            with self.assertRaises(ValueError):
                gpu.oci_spec(Path("/approved/symlink-root"), [], [])
        with patch.object(Path, "resolve", side_effect=FileNotFoundError):
            with self.assertRaises(ValueError):
                gpu.oci_spec(Path("/missing/root"), [], [])
        with patch.object(Path, "is_dir", return_value=False):
            with self.assertRaises(ValueError):
                gpu.oci_spec(Path("/approved/regular-file"), [], [])

    def test_empty_and_exact_single_gpu_inventory(self):
        root = Path("/approved/curated-root")
        self.assertEqual(gpu.oci_spec(root, [], [])["linux"]["devices"], [])
        devices = one_gpu_devices()
        self.assertEqual(gpu.oci_spec(root, [], devices)["linux"]["devices"], devices)

    def test_reject_extra_missing_duplicate_or_unlisted_devices(self):
        valid = one_gpu_devices()
        cases = [valid[:1], valid[:2], valid + [character_device("/dev/nvidia1", 195, 1)],
                 [valid[0], valid[0], valid[2]], [valid[0], valid[1], character_device("/dev/null", 1, 3)],
                 [valid[0], valid[1], character_device("/dev/nvidia-uvm-tools", 511, 1)]]
        for devices in cases:
            with self.subTest(paths=[d["path"] for d in devices]), self.assertRaises(ValueError):
                gpu.oci_spec(Path("/approved/curated-root"), [], devices)

    def test_reject_forged_device_metadata_even_with_allowed_paths(self):
        for key, value in (("major", 1), ("minor", 3), ("type", "b"), ("fileMode", 0o777),
                           ("uid", 1000), ("gid", 1000), ("minor", False), ("extra", "not-allowed")):
            devices = one_gpu_devices()
            devices[0][key] = value
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                gpu.oci_spec(Path("/approved/root"), [], devices)

    def test_spec_copies_verified_inventory(self):
        devices = one_gpu_devices()
        spec = gpu.oci_spec(Path("/approved/root"), [], devices)
        devices[0]["major"] = 1
        self.assertEqual(spec["linux"]["devices"][0]["major"], 195)

    def test_argument_and_inventory_types(self):
        for arguments in ("--enumerate", [None], ["bad\x00argument"]):
            with self.assertRaises(ValueError):
                gpu.oci_spec(Path("/approved/root"), arguments, [])
        for devices in (None, {}, [None], [{}], [{"path": 1}]):
            with self.assertRaises(ValueError):
                gpu.oci_spec(Path("/approved/root"), [], devices)

    def test_environment_not_inherited_or_used_as_device_isolation(self):
        hostile_environment = {"SECRET_CANARY": "not-in-spec", "CUDA_VISIBLE_DEVICES": "all",
                               "NVIDIA_VISIBLE_DEVICES": "all", "LD_PRELOAD": "/outside/inject.so"}
        with patch.dict(os.environ, hostile_environment):
            spec = gpu.oci_spec(Path("/approved/curated-root"), [], one_gpu_devices())
        environment = spec["process"]["env"]
        self.assertEqual(environment, ["PATH=/usr/bin:/bin", "LANG=C", "CUDA_CACHE_DISABLE=1"])
        for prefix in ("SECRET_CANARY=", "CUDA_VISIBLE_DEVICES=", "NVIDIA_VISIBLE_DEVICES=", "LD_PRELOAD="):
            self.assertFalse(any(item.startswith(prefix) for item in environment))
        self.assertEqual(len(spec["linux"]["devices"]), 3)

    def test_no_caps_privilege_elevation_or_host_mounts(self):
        spec = gpu.oci_spec(Path("/approved/curated-root"), [], one_gpu_devices())
        process = spec["process"]
        self.assertTrue(process["noNewPrivileges"])
        self.assertTrue(all(value == [] for value in process["capabilities"].values()))
        self.assertFalse(process["terminal"])
        self.assertEqual(spec["linux"]["namespaces"], [{"type": "network"}])
        self.assertEqual({mount["destination"] for mount in spec["mounts"]}, {"/proc", "/tmp"})
        temporary = next(mount for mount in spec["mounts"] if mount["destination"] == "/tmp")
        self.assertEqual(temporary["type"], "tmpfs")
        self.assertIn("nodev", temporary["options"])
        self.assertIn("nosuid", temporary["options"])
        self.assertIn("size=16777216", temporary["options"])


class LaunchConstructionTests(MockedOciEnvironment):
    def test_pinned_digest_checked_before_any_config_write(self):
        command = gpu.launch_factory(one_gpu_devices())
        with patch.object(gpu, "file_digest", return_value="0" * 64), patch.object(Path, "write_text") as write:
            with self.assertRaises(ValueError):
                command(Path("/approved/runsc"), Path("/approved/case"), Path("/approved/root"), [])
            write.assert_not_called()

    def test_launch_flags_and_serialized_spec_without_launch(self):
        command = gpu.launch_factory(one_gpu_devices())
        with patch.object(gpu, "file_digest", return_value=gpu.RUNSC_SHA256) as digest, \
                patch.object(Path, "write_text") as write:
            argv = command(Path("/approved/runsc"), Path("/approved/case"),
                           Path("/approved/root"), ["--enumerate"])
        digest.assert_called_once_with(Path("/approved/runsc"))
        self.assertEqual(argv[0], "/approved/runsc")
        for flag in ("--rootless", "--network=none", "--host-uds=none", "--platform=systrap",
                     "--overlay2=all:memory", "--nvproxy-allowed-driver-capabilities=compute,utility"):
            self.assertIn(flag, argv)
        self.assertIn("--root=/approved/case/state", argv)
        self.assertIn("--shared-root=/approved/case/shared", argv)
        self.assertEqual(argv[-3:], ["run", "--bundle=/approved/case", "wb-gpu-probe"])
        self.assertNotIn("--network=host", argv)
        self.assertNotIn("--host-uds=all", argv)
        write.assert_called_once()
        serialized = write.call_args.args[0]
        spec = json.loads(serialized)
        self.assertEqual(spec["process"]["args"], ["/probe", "--enumerate"])
        self.assertEqual(spec["linux"]["devices"], one_gpu_devices())

    def test_launch_probe_delegates_only_to_mock_runner(self):
        devices = one_gpu_devices()
        expected = {"status": "mock-only", "surviving_host_processes": [{"pid": 123}], "pipe_eof": False}
        with patch.object(gpu, "run_case", return_value=expected) as run, patch.object(gpu, "inventory") as inventory:
            actual = gpu.launch_probe(Path("/approved/runsc"), Path("/approved/case"),
                                      Path("/approved/root"), ["--enumerate"], devices)
        inventory.assert_not_called()
        self.assertIs(actual, expected)
        run.assert_called_once()
        self.assertEqual(run.call_args.args, (Path("/approved/runsc"), Path("/approved/case"),
                                             Path("/approved/root"), ["--enumerate"]))
        self.assertTrue(callable(run.call_args.kwargs["command_factory"]))


class MetadataCleanupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(Path, "resolve", autospec=True, side_effect=lambda path, strict=False: path))
        self.enterContext(patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700)))
        self.enterContext(patch.object(Path, "is_mount", return_value=False))

    def entry(self, name, kind, *, mounted=False):
        entry = Mock()
        entry.name = name
        entry.lstat.return_value = SimpleNamespace(st_mode=kind | 0o600)
        entry.is_mount.return_value = mounted
        return entry

    def known_entries(self):
        return [self.entry("runsc-wb-gpu-probe.sock", stat.S_IFSOCK),
                self.entry("wb-gpu-probe_sandbox:wb-gpu-probe.lock", stat.S_IFREG),
                self.entry("wb-gpu-probe_sandbox:wb-gpu-probe.state", stat.S_IFREG)]

    def test_deletes_only_three_recognized_bookkeeping_entries(self):
        entries = self.known_entries()
        with patch.object(Path, "iterdir", return_value=iter(entries)):
            removed = gpu.clean_oci_metadata(Path("/approved/case"))
        self.assertEqual(removed, ["state/" + entry.name for entry in entries])
        for entry in entries:
            entry.unlink.assert_called_once_with()

    def test_empty_state_is_idempotent(self):
        with patch.object(Path, "iterdir", return_value=iter(())):
            self.assertEqual(gpu.clean_oci_metadata(Path("/approved/case")), [])

    def test_unknown_entry_prevents_all_deletions(self):
        entries = self.known_entries() + [self.entry("unrelated-file", stat.S_IFREG)]
        with patch.object(Path, "iterdir", return_value=iter(entries)):
            with self.assertRaises(RuntimeError):
                gpu.clean_oci_metadata(Path("/approved/case"))
        for entry in entries:
            entry.unlink.assert_not_called()

    def test_known_names_with_symlink_directory_or_wrong_file_type_rejected(self):
        names = [("runsc-wb-gpu-probe.sock", stat.S_IFREG),
                 ("wb-gpu-probe_sandbox:wb-gpu-probe.lock", stat.S_IFSOCK)]
        names.extend(("wb-gpu-probe_sandbox:wb-gpu-probe.state", kind)
                     for kind in (stat.S_IFLNK, stat.S_IFDIR, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO))
        for name, kind in names:
            entry = self.entry(name, kind)
            with self.subTest(name=name, kind=kind), patch.object(Path, "iterdir", return_value=iter([entry])):
                with self.assertRaises(RuntimeError):
                    gpu.clean_oci_metadata(Path("/approved/case"))
            entry.unlink.assert_not_called()

    def test_mountpoint_rejected_even_with_known_name_and_type(self):
        entry = self.entry("wb-gpu-probe_sandbox:wb-gpu-probe.state", stat.S_IFREG, mounted=True)
        with patch.object(Path, "iterdir", return_value=iter([entry])):
            with self.assertRaises(RuntimeError):
                gpu.clean_oci_metadata(Path("/approved/case"))
        entry.unlink.assert_not_called()

    def test_state_directory_symlink_or_mount_rejected_before_iteration(self):
        for kind in (stat.S_IFLNK, stat.S_IFREG):
            with self.subTest(kind=kind), \
                    patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=kind | 0o700)), \
                    patch.object(Path, "iterdir") as listing:
                with self.assertRaises(RuntimeError):
                    gpu.clean_oci_metadata(Path("/approved/case"))
                listing.assert_not_called()
        with patch.object(Path, "is_mount", return_value=True), patch.object(Path, "iterdir") as listing:
            with self.assertRaises(RuntimeError):
                gpu.clean_oci_metadata(Path("/approved/case"))
            listing.assert_not_called()

    def test_noncanonical_or_relative_case_rejected_before_iteration(self):
        with patch.object(Path, "resolve", return_value=Path("/outside/case")), \
                patch.object(Path, "iterdir") as listing:
            with self.assertRaises(RuntimeError):
                gpu.clean_oci_metadata(Path("/approved/case"))
            listing.assert_not_called()
        with patch.object(Path, "iterdir") as listing:
            with self.assertRaises(RuntimeError):
                gpu.clean_oci_metadata(Path("relative/case"))
            listing.assert_not_called()


class LaunchCleanupGatingTests(unittest.TestCase):
    def result(self, *, survivors=(), pipe_eof=True):
        return {"status": "mock-only", "surviving_host_processes": list(survivors),
                "pipe_eof": pipe_eof, "removed_disposable_state": [], "runtime_state_empty": False,
                "cleanup_confirmed": True}

    def launch(self):
        return gpu.launch_probe(Path("/approved/runsc"), Path("/approved/case"),
                                Path("/approved/root"), ["no-device"], [])

    def test_no_cleanup_with_surviving_process_or_unclosed_pipe(self):
        for result in (self.result(survivors=[{"pid": 123}]), self.result(pipe_eof=False)):
            with patch.object(gpu, "run_case", return_value=result), \
                    patch.object(gpu, "inventory") as inventory, \
                    patch.object(gpu, "clean_oci_metadata") as cleanup, \
                    patch.object(Path, "write_text") as write:
                self.assertIs(self.launch(), result)
                inventory.assert_not_called()
                cleanup.assert_not_called()
                write.assert_not_called()

    def test_no_metadata_cleanup_without_explicit_runtime_cleanup_confirmation(self):
        for flag in (False, None, 1):
            result = self.result()
            result["cleanup_confirmed"] = flag
            with patch.object(gpu, "run_case", return_value=result), \
                    patch.object(gpu, "inventory") as inventory, \
                    patch.object(gpu, "clean_oci_metadata") as cleanup:
                self.launch()
                inventory.assert_not_called()
                cleanup.assert_not_called()

    def test_no_cleanup_with_remaining_gpu_context(self):
        with patch.object(gpu, "run_case", return_value=self.result()), \
                patch.object(gpu, "inventory", return_value=[{"pid": 123, "uuid": "unrelated"}]) as inventory, \
                patch.object(gpu, "clean_oci_metadata") as cleanup, patch.object(Path, "write_text") as write:
            self.launch()
            inventory.assert_called_once_with()
            cleanup.assert_not_called()
            write.assert_not_called()

    def test_inventory_failure_prevents_cleanup(self):
        with patch.object(gpu, "run_case", return_value=self.result()), \
                patch.object(gpu, "inventory", side_effect=RuntimeError("inventory unavailable")), \
                patch.object(gpu, "clean_oci_metadata") as cleanup:
            with self.assertRaises(RuntimeError):
                self.launch()
            cleanup.assert_not_called()

    def test_cleanup_only_after_all_checks_then_records_removed_files(self):
        result = self.result()
        removed = ["state/wb-gpu-probe_sandbox:wb-gpu-probe.state"]
        with patch.object(gpu, "run_case", return_value=result), \
                patch.object(gpu, "inventory", return_value=[]) as inventory, \
                patch.object(gpu, "clean_oci_metadata", return_value=removed) as cleanup, \
                patch.object(Path, "iterdir", side_effect=lambda: iter(())), \
                patch.object(Path, "write_text") as write:
            actual = self.launch()
        inventory.assert_called_once_with()
        cleanup.assert_called_once_with(Path("/approved/case"))
        self.assertEqual(actual["removed_disposable_state"], removed)
        self.assertTrue(actual["runtime_state_empty"])
        self.assertEqual(json.loads(write.call_args.args[0]), actual)

    def test_unrelated_remaining_runtime_state_is_not_declared_empty(self):
        with patch.object(gpu, "run_case", return_value=self.result()), \
                patch.object(gpu, "inventory", return_value=[]), \
                patch.object(gpu, "clean_oci_metadata", return_value=[]), \
                patch.object(Path, "iterdir", autospec=True, side_effect=lambda path: iter(
                    [Path("unrelated")] if path.name == "tmp" else [])), \
                patch.object(Path, "write_text"):
            self.assertFalse(self.launch()["runtime_state_empty"])


GPU_UUID = "GPU-12345678-1234-1234-1234-123456789abc"


def cuda_report():
    return {"ok": True, "phase": "complete", "unassigned_numeric_devices_absent": True,
            "cuda_initialized": True, "single_device_visible": True, "device_count": 1,
            "observed_uuid": GPU_UUID, "uuid_matches": True, "kernel_verified": True,
            "cleanup_succeeded": True, "explicit_device_bytes": 3072, "cuda_error": 0, "system_errno": 0}


def denial_report():
    return {"ok": True, "phase": "no_device", "device_nodes_absent": True,
            "driver_reports_no_device": True, "device_count": -1, "explicit_device_bytes": 0,
            "cuda_error": 100, "system_errno": 0}


class ProbeAssessmentTests(unittest.TestCase):
    def test_complete_cuda_report_needs_host_selected_uuid(self):
        for report in (cuda_report(), json.dumps(cuda_report()), json.dumps(cuda_report()).encode()):
            self.assertTrue(gpu.probe_passed(report, "cuda", GPU_UUID))
        self.assertFalse(gpu.probe_passed(cuda_report(), "cuda"))
        self.assertFalse(gpu.probe_passed(cuda_report(), "cuda", GPU_UUID[:-1] + "d"))
        self.assertFalse(gpu.probe_passed(cuda_report(), "unknown", GPU_UUID))

    def test_every_cuda_flag_is_strictly_true(self):
        flags = [key for key, value in cuda_report().items() if type(value) is bool]
        for key in flags:
            for value in (False, 1, "true", None):
                with self.subTest(field=key, value=value):
                    self.assertFalse(gpu.probe_passed({**cuda_report(), key: value}, "cuda", GPU_UUID))

    def test_cuda_numeric_identity_and_error_checks(self):
        for key, value in (("device_count", 2), ("device_count", True), ("device_count", 1.0),
                           ("explicit_device_bytes", 3073), ("cuda_error", 1), ("cuda_error", False),
                           ("system_errno", 1), ("phase", "hold"), ("observed_uuid", "GPU-wrong")):
            with self.subTest(field=key, value=value):
                self.assertFalse(gpu.probe_passed({**cuda_report(), key: value}, "cuda", GPU_UUID))

    def test_no_device_requires_explicit_driver_outcome(self):
        self.assertTrue(gpu.probe_passed(denial_report(), "no-device"))
        self.assertTrue(gpu.probe_passed({**denial_report(), "device_count": 0, "cuda_error": 0}, "no-device"))
        for key, value in (("ok", 1), ("device_nodes_absent", False), ("driver_reports_no_device", False),
                           ("device_count", 0), ("cuda_error", 0), ("explicit_device_bytes", 1),
                           ("system_errno", 1), ("cuda_error", 999), ("device_count", False)):
            with self.subTest(field=key, value=value):
                self.assertFalse(gpu.probe_passed({**denial_report(), key: value}, "no-device"))

    def test_reject_sparse_unknown_duplicate_nonfinite_and_oversized_reports(self):
        examples = [{"ok": True}, {**cuda_report(), "extra": True}, "{}", b"[]", b"null", [], None, "not-json",
                    "READY kernel_verified=true", '{"ok":true,"ok":false}', '{"ok":NaN}',
                    " " * 4097 + "{}", {**cuda_report(), "device_count": float("inf")}]
        incomplete = cuda_report()
        incomplete.pop("cleanup_succeeded")
        examples.append(incomplete)
        for report in examples:
            with self.subTest(report=str(report)[:80]):
                self.assertFalse(gpu.probe_passed(report, "cuda", GPU_UUID))


if __name__ == "__main__":
    unittest.main()
