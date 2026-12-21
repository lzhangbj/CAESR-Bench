"""Bounded isolated exploratory runtime; no public reference or cross-trial mount."""
from pathlib import Path
import importlib.util,os,subprocess,time,signal,tempfile,json,resource
import psutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from caesrbench.tasks.d6_common.evaluation import workspace_limit_reason
from caesrbench.tasks.d6_common.lifecycle import cleanup_process_group
from paths import ROOT,OUT
spec=importlib.util.spec_from_file_location('sandbox_transport',ROOT/'scripts/d6_3_pilot/transport.py');base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
command=base.command
LIMITS={'cpu_affinity_count':16,'aggregate_rss_bytes':16*1024**3,'workspace_bytes':8*1024**3,'process_count':128,'per_file_bytes':1024**3,'workspace_files':20000}
def limits():resource.setrlimit(resource.RLIMIT_FSIZE,(LIMITS['per_file_bytes'],LIMITS['per_file_bytes']))
def run(work,public,argv,seconds=60,extra_mounts=()):
 if argv and argv[0]=='c2-public-test':argv=['python3','/public/c2_tools.py','run-demo',*argv[1:]]
 env=dict(os.environ);env.pop('LD_PRELOAD',None);start=time.monotonic();peak=0;reason=None
 with tempfile.TemporaryFile() as stdout,tempfile.TemporaryFile() as stderr:
  proc=subprocess.Popen(command(work,public,argv,extra_mounts=extra_mounts),stdout=stdout,stderr=stderr,start_new_session=True,env=env)
  allowed=set(sorted(os.sched_getaffinity(0))[16:32] if 'trial_2' in str(work) else sorted(os.sched_getaffinity(0))[:16]);last_disk=start;children=[]
  while proc.poll() is None:
   if time.monotonic()-start>seconds:reason='timeout'
   try:
    children=psutil.Process(proc.pid).children(recursive=True);rss=0
    for p in children:
     try:
      rss+=p.memory_info().rss
      if not set(p.cpu_affinity())<=allowed:reason='CPU affinity boundary'
     except psutil.NoSuchProcess:pass
    peak=max(peak,rss)
    if rss>LIMITS['aggregate_rss_bytes']:reason='aggregate memory limit'
    if len(children)>LIMITS['process_count']:reason='process limit'
   except psutil.NoSuchProcess:pass
   if time.monotonic()-last_disk>1:
    reason=workspace_limit_reason(work) or reason
    last_disk=time.monotonic()
   if reason:
    for p in reversed(children):
     try:p.kill()
     except psutil.NoSuchProcess:pass
    try:os.killpg(proc.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    break
   time.sleep(.1)
  cleanup=cleanup_process_group(proc,children);reason=workspace_limit_reason(work) or reason;stdout.seek(0);stderr.seek(0)
  return dict(exit_code=(124 if reason=='timeout' else 125) if reason else proc.returncode,stdout=stdout.read().decode(errors='replace'),stderr=stderr.read().decode(errors='replace'),resource_limit=reason,peak_rss_bytes=peak,elapsed_seconds=time.monotonic()-start,cleanup_confirmed=cleanup)
