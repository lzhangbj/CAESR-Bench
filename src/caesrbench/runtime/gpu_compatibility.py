"""Curated OCI preparation for bounded, authored GPU compatibility diagnostics.

No general agent execution, resource qualification, or implicit GPU lease.
"""

import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import threading
import time

from caesrbench.runtime.cpu_isolation import RUNSC_SHA256, file_digest, run_case
from caesrbench.runtime.gvisor_preflight import local_path, run_bounded


def device_record(path: str) -> dict:
    if not re.fullmatch(r"/dev/nvidia(?:[0-9]+|ctl|-uvm)", path):
        raise ValueError("only explicit NVIDIA compute device nodes are allowed")
    info = Path(path).lstat()
    if not stat.S_ISCHR(info.st_mode):
        raise ValueError("expected an actual character device, not a symlink")
    return {"path": path, "type": "c", "major": os.major(info.st_rdev),
            "minor": os.minor(info.st_rdev), "fileMode": 0o666, "uid": 0, "gid": 0}


def oci_spec(rootfs: Path, arguments: list[str], devices: list[dict], *, gpu_count: int = 1) -> dict:
    if not isinstance(rootfs, Path) or not rootfs.is_absolute() or rootfs == Path("/"):
        raise ValueError("an explicit curated root is required")
    try:
        canonical_root = rootfs.resolve(strict=True)
        if canonical_root != rootfs or not rootfs.is_dir():
            raise ValueError("curated root must be an existing canonical directory without symlink aliases")
    except OSError as exc:
        raise ValueError("curated root is not available") from exc
    if type(arguments) is not list or any(type(arg) is not str or "\x00" in arg for arg in arguments):
        raise ValueError("probe arguments must be an explicit string list")
    if type(devices) is not list or any(type(entry) is not dict or type(entry.get("path")) is not str for entry in devices):
        raise ValueError("devices must be explicit device-record objects")
    paths = [entry["path"] for entry in devices]
    if type(gpu_count) is not int or gpu_count not in (0, 1, 2):
        raise ValueError("GPU count must be zero, one or two")
    numeric_paths = [p for p in paths if re.fullmatch(r"/dev/nvidia[0-9]+", p)]
    if devices and (gpu_count == 0 or len(numeric_paths) != gpu_count or len(paths) != gpu_count+2 or
            len(set(paths)) != len(paths) or
            set(paths) != {*numeric_paths, "/dev/nvidiactl", "/dev/nvidia-uvm"}):
        raise ValueError("GPU profile requires exactly its assigned GPUs and two control devices")
    verified_devices = []
    for entry in devices:
        observed = device_record(entry["path"])
        # Re-observe character-device identity rather than trusting injected major/minor
        # numbers or treating environment visibility flags as an access boundary.
        if entry != observed or any(type(entry[key]) is not type(value) for key, value in observed.items()):
            raise ValueError("device record differs from the observed allowed character device")
        verified_devices.append(observed)
    return {
        "ociVersion": "1.0.2", "root": {"path": str(rootfs), "readonly": True},
        "process": {"terminal": False, "user": {"uid": 0, "gid": 0},
                    "args": ["/probe", *arguments], "cwd": "/",
                    "env": ["PATH=/usr/bin:/bin", "LANG=C", "CUDA_CACHE_DISABLE=1"],
                    "noNewPrivileges": True,
                    "capabilities": {name: [] for name in
                                     ("bounding", "effective", "inheritable", "permitted", "ambient")}},
        "mounts": [{"destination": "/proc", "type": "proc", "source": "proc"},
                   {"destination": "/tmp", "type": "tmpfs", "source": "tmpfs",
                    "options": ["nosuid", "nodev", "size=16777216"]}],
        "linux": {"namespaces": [{"type": "network"}], "devices": verified_devices},
    }


