"""D1 stage wrapper consuming only controller-generated, admission-bound context.

Normal execution delegates unchanged to d1_entry. A failed build for D1.1/2/4
has no capture: its trusted judge translates that fact without running a scorer.
No candidate status is inferred from an arbitrary process failure or guest JSON.
"""
import argparse
import json
from pathlib import Path
import runpy
import sys

CONTEXT = '/stage/runtime/d1-context.json'
ENTRY = '/stage/runtime/d1_entry.py'


def candidate_report(task_id, stage_id, context):
    if (context.get('schema') != 'd1-stage-context-v1' or context.get('task_id') != task_id
            or context.get('stage_id') != stage_id):
        raise ValueError('D1 trusted stage context identity mismatch')
    statuses = context.get('predecessor_statuses')
    if not isinstance(statuses, dict) or any(v not in ('completed', 'candidate_failed') for v in statuses.values()):
        raise ValueError('Uncertain/infrastructure status cannot become a candidate result')
    if task_id in ('D1.1', 'D1.2', 'D1.4') and stage_id == 'judge_score':
        if set(statuses) != {'build'}:
            raise ValueError('Trusted build status is required')
        if statuses['build'] == 'candidate_failed':
            return dict(task_id=task_id, status='invalid_submission', primary_score=None,
                error='accepted build failed before producing a usable capture',
                failure_origin='authenticated_build_receipt', scientific_admission=False,
                official_run=False, benchmark_eligible=False)
    if any(v != 'completed' for v in statuses.values()):
        raise ValueError('D1 native terminal candidate outcome requires a shared short-circuit')
    return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task',required=True)
    parser.add_argument('--stage',required=True)
    parser.add_argument('--accepted-body-sha256')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    context=json.loads(Path(CONTEXT).read_bytes())
    report=candidate_report(args.task,args.stage,context)
    if report is not None:
        output=Path('/work/results');output.mkdir(parents=True,exist_ok=True)
        (output/'report.json').write_text(json.dumps(report,allow_nan=False)+'\n')
        return
    runpy.run_path(ENTRY,run_name='__main__')


if __name__=='__main__': main()
