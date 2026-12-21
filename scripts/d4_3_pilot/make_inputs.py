"""Build batch controls and private material-point truth after all references exist."""

from common import OUT, SOURCE, active_reference, json, require_writable_run, write
from caesrbench.tasks.d4_3_cloth.config import CASE_NAMES, material_ids, material_points
import numpy as np
import re


def main():
    require_writable_run()
    rows = json.loads((OUT / "plan.json").read_text())["cases"]
    assert {row["id"] for row in rows} == set(CASE_NAMES)
    points = material_points()
    rest = np.load(SOURCE / "bundle/scene/cloth_rest.npz")["positions"]
    ids = material_ids(rest)
    references = {name: active_reference(name) for name in CASE_NAMES}
    unresolved = []
    for name, source in references.items():
        warnings = [
            line
            for line in (source.parent / "native.log").read_text().splitlines()
            if re.search(r"\b(warn|warning|error)\b", line, re.I)
            and "Contact default kappa" not in line
        ]
        if warnings:
            unresolved.append(dict(case=name, warnings=warnings))
    write(
        OUT / "reference_warning_gate.json",
        dict(passed=not unresolved, cases=unresolved),
    )
    if unresolved:
        raise RuntimeError(
            "Reference warnings require resolution before qualification/pilot"
        )
    write(OUT / "private_material_mapping.json", dict(ids=ids.tolist()))
    for name, source in references.items():
        inputs = OUT / "inputs" / name
        truth = OUT / "truth" / name
        inputs.mkdir(parents=True, exist_ok=True)
        truth.mkdir(parents=True, exist_ok=True)
        with np.load(
            OUT / "cases" / name / "controls.npz", allow_pickle=False
        ) as controls:
            np.savez_compressed(
                inputs / "input.npz",
                **dict(controls),
                output_times_s=np.arange(201) * 0.04,
                material_points_m=points,
            )
        with np.load(source, allow_pickle=False) as states:
            np.savez_compressed(
                truth / "truth.npz",
                times_s=states["times_s"],
                positions=states["positions"][:, ids],
            )
    print("Built 24 inputs and 24 private material-point truths")


if __name__ == "__main__":
    main()
