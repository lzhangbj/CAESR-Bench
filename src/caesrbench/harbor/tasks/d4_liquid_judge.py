"""Independent trusted D4.4 judge over the previously bound pure scorer.

Inputs must be staged by the trusted controller from verified handoffs. The
submission program is never loaded here; the shared stage owns the deadline.
"""
import argparse
import json
from pathlib import Path

from caesrbench.harbor.tasks.d4 import binding_from_dict
from caesrbench.harbor.tasks.d4_liquid import LiquidScorer


def judge(source_root, source_binding, references, captures, job):
    scorer = LiquidScorer(binding_from_dict(json.loads(Path(source_binding).read_text())), Path(source_root))
    names = job['names']
    if (not names or len(set(names)) != len(names) or not set(names) <= set(scorer.corpus['cases'])
            or not isinstance(job['failures'], dict) or not set(job['failures']) <= set(names)):
        raise ValueError('Invalid trusted liquid case/failure selection')
    # Missing captures already become original InvalidOutput. A confirmed failed
    # execution must also be zero even if it happened to leave plausible files.
    refs = {n: Path(references) / n for n in scorer.corpus['cases']}
    for n in names:
        scorer._validate_reference(refs[n])
    original_score = scorer.score
    def score(output, reference):
        if Path(reference).name in job['failures']:
            return dict(valid=False, **scorer._invalid(20, scorer.tail_fraction),
                        failure_kind='submission_invalid', error='execution_failure')
        return original_score(output, reference)
    scorer.score = score
    return scorer.score_cases({n: Path(captures) / n for n in names}, refs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source-root', 'source-binding', 'references', 'captures', 'job', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    report = judge(args.source_root, args.source_binding, args.references, args.captures,
                   json.loads(args.job.read_text()))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
