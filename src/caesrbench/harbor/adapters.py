"""Draft dimension SPI: describe task behavior, never own Pods or the agent clock.

Artifact dispatch and trusted report construction live in artifact.py. Online
service protocols remain separate; registering an adapter grants no Pod access.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Mapping, Protocol, Sequence

from .schema import FileIdentity, TaskBinding
from .results import CaseReport
if TYPE_CHECKING:
    from .artifact_data import StageDataPlan


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    reasons: tuple[str, ...]
    files: tuple[FileIdentity, ...]


@dataclass(frozen=True)
class StageInvocation:
    stage_id: str
    argv: tuple[str, ...]
    inputs: tuple[FileIdentity, ...]
    expected_outputs: tuple[str, ...]
    case_key: str | None = None
    data_plan: StageDataPlan | None = None
    failure_outputs: tuple[str, ...] | None = None


class DimensionAdapter(Protocol):
    """Maintainer-side only; private case keys must never enter public exports.

    decode_result receives reports[case_id][stage_id][relative_json_output]
    containing original native objects, and a separately authenticated lifecycle
    with cases[case_id].stages[stage_id] receipts and cleanup_confirmed. It returns
    exactly case_id -> CaseReport. It does not issue lifecycle facts, reassign
    task/case identity, aggregate implicitly, or grant formal qualification.
    """
    def bindings(self) -> Sequence[TaskBinding]: ...
    def prepare_public(self, binding: TaskBinding, destination: Path) -> Sequence[FileIdentity]: ...
    def validate_submission(self, binding: TaskBinding, artifact: Path) -> ValidationResult: ...
    def post_submit_stages(self, binding: TaskBinding, accepted_receipt: Mapping) -> Sequence[StageInvocation]: ...
    def decode_result(self, binding: TaskBinding, reports: Mapping, lifecycle_receipt: Mapping) -> Mapping[str, CaseReport]: ...
