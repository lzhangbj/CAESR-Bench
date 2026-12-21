"""D8 preparation helpers, not a runnable Harbor adapter.

No Pod, clock, simulator or old launcher is created here. Source bundles remain
maintainer-only until the shared exporter binds the new public budget/contract.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile, relative_path


@dataclass(frozen=True)
class Task:
    folder: str
    profile: str
    contract_sha256: str  # effective contract identity from C3_CURRENT
    contract_file_sha256: str
    max_actions: int
    control_dt_s: float
    replay_count: int
    action_bytes: int | None


TASKS = {
    "D8.1": Task("d8_1_cable_assembly", "d81-cable-assembly-offline-dev-v7",
        "c70faa44013d6c5f441457b064d929d9d9e56b3e8b8330dbfb6b31974905147d",
        "1d3dfe3b440a008b6094a1e5fc9f0beee0b101b785daabfb1d0f1ab952d1a329", 20000, .02, 1, None),
    "D8.2": Task("d8_2_heavy_lift", "d82-heavy-lift-offline-dev-v5",
        "3212cd0a978f6d05741cb09a6b21c7e79d2deb7cef5ff16df1a13b3ce222b220",
        "1ddcecbee8d1033dffa0b2604dbf243943b4cea7e65db5f7ddae26748b913476", 6000, .05, 2, 16 * 1024**2),
    "D8.3": Task("d8_3_deadstick", "d83-deadstick-offline-dev-v5",
        "d56c9c4d7ab61376deef64255ce59d2cae6ad3d0e37108968a3b783aae631cb7",
        "541d65bbeae7114ac3d5e34537df9bf4a0b6e277a3f8b52788f536e57c2d4a56", 20000, .05, 2, 16 * 1024**2),
    "D8.4": Task("d8_4_beam_installation", "d84-beam-installation-offline-dev-v4",
        "f43be45810c55941eff6f06e85cbb9a5ea88657e179453d859632826d8ed9b44",
        "9b459c8d3f81be4e67e28e8b30fe3aaee00dc3ea7ec68751312610e1674d6d4e", 20000, .04, 2, 16 * 1024**2),
    "D8.5": Task("d8_5_vestibule", "d85-tiago-vestibule-offline-dev-v4",
        "245fb73b7614c9576870f90d3e3891b1136a893ae7abfcccc2e54fa750db257f",
        "330219db723798ca09b7c54c08e0164697da3cd93cd81fced60e62f933a58e3a", 16000, .05, 2, 16 * 1024**2),
}


def sha256(path: Path) -> str:
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def task_spec(task_id: str, root: Path):
    """Load the pinned public action schema without constructing a world."""
    from caesrbench.tasks.c3_common.interface_spec import spec_from_dict
    task = TASKS[task_id]
    path = f"src/caesrbench/tasks/{task.folder}/contract.json"
    FileIdentity(path, task.contract_file_sha256).verify(root)
    spec = spec_from_dict(json.loads((root / path).read_text())["interface"])
    if (spec.task_id, spec.profile, spec.control_dt_s) != (task_id, task.profile, task.control_dt_s):
        raise ContractError("D8 action schema identity mismatch")
    return spec


def audit_profile(profile: TaskProfile) -> dict:
    """Check D8-specific invariants missing from generic structural validation."""
    task = TASKS[profile.task_id]
    stages = {s.stage_id: s.data for s in profile.stages}
    expected = dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
        memory_limit_mib=32768, gpu_count=1, gpu_types=["H100 80GB"], workspace_mib=65536, runtime_mib=24576)
    for name in ("development", "development_simulator", "replay"):
        if stages[name]["resources"] != expected or stages[name]["concurrency"] != 1:
            raise ContractError(f"{profile.task_id}: wrong {name} resources/concurrency")
    for name in ("development", "development_simulator"):
        if (stages[name]["budget_scope"], stages[name]["active_seconds"]) != ("development", 3600):
            raise ContractError("D8 development must share one 3600-second deadline")
    sim = stages["development_simulator"]
    if sim.get("node_relation") != "different_worker_from_development" or sim.get("overlaps") != ["development"]:
        raise ContractError("D8 development needs a paired simulator on a different worker")
    replay = stages["replay"]
    if (replay["active_seconds"], replay["budget_scope"], replay.get("replay_count")) != (1200, "replay", task.replay_count):
        raise ContractError("D8 production replays must share one 1200-second scope")
    if (replay.get("renderer", "missing") is not None or
        replay.get("requires_previous_resource_release") is not True or
        set(replay["depends_on"]) != {"development", "development_simulator"}):
        raise ContractError("D8 replay requires released development Pods and no renderer")
    if len({stages[n]["resource_group"] for n in ("development", "development_simulator", "replay")}) != 3:
        raise ContractError("D8 final replay must use a fresh allocation")
    return dict(task_id=profile.task_id, profile_sha256=profile.sha256,
        evaluation_unit="one frozen action sequence in one deterministic scene",
        case_count=1, replay_count=task.replay_count, max_actions=task.max_actions,
        action_bytes=task.action_bytes, metadata_bytes=65536, replay_report_bytes=4 * 1024**2,
        development_peak=dict(cpu=32, memory_mib=65536, gpu_count=2, workspace_mib=131072, runtime_mib=49152),
        replay_peak=dict(cpu=16, memory_mib=32768, gpu_count=1, workspace_mib=65536, runtime_mib=24576),
        unresolved=profile.blockers(), observed=None, runtime_ready=False)


def source_bindings(inventory: dict) -> tuple[TaskBinding, ...]:
    """Bind a verified source snapshot; this does not qualify its new execution identity.

    source_commit is the audited main-tree HEAD, not a claim that the release was
    built from a clean commit. Per-file release hashes remain authoritative.
    Runtime manifests stay separate because the draft TaskBinding has no runtime field.
    """
    profiles = load_profiles()
    result = []
    for task_id, task in TASKS.items():
        row = inventory["tasks"][task_id]
        if row["profile"] != task.profile:
            raise ContractError("Source profile mismatch")
        public = {x["path"] for x in row["public_files"]}
        result.append(TaskBinding(task_id=task_id, profile_sha256=profiles[task_id].sha256,
            source_commit=inventory["source_worktree_head"],
            selector=FileIdentity(**inventory["task_selector"]),
            release_manifest=FileIdentity(**inventory["release_manifest"]),
            public_files=tuple(FileIdentity(x["path"], x["sha256"]) for x in row["public_files"]),
            private_files=tuple(FileIdentity(x["path"], x["sha256"]) for x in row["private_files"] if x["path"] not in public),
            entrypoints=row["entrypoints"]))
    return tuple(result)


def prepare_public_sources(binding: TaskBinding, source_root: Path, destination: Path) -> tuple[FileIdentity, ...]:
    """Copy only hashed public inputs, retaining source paths for exporter review.

    This is NOT a complete agent package: generated sensors, model/calibration,
    feedback selection, composed client and migration contract remain shared work.
    """
    binding.verify(source_root, load_profiles()[binding.task_id])
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    for member in binding.public_files:
        target = destination / member.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source_root / member.path).read_bytes())
        member.verify(destination)
    return binding.public_files


def validate_submission(task_id: str, directory: Path, *, root: Path) -> ValidationResult:
    """Format-only check of quiescent data. This never issues acceptance/freeze receipts.

    Trusted acceptance must rerun the original freeze and bind its hashes before
    the development deadline. Infrastructure/import failures propagate, not invalid.
    """
    task = TASKS[task_id]
    spec = task_spec(task_id, root)
    if task_id == "D8.1":
        from caesrbench.tasks.d8_1_cable_assembly import submission
        read = submission._read
    else:
        from caesrbench.tasks.c3_common.d8_submission import Submission
        service = Submission(SimpleNamespace(SPEC=spec, PROFILE=task.profile, FINAL_MAX_TICKS=task.max_actions))
        read = service.read
    try:
        if not Path(directory).is_dir() or Path(directory).is_symlink():
            raise ValueError("Submission must be a regular directory")
        _, files = read(directory)
        identities = tuple(FileIdentity(name, sha256(raw) if isinstance(raw, Path)
            else hashlib.sha256(raw).hexdigest()) for name, raw in files.items())
        return ValidationResult(True, (), identities)
    except (ValueError, OSError, OverflowError, RecursionError) as exc:
        return ValidationResult(False, (str(exc),), ())


def verify_frozen_files(task_id: str, directory: Path, receipt: dict) -> ValidationResult:
    """Check an already trusted receipt's exact files; does not authenticate it."""
    try:
        if receipt.get("schema_version") != "c3-plan-freeze-v2" or receipt.get("profile") != TASKS[task_id].profile:
            raise ContractError("Wrong freeze schema/profile")
        names = receipt.get("files")
        if not isinstance(names, dict) or "submission.json" not in names or len(names) not in (2, 3):
            raise ContractError("Incomplete frozen file inventory")
        identities = []
        for name, digest in names.items():
            relative_path(name)
            if "/" in name or name.startswith(".") or name == "freeze.json":
                raise ContractError("Frozen files must be ordinary basenames")
            identity = FileIdentity(name, digest)
            identity.verify(directory)
            identities.append(identity)
        return ValidationResult(True, (), tuple(identities))
    except (ValueError, OSError, TypeError) as exc:
        return ValidationResult(False, (str(exc),), ())


