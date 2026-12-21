from common import *
import numpy as np, re
from caesrbench.tasks.d4_3_cloth.geometry import audit
from geometry_parallel import one
from caesrbench.tasks.d4_3_cloth.config import CASE_NAMES, CONFIRMATION_CASES


def main():
    require_writable_run()
    plan = json.loads((OUT / "plan.json").read_text())
    rows = []
    confirm = []
    alignment = []
    release = json.loads((OUT / "reference_release_plan.json").read_text())
    assert {row["id"] for row in plan["cases"]} == set(CASE_NAMES)
    rest = dict(np.load(SOURCE / "bundle/scene/cloth_rest.npz"))
    for row in plan["cases"]:
        name = row["id"]
        path = active_reference(name)
        z = np.load(path)
        x = z["positions"]
        assert x.shape == (201, 4225, 3) and np.isfinite(x).all()
        logs = (path.parent / "native.log").read_text(errors="replace")
        warnings = [
            line
            for line in logs.splitlines()
            if re.search(r"\b(warn|warning|error)\b", line, re.I)
            and "Contact default kappa" not in line
        ]
        # All exported frames, not merely visually selected snapshots.
        dest = OUT / "geometry" / f"{name}.json"
        one(row)
        geom = json.loads(dest.read_text())
        passed = (
            not warnings
            and geom["minimum_area_ratio"] >= 1e-4
            and geom["maximum_edge_ratio"] <= 2
            and geom["frames_with_proper_crossings"] == 0
        )
        rows.append(
            dict(
                case=name,
                passed=passed,
                warnings=warnings,
                source_sha256=sha(path),
                geometry=str(dest.relative_to(OUT)),
            )
        )
        print(name, "passed", passed, flush=True)
    jobs = list(release["jobs"])
    for j in jobs:
        if j["cap"] != 900:
            continue
        a = np.load(active_reference(j["case"]))["positions"]
        path = active_reference(j["name"])
        b = np.load(path)["positions"]
        t = np.arange(201) * 0.04
        d = np.linalg.norm(a - b, axis=-1)
        mean = float(
            np.stack(
                [d[t < 1].mean(0), d[(t >= 1) & (t < 6)].mean(0), d[t >= 6].mean(0)]
            ).mean()
        )
        p99 = float(np.quantile(d, 0.99))
        mx = float(d.max())
        warnings = [
            s
            for s in (path.parent / "native.log").read_text().splitlines()
            if re.search(r"\b(warn|warning|error)\b", s, re.I)
            and "Contact default kappa" not in s
        ]
        confirm.append(
            dict(
                case=j["case"],
                mean_m=mean,
                p99_m=p99,
                max_m=mx,
                warnings=warnings,
                passed=not warnings and mean <= 0.001 and p99 <= 0.005 and mx <= 0.02,
            )
        )
    if release:
        for name, old in [
            ("D1_common", "D1_common"),
            ("D2_stretch", "D2_stretch"),
            ("D3_shear", "D3_shear"),
            ("D4_bend", "D4_bend"),
            ("ordinary_01", "T1_ordinary"),
            ("challenge_01", "T2_challenge"),
        ]:
            p = active_reference(name)
            a = np.load(p)["positions"]
            b = np.load(SOURCE / "results" / old / "states.npz")["positions"]
            d = np.linalg.norm(a - b, axis=-1)
            t = np.arange(201) * 0.04
            mean = float(
                np.stack(
                    [d[t < 1].mean(0), d[(t >= 1) & (t < 6)].mean(0), d[t >= 6].mean(0)]
                ).mean()
            )
            p99 = float(np.quantile(d, 0.99))
            mx = float(d.max())
            warnings = [
                line
                for line in (p.parent / "native.log").read_text().splitlines()
                if re.search(r"\b(warn|warning|error)\b", line, re.I)
                and "Contact default kappa" not in line
            ]
            alignment.append(
                dict(
                    case=name,
                    old_case=old,
                    mean_m=mean,
                    p99_m=p99,
                    max_m=mx,
                    warnings=warnings,
                    passed=not warnings
                    and mean <= 0.001
                    and p99 <= 0.005
                    and mx <= 0.02,
                )
            )
    assert {r["case"] for r in confirm} == set(CONFIRMATION_CASES)
    assert len(alignment) == 6
    result = dict(
        cases=rows,
        confirmations=confirm,
        previous_media_alignment=alignment,
        passed=all(r["passed"] for r in rows + confirm + alignment),
        limitations="All 201 exported frames per case screened for proper nonadjacent triangle crossings; excludes shared vertices, coplanar touching and between-frame events. Seven declared cap comparisons do not establish every-case convergence.",
    )
    write(OUT / "reference_validation.json", result)
    print("REFERENCE VALIDATION", result["passed"], flush=True)
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
