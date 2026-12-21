"""Bounded authored resource diagnostics; never authorizes arbitrary agent code.

No cgroup writes, GPU workloads, GPU lease changes, global configuration or
unbounded stress. Failed limits are observations, not reasons to increase load.
"""

import argparse
import errno
import json
import os
from pathlib import Path

from caesrbench.runtime.cpu_isolation import RUNSC_SHA256, file_digest, process_table, run_case
from caesrbench.runtime.gpu_compatibility import clean_oci_metadata, launch_factory, oci_spec
from caesrbench.runtime.gvisor_preflight import local_path, run_bounded

MIB = 1024 * 1024
MODES = {"as-limit", "file-limit", "tmpfs-limit", "nofile-limit", "fork-limit",
         "cpu-limit", "affinity", "output-limit"}


def resource_spec(rootfs: Path, mode: str, *, control: bool = False) -> dict:
    if type(mode) is not str or mode not in MODES or type(control) is not bool:
        raise ValueError("only fixed authored resource modes are allowed")
    spec = oci_spec(rootfs, [mode], [])
    spec["process"]["user"] = {"uid": 1000, "gid": 1000}
    limits = {"RLIMIT_CORE": 0, "RLIMIT_AS": 128 * MIB,
              "RLIMIT_FSIZE": 4 * MIB, "RLIMIT_NOFILE": 64, "RLIMIT_NPROC": 32,
              "RLIMIT_CPU": 5}
    if not control:
        selected = {"as-limit": ("RLIMIT_AS", 64 * MIB),
                    "file-limit": ("RLIMIT_FSIZE", 65536),
                    "nofile-limit": ("RLIMIT_NOFILE", 32),
                    "fork-limit": ("RLIMIT_NPROC", 8),
                    "cpu-limit": ("RLIMIT_CPU", 1)}
        if mode in selected:
            name, value = selected[mode]
            limits[name] = value
    spec["process"]["rlimits"] = [{"type": name, "soft": value, "hard": value}
                                    for name, value in limits.items()]
    # A read-only root without an overlay prevents scratch-quota bypass by
    # writing elsewhere in the root. No other writable mounts are exposed.
    scratch = MIB if mode == "tmpfs-limit" and not control else 4 * MIB
    spec["mounts"][1]["options"] = ["nosuid", "nodev", "mode=1777",
                                    f"size={scratch}"]
    return spec


def resource_command(mode: str, control: bool):
    def command(runsc, directory, rootfs, arguments):
        if arguments != [mode]:
            raise ValueError("unexpected resource fixture arguments")
        argv = launch_factory([])(runsc, directory, rootfs, arguments)
        spec = resource_spec(rootfs, mode, control=control)
        (directory / "config.json").write_text(json.dumps(spec, indent=2) + "\n")
        # Do not leave uncapped debug logs outside the stdout/stderr controller.
        argv = [arg for arg in argv if arg != "--debug" and not arg.startswith("--debug-log=")]
        return ["--overlay2=none" if arg == "--overlay2=all:memory" else arg for arg in argv]
    return command


def inspect_host() -> dict:
    mount = Path("/sys/fs/cgroup")
    def read(name):
        try:
            return (mount / name).read_text().strip()
        except OSError:
            return None
    return {"cgroup_mount_readonly": bool(os.statvfs(mount).f_flag & os.ST_RDONLY),
            "node_cgroup_cpu_max": read("cpu.max"), "node_cgroup_memory_max": read("memory.max"),
            "node_cgroup_pids_max": read("pids.max"),
            "host_affinity": sorted(os.sched_getaffinity(0)),
            "per_evaluation_cgroup_delegation_established": False,
            "host_configuration_changed": False}


class AffinityObserver:
    """Sample only tracked runtime threads, without reading unrelated command lines.

    Sampling provides evidence of affinity preservation, not an exclusive CPU
    reservation, aggregate CPU accounting, or exhaustive escape prevention.
    """
    def __init__(self):
        self.expected = set(sorted(os.sched_getaffinity(0))[:2])
        self.sample_count = 0
        self.observed = set()
        self.outside = set()
        self.errors = []

    def __call__(self, identities):
        records = process_table()
        for pid, started in identities.items():
            if pid not in records or records[pid][1] != started or records[pid][2] == "Z":
                continue
            try:
                tasks = list((Path("/proc") / str(pid) / "task").iterdir())
                for task in tasks:
                    try:
                        mask = set(os.sched_getaffinity(int(task.name)))
                    except ProcessLookupError:
                        continue
                    self.sample_count += 1
                    self.observed.update(mask)
                    self.outside.update(mask - self.expected)
            except (FileNotFoundError, ProcessLookupError):
                continue
            except OSError as exc:
                if len(self.errors) < 8:
                    self.errors.append(type(exc).__name__)

    def report(self):
        return {"expected_host_cpus": sorted(self.expected), "observed_host_cpus": sorted(self.observed),
                "outside_expected": sorted(self.outside), "thread_samples": self.sample_count,
                "errors": self.errors, "sampled_affinity_preserved": self.sample_count > 0 and not self.outside and not self.errors,
                "exclusive_cpu_reservation": False, "hard_cpu_time_quota": False}


