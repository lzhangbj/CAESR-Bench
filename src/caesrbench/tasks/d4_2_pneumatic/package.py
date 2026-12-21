"""Current pneumatic cluster candidate validation and clean candidate preparation."""
from pathlib import Path
import shutil

from caesrbench.tasks.c2_visual.contract import load_config
from caesrbench.tasks.d4_1_rigid_collision.package import digest, inventory, validate_receipt
from .contract import SPEC, read_json, validate_query

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CANDIDATE = ROOT / 'artifacts/d4_2_pneumatic/current'
DEFAULT_RUNTIME = ROOT / 'artifacts/d4_3/current/runtime'


def public_names(demo_cases=None):
    names = {'structure.json', 'topology.json', 'cameras.json', 'INPUT_CONTRACT.md',
             'TASK.md', 'evaluation_spec.json'}
    for name in (demo_cases or [f'demo_{i:02d}' for i in range(1, 5)]):
        names.update(f'demos/{name}/{f}' for f in
                     ('control.json', 'pressure.npz', 'top.mp4', 'side.mp4', 'oblique.mp4'))
    return names


def validate(candidate):
    """Validate current data/contracts; qualification is a separate source-bound check."""
    from .cluster_policy import POLICY, audit_public
    candidate = Path(candidate)
    config = load_config(candidate / 'task_config.json')
    if config['task_id'] != 'D4.2' or config.get('pilot_policy') != POLICY:
        raise ValueError('Expected the current pneumatic cluster candidate')
    manifest = validate_receipt(candidate / 'package')
    audit_public(candidate / 'package/public')
    if read_json(candidate / 'package/public/evaluation_spec.json') != SPEC:
        raise ValueError('Scoring contract differs from the frozen pneumatic thresholds')
    cases = candidate / 'package/private/cases'
    if {p.name for p in cases.iterdir()} != set(config['cases']):
        raise ValueError('Private case inventory differs from task_config')
    for case in config['cases']:
        validate_query(read_json(cases / case / 'query.json'))
    return manifest


def prepare(output, *, source=DEFAULT_CANDIDATE):
    """Create a new data-identical candidate with current stage code, without old receipts."""
    source, output = Path(source).resolve(), Path(output).resolve()
    validate(source)
    if read_json(source/'task_config.json').get('tail_metric',{}).get('metric_version')!='c2-observable-v1':
        raise ValueError('Use the versioned D4 maintenance migration for older metric candidates')
    if output.exists() or output.is_relative_to(source):
        raise ValueError('Use a new destination outside the source candidate')
    output.mkdir(parents=True)
    shutil.copytree(source / 'package', output / 'package')
    shutil.copy2(source / 'task_config.json', output / 'task_config.json')
    shutil.copytree(source / 'evidence', output / 'evidence')
    stage = output / 'stage_code'
    stage.mkdir()
    scripts = ROOT / 'scripts/d4_2_pneumatic/cluster'
    for name in ('rollout.py', 'public_test.py', 'score.py'):
        shutil.copy2(scripts / name, stage / name)
    for name in ('contract.py', 'evaluate.py', 'output_contract.py'):
        text = Path(__file__).with_name(name).read_text().replace('from .contract import', 'from contract import').replace('from .output_contract import', 'from output_contract import')
        (stage / name).write_text(text)
    from .contract import write_json
    config=read_json(output/'task_config.json')
    shutil.copy2(ROOT/'src/caesrbench/tasks/d4_common/tail_metrics.py',stage/'tail_metrics.py')
    shutil.copy2(ROOT/'src/caesrbench/tasks/d4_common/observable_metric.py',stage/'observable_metric.py')
    shutil.copy2(ROOT/'src/caesrbench/tasks/c2_common/metric.py',stage/'c2_metric.py')
    config['scoring_files']=list(dict.fromkeys(config['scoring_files']+['output_contract.py','tail_metrics.py','observable_metric.py','c2_metric.py']))
    write_json(output/'task_config.json',config)
    validate(output)
    return dict(task='D4.2', candidate=str(output), status='qualification_required',
                source_package_sha256=digest(source / 'package/manifest.json'),
                model_calls=0, historical_receipts_copied=False)
