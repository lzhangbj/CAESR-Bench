"""Opt-in gVisor compatibility diagnostic, NOT an untrusted execution backend.

Runs only version/driver-list queries and a compiled repository-authored hello.
Never enables GPU access, host-setting adjustment, or global runtime installation.
Requires a locally installed, independently checksum-verified runsc release.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time


def supported_drivers(output: str) -> set[str]:
    return {line.strip() for line in output.splitlines()
            if re.fullmatch(r"\d+\.\d+\.\d+", line.strip())}


def host_driver(text: str) -> str | None:
    match = re.search(r"Kernel Module.*?\s(\d+\.\d+\.\d+)\s", text)
    return match.group(1) if match else None


def local_path(path: Path, repo: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(repo.resolve()) or resolved == repo.resolve():
        raise ValueError("probe paths must be children of the repository")
    return resolved


def startup_command(runsc: Path, directory: Path, rootfs: Path, platform: str) -> list[str]:
    if platform not in {"systrap", "ptrace"}:
        raise ValueError("only administrator-free diagnostic platforms are permitted")
    return [str(runsc), "--rootless", f"--root={directory / 'state'}",
            f"--shared-root={directory / 'shared'}", "--host-settings=ignore",
            "--network=none", f"--platform={platform}",
            f"--debug-log={directory / 'debug.log'}", "--debug",
            "do", f"--root={rootfs}", "--cwd=/", "/hello"]


def run_bounded(command: list[str], directory: Path, *, uid: int | None = None,
                gid: int | None = None, seconds: float = 15) -> dict:
    """Bound reviewed diagnostic commands, not hostile programs or resource tests."""
    cpus = sorted(os.sched_getaffinity(0))[:2]
    # Do not use RLIMIT_FSIZE as a log cap: it also limits gVisor's application
    # memory memfd and breaks startup. These are tiny trusted diagnostics only;
    # a future execution backend needs separately bounded output and real quotas.
    wrapped = ["/usr/bin/taskset", "-c", ",".join(map(str, cpus)),
               "/usr/bin/prlimit", "--cpu=10:10",
               "--core=0:0", "--", *command]
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "GOMAXPROCS": "2",
           "TMPDIR": str(directory / "tmp"), "XDG_RUNTIME_DIR": str(directory / "xdg")}
    directory.mkdir(parents=True, exist_ok=False)
    for name in ("tmp", "xdg", "state", "shared"):
        (directory / name).mkdir(mode=0o700)
        if uid is not None:
            os.chown(directory / name, uid, gid)
    if uid is not None:
        os.chown(directory, uid, gid)
    started = time.monotonic()
    options = {} if uid is None else {"user": uid, "group": gid, "extra_groups": []}
    with (directory / "stdout.txt").open("xb") as out, (directory / "stderr.txt").open("xb") as err:
        process = subprocess.Popen(wrapped, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                   stdout=out, stderr=err, start_new_session=True, close_fds=True,
                                   **options)
        timed_out = False
        try:
            process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            # Exact group created by this diagnostic, never existing workloads.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=3)
    return {"command": command, "exit_code": process.returncode, "timed_out": timed_out,
            "elapsed_seconds": time.monotonic() - started,
            "stdout": (directory / "stdout.txt").read_bytes()[:65536].decode(errors="replace"),
            "stderr": (directory / "stderr.txt").read_bytes()[:65536].decode(errors="replace")}


def investigate(runsc: Path, output: Path, repo: Path) -> dict:
    runsc, output = local_path(runsc, repo), local_path(output, repo)
    if not runsc.is_file():
        raise ValueError("local verified runsc binary is missing")
    for executable in ("/usr/bin/taskset", "/usr/bin/prlimit", "/usr/bin/cc"):
        if not Path(executable).is_file():
            raise ValueError("required local diagnostic tool is missing")
    output.mkdir(parents=True, exist_ok=False)
    version = run_bounded([str(runsc), "--version"], output / "version")
    drivers = run_bounded([str(runsc), "nvproxy", "list-supported-drivers"], output / "drivers")
    nvidia = Path("/proc/driver/nvidia/version")
    driver = host_driver(nvidia.read_text()) if nvidia.exists() else None
    rootfs = output / "rootfs"
    rootfs.mkdir()
    source = Path(__file__).with_name("probes") / "gvisor_hello.c"
    build = run_bounded(["/usr/bin/cc", "-static", "-O2", "-o", str(rootfs / "hello"), str(source)],
                        output / "compile")
    launches = {}
    # Drop actual host UID before rootless startup, when this session itself is root.
    # This changes only our new probe process and ownership of its fresh output paths.
    uid, gid = (65534, 65534) if os.geteuid() == 0 else (None, None)
    if build["exit_code"] == 0:
        for platform in ("systrap", "ptrace"):
            directory = output / platform
            launches[platform] = run_bounded(startup_command(runsc, directory, rootfs, platform),
                                              directory, uid=uid, gid=gid)
            launches[platform]["cpu_hello_passed"] = (
                launches[platform]["exit_code"] == 0 and
                "CAESRBENCH_GVISOR_CPU_OK" in launches[platform]["stdout"])
    result = {
        "schema_version": "0.1", "diagnostic_only": True, "qualified": False,
        "runsc_sha256": hashlib.sha256(runsc.read_bytes()).hexdigest(),
        "version": version, "host_driver": driver, "driver_listing": drivers,
        "driver_listed_supported": bool(driver and drivers["exit_code"] == 0 and
                                         driver in supported_drivers(drivers["stdout"])),
        "cgroup_mount_readonly": bool(os.statvfs("/sys/fs/cgroup").f_flag & os.ST_RDONLY),
        "aggregate_resource_limits_qualified": False, "gpu_execution_tested": False,
        "host_settings_changed": False, "probe_host_uid": uid if uid is not None else os.geteuid(),
        "compile": build, "launches": launches,
    }
    (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runsc", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    # This diagnostic is intentionally repository-local, not an installed worker API.
    repo = Path(__file__).resolve().parents[3]
    result = investigate(args.runsc, args.output, repo)
    print(json.dumps({"qualified": False, "driver_listed_supported": result["driver_listed_supported"],
                      "cpu_hello": {key: value["cpu_hello_passed"] for key, value in result["launches"].items()},
                      "gpu_execution_tested": False, "report": str(args.output / "report.json")}))
    return 2  # Compatibility evidence is never production qualification.


if __name__ == "__main__":
    raise SystemExit(main())
