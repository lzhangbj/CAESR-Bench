from common import *
import itertools, shutil, numpy as np


def main():
    require_writable_run()
    public = OUT / "public"
    public.mkdir(exist_ok=False)
    points = np.array(
        [
            [x, 0, z]
            for x, z in itertools.product(
                np.linspace(-0.6, 0.6, 17), np.linspace(0.4, 1.6, 17)
            )
        ]
    )
    scene = dict(
        schema="d43-vigorous-pilot-v1",
        units="SI",
        axes="x right, y depth, z up",
        material_domain_m=[[-0.6, 0.6], [0.4, 1.6]],
        material_points_m=points.tolist(),
        duration_s=8.0,
        output_times_s=(np.arange(201) * 0.04).tolist(),
        attachment_material_points_m=[[-0.6, 0, 1.6], [0.6, 0, 1.6]],
        attachment_stiffness_N_m=[468.75, 234.375],
        gravity_m_s2=[0, 0, -9.8],
        reset="Same initial state in every demo and test; infer observed initial geometry/motion from supplied initial RGB. No hidden reset change.",
        texture="12 by 12 checker pattern in normalized rest x/z; material point identity stays fixed",
        time_convention="Backward Euler reference, dt=0.01 s, no extra physical damping; Newton velocity tol=1e-4 absolute, max_iter=600, linear tol=1e-7, line search max_iter=40",
    )
    write(public / "scene.json", scene)
    cameras = json.loads((SOURCE / "media/D1_common/render_receipt.json").read_text())[
        "cameras"
    ]
    write(
        public / "cameras.json",
        dict(
            resolution=[640, 480],
            projection="orthographic",
            camera_axes="columns of camera_to_world; camera looks down local -Z; image top is +local Y",
            cameras=cameras,
        ),
    )
    for name in ["D1_common", "D2_stretch", "D3_shear", "D4_bend"]:
        d = public / "demos" / name
        d.mkdir(parents=True)
        shutil.copy2(
            SOURCE / "bundle/cases" / name / "controls.npz", d / "controls.npz"
        )
        for view in ["front", "side", "rear"]:
            shutil.copy2(SOURCE / "media" / name / f"{view}.mp4", d / f"{view}.mp4")
            for frame in [0, 25, 45, 65, 85, 105, 125, 150, 200]:
                dest = d / "frames" / view
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(
                    SOURCE / "media" / name / view / f"{frame:04d}.png",
                    dest / f"{frame:04d}.png",
                )
        controls = dict(np.load(d / "controls.npz"))
        np.savez_compressed(
            d / "input.npz",
            **controls,
            output_times_s=np.arange(201) * 0.04,
            material_points_m=points,
        )
    for name in ["contact_support.py", "contact_example.py"]:
        shutil.copy2(TASK_SOURCE / name, public / name)
    shutil.copytree(SOURCE / "bundle/scene/licenses", public / "licenses")
    write(
        public / "native_manifest.json",
        dict(
            version="pyuipc 0.0.28",
            path="/stage/native",
            files=inventory(SOURCE / "bundle/native"),
        ),
    )
    shutil.copy2(TASK_SOURCE / "protocol.py", public / "protocol.py")
    shutil.copy2(TASK_SOURCE / "coordinates.py", public / "coordinates.py")
    plan = json.loads((OUT / "plan.json").read_text())
    write(
        public / "budget.json",
        dict(
            development_seconds=plan["development_seconds"],
            case_seconds=plan["simulation_seconds_per_case"],
            cpu=8,
            ram_gib=32,
            gpu=1,
            storage_gib=8,
            submission_limit_mib=256,
            network=False,
            feedback="public schema checks only, no ground-truth scores",
            metric=plan["metric"],
        ),
    )
    (public / "TASK.md").write_text(
        (ROOT / "doc/release/task_spec/D4.3/TASK.md").read_text()
    )
    (public / "DEVELOPMENT.md").write_text(
        "Read TASK.md for the complete batch interface and tool instructions. Keep files under /work. Public demo images can be opened with inspect_image. No hidden scores are available.\n"
    )
    write(OUT / "public_manifest.json", inventory(public))
    print(
        "Public package created without private geometry, material coefficients or test controls"
    )


if __name__ == "__main__":
    main()
