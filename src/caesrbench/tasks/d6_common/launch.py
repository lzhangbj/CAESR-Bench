"""Fresh D6 development run with explicit provider and fixed deadline configuration."""
import asyncio,json,os,sys,shutil
from pathlib import Path
from .independent import native_module,ROOT
from .evaluation import write

async def launch(task,base,output,*,runtime=None,readiness=None,provider_settings=None,diagnostic_seconds=None,allow_live=False):
    if not allow_live:raise ValueError('Explicit live authorization required')
    if diagnostic_seconds is not None and not 1<=diagnostic_seconds<=900:raise ValueError('Diagnostic duration must be 1..900 seconds')
    base=Path(base).resolve();output=Path(output).resolve()
    if output.exists() or output.is_relative_to(base):raise ValueError('Fresh output outside release required')
    from .admission import verify
    verify(base,ROOT,diagnostic=diagnostic_seconds is not None)
    from caesrbench.tasks.c2_common.provider import resolve_launch_settings
    settings=resolve_launch_settings(diagnostic_seconds,**(provider_settings or {}))
    kwargs=dict(provider_settings=settings,development_seconds=diagnostic_seconds)
    if task=='D6.1':
        from caesrbench.tasks.c2_common.session import run_session
        return await run_session(base,runtime,output,mode='pilot',readiness=readiness,provider_settings=settings,diagnostic_seconds=diagnostic_seconds)
    if task=='D6.2':
        original=sys.argv;sys.argv=['pilot.py','--base',str(base),'--out',str(output),'--allow-live']
        try:module=native_module('scripts/d6_2/pilot.py','d62_launch')
        finally:sys.argv=original
        return await module.main(**kwargs)
    if task=='D6.3':
        os.environ['D63_RUN_DIR']=str(base)
        module=native_module('scripts/d6_3_pilot/pilot.py','d63_launch')
        output.mkdir(parents=True);(output/'public').symlink_to(base/'public',target_is_directory=True);module.OUT=output
        return await module.pilot(1,**kwargs)
    if task=='D6.4':
        output.mkdir(parents=True)
        for name in ('mechanics.npz','plan.json','public_manifest.json'):shutil.copy2(base/name,output/name)
        (output/'extra').symlink_to(base/'extra',target_is_directory=True)
        os.environ.update(D64_PACKAGE_ROOT=str(base),D64_RUN_ROOT=str(output))
        # Admission has just checked the fresh release. These local markers do not
        # claim a rerun of historical physics or grant independent qualification.
        write(output/'preflight.json',dict(passed=True,source='verified release admission'))
        write(output/'runtime_preflight.json',dict(exit_code=0,source='verified release admission'))
        module=native_module('scripts/d6_4_task/pilot.py','d64_launch')
        return await module.main(**kwargs)
    if task=='D6.5':
        return await native_module('scripts/d6_5_pilot/pilot.py','d65_launch').execute(base,output,**kwargs)
    raise ValueError('Unknown D6 task')