def probe_passed(payload, mode: str, expected_uuid: str | None = None, *, expected_uuids=None) -> bool:
    """Fail-closed assessment of the authored probe's final JSON, not exit status.

    CUDA identity is checked against the trusted host-selected UUID. This is a
    bounded compatibility result, not certification of GPU resource isolation.
    Hold/cancellation READY lines are not final success reports and are rejected.
    """
    from caesrbench.core.codec import dumps, loads
    from caesrbench.core.errors import ContractError

    try:
        if type(payload) is dict:
            result = loads(dumps(payload), max_bytes=4096)
        elif type(payload) in (str, bytes):
            result = loads(payload, max_bytes=4096)
        else:
            return False
    except ContractError:
        return False
    if mode == "no-device":
        required = {"ok", "phase", "device_nodes_absent", "driver_reports_no_device",
                    "device_count", "explicit_device_bytes", "cuda_error", "system_errno"}
        if set(result) != required or result["phase"] != "no_device":
            return False
        if any(result[key] is not True for key in ("ok", "device_nodes_absent", "driver_reports_no_device")):
            return False
        if any(type(result[key]) is not int for key in ("device_count", "explicit_device_bytes", "cuda_error", "system_errno")):
            return False
        return (result["explicit_device_bytes"] == 0 and result["system_errno"] == 0 and
                (result["cuda_error"], result["device_count"]) in ((100, -1), (0, 0)))
    if mode != "cuda" or type(expected_uuid) is not str or not re.fullmatch(
            r"GPU-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", expected_uuid):
        return False
    multiple = expected_uuids is not None
    if multiple and (type(expected_uuids) not in (list, tuple) or len(expected_uuids) != 2 or
            any(type(uuid) is not str or not re.fullmatch(
                r"GPU-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", uuid)
                for uuid in expected_uuids) or
            len(set(expected_uuids)) != 2 or expected_uuid not in expected_uuids):
        return False
    visible_flag = "assigned_devices_visible" if multiple else "single_device_visible"
    flags = ("ok", "unassigned_numeric_devices_absent", "cuda_initialized", visible_flag,
             "uuid_matches", "kernel_verified", "cleanup_succeeded")
    required = {*flags, "phase", "device_count", "observed_uuid", "explicit_device_bytes", "cuda_error", "system_errno"}
    if multiple:
        required.add("observed_uuids")
    if set(result) != required or result["phase"] != "complete":
        return False
    if any(result[key] is not True for key in flags):
        return False
    if any(type(result[key]) is not int for key in ("device_count", "explicit_device_bytes", "cuda_error", "system_errno")):
        return False
    if multiple and (type(result['observed_uuids']) is not list or
            len(result['observed_uuids']) != 2 or
            any(type(uuid) is not str for uuid in result['observed_uuids']) or
            set(result['observed_uuids']) != set(expected_uuids)):
        return False
    return (result["device_count"] == (2 if multiple else 1) and result["observed_uuid"] == expected_uuid and
            result["explicit_device_bytes"] == 3072 and result["cuda_error"] == 0 and result["system_errno"] == 0)


def probe_arguments(gpu: dict, index: int = 0) -> list[str]:
    """Trusted assigned identities; never substitute CUDA visibility variables."""
    uuids = gpu.get('selected_uuids', [gpu['selected_uuid']])
    paths = gpu.get('selected_devices', [gpu['selected_device']])
    if (len(uuids) not in (1, 2) or len(paths) != len(uuids) or
            len(set(uuids)) != len(uuids) or len(set(paths)) != len(paths) or
            type(index) is not int or not 0 <= index < len(uuids)):
        raise ValueError('Invalid assigned GPU identity inventory')
    if len(uuids) == 1:
        return [uuids[0], paths[0]]
    return ['multi', uuids[0], paths[0], uuids[1], paths[1], str(index)]


def launch_factory(devices: list[dict]):
    def command(runsc, directory, rootfs, arguments):
        if file_digest(runsc) != RUNSC_SHA256:
            raise ValueError("pinned verified runsc required")
        (directory / "config.json").write_text(
            json.dumps(oci_spec(rootfs, arguments, devices), indent=2) + "\n")
        return [str(runsc), "--rootless", f"--root={directory / 'state'}",
                f"--shared-root={directory / 'shared'}", "--host-settings=ignore",
                "--network=none", "--host-uds=none", "--platform=systrap",
                "--overlay2=all:memory", "--nvproxy-allowed-driver-capabilities=compute,utility",
                f"--debug-log={directory / 'debug.log'}", "--debug",
                "run", f"--bundle={directory}", "wb-gpu-probe"]
    return command


