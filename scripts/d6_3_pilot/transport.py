"""Isolated CPU trial runtime: public package + own work, no repository or network."""
import os,subprocess,signal,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
RUNTIME=ROOT/'artifacts/d4_3/current/runtime';EXTRA=ROOT/'artifacts/d6_3/current/runtime_extra';BLENDER=ROOT/'.cache/c05v-blender-final/rootfs/opt/blender'
def command(work,public,argv,readonly=False,extra_mounts=()):
 (Path(work)/'.tmp').mkdir(parents=True,exist_ok=True)
 cmd=['bwrap','--ro-bind',str(RUNTIME),'/', '--dev','/dev','--bind',str(Path(work)/'.tmp'),'/tmp','--unshare-all','--die-with-parent','--new-session','--clearenv',
 '--tmpfs','/opt','--ro-bind',str(RUNTIME/'opt/lib'),'/opt/lib','--ro-bind',str(RUNTIME/'opt/python'),'/opt/python','--ro-bind',str(EXTRA),'/opt/share','--ro-bind',str(BLENDER),'/opt/blender','--ro-bind',str(BLENDER.parents[1]/'lib/x86_64-linux-gnu'),'/opt/blender-system-libs',
 '--ro-bind',str(public),'/public','--ro-bind' if readonly else '--bind',str(work),'/work',
 '--setenv','PATH','/public:/usr/bin:/bin','--setenv','LD_LIBRARY_PATH','/opt/blender/lib:/opt/blender-system-libs:/opt/lib:/opt/share/lib','--setenv','PYTHONPATH','/public:/opt/share','--setenv','NUMBA_CACHE_DIR','/work/.numba','--setenv','OPENBLAS_NUM_THREADS','1','--setenv','OMP_NUM_THREADS','1','--chdir','/work']
 for source,target in extra_mounts:cmd+=['--ro-bind',str(source),target]
 cpus=sorted(os.sched_getaffinity(0));offset=16 if 'trial_2' in str(work) else 0
 return ['taskset','-c',','.join(map(str,cpus[offset:offset+16]))]+cmd+['--',*argv]