def decode_legacy_report(task_id: str, report: dict) -> dict:
    """Translate trusted legacy offline output, not a new Harbor receipt protocol.

    Scores retain their original 0..100 units. Missing/infrastructure/cleanup
    failures cannot become zeros. Replay consistency is separate evidence; the
    legacy path did not redefine task score when its comparison was false.
    """
    task = TASKS[task_id]
    out = dict(task_id=task_id, complete=False, score=None, reward=None,
        status=report.get("status", "missing_result"), cleanup_confirmed=report.get("cleanup_confirmed") is True,
        raw_report=deepcopy(report), runtime_validated=False)
    if report.get("task_id") != task_id:
        raise ContractError("Report task mismatch")
    if report.get("status") != "evaluated":
        return out
    evaluation = report.get("evaluation", {})
    if report.get("cleanup_confirmed") is not True or evaluation.get("cleanup_confirmed") is not True:
        out["status"] = "cleanup_unconfirmed"
        out["cleanup_confirmed"] = False
        return out
    if evaluation.get("status") != "passed":
        out["status"] = "infrastructure_failed"
        return out
    replay = evaluation.get("replay", {})
    if (replay.get("schema_version"), replay.get("task_id"), replay.get("profile")) != ("c3-wave1-replay-v1", task_id, task.profile):
        raise ContractError("Replay identity mismatch")
    if replay.get("renderer", "missing") is not None:
        raise ContractError("Final replay must not render")
    frozen = evaluation.get("frozen", {})
    if (not frozen.get("files") or replay.get("frozen", {}).get("files") != frozen["files"]
            or replay.get("frozen", {}).get("rows") != frozen.get("rows")):
        raise ContractError("Replay consumed different frozen data")
    if frozen.get("schema_version") != "c3-plan-freeze-v2" or frozen.get("profile") != task.profile:
        raise ContractError("Freeze identity mismatch")
    if type(frozen.get("rows")) is not int or not 1 <= frozen["rows"] <= task.max_actions:
        raise ContractError("Invalid frozen action count")
    for name, digest in frozen["files"].items():
        identity = FileIdentity(name, digest)
        if "/" in identity.path or name.startswith(".") or name == "freeze.json":
            raise ContractError("Invalid frozen basename")
    result = replay.get("result", {})
    if not result or "score" not in result:
        out["status"] = "missing_result"
        return out
    if result.get("submitted_rows") != frozen["rows"]:
        raise ContractError("Result/freeze action count mismatch")
    executed = result.get("executed_rows")
    if type(executed) is not int or not 0 <= executed <= frozen["rows"]:
        raise ContractError("Invalid executed action count")
    FileIdentity("trace", result.get("trace_sha256", ""))
    if task.replay_count == 1 and "replay_bit_identical" in replay:
        raise ContractError("D8.1 production must replay once")
    score = result["score"]
    if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 100:
        raise ContractError("Invalid original score")
    if report.get("score") != score or report.get("result") != result:
        raise ContractError("Controller/replay score mismatch")
    if task.replay_count == 2 and type(replay.get("replay_bit_identical")) is not bool:
        out["status"] = "missing_replay_comparison"
        return out
    out.update(complete=True, score=score, reward=score, result=deepcopy(result),
        replay_count=task.replay_count, replay_bit_identical=replay.get("replay_bit_identical"))
    return out



def case_report(task_id: str, report: dict):
    """Project one fixed scene into the shared, private-by-default result protocol.

    The two production replays are consistency checks for the SAME case, not two
    scored cases or a new averaging rule. Final reward publication remains shared.
    """
    from caesrbench.harbor.results import CaseReport
    converted = decode_legacy_report(task_id, report)
    status = 'evaluated' if converted['complete'] else {
        'no_submission': 'no_submission', 'invalid_submission': 'invalid_submission',
        'infrastructure_failed': 'infrastructure_error', 'model_failed': 'agent_error',
        'cancelled': 'cancelled',
    }.get(converted['status'], 'incomplete')
    return CaseReport.from_dict(dict(task_id=task_id, case_id='fixed_scene', status=status,
        cleanup_confirmed=converted['cleanup_confirmed'],
        scores={'score': {'value': converted['score'], 'unit': 'points (0..100)'}},
        raw_report=converted['raw_report'], evidence=[]))
