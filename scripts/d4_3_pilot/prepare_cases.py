"""Freeze 12 ordinary + 12 challenge controls before reference evaluation."""

from common import *
import numpy as np, shutil
from caesrbench.tasks.d4_3_cloth.corpus import profile
from caesrbench.tasks.d4_3_cloth.config import DEMO_NAMES, CONFIRMATION_CASES, DEVELOPMENT_SECONDS


def prepare():
    require_writable_run()
    OUT.mkdir(parents=True, exist_ok=False)
    base = np.array(
        json.loads((SOURCE / "bundle/scene/scene.json").read_text())[
            "initial_targets_m"
        ]
    )
    t = np.arange(801) * 0.01
    cases = []
    for group, original in [("ordinary", "T1_ordinary"), ("challenge", "T2_challenge")]:
        for i in range(12):
            name = f"{group}_{i+1:02d}"
            d = OUT / "cases" / name
            d.mkdir(parents=True)
            if i == 0:
                shutil.copy2(
                    SOURCE / "bundle/cases" / original / "controls.npz",
                    d / "controls.npz",
                )
                c = dict(np.load(d / "controls.npz"))
                details = dict(
                    source=original, retained=True, previously_public_video=True
                )
            else:
                phase = [0, 0.12, 0.24, 0.35][i % 4]
                reverse = -1 if i % 2 else 1
                knots = np.array([0, 1, 1.8, 2.4, 3.25, 3.7, 4.6, 5.1, 6, 8], float)
                a = profile(t, knots, [0, 0, 1, 1, -0.9, -0.9, 0.7, 0.7, 0, 0])
                k = knots.copy()
                k[1:8] += phase
                b = profile(t, k, [0, 0, 1, 1, -0.8, -0.8, 0.65, 0.65, 0, 0])
                close = profile(
                    t,
                    [0, 1, 1.8, 2.5, 3.4, 4.2, 5.2, 6, 8],
                    [0, 0, 0, 0.6, 1, 1, 0.5, 0, 0],
                )
                high = group == "challenge"
                shift = (0.10 + 0.015 * (i % 5)) if high else (0.07 + 0.02 * (i % 5))
                shear = (0.25 + 0.018 * (i % 5)) if high else (0.12 + 0.025 * (i % 5))
                depth = (0.24 + 0.015 * (i % 5)) if high else (0.12 + 0.018 * (i % 5))
                gather = (0.10 + 0.012 * (i % 6)) if high else (0.02 + 0.012 * (i % 4))
                x = np.broadcast_to(base, (801, 2, 3)).copy()
                x[:, :, 0] += reverse * shift * b[:, None]
                side = i % 2
                x[:, side, 2] += shear * (b if i % 3 else a)
                x[:, 0, 1] += reverse * depth * a
                x[:, 1, 1] -= reverse * depth * (b if high else a)
                x[:, 0, 0] += gather * close
                x[:, 1, 0] -= gather * close
                # Change the order of transverse excitation independently of rigid motion.
                if i in (4, 7, 10):
                    x[:, :, 1] *= -1
                if name == "challenge_05":
                    x = base + 0.85 * (x - base)
                c = dict(times_s=t, targets_m=x)
                np.savez_compressed(d / "controls.npz", **c)
                details = dict(
                    retained=False,
                    phase_delay_s=phase,
                    translation_m=shift,
                    shear_m=shear,
                    depth_m=depth,
                    gather_m=gather,
                    raised_side=side,
                    reverse=reverse,
                    revision_scale_from_initial_design=(
                        0.85 if name == "challenge_05" else 1.0
                    ),
                )
            v = np.diff(c["targets_m"], axis=0) / 0.01
            acc = np.diff(v, axis=0) / 0.01
            row = dict(
                id=name,
                group=group,
                design=details,
                speed_max_m_s=float(np.linalg.norm(v, axis=-1).max()),
                acceleration_max_m_s2=float(np.linalg.norm(acc, axis=-1).max()),
                controls_sha256=sha(d / "controls.npz"),
            )
            assert np.array_equal(c["targets_m"][0], base) and np.allclose(
                c["targets_m"][-1], base
            )
            write(d / "design.json", row)
            cases.append(row)
    assert len(set(x["controls_sha256"] for x in cases)) == 24
    jobs = [dict(name=r["id"], case=r["id"], cap=600) for r in cases]
    jobs += [dict(name=n, case=n, cap=600) for n in DEMO_NAMES]
    jobs += [dict(name=n + "__confirm900", case=n, cap=900) for n in CONFIRMATION_CASES]
    plan = dict(
        stage="pilot preparation authorized",
        cases=cases,
        jobs=jobs,
        model_backend="claude-local",
        model="claude-opus-5-5",
        pilot_runs=1,
        development_seconds=DEVELOPMENT_SECONDS,
        simulation_seconds_per_case=180,
        simulation_total_seconds=4500,
        qualification="current candidate model-free end-to-end, separate from historical qualification",
        reference_resources=dict(
            cpu=8, ram_gib=32, gpu=1, storage_gib=12, seconds=3300
        ),
        max_concurrent_gpus=3,
        max_total_gpu_hours=10,
        automatic_inference_retries=0,
        reference_dt_s=0.01,
        reference_cap=600,
        reference_gates=dict(
            require_no_solver_warnings=True,
            finite_frames=201,
            min_area_ratio=1e-4,
            max_edge_ratio=2,
            repeat_mean_m=0.001,
            repeat_p99_m=0.005,
            repeat_max_m=0.02,
        ),
        metric=dict(
            tau_m=0.02,
            k=2,
            tail_fraction=0.25,
            phases_s=[0, 1, 6, 8],
            group_weight=0.5,
            interpretation="Provisional pilot diagnostic, not final accuracy qualification; 20 mm scale from declared image precision scenarios and k=2 smooth near zero. Never tune after pilot results.",
        ),
        exposure_policy="Retain the original two tests; prior public exposure recorded. Agent guest has no network or prior conversation.",
    )
    write(OUT / "plan.json", plan)
    write(
        OUT / "reference_release_plan.json",
        dict(
            jobs=jobs,
            reference_cap=600,
            confirmation_cap=900,
            linear_tolerance=1e-7,
            line_search_max_iter=40,
            dt_s=0.01,
            resources=plan["reference_resources"],
            must_align_previous_demo_and_original_test_states=True,
            alignment_gates=dict(mean_m=0.001, p99_m=0.005, max_m=0.02),
        ),
    )
    for i in range(3):
        d = OUT / f"reference_batch_{i+1}"
        shutil.copytree(
            SOURCE / "bundle",
            d / "bundle",
            ignore=shutil.ignore_patterns("cases", "__pycache__"),
        )
        shutil.copytree(OUT / "cases", d / "bundle/cases")
        shutil.copy2(
            Path(__file__).with_name("reference_worker.py"), d / "bundle/worker.py"
        )
        for name in DEMO_NAMES:
            shutil.copytree(SOURCE / "bundle/cases" / name, d / "bundle/cases" / name)
        shutil.copy2(TASK_SOURCE / "reference.py", d / "bundle/reference.py")
        write(d / "bundle/job.json", dict(jobs=jobs[i::3]))
        write(d / "probe_plan.json", dict(resources=plan["reference_resources"]))
    write(OUT / "control_inventory.json", inventory(OUT / "cases"))
    print(
        "Prepared 24 cases + 4 demo alignments + 7 confirmations using accepted settings"
    )


if __name__ == "__main__":
    prepare()
