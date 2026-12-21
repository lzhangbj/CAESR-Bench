"""Fresh cluster stages for candidate execution and private numerical judging."""

from common import *
import asyncio, shutil, time, numpy as np, tempfile
from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
from caesrbench.tasks.d4_3_cloth.session import validate_submission
from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES
from caesrbench.tasks.c2_common.evaluation_support import case_coverage

RESOURCES = dict(cpu=8, ram_gib=32, gpu=1, storage_gib=13, seconds=4500)


async def provision(b, public):
    result = await b.prepare_cluster(RUNTIME, public)
    if b.role != "scoring":
        assert (
            inventory(NATIVE)
            == json.loads((Path(public) / "native_manifest.json").read_text())["files"]
        )
        await b.put_directory(
            NATIVE, "/runtime/stage/native", max_bytes=256 * 1024**2
        )
    return result


def identity():
    shared = [
        "tasks/c2_visual/cluster.py",
        "tasks/c2_common/submission.py",
        "tasks/c2_common/lifecycle.py",
        "tasks/c2_common/evaluation_support.py",
        "tasks/d4_common/tail_metrics.py",
        "tasks/d4_common/observable_metric.py",
        "tasks/c2_common/metric.py",
        "tasks/c2_common/corpus.py",
        "tasks/c2_registry.py",
        "tasks/d4_common/c2_policy.py",
        "tasks/d4_3_cloth/cluster_backend.py",
        "tasks/d4_3_cloth/cluster_tools.py",
        "tasks/d4_3_cloth/session.py",
        "tasks/d4_1_rigid_collision/session.py",
        "tasks/d4_1_rigid_collision/package.py",
        "runtime/kubernetes_backend.py",
        "runtime/probes/session_worker.py",
        "agents/controlled.py",
        "agents/common_tools.py",
        "agents/providers/claude_account.py",
        "agents/providers/claude_account_state.py",
    ]
    return dict(
        shared_source={name: sha(ROOT / "src/caesrbench" / name) for name in shared},
        task_source={
            n: sha(TASK_SOURCE / n)
            for n in [
                "protocol.py",
                "config.py",
                "coordinates.py",
                "contact_support.py",
                "contact_example.py",
                "reference.py",
                "geometry.py",
            ]
        },
        public=inventory(OUT / "public"),
        runtime_manifest=sha(RUNTIME / "runtime_manifest.json"),
        controls=inventory(OUT / "cases"),
        truth=inventory(OUT / "truth"),
        source={
            name: sha(Path(__file__).with_name(name))
            for name in [
                "common.py",
                "pipeline.py",
                "score_worker.py",
                "pilot.py",
                "qualify.py",
                "prepare_cases.py",
                "prepare_public.py",
                "reference_worker.py",
                "make_inputs.py",
                "geometry_parallel.py",
                "validate_reference.py",
            ]
        },
    )


CAPTURE = """import pathlib,stat,shutil,json
p=pathlib.Path('/workspace/session/work/prediction.npz'); out=pathlib.Path('/workspace/session/pilot-capture')
shutil.rmtree(out,ignore_errors=True);out.mkdir()
try:
 s=p.lstat();assert stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_size<=8*1024**2
 shutil.copyfile(p,out/'prediction.npz');print(json.dumps({'valid':True}))
except Exception as e:print(json.dumps({'valid':False,'error':type(e).__name__}))
"""


