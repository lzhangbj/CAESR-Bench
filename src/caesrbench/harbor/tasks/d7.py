"""D7 maintainer-side source preparation, deliberately not a runtime adapter.

Only the selected frozen release is accepted. Source public packages retain their
historical budget and are exported for inspection, never as runnable Harbor tasks.
No simulator import, launcher, model, Pod, clock, or scoring formula lives here.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import shutil
import tempfile

from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CaseReport, gate_cases
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile


RELEASE = "c3-recovery-engineering-20261105"
PREFIX = f"releases/{RELEASE}/"
SELECTOR = FileIdentity("releases/C3_CURRENT_RELEASE.json",
                        "a0dd3e21fe9b3b619c034bd931f32a1a01bbbc8b98e1b7df6ec73037f4ac7a96")
MANIFEST = FileIdentity(PREFIX + "RELEASE_MANIFEST.json",
                        "4fa5b6af7be11910b59e2849950a167b0df084a37a83b20c209d086ebab216d6")


@dataclass(frozen=True)
class SourceTask:
    profile: str
    directory: str
    interface: str
    contract_sha256: str
    assets: str
    audit_mib: int


TASKS = {
    "D7.1": SourceTask("d71-mixer-quick-service-dev-v1", "d7_1_tool_assembly",
        "interface_mixer_quick.py", "fb1e81500b82b9bb7d6d2aeb73150da0b9623e3c12fac1535e4e10ec73bd9982",
        "data/c3/d71/", 1024),
    "D7.2": SourceTask("d72-g1-getup-online-dev-v3", "d7_2_getup", "interface.py",
        "5b6b8b74d8e6f8ddea15cc23cca17391c2997540a66587b43641d4308a6d4476", "data/c3/assets/g1/", 64),
    "D7.3": SourceTask("d73-bdouble-checkpoints-online-dev-v4", "d7_3_bdouble", "interface.py",
        "81981d69026b84b0088b1ade21e35cdb6f5a6a741f9de8b2c211e2e536b7f1d6", "data/c3/assets/bdouble/", 64),
    "D7.4": SourceTask("d74-fetch-recovery-online-dev-v2", "d7_4_cooperative_navigation", "interface.py",
        "d43be0f67155090d4016ebc8d58c73f337f197241e31a266c4afea6f5f917476", "data/c3/assets/fetch/", 1024),
    "D7.5": SourceTask("d75-g1-table-tennis-online-dev-v12", "d7_5_table_tennis", "interface.py",
        "f8f7fb1ed860a427228326d7e5c37bf79900ba6cfabdad36887ad35d466b23b2", "data/c3/assets/g1/", 64),
}


def check_target(profile: TaskProfile) -> dict:
    """Check D7 exceptions against the shared catalog; observations stay unknown."""
    if profile.task_id not in TASKS or profile.data["execution_mode"] != "online":
        raise ContractError("D7 requires the selected online task")
    if profile.data["profile"] != TASKS[profile.task_id].profile:
        raise ContractError("D7 target points to a different source profile")
    expected_topology = dict(development_pods=2, different_workers=True, exclude_inference_pool=True,
        one_action_writer=True, post_submit_pods=0,
        development_overlap=["development", "development_simulator"],
        development_peak=dict(cpu=32, memory_mib=65536, gpu_count=2, workspace_mib=131072, runtime_mib=49152))
    if profile.data["topology"] != expected_topology:
        raise ContractError("D7 topology or complete pair admission differs from the plan")
    stages = {s.stage_id: s.data for s in profile.stages}
    if set(stages) != {"prepare", "development", "development_simulator", "transfer", "cleanup", "summary"}:
        raise ContractError("D7 has no post-submit execution or separate judge Pod")
    expected = dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
                    memory_limit_mib=32768, gpu_count=1, gpu_types=["H100 80GB"],
                    workspace_mib=65536, runtime_mib=24576)
    for name, role in (("development", "untrusted_agent"), ("development_simulator", "trusted_simulator")):
        stage = stages[name]
        if (stage["resources"] != expected or stage["active_seconds"] != 3600
                or stage["budget_scope"] != "development" or stage["concurrency"] != 1
                or stage["role"] != role or stage["depends_on"] != ["prepare"]):
            raise ContractError(f"D7 target drift in {name}")
    sim = stages["development_simulator"]
    if sim.get("node_relation") != "different_worker_from_development" or sim.get("overlaps") != ["development"]:
        raise ContractError("D7 requires simultaneous agent/simulator on different workers")
    return dict(profile_sha256=profile.sha256, structural_validation="passed", runtime_ready=False,
                observed={name: stage.get("observed") for name, stage in stages.items()},
                execution_peak=dict(cpu=32, memory_mib=65536, gpu_count=2,
                                    workspace_mib=131072, runtime_mib=49152, ephemeral_storage_mib=180224),
                controller_included_in_peak=False, unresolved=profile.blockers())


def copy_verified(root: Path, files: tuple[FileIdentity, ...], destination: Path,
                  *, strip_prefix: str = "") -> tuple[FileIdentity, ...]:
    """Copy an explicit allowlist atomically to a new directory, then rehash it."""
    if destination.exists() or destination.is_symlink():
        raise ContractError("Destination must not exist; refusing to mix packages")
    mapped = []
    for item in files:
        if not item.path.startswith(strip_prefix):
            raise ContractError("File outside the selected package")
        mapped.append(FileIdentity(item.path[len(strip_prefix):], item.sha256))
        item.verify(root)
    if len({f.path for f in mapped}) != len(mapped):
        raise ContractError("Duplicate destination path")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".d7-stage-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "package"
        staged.mkdir()
        for original, output in zip(files, mapped):
            path = staged / output.path
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / original.path, path)
            output.verify(staged)
        staged.rename(destination)
    return tuple(mapped)


class D7Sources:
    """Explicit source or relocated staging root; never discovers a sibling tree."""

    def __init__(self, root: Path, *, source_commit: str):
        self.root = Path(root)
        self.source_commit = source_commit
        SELECTOR.verify(self.root)
        MANIFEST.verify(self.root)
        self.selector = json.loads((self.root / SELECTOR.path).read_text())
        manifest = json.loads((self.root / MANIFEST.path).read_text())
        if self.selector["resolved_directory"] != RELEASE or manifest["release_id"] != RELEASE:
            raise ContractError("Selected release changed; explicit rebinding required")
        self.files = manifest["files"]
        self.profiles = load_profiles()
        for task_id, task in TASKS.items():
            if manifest["profiles"].get(task_id) != task.profile:
                raise ContractError("Release profile mismatch")
            check_target(self.profiles[task_id])

    def inventory(self, task_id: str) -> dict[str, tuple[FileIdentity, ...]]:
        task = TASKS[task_id]
        groups = {
            "public": (f"public/{task_id}/",),
            "private_task": (f"src/caesrbench/tasks/{task.directory}/", task.assets),
            "shared_source": ("src/caesrbench/tasks/c3_common/", "scripts/c3_release/", "scripts/c3_startup/"),
            "runtime": ("data/c3/runtime/",),
        }
        result = {group: tuple(FileIdentity(PREFIX + p, meta["sha256"])
                             for p, meta in sorted(self.files.items()) if p.startswith(prefixes))
                for group, prefixes in groups.items()}
        result["shared_source"] += tuple(FileIdentity(PREFIX + p, self.files[p]["sha256"])
            for p in ("doc/release/task_spec/C3_CURRENT.json", "RELEASE_STATUS.json", "requirements.txt",
                      "src/caesrbench/__init__.py", "src/caesrbench/tasks/__init__.py"))
        return result

    def binding(self, task_id: str) -> TaskBinding:
        task = TASKS[task_id]
        inventory = self.inventory(task_id)
        return TaskBinding(task_id=task_id, profile_sha256=self.profiles[task_id].sha256,
            source_commit=self.source_commit, selector=SELECTOR, release_manifest=MANIFEST,
            public_files=inventory["public"],
            private_files=inventory["private_task"] + inventory["shared_source"] + inventory["runtime"],
            entrypoints={"source_public_builder": PREFIX + "src/caesrbench/tasks/c3_common/wave1_package.py",
                         "source_online_runner": PREFIX + "src/caesrbench/tasks/c3_common/online_runner.py",
                         "source_world": PREFIX + f"src/caesrbench/tasks/{task.directory}/{task.interface}"})

    def verify_public(self, task_id: str) -> dict:
        task = TASKS[task_id]
        files = self.inventory(task_id)["public"]
        for identity in files:
            identity.verify(self.root)
        prefix = PREFIX + f"public/{task_id}/"
        root = self.root / prefix
        manifest = json.loads((root / "manifest.json").read_text())
        actual = {f.path[len(prefix):]: f.sha256 for f in files if f.path != prefix + "manifest.json"}
        if manifest["files"] != actual or manifest["task_id"] != task_id or manifest["profile"] != task.profile:
            raise ContractError("Public manifest and frozen release inventory disagree")
        contract = json.loads((root / "contract.json").read_text())
        if (contract["task_id"] != task_id or contract["profile"] != task.profile
                or contract["contract_sha256"] != task.contract_sha256 or contract["mode"] != "online"
                or contract["active_stage_seconds"] != 6000 or contract["allow_reset"] is not False
                or contract["artifact_kind"] is not None or contract["automatic_success_end"] is not True):
            raise ContractError("Source online contract mismatch")
        current_path = "doc/release/task_spec/C3_CURRENT.json"
        FileIdentity(PREFIX + current_path, self.files[current_path]["sha256"]).verify(self.root)
        selected = json.loads((self.root / PREFIX / current_path).read_text())["tasks"][task_id]
        if any(selected[key] != contract[key] for key in (
                "profile", "mode", "contract_sha256", "content_version", "protocol_version", "control_dt_s")):
            raise ContractError("Selected task metadata and public contract disagree")
        return contract

    def bindings(self) -> tuple[TaskBinding, ...]:
        return tuple(self.binding(task_id) for task_id in TASKS)

    def stage_sources(self, destination: Path) -> tuple[FileIdentity, ...]:
        """Restore only listed inputs, not a complete runnable installation."""
        files = {f.path: f for binding in self.bindings()
                 for f in (binding.selector, binding.release_manifest, *binding.public_files, *binding.private_files)}
        for task_id in TASKS:
            self.verify_public(task_id)
        return copy_verified(self.root, tuple(files[p] for p in sorted(files)), destination)

    def export_source_public(self, task_id: str, destination: Path) -> tuple[FileIdentity, ...]:
        """Historical source public package for inspection; still 6000 seconds."""
        self.verify_public(task_id)
        return copy_verified(self.root, self.inventory(task_id)["public"], destination,
                             strip_prefix=PREFIX + f"public/{task_id}/")

    def audit(self, inherited_root: Path | None = None) -> dict:
        rows, verified = {}, set()
        for task_id, task in TASKS.items():
            binding = self.binding(task_id)
            for f in (*binding.public_files, *binding.private_files):
                if f.path not in verified:
                    f.verify(self.root)
                    verified.add(f.path)
            contract = self.verify_public(task_id)
            groups = self.inventory(task_id)
            differences = []
            if inherited_root is not None:
                for f in groups["private_task"]:
                    relative = f.path[len(PREFIX):]
                    if not relative.startswith("src/"):
                        continue
                    path = inherited_root / relative
                    observed = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
                    if observed != f.sha256:
                        differences.append(dict(path=relative, selected_sha256=f.sha256, inherited_sha256=observed))
            rows[task_id] = dict(source=asdict(task), target=check_target(self.profiles[task_id]),
                source_contract={key: contract[key] for key in (
                    "content_version", "protocol_version", "control_dt_s", "physics_dt_s", "batch_max_actions",
                    "active_stage_seconds", "final_evaluation_seconds", "feedback_defaults", "submission_limits")},
                evaluation_unit="one irreversible live episode per coding session; no final replay or file submission",
                public_path_mapping=f"{PREFIX}public/{task_id}/ -> /public/ (source only)",
                private_path_mapping=f"{PREFIX} -> trusted installation root (never guest mounted)",
                inventory={key: [asdict(f) for f in value] for key, value in groups.items() if key != "runtime"},
                runtime_inventory_ref="runtime_files", inherited_task_differences=differences,
                source_public_bytes=sum(self.files[f.path[len(PREFIX):]]["bytes"] for f in groups["public"]),
                missing_runtime_dependencies=["external Blender 4.5.3 archive/install not staged",
                    "transitive imports outside listed C3/task sources not proven",
                    "trusted native CLI, remote SDK and Harbor online lifecycle not integrated"])
        return dict(schema="d7-source-preparation-v1", shared_schema="0.1.0-draft", source_commit=self.source_commit,
            selector=asdict(SELECTOR), release_manifest=asdict(MANIFEST), verified_file_count=len(verified),
            runtime_files=[asdict(f) for f in self.inventory("D7.1")["runtime"]],
            archive_hashes={"source": self.selector["archive_sha256"], "runtime": self.selector["runtime_archive_sha256"],
                            "verification": "selector declarations only; archives not rehashed"},
            source_qualification={key: self.selector[key] for key in (
                "engineering_validation", "agent_validation", "full_qualification", "formal_qualification")},
            runtime_ready=False, model_calls=0, pod_calls=0, tasks=rows)


def decode_source_report(task_id: str, report: dict) -> dict:
    """Convert an already trusted native report through the shared result gate.

    This is a source-format fixture, not a Harbor receipt verifier. The result
    is maintainer-only, never a live SDK response. One episode is the whole task;
    its original 0–100 score is preserved without averaging or normalization.
    """
    task = TASKS[task_id]
    native = deepcopy(report)
    if report.get("task_id") != task_id:
        raise ContractError("Report belongs to a different task")
    status, score, success = "incomplete", None, None
    if report.get("cleanup_confirmed") is not True or report.get("status") == "infrastructure_failed":
        status = "infrastructure_error"
    elif report.get("status") in {"evaluated", "resource_limit"}:
        result = report.get("result")
        if isinstance(result, dict):
            if result.get("task_id") != task_id or result.get("profile") != task.profile or result.get("mode") != "online":
                raise ContractError("Trusted result identity mismatch")
            if result.get("valid") is not True:
                status = "infrastructure_error"
            elif result.get("episode_id") and result.get("termination_reason"):
                if result["termination_reason"] not in {"success", "finish", "agent_stop", "stage_timeout", "resource_limit"}:
                    status = "infrastructure_error"
                else:
                    score = result.get("score")
                    if (isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100
                            or not math.isfinite(score) or type(result.get("success")) is not bool):
                        raise ContractError("Invalid native score/success; never coerce missing values to zero")
                    status, success = "evaluated", result["success"]
    case = CaseReport.from_dict(dict(task_id=task_id, case_id="live_episode", status=status,
        cleanup_confirmed=report.get("cleanup_confirmed"),
        scores={"score": {"value": score, "unit": "points (0-100)"}}, raw_report=native, evidence=[]))
    gate = gate_cases(task_id=task_id, expected_case_ids=("live_episode",), reports=(case,))
    return dict(task_id=task_id, source_profile=task.profile, native_status=report.get("status"),
        status=status, primary_score=score if gate.score_eligible else None,
        success=success if gate.score_eligible else None, native_report=case.data["raw_report"],
        coverage=dict(expected_episodes=1, completed_episodes=gate.data["coverage"]["completed_count"]),
        shared_result_gate=gate.data,
        qualification="source_report_conversion_only; Harbor runtime unverified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--inherited-root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", type=Path)
    args = parser.parse_args()
    sources = D7Sources(args.source_root, source_commit=args.source_commit)
    report = sources.audit(args.inherited_root)
    if args.stage:
        files = sources.stage_sources(args.stage)
        relocated = D7Sources(args.stage, source_commit=args.source_commit)
        for binding in relocated.bindings():
            binding.verify(args.stage, relocated.profiles[binding.task_id])
        report["staging"] = dict(path=str(args.stage), files=len(files), verification="all copied bytes rehashed",
                                 runtime_ready=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(dict(tasks=len(report["tasks"]), verified_files=report["verified_file_count"],
                          runtime_ready=False, evidence=str(args.output))))


if __name__ == "__main__":
    main()