def run_resource_case(runsc: Path, output: Path, rootfs: Path, mode: str, control: bool) -> dict:
    observer = AffinityObserver()
    case = run_case(runsc, output, rootfs, [mode], command_factory=resource_command(mode, control),
                    observer=observer)
    case["host_thread_affinity"] = observer.report()
    # This profile exposes no GPU devices; no GPU inventory query or GPU lease
    # is needed. Metadata removal must follow confirmed runtime cleanup.
    if case.get("cleanup_confirmed") is True and not case["surviving_host_processes"] and case["pipe_eof"]:
        case["removed_disposable_state"].extend(clean_oci_metadata(output))
        case["runtime_state_empty"] = all(not any((output / name).iterdir())
                                          for name in ("tmp", "state", "shared", "xdg"))
    case["mode"], case["negative_control"] = mode, control
    try:
        from caesrbench.core.codec import loads
        payload = loads(case["stdout"], max_bytes=8192)
    except ValueError:
        payload = None
    case["probe_result"] = payload
    (output / "case.json").write_text(json.dumps(case, indent=2) + "\n")
    return case


def qualification_gate() -> dict:
    """Explicit unresolved requirements; narrow probe success cannot bypass this gate."""
    return {"qualified": False, "agent_execution_enabled": False,
            "hard_aggregate_limits_qualified": False,
            "blockers": ["hard_per_evaluation_host_ram_limit_not_established",
                         "hard_runtime_tree_process_limit_not_established",
                         "cpu_resource_budget_policy_not_qualified",
                         "gpu_resource_budget_policy_not_qualified",
                         "arbitrary_runtime_descendant_cleanup_not_qualified"]}


def case_verified(case: dict, mode: str, control: bool = False) -> bool:
    """Check bounded fixture evidence, including the more permissive negative controls."""
    if (type(case) is not dict or type(mode) is not str or mode not in MODES or
            type(control) is not bool or (control and mode in {"cpu-limit", "output-limit", "affinity"})):
        return False
    if (case.get("cleanup_confirmed") is not True or case.get("runtime_state_empty") is not True or
            case.get("surviving_host_processes") != [] or case.get("pipe_eof") is not True):
        return False
    if mode == "output-limit":
        return case.get("status") == "output_limit" and case.get("stdout") == "X" * 65536 and case.get("stderr") == ""
    if mode == "cpu-limit":
        return (not control and case.get("status") == "finished" and type(case.get("exit_code")) is int and case.get("exit_code") == 137 and
                case.get("stdout") == "READY cpu-limit soft=1 hard=1\n" and
                case.get("cleanup_signals") == [])
    payload = case.get("probe_result")
    if (type(payload) is not dict or payload.get("mode") != mode or "error" in payload or
            case.get("status") != "finished" or type(case.get("exit_code")) is not int or
            case["exit_code"] != (1 if control else 0) or payload.get("ok") is not (not control)):
        return False
    fields = {
        "as-limit": {"small_baseline_passed", "rlimit_as_soft", "rlimit_as_hard", "attempt_bytes", "mmap_denied", "errno"},
        "file-limit": {"rlimit_fsize_soft", "rlimit_fsize_hard", "write_denied", "errno", "file_bytes", "written_bytes", "max_attempt_bytes"},
        "tmpfs-limit": {"enospc", "errno", "file_bytes", "written_bytes", "max_attempt_bytes"},
        "nofile-limit": {"rlimit_nofile_soft", "rlimit_nofile_hard", "emfile", "errno", "opened_count", "max_attempts", "closed_all"},
        "fork-limit": {"rlimit_nproc_soft", "rlimit_nproc_hard", "eagain", "errno", "spawned_count", "max_children", "reaped_all", "children_exited_normally", "real_uid", "effective_uid"},
        "affinity": {"affinity_count", "cpus"},
    }
    if set(payload) != fields[mode] | {"mode", "ok"}:
        return False
    def exact(key, value):
        return type(payload.get(key)) is type(value) and payload[key] == value
    def within(key, minimum, maximum):
        return type(payload.get(key)) is int and minimum <= payload[key] <= maximum
    if mode == "as-limit":
        limit = (128 if control else 64) * MIB
        return (exact("rlimit_as_soft", limit) and exact("rlimit_as_hard", limit) and
                exact("small_baseline_passed", True) and exact("attempt_bytes", 96 * MIB) and
                exact("mmap_denied", not control) and exact("errno", 0 if control else errno.ENOMEM))
    if mode == "file-limit":
        limit, written = (4 * MIB, 131072) if control else (65536, 65536)
        return (exact("rlimit_fsize_soft", limit) and exact("rlimit_fsize_hard", limit) and
                exact("file_bytes", written) and exact("written_bytes", written) and
                exact("max_attempt_bytes", 131072) and exact("write_denied", not control) and
                exact("errno", 0 if control else errno.EFBIG))
    if mode == "tmpfs-limit":
        written = 2 * MIB if control else MIB
        return (exact("file_bytes", written) and exact("written_bytes", written) and
                exact("max_attempt_bytes", 2 * MIB) and exact("enospc", not control) and
                exact("errno", 0 if control else errno.ENOSPC))
    if mode == "nofile-limit":
        limit = 64 if control else 32
        return (exact("rlimit_nofile_soft", limit) and exact("rlimit_nofile_hard", limit) and
                exact("closed_all", True) and exact("max_attempts", 48) and
                (exact("opened_count", 48) if control else within("opened_count", 1, 32)) and
                exact("emfile", not control) and exact("errno", 0 if control else errno.EMFILE))
    if mode == "fork-limit":
        limit = 32 if control else 8
        return (exact("rlimit_nproc_soft", limit) and exact("rlimit_nproc_hard", limit) and
                exact("reaped_all", True) and exact("children_exited_normally", True) and
                exact("real_uid", 1000) and exact("effective_uid", 1000) and exact("max_children", 12) and
                (exact("spawned_count", 12) if control else within("spawned_count", 1, 7)) and
                exact("eagain", not control) and exact("errno", 0 if control else errno.EAGAIN))
    if mode == "affinity":
        cpus = payload.get("cpus")
        return (type(cpus) is list and bool(cpus) and all(type(cpu) is int and cpu >= 0 for cpu in cpus)
                and cpus == sorted(set(cpus)) and exact("affinity_count", len(cpus)))
    return False


