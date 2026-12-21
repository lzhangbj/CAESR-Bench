"""Learner entrypoint runner; validates output, never reads a reference trajectory.
The component support is the in-process library (sdk.SupportClient); --socket is accepted and ignored."""
import argparse,importlib.util,json,sys
from pathlib import Path
import numpy as np
try:from .sdk import SupportClient,load_task
except ImportError:from sdk import SupportClient,load_task
try:from .validation import validate
except ImportError:from validation import validate

def main():
    p=argparse.ArgumentParser();p.add_argument('--case',required=True);p.add_argument('--solution',required=True);p.add_argument('--socket',default=None,help='ignored: the component runs in-process');p.add_argument('--output',required=True);a=p.parse_args()
    spec=importlib.util.spec_from_file_location('agent_solution',a.solution);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    client=SupportClient(a.socket)
    try:output=mod.rollout(load_task(a.case),client)
    finally:client.close()
    arrays=validate(output)
    np.savez_compressed(a.output,**arrays)
if __name__=='__main__':main()
