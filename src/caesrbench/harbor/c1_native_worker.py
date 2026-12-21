"""Standalone C1 readonly input extension; original worker execution is unchanged.

Installed only by the trusted runtime installer. This file imports no task code.
The wrapper re-enters itself for detached children and retains original gVisor,
nvproxy, cancellation, resource and command-state implementations.
"""
import importlib.util
import json
from pathlib import Path
import re

BASE=Path('/workspace/session')
SCHEMA='harbor-c1-workspace-inputs-v1'
NAMES={'stage','inputs','public'}


def stage_mounts(base=BASE):
    marker=base/'harbor-c1-inputs.json'
    if any(p.is_symlink() for p in (marker,*marker.parents)) or marker.stat().st_size>16384:
        raise ValueError('Untrusted C1 projection marker')
    value=json.loads(marker.read_text())
    if (set(value)!={'schema','state','trees'} or value['schema']!=SCHEMA or value['state']!='ready'
            or not isinstance(value['trees'],dict) or not value['trees'] or not set(value['trees'])<=NAMES):
        raise ValueError('C1 projection is not ready')
    root=base/'work/harbor-c1-inputs';mounts=[]
    for name,sha in value['trees'].items():
        if not isinstance(sha,str) or re.fullmatch('[0-9a-f]{64}',sha) is None:
            raise ValueError('C1 projection inventory missing')
        source=root/name
        if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):
            raise ValueError('Linked or missing C1 input tree')
        mounts.append(dict(destination='/'+name,type='bind',source=str(source),options=['rbind','ro','nosuid','nodev']))
    return [dict(destination='/work/harbor-c1-inputs',type='bind',source=str(root),
                 options=['rbind','ro','nosuid','nodev']),*mounts]


def main():
    spec=importlib.util.spec_from_file_location('c1_original_worker',BASE/'c1-session-worker.py')
    worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
    worker.__file__='/workspace/worker.py'
    worker.harbor_stage_mounts=stage_mounts
    worker.main()


if __name__=='__main__':main()
