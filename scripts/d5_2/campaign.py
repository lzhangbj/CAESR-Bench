"""Run 100-minute attempts, then independently score frozen submissions.

This command makes model calls and allocates GPUs. Use a new output directory;
completed evidence cannot be overwritten. Tokens and cost are telemetry only.
"""

# Keep direct CLI execution and package imports consistent.
if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[2] / "src")]

import argparse
import asyncio
from pathlib import Path

from scripts.d5_2.common import ACTIVE_SECONDS, MAX_ATTEMPTS, MODEL, read_json, write


async def main(output,candidate=None,diagnostic_seconds=None,provider=None,model=None,effort=None):
    from caesrbench.tasks.c2_common.provider import resolve_launch_settings
    settings=resolve_launch_settings(diagnostic_seconds,provider,model,effort)
    provider,model,effort=(settings[k] for k in ('provider','model','effort'))
    # Imports follow argument parsing so --help does not load cluster providers.
    from scripts.d5_2 import run
    from scripts.d5_2 import evaluate
    from scripts.d5_2.report import summary
    from scripts.d5_2.verify import verify_package

    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f"Use a new campaign directory: {output}")
    if candidate is None:
        raise ValueError('Live model launch requires an explicit qualified --candidate')
    if candidate is None:verify_package()
    else:
        from caesrbench.tasks.d5_common.current import require_session
        require_session("D5.2",candidate,diagnostic_seconds)
    output.mkdir(parents=True)
    write(
        output / "policy.json",
        dict(
            backend=provider,
            model=model,reasoning_effort=effort,
            active_seconds=diagnostic_seconds or ACTIVE_SECONDS,
            diagnostic_only=diagnostic_seconds is not None,
            max_attempts=1,
            token_limit=None,
            cost_limit=None,
            output_limit="CLI/model default",
            setup_and_scoring_counted=False,
        ),
    )
    await run.main(output,candidate,diagnostic_seconds,provider=provider,model=model,effort=effort)
    completion = read_json(output / "development_completion.json")
    if not completion["all_cleaned"] or any(
        row["status"] == "infrastructure_failure" for row in completion["attempts"]
    ):
        write(
            output / "campaign_status.json",
            dict(
                status="blocked", reason="development infrastructure or cleanup failure"
            ),
        )
        return
    if diagnostic_seconds is not None:
        write(output/'campaign_status.json',dict(status='diagnostic_complete',private_evaluation='not_requested',primary_score=None))
        return
    if candidate is not None:
        from caesrbench.tasks.d5_common.current import D5Task
        results=[]
        for row in completion['attempts']:
            if row['status']=='submitted':
                index=row['attempt']
                try:
                    result=await asyncio.to_thread(D5Task('D5.2',candidate).evaluate,
                        output/'runs'/str(index)/'submission',output=output/'unified_evaluation'/str(index))
                except BaseException:
                    write(output/'campaign_status.json',dict(status='evaluation_failed',development_status='submitted',submission_accepted=True,evaluation_status='failed',failure_category='infrastructure',cleanup_confirmed=completion['all_cleaned']))
                    raise
                results.append(dict(attempt=index,result=result))
        write(output/'unified_results.json',results)
        accepted=bool(results)
        complete=accepted and all(r['result'].get('complete_corpus') is True for r in results)
        write(output/'campaign_status.json',dict(status='evaluated' if complete else 'evaluation_incomplete' if accepted else 'no_submission',development_status='submitted' if accepted else completion['attempts'][-1]['status'],submission_accepted=accepted,evaluation_status='complete' if complete else 'incomplete' if accepted else 'not_requested',cleanup_confirmed=completion['all_cleaned'],failure_category=None if complete else 'deadline' if not accepted and completion['attempts'][-1]['status']=='deadline_no_submission' else 'candidate',metric_version='c2-observable-v1:D5.2'))
        return
    await evaluate.main(output)
    evaluation = read_json(output / "evaluation_completion.json")
    blocked = not evaluation["all_cleaned"] or any(
        row.get("failure") == "infrastructure_failure" for row in evaluation["results"]
    )
    write(
        output / "campaign_status.json",
        dict(status="blocked" if blocked else "completed"),
    )
    write(output / "summary.json", summary(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--candidate",type=Path)
    parser.add_argument("--diagnostic-seconds",type=int)
    parser.add_argument('--provider');parser.add_argument('--model');parser.add_argument('--effort')
    args=parser.parse_args()
    if args.diagnostic_seconds and args.candidate is None:parser.error("diagnostic requires --candidate")
    asyncio.run(main(args.output,args.candidate,args.diagnostic_seconds,args.provider,args.model,args.effort))
