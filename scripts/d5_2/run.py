"""One isolated deadline-only attempt using the explicit provider/model roster."""

# Keep direct CLI execution and package imports consistent.
if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[2] / "src")]

import asyncio, hashlib, json, sys, time, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from scripts.d5_2.common import write, ACTIVE_SECONDS, MAX_ATTEMPTS, RUNTIME
from scripts.d5_2.model import TimeOnlyClaude
from scripts.d5_2.tools import Tools
from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
from caesrbench.tasks.d4_1_rigid_collision.session import PersistentControlledAgent

POINTER = json.loads(
    (ROOT / "doc/release/task_spec/D5.2/CURRENT_PUBLIC_PACKAGE.json").read_text()
)
PUBLIC = ROOT / POINTER["public_package"]


def models(model):
    seen = set()
    if not hasattr(model,'directory'):
        return sorted({r['returned_model'] for r in model.records if r.get('returned_model')})
    for p in model.directory.glob("*/stdout.jsonl"):
        for line in p.read_bytes().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "system" and e.get("subtype") == "init":
                seen.add(e.get("model"))
    return sorted(seen)


def usage(model):
    if not hasattr(model,'directory'):
        records=[r for r in model.records if r.get('usage')]
        return dict(input_tokens=sum(r['usage'].get('input_tokens') or 0 for r in records),output_tokens=sum(r['usage'].get('output_tokens') or 0 for r in records),reported_cost_usd=None,result_records=len(records),source='normalized hosted response usage; cost unavailable')
    totals = dict(
        input_tokens=0, output_tokens=0, reported_cost_usd=0.0, result_records=0
    )
    for p in model.directory.glob("*/stdout.jsonl"):
        for line in p.read_bytes().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") != "result":
                continue
            u = e.get("usage", {})
            totals["input_tokens"] += sum(
                u.get(k, 0) or 0
                for k in (
                    "input_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                )
            )
            totals["output_tokens"] += u.get("output_tokens", 0) or 0
            totals["reported_cost_usd"] += e.get("total_cost_usd", 0) or 0
            totals["result_records"] += 1
    return totals


async def attempt(index, output, public=PUBLIC, active_seconds=ACTIVE_SECONDS,provider='claude-local',model='claude-opus-5-5',effort='high'):
    root = output / "runs" / str(index)
    root.mkdir(parents=True, exist_ok=False)
    b = C2ClusterSandbox(
        root / "development",
        role="development",
        resources=dict(cpu=4, ram_gib=16, gpu=1, storage_gib=12, seconds=active_seconds),
        phase_seconds=active_seconds,
        queue_seconds=180,
    )
    report = dict(
        attempt=index,
        backend=provider,
        requested_model=model,reasoning_effort=effort,
        status="preparing",
        model_calls=0,
    )
    m = agent = None
    started = None
    try:
        write(root / "prepare.json", await b.prepare_cluster(RUNTIME, public))
        init = await b.execute(
            [
                "python",
                "-c",
                'from pathlib import Path;Path("/work/submission").mkdir(exist_ok=True);Path("/work/feedback").mkdir(exist_ok=True)',
            ],
            30,
        )
        if init["exit_code"] != 0:
            raise RuntimeError("Workspace initialization failed")
        started = time.monotonic()
        deadline = started + active_seconds
        from caesrbench.tasks.c2_common.provider import create_model
        m,route = create_model(root/'provider',provider=provider,model=model,effort=effort,allow_live=True)
        report['provider_route']=route
        from caesrbench.tasks.c2_common.agent_tools import TOOLS, compile_action
        agent = PersistentControlledAgent(
            m,
            settings=dict(getattr(m,"default_settings",{})),
            max_requests=None,
            max_context_bytes=None,
            max_retries=None,
            explicit_submission=True,tools=TOOLS,action_compiler=compile_action,
        )
        tools = Tools(b, public, root / "tools", deadline=deadline)
        feedback = None
        actions = []
        while tools.remaining() > 0:
            context = dict(
                task="D5.2 complete cloth/body/table/self-contact implementation",
                task_path="/public/TASK.md",
                tool_guide="/public/DEVELOPMENT.md",
                remaining_seconds=tools.remaining(),
                periodic_time_only=True,development_seconds=active_seconds,
                time_policy=f"{active_seconds} seconds active development; token and cost usage are telemetry only. Submit explicitly before the deadline.",
                public_inputs="Public videos and SDK only. Implement eight callbacks. No private trajectory feedback. Mesh/timestep are fixed; no physical calibration or refinement required.",
            )
            action = await asyncio.wait_for(
                agent.next_action(context, feedback), tools.remaining()
            )
            actions.append(action)
            write(root / "actions.json", actions)
            write(root / "agent_audit.json", agent.audit_record())
            write(root / "provider_records.json", m.records)
            print(
                "ATTEMPT", index, "ACTION", len(actions), action.get("type"), flush=True
            )
            if action.get("type") == "finish":
                if action.get("explicit") is not True:
                    report["status"] = "stopped_without_submission"
                    break
                try:
                    receipt = await asyncio.wait_for(
                        tools.freeze(root / "submission"), tools.remaining()
                    )
                except ValueError as e:
                    feedback = dict(exit_code=1, stdout="", stderr=str(e))
                    continue
                write(root / "submission_receipt.json", receipt)
                agent.submission_accepted(receipt)
                report["status"] = "submitted"
                break
            if action.get("type") == "stop":
                report["status"] = "stopped_without_submission"
                break
            feedback = await asyncio.wait_for(tools.execute(action), tools.remaining())
        else:
            report["status"] = "deadline_no_submission"
        if report["status"] == "preparing":
            report["status"] = "no_submission"
    except BaseException as e:
        report.update(
            status=(
                "deadline_no_submission"
                if isinstance(e, TimeoutError)
                or (started is not None and time.monotonic() >= deadline)
                else "infrastructure_failure"
            ),
            error=type(e).__name__ + ": " + str(e),
        )
        write(
            root / "error.json",
            dict(error=report["error"], traceback=traceback.format_exc()),
        )
    finally:
        ended = time.monotonic()
        if agent:
            agent.freeze()
            write(root / "agent_audit.json", agent.audit_record())
            report["model_calls"] = agent.requests
        if m:
            write(root / "provider_records.json", m.records)
            report["actual_init_models"] = models(m)
            report["usage_telemetry"] = usage(m)
        if report["status"] != "submitted":
            try:
                await b.get_directory(
                    "/workspace/session/work/submission",
                    root / "unsubmitted_sources",
                    max_bytes=5 * 1024**3,
                )
            except Exception as e:
                report["partial_collection_error"] = type(e).__name__
        report["development_status"] = ("submitted" if report["status"]=="submitted" else "deadline_no_submission" if report["status"]=="deadline_no_submission" else "infrastructure_error" if report["status"]=="infrastructure_failure" else "no_submission")
        report["submission_accepted"] = report["status"]=="submitted"
        report["evaluation_status"] = "pending" if report["submission_accepted"] else "not_requested"
        report["failure_category"] = "deadline" if report["status"]=="deadline_no_submission" else "infrastructure" if report["status"]=="infrastructure_failure" else None
        report["development_seconds"] = None if started is None else ended - started
        report["cleanup_confirmed"] = await b.close()
        report["collection_cleanup_seconds"] = time.monotonic() - ended
        write(root / "report.json", report)
    print("ATTEMPT_RESULT", json.dumps(report), flush=True)
    return report


async def main(output,candidate=None,diagnostic_seconds=None,provider=None,model=None,effort=None):
    from caesrbench.tasks.c2_common.provider import resolve_launch_settings
    settings=resolve_launch_settings(diagnostic_seconds,provider,model,effort)
    provider,model,effort=(settings[k] for k in ('provider','model','effort'))
    output = Path(output)
    if candidate is None:
        raise ValueError('Live model launch requires an explicit qualified --candidate')
    if candidate is None:
        public=PUBLIC;binding=POINTER
        manifest=json.loads((ROOT / POINTER['manifest']).read_text())
    else:
        from caesrbench.tasks.d5_common.current import require_session
        selected=require_session('D5.2',candidate,diagnostic_seconds);public=Path(selected['public'])
        binding=dict(public_package=str(public),candidate=str(candidate),metric_version=selected['contract']['metric']['metric_version'])
        manifest=json.loads((Path(candidate)/'public_manifest.json').read_text())
    if not all(hashlib.sha256((public / p).read_bytes()).hexdigest()==h for p,h in manifest.items()):
        raise ValueError('Public package changed')
    write(output / 'public_binding.json',binding)
    write(
        output / "runner_manifest.json",
        {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(__file__).parent.glob("*.py")
        },
    )
    # Sequential independent attempts receive no private scoring feedback.
    rows = []
    # One roster entry owns one fixed 6000-second session. Repeats are explicit external runs.
    for i in range(1, 2):
        r = await attempt(i, output, public,diagnostic_seconds or ACTIVE_SECONDS,provider,model,effort)
        rows.append(r)
        write(output / "attempt_results.json", rows)
        if not r["cleanup_confirmed"] or r["status"] == "infrastructure_failure":
            break
    write(
        output / "development_completion.json",
        dict(
            attempts=rows,
            policy="time_only",
            active_seconds_per_attempt=diagnostic_seconds or ACTIVE_SECONDS,
            diagnostic_only=diagnostic_seconds is not None,
            all_cleaned=all(r["cleanup_confirmed"] for r in rows),
        ),
    )