async def evaluate(submission, directory, names=None, seconds=180):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    validate_submission(submission)
    expected = [
        r["id"] for r in json.loads((OUT / "plan.json").read_text())["cases"]
    ]
    coverage = case_coverage(expected, names)
    names = coverage['requested_cases']
    captures = directory / "captures"
    captures.mkdir()
    failures = {}
    stages = []
    b = C2ClusterSandbox(
        directory / "simulation",
        role="simulation",
        resources=RESOURCES,
        phase_seconds=max(300, min(4500, len(names) * seconds + 120)),
        queue_seconds=600,
    )
    try:
        await provision(b, OUT / "public")
        await b.put_directory(
            submission, "/runtime/stage/submission", max_bytes=MAX_SUBMISSION_BYTES, submission=True
        )
        for name in names:
            await b.trusted_exec(
                [
                    "/usr/bin/python3",
                    "-c",
                    "import pathlib,shutil;p=pathlib.Path('/workspace/session/work');shutil.rmtree(p);p.mkdir();(p/'submission').mkdir();(p/'memory').mkdir();(p/'logs').mkdir();pathlib.Path('/runtime/stage/input.npz').unlink(missing_ok=True)",
                ]
            )
            await b.put_file(
                OUT / "inputs" / name / "input.npz", "/runtime/stage/input.npz"
            )
            result = await b.execute(
                [
                    "python3",
                    "-c",
                    "import os,sys;os.chdir('/stage/submission');os.execvp(sys.argv[1],sys.argv[1:])",
                    "python3",
                    "/stage/submission/main.py",
                    "--input",
                    "/stage/input.npz",
                    "--output",
                    "/work/prediction.npz",
                ],
                seconds,
            )
            write(directory / (name + "_execution.json"), result)
            if result.get("cleanup_confirmed") is not True:
                raise RuntimeError("Process cleanup unconfirmed")
            if result.get("exit_code") != 0 or result.get("error"):
                failures[name] = "execution failed or timed out"
            else:
                selected = json.loads(
                    await b.trusted_exec(["/usr/bin/python3", "-c", CAPTURE])
                )
                if not selected["valid"]:
                    failures[name] = "missing, oversized or unsafe capture"
                else:
                    await b.get_directory(
                        "/workspace/session/pilot-capture",
                        captures / name,
                        max_bytes=8 * 1024**2,
                    )
            write(directory / "progress.json", dict(case=name, failures=failures))
    finally:
        stages.append(dict(stage="simulation", cleanup_confirmed=await b.close()))
        write(directory / "cleanup.json", stages)
    if not stages[-1]["cleanup_confirmed"]:
        raise RuntimeError("Simulation cleanup failed")
    b = C2ClusterSandbox(
        directory / "scoring",
        role="scoring",
        resources={**RESOURCES, "gpu": 0, "seconds": 600},
        queue_seconds=600,
    )
    try:
        await provision(b, OUT / "public")
        inputs = directory / "score_inputs"
        inputs.mkdir()
        for name in names:
            d = inputs / name
            d.mkdir()
            shutil.copy2(OUT / "truth" / name / "truth.npz", d / "truth.npz")
            if (captures / name / "prediction.npz").exists():
                shutil.copy2(captures / name / "prediction.npz", d / "prediction.npz")
        corpus_args={}
        if (OUT/'corpus.json').exists():
            from caesrbench.tasks.c2_common.corpus import report_metadata
            corpus=json.loads((OUT/'corpus.json').read_text())
            corpus_args=dict(case_groups=corpus['case_groups'],corpus_metadata=report_metadata(corpus))
        write(inputs / "job.json", dict(names=names, expected_cases=expected, failures=failures, tail_fraction=json.loads((OUT/"public/tail_metric.json").read_text())["tail_fraction"],**corpus_args))
        await b.put_directory(
            inputs, "/runtime/stage/score_inputs", max_bytes=256 * 1024**2
        )
        await b.put_file(
            Path(__file__).with_name("score_worker.py"),
            "/runtime/stage/score_worker.py",
        )
        await b.put_file(TASK_SOURCE / "protocol.py", "/runtime/stage/protocol.py")
        await b.put_file(ROOT / 'src/caesrbench/tasks/c2_common/evaluation_support.py',
                         '/runtime/stage/evaluation_support.py')
        await b.put_file(ROOT / "src/caesrbench/tasks/d4_common/tail_metrics.py", "/runtime/stage/tail_metrics.py")
        await b.put_file(ROOT / "src/caesrbench/tasks/d4_common/observable_metric.py", "/runtime/stage/observable_metric.py")
        await b.put_file(ROOT / "src/caesrbench/tasks/c2_common/metric.py", "/runtime/stage/c2_metric.py")
        result = await b.execute(["python3", "/stage/score_worker.py"], 300)
        write(directory / "scoring_execution.json", result)
        if result.get("exit_code") != 0 or result.get("cleanup_confirmed") is not True:
            raise RuntimeError("Trusted scorer failed")
        await b.get_directory(
            "/workspace/session/work/results",
            directory / "results",
            max_bytes=16 * 1024**2,
        )
    finally:
        stages.append(dict(stage="scoring", cleanup_confirmed=await b.close()))
        write(directory / "cleanup.json", stages)
    if not all(s["cleanup_confirmed"] for s in stages):
        raise RuntimeError("Stage cleanup failed")
    report = json.loads((directory / "results/report.json").read_text())
    assert len(report["cases"]) == len(names)
    report["cleanup_confirmed"] = True
    if (OUT/"corpus.json").exists():
        from caesrbench.tasks.c2_common.reporting import attach_scores
        report=attach_scores(report,json.loads((OUT/"corpus.json").read_text()),task_id="D4.3")
    write(directory / "report.json", report)
    return report
