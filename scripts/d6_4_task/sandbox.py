"""Bounded local diagnostic sandbox, public files only; no host/network mounts."""
from common import *
import os,subprocess,signal
from caesrbench.tasks.d6_common.lifecycle import cleanup_process_group
def command(work,public,argv,extra_mounts=()):
 work=Path(work);(work/'.tmp').mkdir(parents=True,exist_ok=True)
 cmd=['bwrap','--ro-bind',str(RUNTIME),'/', '--dev','/dev','--bind',str(work/'.tmp'),'/tmp','--unshare-all','--die-with-parent','--new-session','--clearenv','--ro-bind',str(OUT/'extra'),'/opt/share','--ro-bind',str(public),'/public','--bind',str(work),'/work','--setenv','PATH','/public:/usr/bin:/bin','--setenv','LD_LIBRARY_PATH','/opt/lib:/opt/share/lib','--setenv','PYTHONPATH','/public:/opt/share','--setenv','OPENBLAS_NUM_THREADS','1','--setenv','OMP_NUM_THREADS','1','--chdir','/work']
 for source,target in extra_mounts:cmd+=['--ro-bind',str(source),target]
 cpus=sorted(os.sched_getaffinity(0))[:8]
 return ['taskset','-c',','.join(map(str,cpus))]+cmd+['--',*argv]
def run(work,public,argv,seconds=120,extra_mounts=()):
 if argv and argv[0]=='c2-public-test':argv=['python3','/public/c2_tools.py','run-demo',*argv[1:]]
 env=dict(os.environ);env.pop('LD_PRELOAD',None)
 p=subprocess.Popen(command(work,public,argv,extra_mounts),stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,env=env)
 timed_out=False
 try:a,b=p.communicate(timeout=seconds)
 except subprocess.TimeoutExpired:
  timed_out=True;cleanup_process_group(p);a,b=p.communicate()
 cleanup=cleanup_process_group(p)
 return dict(exit_code=124 if timed_out else p.returncode,stdout=a.decode(errors='replace'),stderr=b.decode(errors='replace'),timeout=timed_out,cleanup_confirmed=cleanup)