def launch_probe(runsc: Path, directory: Path, rootfs: Path,
                 arguments: list[str], devices: list[dict], **options) -> dict:
    """Caller must hold the approved GPU lease before passing any devices."""
    result = run_case(runsc, directory, rootfs, arguments,
                      command_factory=launch_factory(devices), **options)
    if (result.get("cleanup_confirmed") is True and
            not result["surviving_host_processes"] and result["pipe_eof"] and not inventory()):
        result["removed_disposable_state"].extend(clean_oci_metadata(directory))
        result["runtime_state_empty"] = all(not any((directory / name).iterdir())
                                            for name in ("tmp", "state", "shared", "xdg"))
        (directory / "case.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def clean_oci_metadata(directory: Path) -> list[str]:
    """Only after confirmed runtime death: remove three known OCI bookkeeping files.

    Never invoke runsc delete using stale host PIDs from its persisted state.
    This is not a process-killing or general recursive-delete operation.
    """
    state = directory / "state"
    if (not directory.is_absolute() or directory.resolve(strict=True) != directory or
            not stat.S_ISDIR(state.lstat().st_mode) or state.is_mount() or
            state.resolve(strict=True) != state):
        raise RuntimeError("OCI state directory must be canonical, unmounted and not a symlink")
    expected = {"runsc-wb-gpu-probe.sock": stat.S_ISSOCK,
                "wb-gpu-probe_sandbox:wb-gpu-probe.lock": stat.S_ISREG,
                "wb-gpu-probe_sandbox:wb-gpu-probe.state": stat.S_ISREG}
    entries = list(state.iterdir())
    if any(path.name not in expected or not expected[path.name](path.lstat().st_mode)
           or path.is_mount() for path in entries):
        raise RuntimeError("unknown OCI state; refuse disposable-state cleanup")
    removed = []
    for path in entries:
        path.unlink()
        removed.append("state/" + path.name)
    return removed


def inventory() -> list[dict]:
    result = subprocess.run(
        ["/usr/bin/nvidia-smi", "--query-compute-apps=pid,gpu_uuid,used_memory",
         "--format=csv,noheader,nounits"], env={"PATH": "/usr/bin:/bin", "LANG": "C"},
        capture_output=True, text=True, timeout=10, check=True)
    rows = []
    for line in result.stdout.splitlines():
        pid, uuid, memory = [part.strip() for part in line.split(",")]
        rows.append({"pid": int(pid), "uuid": uuid, "memory_mib": memory})
    return rows


def prepare(runsc: Path, output: Path, *, selected=None) -> dict:
    """Compile/copy a fixed root with read-only GPU metadata queries, no CUDA work."""
    if file_digest(runsc) != RUNSC_SHA256:
        raise ValueError("pinned verified runsc required")
    output.mkdir(parents=True, exist_ok=False)
    root = output / "rootfs"
    for name in ("tmp", "proc", "dev", "lib/x86_64-linux-gnu", "lib64"):
        (root / name).mkdir(parents=True, exist_ok=True)
    # The rootless gofer bind-mounts declared host devices onto these empty
    # targets in its private namespace. It cannot create them in a root-owned
    # curated directory. These are ordinary files, not host device nodes.
    selected = [selected_gpu()] if selected is None else selected
    if (type(selected) is not list or len(selected) not in (1, 2) or
            len({uuid for uuid, _ in selected}) != len(selected) or
            len({path for _, path in selected}) != len(selected) or
            any(not re.fullmatch(r"/dev/nvidia[0-9]+", path) for _, path in selected)):
        raise ValueError("Invalid selected GPU inventory")
    for path in (*[path for _, path in selected], "/dev/nvidiactl", "/dev/nvidia-uvm"):
        (root / path.lstrip("/")).touch(exist_ok=False)
    source = Path(__file__).with_name("probes") / "gpu_compatibility.c"
    result = run_bounded([
        "/usr/bin/cc", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I/usr/local/cuda/targets/x86_64-linux/include", str(source),
        "-L/usr/lib/x86_64-linux-gnu", "-lcuda", "-o", str(root / "probe")],
        output / "compile")
    if result["exit_code"] != 0:
        raise RuntimeError("offline GPU probe compilation failed; see compile logs")
    # Explicit copies, never a bind of host /usr, /lib, /dev, or a home directory.
    libraries = ["libcuda.so.1", "libnvidia-ptxjitcompiler.so.1", "libnvidia-nvvm.so.4",
                 "libc.so.6", "libm.so.6", "libdl.so.2", "libpthread.so.0", "librt.so.1"]
    for name in libraries:
        shutil.copyfile(Path("/usr/lib/x86_64-linux-gnu") / name,
                        root / "lib/x86_64-linux-gnu" / name)
    shutil.copyfile("/lib64/ld-linux-x86-64.so.2", root / "lib64/ld-linux-x86-64.so.2")
    (root / "lib64/ld-linux-x86-64.so.2").chmod(0o755)
    files = {str(path.relative_to(root)): file_digest(path)
             for path in root.rglob("*") if path.is_file()}
    manifest = {"runsc_sha256": file_digest(runsc), "source_sha256": file_digest(source),
                "rootfs_files": files, "compile": result, "gpu_execution_tested": False}
    (output / "prepared.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def validate_prepared(output: Path, runsc: Path) -> None:
    """Read-only hash validation before a GPU lease can be authorized."""
    manifest = json.loads((output / "prepared.json").read_text())
    root = output / "rootfs"
    if file_digest(runsc) != RUNSC_SHA256 or manifest["runsc_sha256"] != RUNSC_SHA256:
        raise ValueError("runtime hash changed")
    source = Path(__file__).with_name("probes") / "gpu_compatibility.c"
    if file_digest(source) != manifest["source_sha256"]:
        raise ValueError("authored source changed after preparation")
    actual = {str(path.relative_to(root)): file_digest(path)
              for path in root.rglob("*") if path.is_file()}
    if actual != manifest["rootfs_files"]:
        raise ValueError("curated root changed after preparation")


def selected_gpu() -> tuple[str, str]:
    """Read-only UUID-to-device mapping; never assume CUDA ordinal equals minor."""
    query = subprocess.run(["/usr/bin/nvidia-smi", "--id=0", "--query-gpu=uuid",
                            "--format=csv,noheader"], capture_output=True, text=True,
                           timeout=10, check=True, env={"PATH": "/usr/bin:/bin", "LANG": "C"})
    uuid = query.stdout.strip()
    if not re.fullmatch(r"GPU-[0-9a-f-]{36}", uuid):
        raise ValueError("unexpected host GPU UUID")
    return uuid, _device_for_uuid(uuid)


def selected_gpus(count: int) -> list[tuple[str, str]]:
    """Map the complete outer allocation by UUID; host ordinals are not minors."""
    if type(count) is not int or count not in (1, 2):
        raise ValueError('Requested GPU count must be one or two')
    query = subprocess.run(["/usr/bin/nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=10, check=True,
                           env={"PATH": "/usr/bin:/bin", "LANG": "C"})
    uuids = [line.strip() for line in query.stdout.splitlines()]
    if len(uuids) != count or len(set(uuids)) != count or any(not re.fullmatch(
            r"GPU-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", uuid) for uuid in uuids):
        raise RuntimeError('GPU profile requires exactly its requested outer-pod GPU identities')
    selected = [(uuid, _device_for_uuid(uuid)) for uuid in uuids]
    if len({path for _, path in selected}) != count:
        raise RuntimeError('Assigned GPU UUIDs map to duplicate device paths')
    return selected


def _device_for_uuid(uuid: str) -> str:
    matches = []
    for info_path in Path("/proc/driver/nvidia/gpus").glob("*/information"):
        info = dict(line.split(":", 1) for line in info_path.read_text().splitlines() if ":" in line)
        if info.get("GPU UUID", "").strip() == uuid:
            matches.append(info.get("Device Minor", "").strip())
    if len(matches) != 1 or not matches[0].isdecimal():
        raise ValueError("cannot map selected UUID to its observed host device minor")
    selected_path = f"/dev/nvidia{int(matches[0])}"
    return selected_path


def execute_prepared(runsc: Path, output: Path) -> dict:
    """Only invoke inside the separately approved node-local GPU transition lease."""
    validate_prepared(output, runsc)
    root = output / "rootfs"
    if inventory():
        raise RuntimeError("expected lease with no pre-existing compute contexts")
    uuid, selected_path = selected_gpu()
    devices = [device_record(p) for p in (selected_path, "/dev/nvidiactl", "/dev/nvidia-uvm")]
    cases = {}
    report = {"checkpoint": "gpu-compatibility", "qualified": False,
              "aggregate_resource_limits_qualified": False, "gpu_checks_passed": False,
              "gpu_execution_tested": False,
              "rendering_tested": False, "selected_uuid": uuid, "devices": devices,
              "host_settings_changed": False, "cases": cases}
    try:
        for name, args, devs in (("cpu-denial", ["no-device"], []),
                                 ("cuda-first", [uuid, selected_path], devices),
                                 ("cuda-fresh", [uuid, selected_path], devices)):
            cases[name] = launch_probe(runsc, output / name, root, args, devs)
            cases[name]["compute_contexts_after"] = inventory()
            cases[name]["probe_checks_passed"] = probe_passed(
                cases[name]["stdout"], "no-device" if name == "cpu-denial" else "cuda", uuid)
            # Fail closed before continuing if any normal case fails.
            if (cases[name]["exit_code"] != 0 or cases[name]["compute_contexts_after"] or
                    not cases[name]["probe_checks_passed"]):
                return report
            if name.startswith("cuda-"):
                report["gpu_execution_tested"] = True
        cases["timeout"] = launch_probe(runsc, output / "timeout", root,
                                         [uuid, selected_path, "hold"], devices, stop_mode="timeout")
        cases["timeout"]["compute_contexts_after"] = inventory()
        ready, cancel = threading.Event(), threading.Event()
        def cancel_ready():
            if ready.wait(5):
                time.sleep(0.3)
                cancel.set()
        thread = threading.Thread(target=cancel_ready, daemon=True)
        thread.start()
        try:
            cases["cancellation"] = launch_probe(
                runsc, output / "cancellation", root, [uuid, selected_path, "hold"], devices,
                cancel_event=cancel, ready_event=ready)
        finally:
            thread.join(5.5)
        cases["cancellation"]["compute_contexts_after"] = inventory()
        expected_ready = f"READY kernel_verified=true uuid={uuid} explicit_device_bytes=3072\n"
        report["gpu_checks_passed"] = (
            cases["timeout"]["status"] == "timeout" and cases["timeout"]["ready_observed"] and
            cases["cancellation"]["status"] == "cancelled" and cases["cancellation"]["ready_observed"] and
            all(cases[name]["stdout"] == expected_ready for name in ("timeout", "cancellation")) and
            all(c.get("cleanup_confirmed") is True and
                not c["compute_contexts_after"] and not c["surviving_host_processes"] and
                c["pipe_eof"] and c["runtime_state_empty"] for c in cases.values()))
        return report
    finally:
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runsc", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--execute-prepared", action="store_true")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[3]
    runsc, output = local_path(args.runsc, repo), local_path(args.output, repo)
    if args.prepare:
        prepare(runsc, output)
        print(json.dumps({"prepared": True, "gpu_execution_tested": False}))
        return 0
    result = execute_prepared(runsc, output)
    print(json.dumps({"gpu_checks_passed": result["gpu_checks_passed"], "qualified": False}))
    return 0 if result["gpu_checks_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
