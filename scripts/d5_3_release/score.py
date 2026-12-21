"""Maintainer-only score command; never executes submission code."""
import argparse,json,numpy as np
from metric.scoring import score_trajectory, MetricConfig
from metric.output_io import load_observables
p=argparse.ArgumentParser();p.add_argument('--metric-version');p.add_argument('--prediction',required=True);p.add_argument('--case',required=True);p.add_argument('--output',required=True);a=p.parse_args()
from pathlib import Path
case=Path(a.case)
config=Path(__file__).with_name('metric.json')
version=a.metric_version or (json.loads(config.read_text())['metric_version'] if config.exists() else 'd5.3-observable-v0.2')
reference=load_observables(case/'reference.npz')
try:prediction=load_observables(a.prediction)
except (ValueError,OSError):prediction={}
result=score_trajectory(prediction,reference,json.loads((case/'controls.json').read_text())['knots'],metric=MetricConfig(version=version))
Path(a.output).write_text(json.dumps(result,indent=2)+'\n')
