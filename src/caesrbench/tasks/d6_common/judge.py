"""Bounded trusted scorer subprocess with explicit failure categories."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from .budget import SCORING_SECONDS
from .errors import InfrastructureError, InvalidPrediction, reference_json


def run_judge(module, function, arguments, *, read_json=False, seconds=SCORING_SECONDS, keyword_arguments=None):
    env=dict(os.environ)
    src=str(Path(__file__).resolve().parents[3])
    env['PYTHONPATH']=src+os.pathsep+env.get('PYTHONPATH','')
    command=[sys.executable,'-m','caesrbench.tasks.d6_common.judge',
             '--module',str(Path(module).resolve()),'--function',function,
             '--arguments',json.dumps([str(x) for x in arguments]),
             '--keyword-arguments',json.dumps(keyword_arguments or {})]
    if read_json:command.append('--read-json')
    try:
        result=subprocess.run(command,capture_output=True,text=True,env=env,timeout=seconds,check=True)
        envelope=json.loads(result.stdout)
    except (subprocess.SubprocessError,ValueError,OSError) as exc:
        raise InfrastructureError('Independent scorer failed or timed out') from exc
    if envelope.get('error')=='candidate':raise InvalidPrediction(envelope['message'])
    if envelope.get('error'):raise InfrastructureError(envelope['message'])
    return envelope['result']


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--module',required=True);parser.add_argument('--function',required=True)
    parser.add_argument('--arguments',required=True);parser.add_argument('--read-json',action='store_true')
    parser.add_argument('--keyword-arguments',default='{}')
    args=parser.parse_args()
    try:
        sys.path.insert(0,str(Path(args.module).parent))
        spec=importlib.util.spec_from_file_location('d6_scoring_worker',args.module)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        values=json.loads(args.arguments)
        if args.read_json:
            # The first trajectory is trusted; prediction parse errors belong to the candidate.
            reference=reference_json(values[0])
            try:prediction=json.loads(Path(values[1]).read_text())
            except (ValueError,OSError) as exc:raise InvalidPrediction('Cannot read prediction JSON') from exc
            values=[reference,prediction]
        envelope={'result':getattr(module,args.function)(*values,**json.loads(args.keyword_arguments))}
        json.dumps(envelope,allow_nan=False)
    except InvalidPrediction as exc:envelope={'error':'candidate','message':str(exc)}
    except Exception as exc:envelope={'error':'infrastructure','message':type(exc).__name__+': '+str(exc)}
    print(json.dumps(envelope,allow_nan=False))


if __name__=='__main__':main()
