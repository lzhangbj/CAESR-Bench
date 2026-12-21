"""Frozen submissions only, current public support, existing frozen metric/controls."""

# Keep direct CLI execution and package imports consistent.
if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[2] / "src")]

import asyncio, hashlib, json, shutil, sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
from scripts.d5_2.metric import score, load_trajectory, validate_reference
from caesrbench.tasks.c2_common.evaluation_support import reference_checked
from scripts.d5_2.common import write, RUNTIME
from scripts.d5_2.tools import validate

HIST = ROOT / "artifacts/d5_2/challenge_20261023"


async def rollout(index, case, probe, bundle, params, output, public, *, shape_case=None, reference_path=None, control_name=None):
    native_case = shape_case or case
    out = output / "evaluation" / str(index) / (("probe_" if probe else "demo_") + case)
    out.mkdir(parents=True, exist_ok=False)
    b = C2ClusterSandbox(
        out / "execution",
        role="scoring",
        resources=dict(
            cpu=4, ram_gib=16, gpu=1, storage_gib=12, seconds=1500 if probe else 2300
        ),
        queue_seconds=180,
    )
    status = dict(attempt=index, case=case, probe=probe, valid=False, success=False)
    try:
        if reference_path is not None:
            ref = Path(reference_path)
        elif probe:
            ref = HIST / "probes" / case / "0/results/trajectory.npz"
        else:
            ref = (
                ROOT
                / json.loads(
                    (
                        ROOT / "doc/release/task_spec/D5.2/FIXED_CANDIDATE_CURRENT.json"
                    ).read_text()
                )["reference"][case]["path"]
                / "trajectory.npz"
            )
        reference = reference_checked('D5.2', case, ref,
                                      lambda path: validate_reference(load_trajectory(path)))
        write(
            out / "prepare.json",
            await b.prepare_cluster(RUNTIME, public),
        )
        await b.put_directory(
            bundle, "/runtime/stage/candidate", max_bytes=6 * 1024**3, submission=True
        )
        plugin = "/stage/candidate/candidate.so"
        if not probe:
            compiled = await b.execute(
                [
                    "python",
                    "/public/sdk/compile_plugin.py",
                    "/stage/candidate/contact.cu",
                    "/work/build",
                ],
                650,
            )
            write(out / "compile_execution.json", compiled)
            await b.get_directory(
                "/workspace/session/work/build", out / "build", max_bytes=32 * 1024**2
            )
            if compiled["exit_code"] != 0:
                status["failure"] = "candidate_compilation"
                return status
            plugin = "/work/build/candidate.so"
        args = [
            "python",
            "/public/sdk/simulate.py",
            "--root",
            "/work/results",
            "--case",
            native_case,
            "--plugin",
            plugin,
            "--friction",
            str(params["friction"]),
            "--state",
            params["state"],
        ]
        if probe:
            args += ["--control", "/stage/candidate/" + (control_name or case) + ".json"]
        execution = await b.execute(args, 1250)
        write(out / "execution.json", execution)
        if execution["exit_code"] != 0:
            status.update(
                failure="candidate_execution", exit_code=execution["exit_code"]
            )
            try:
                await b.get_directory(
                    "/workspace/session/work/results/" + native_case,
                    out / "partial_results",
                    max_bytes=32 * 1024**2,
                )
            except Exception as e:
                status["partial_collection_error"] = type(e).__name__
            return status
        await b.get_directory(
            "/workspace/session/work/results/" + native_case,
            out / "results",
            max_bytes=96 * 1024**2,
        )
        try:
            result = score(
                load_trajectory(out / "results/trajectory.npz", reference), reference,
                metric_version=json.loads((public / "metric.json").read_text())["metric_version"] if (public / "metric.json").exists() else None,
            )
            stats = json.loads((out / "results/frame_stats.json").read_text())
            receipt = json.loads((out / "results/receipt.json").read_text())
            valid = len(stats) == 4800 and all(
                x["completed"] and x["converged"] for x in stats
            )
            status.update(
                valid=valid,
                metric=result,
                elapsed_s=receipt["elapsed_s"],
                success=valid
                and result["equal_group_mean_m"] <= 0.01
                and result["cloth"]["p95_m"] <= 0.03
                and result["object_surface"]["p95_m"] <= 0.03,
            )
        except (ValueError, KeyError, OSError, TypeError) as e:
            status.update(
                failure="candidate_output_invalid",
                error=type(e).__name__ + ": " + str(e),
            )
    except BaseException as e:
        status.update(
            failure="infrastructure_failure", error=type(e).__name__ + ": " + str(e)
        )
    finally:
        status["cleanup_confirmed"] = await b.close()
        write(out / "status.json", status)
        print(
            "EVALUATION",
            json.dumps({k: v for k, v in status.items() if k != "metric"}),
            flush=True,
        )
    return status


async def main(output):
    output = Path(output)
    binding = json.loads((output / "public_binding.json").read_text())
    public = ROOT / binding["public_package"]
    completion = json.loads((output / "development_completion.json").read_text())
    assert completion["all_cleaned"]
    controls = json.loads((HIST / "probe_controls.json").read_text())
    rows = []
    gates = []
    for attempt in completion["attempts"]:
        if attempt["status"] != "submitted":
            continue
        index = attempt["attempt"]
        source = output / "runs" / str(index) / "submission"
        receipt = validate(source)
        assert receipt == json.loads(
            (source.parent / "submission_receipt.json").read_text()
        )
        bundle = output / "scoring_bundles" / str(index)
        shutil.copytree(source, bundle)
        for case, control in controls.items():
            write(bundle / (case + ".json"), control)
        result = await rollout(
            index, "D2_box_diagonal", False, bundle, receipt["params"], output, public
        )
        rows.append(result)
        write(output / "evaluation_results.json", rows)
        infrastructure_failed = (
            not result["cleanup_confirmed"]
            or result.get("failure") == "infrastructure_failure"
        )
        gate_passed = not infrastructure_failed and result["valid"]
        gates.append(dict(
            attempt=index, case="D2_box_diagonal", criterion="execution_and_output_validity",
            passed=gate_passed, accuracy_used=False,
            status="infrastructure_failure" if infrastructure_failed else
                   "passed" if gate_passed else "candidate_invalid",
            skipped_probes=[] if gate_passed else list(controls),
            probe_status="pending" if gate_passed else "not_executed",
        ))
        write(output / "evaluation_gates.json", gates)
        if (
            not result["cleanup_confirmed"]
            or result.get("failure") == "infrastructure_failure"
        ):
            break
        if not result["valid"]:
            continue
        shutil.copy2(
            output
            / "evaluation"
            / str(index)
            / "demo_D2_box_diagonal/build/candidate.so",
            bundle / "candidate.so",
        )
        cases = list(controls)
        for batch in [cases[:2], cases[2:]]:
            results = await asyncio.gather(
                *(
                    rollout(index, c, True, bundle, receipt["params"], output, public)
                    for c in batch
                )
            )
            rows += results
            write(output / "evaluation_results.json", rows)
            if not all(
                r["cleanup_confirmed"] and r.get("failure") != "infrastructure_failure"
                for r in results
            ):
                raise RuntimeError("Scoring infrastructure/cleanup failure")
        gates[-1]["probe_status"] = "executed"
        write(output / "evaluation_gates.json", gates)
    write(
        output / "evaluation_completion.json",
        dict(
            results=rows,
            rollouts=len(rows),
            all_cleaned=all(r["cleanup_confirmed"] for r in rows),
            gates=gates,
        ),
    )