def investigate(runsc: Path, output: Path, repo: Path) -> dict:
    runsc, output = local_path(runsc, repo), local_path(output, repo)
    if file_digest(runsc) != RUNSC_SHA256:
        raise ValueError("pinned verified runsc required")
    output.mkdir(parents=True, exist_ok=False)
    rootfs = output / "rootfs"
    for name in ("tmp", "proc", "dev"):
        (rootfs / name).mkdir(parents=True, exist_ok=True)
    source = Path(__file__).with_name("probes") / "resource_limits.c"
    build = run_bounded(["/usr/bin/cc", "-static", "-O2", "-Wall", "-Wextra", "-Werror",
                         str(source), "-o", str(rootfs / "probe")], output / "compile")
    if build["exit_code"] != 0:
        raise RuntimeError("authored resource probe failed compilation; inspect compile logs")
    report = {"schema_version": "0.1", "checkpoint": "resource-cleanup-qualification",
              **qualification_gate(), "host": inspect_host(), "diagnostics_completed": False,
              "gpu_workloads_launched": False, "gpu_processes_changed": False,
              "runsc_sha256": file_digest(runsc), "source_sha256": file_digest(source),
              "probe_sha256": file_digest(rootfs / "probe"), "cases": {}}
    try:
        for mode in sorted(MODES):
            for control in ([False, True] if mode in {"as-limit", "file-limit", "tmpfs-limit",
                                                       "nofile-limit", "fork-limit"} else [False]):
                name = mode + ("-control" if control else "")
                case = run_resource_case(runsc, output / name, rootfs, mode, control)
                case["expected_behavior_observed"] = case_verified(case, mode, control)
                report["cases"][name] = case
                if (case.get("cleanup_confirmed") is not True or not case["runtime_state_empty"] or
                        case["surviving_host_processes"] or not case["pipe_eof"]):
                    report["stopped_reason"] = "cleanup_not_confirmed"
                    return report
        report["diagnostics_completed"] = True
        report["sampled_host_affinity_preserved"] = all(
            c["host_thread_affinity"]["sampled_affinity_preserved"] for c in report["cases"].values())
        report["bounded_checks_passed"] = all(c["expected_behavior_observed"] for c in report["cases"].values())
        report["paired_controls"] = {mode: all(report["cases"][mode + suffix]["expected_behavior_observed"]
                                               for suffix in ("", "-control"))
                                     for mode in ("as-limit", "file-limit", "tmpfs-limit", "nofile-limit", "fork-limit")}
        return report
    finally:
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runsc", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = investigate(args.runsc, args.output, Path(__file__).resolve().parents[3])
    print(json.dumps({key: report[key] for key in ("qualified", "diagnostics_completed", "blockers")}))
    return 0 if report["diagnostics_completed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
