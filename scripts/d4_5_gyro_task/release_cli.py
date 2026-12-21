"""Inspect/check the selected gyro candidate or evaluate an existing submission."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from caesrbench.tasks.d4_common.current import D4Task


def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['inspect','check','evaluate']);p.add_argument('--submission',type=Path);p.add_argument('--output',type=Path);a=p.parse_args()
 task=D4Task('D4.5')
 if a.action=='evaluate':
  if not a.submission or not a.output:p.error('evaluate requires --submission and --output')
  result=task.evaluate(a.submission,output=a.output)
 else:result=getattr(task,a.action)()
 print(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__':main()
