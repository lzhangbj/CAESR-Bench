"""Pinned delivery inputs and explicit fresh-run destination for D4.3 maintenance."""

from pathlib import Path
import hashlib
import json
import os
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
TASK_SOURCE = ROOT / "src/caesrbench/tasks/d4_3_cloth"
SOURCE = ROOT / "artifacts/d4_3/current/source"
NATIVE = ROOT / "assets/native/D4.3"
DELIVERY = ROOT / "artifacts/d4_3/current/case"
OUT = Path(os.environ.get("D43_RUN_DIR", str(DELIVERY))).resolve()
from caesrbench.tasks.c2_common.release import runtime_path
RUNTIME = runtime_path('D4.3', ROOT)


def require_writable_run():
    """Never rewrite accepted evidence, its nested records, or source assets."""
    if not os.environ.get("D43_RUN_DIR"):
        raise ValueError(
            "Set D43_RUN_DIR to a fresh run directory; accepted delivery is read-only"
        )
    artifact_root = (ROOT / "artifacts/d4_3").resolve()
    # The unified release selects one immutable input package. Pilot output is
    # separately checked by run_output; accepting this exact package grants no
    # permission to overwrite a release directory or one of its descendants.
    release_file = ROOT/'release.json'
    if release_file.is_file():
        from caesrbench.tasks.c2_common.release import selected
        package = Path(selected('D4.3', release_file)['package']).resolve()
        if OUT == package:
            from caesrbench.tasks.c2_common.corpus import validate_config
            validate_config(json.loads((OUT/'corpus.json').read_text()))
            if json.loads((OUT/'plan.json').read_text()).get('interface_version') != 'c2-interface-v2':
                raise ValueError('Explicit current interface candidate required')
            return
    core_root=(ROOT/'artifacts/c2_core12_v1_20261101_r1/candidates/D4.3').resolve()
    interface_root=(ROOT/'artifacts/c2_interface_v2_20261101_r1/candidates/D4.3').resolve()
    final_interface_root=(ROOT/'artifacts/c2_interface_v2_20261101_r1/candidates/D4.3-final').resolve()
    final2_interface_root=(ROOT/'artifacts/c2_interface_v2_20261101_r1/candidates/D4.3-final2').resolve()
    deadline_root=(ROOT/'artifacts/c2_deadline_only_20261102_r1/candidates/D4.3').resolve()
    hosted_root=(ROOT/'artifacts/c2_hosted_roster_20261102_r1/candidates/D4.3').resolve()
    if OUT in (core_root,interface_root,final_interface_root,final2_interface_root,deadline_root,hosted_root):
        from caesrbench.tasks.c2_common.corpus import validate_config
        validate_config(json.loads((OUT/'corpus.json').read_text()))
        if OUT in (interface_root,final_interface_root,final2_interface_root,deadline_root,hosted_root) and json.loads((OUT/'plan.json').read_text()).get('interface_version')!='c2-interface-v2':
            raise ValueError('Explicit new interface candidate required')
        return
    if OUT == artifact_root or not OUT.is_relative_to(artifact_root):
        raise ValueError("D43_RUN_DIR must be a child directory of artifacts/d4_3")
    for protected in (
        DELIVERY,
        SOURCE,
        artifact_root / "current",
        artifact_root / "history",
    ):
        protected = protected.resolve()
        if OUT.is_relative_to(protected) or protected.is_relative_to(OUT):
            raise ValueError("D43_RUN_DIR overlaps protected delivery/runtime/evidence")


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(path):
    return {
        str(p.relative_to(path)): sha(p) for p in sorted(path.rglob("*")) if p.is_file()
    }


def active_reference(name):
    consolidated = OUT / "references" / name / "states.npz"
    if consolidated.exists():
        return consolidated
    found = list(OUT.glob(f"reference_batch_*/results/{name}/states.npz"))
    if len(found) != 1:
        raise FileNotFoundError("Expected exactly one reference: " + name)
    return found[0]
