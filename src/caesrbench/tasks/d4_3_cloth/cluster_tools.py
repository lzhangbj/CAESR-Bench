"""D4.3 async tools: computation stays in the allocated cluster pod."""
import asyncio
import json
import math
from pathlib import Path, PurePosixPath
import tempfile
import time

from caesrbench.agents.common_tools import FILE_TOOL, compile_action
from caesrbench.perception.png import MAX_IMAGE_BASE64
from caesrbench.runtime.kubernetes_backend import BackendError
from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES

TRUSTED_ROOT='/workspace/session/d43-trusted'
WORK_ROOT='/workspace/session/work'
# A controller-selected path only. Never follow guest-controlled directory links.
READ_FILE = r'''
import os,stat,sys
root,relative,limit=sys.argv[1],sys.argv[2],int(sys.argv[3])
parts=relative.split('/')
assert parts and all(p not in ('','.','..') for p in parts)
fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
try:
 for part in parts[:-1]:
  child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=child
 leaf=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
 try:
  info=os.fstat(leaf)
  assert stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size<=limit
  data=os.read(leaf,limit+1);assert len(data)<=limit
  sys.stdout.buffer.write(data)
 finally:os.close(leaf)
finally:os.close(fd)
'''


class DevelopmentResourceLimit(RuntimeError):
    """A genuine terminal candidate resource violation, not infrastructure."""
    def __init__(self, result):
        self.result = result
        super().__init__(result.get('resource_failure', 'resource_limit'))


class ClusterDevelopmentTools:
    def __init__(self,backend,public,output,*,deadline,
                 rollout_script='/stage/runtime/cluster_rollout.py',
                 preview_script=TRUSTED_ROOT+'/cluster_preview.py',
                 blender=TRUSTED_ROOT+'/render-root/opt/blender/blender',
                 render_script=TRUSTED_ROOT+'/render_blender.py'):
        if not math.isfinite(deadline):raise ValueError('Finite development deadline required')
        self.backend=backend;self.public=Path(public);self.output=Path(output)
        self.output.mkdir(parents=True,exist_ok=True)
        self.deadline=deadline;self.sequence=0;self.tests={};self.frozen=False
        self.rollout_script=rollout_script;self.preview_script=preview_script
        self.blender=blender;self.render_script=render_script
        self._lock=asyncio.Lock()

    def remaining(self):
        from caesrbench.tasks.c2_common.lifecycle import remaining_seconds
        return remaining_seconds(self.deadline,now=time.monotonic())

    async def guest(self,argv,seconds=None):
        if self.frozen:raise ValueError('Submission already frozen')
        budget=self.remaining() if seconds is None else min(seconds,self.remaining())
        if budget<=0:raise TimeoutError('Development deadline reached')
        if self.backend.closed or not self.backend.clean:
            raise BackendError('Development sandbox unavailable')
        result=await self.backend.execute(argv,budget)
        if result.get('status') == 'resource_limit' or result.get('resource_failure'):
            raise DevelopmentResourceLimit(result)
        if result.get('cleanup_confirmed') is not True:
            self.backend.clean=False
            raise BackendError('Guest command cleanup was not confirmed')
        return result

    async def read_feedback(self,path,limit=2*1024**2):
        p=PurePosixPath(path)
        if not p.is_absolute() or '..' in p.parts or not p.is_relative_to('/work/feedback'):
            raise ValueError('Trusted transfer requires a feedback path')
        relative=p.relative_to('/work').as_posix()
        raw=await self.backend._exec(['/usr/bin/python3','-c',READ_FILE,WORK_ROOT,relative,str(limit)],
                                     timeout=max(.1,min(30,self.remaining())),output_limit=limit)
        return raw

    async def public_check(self,level="package"):
        if self.frozen:raise ValueError('Submission already frozen')
        from .session import validate_submission
        with tempfile.TemporaryDirectory(prefix='d43-cluster-check-',dir=self.output) as temp:
            path=Path(temp)/'submission'
            await self.backend.get_directory(WORK_ROOT+'/submission',path,max_bytes=MAX_SUBMISSION_BYTES,submission=True)
            receipt=validate_submission(path)
        return dict(valid=True,files=len(receipt['files']),correctness_evaluated=False,requested_level=level,interface_checked=False,
                    checked=['package integrity','total bytes','batch entrypoint declaration'],
                    not_checked=['execution','output validity','hidden accuracy'])

    async def freeze(self,destination):
        """Transfer/validate inert files only; never import or execute them here."""
        async with self._lock:
            if self.frozen:raise ValueError('Submission already frozen')
            if self.remaining()<=0:raise TimeoutError('Development deadline reached')
            from .session import validate_submission
            destination=Path(destination)
            if destination.exists():raise ValueError('Submission destination already exists')
            destination.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='d43-freeze-',dir=destination.parent) as temp:
                candidate=Path(temp)/'submission'
                await self.backend.get_directory(WORK_ROOT+'/submission',candidate,max_bytes=MAX_SUBMISSION_BYTES,submission=True)
                receipt=validate_submission(candidate)
                from caesrbench.tasks.c2_common.lifecycle import accept_staged
                accept_staged(candidate,destination,receipt,deadline=self.deadline)
            self.frozen=True
            self.backend._artifact_frozen=True
            return receipt

    def demo(self,name):
        if not isinstance(name,str) or name in ('.','..') or '/' in name or '\\' in name:
            raise ValueError('Invalid demonstration ID')
        path=self.public/'demos'/name
        if not path.is_dir() or path.is_symlink():raise ValueError('Unknown public demonstration')
        return name

    async def public_test(self,demo,timeout_seconds=None):
        demo=self.demo(demo)
        directory=f'/work/feedback/public-test-{self.sequence:05d}'
        output=directory+'/prediction.npz'
        # The current cloth ABI is one batch NPZ, not the historical rigid-body
        # JSONL rollout helper. Execute the same entrypoint/cwd as private cases.
        script=("import os,pathlib,subprocess,sys;"
                "pathlib.Path(sys.argv[2]).parent.mkdir(parents=True,exist_ok=True);"
                "os.chdir('/work/submission');"
                "subprocess.run([sys.executable,'/work/submission/main.py','--input',sys.argv[1],'--output',sys.argv[2]],check=True);"
                "subprocess.run([sys.executable,'/public/c2_tools.py','output-check',sys.argv[2],'--input',sys.argv[1]],check=True)")
        result=await self.guest(['python3','-c',script,
            '/public/demos/'+demo+'/input.npz',output],self.remaining() if timeout_seconds is None else min(timeout_seconds,self.remaining()))
        if result.get('exit_code')!=0 or result.get('error'):
            self.tests.pop(demo,None)
            return dict(demo=demo,contract_passed=False,error=result.get('error') or result.get('stderr') or 'Public command failed',hidden_feedback=False,execution=result)
        value=dict(demo=demo,contract_passed=True,
            exported_frames=201,expected_frames=201,hidden_feedback=False,
            checked=['public batch execution','output schema','clock','finiteness','world guard'],
            not_checked=['hidden accuracy'],execution=result,predicted_states=output,
            note='Public interface diagnostics only; no reference states or correctness score.')
        self.tests[demo]=dict(directory=directory,frames=201,output=output)
        return value

    async def inspect_image(self,request):
        # Pillow decoding executes within the guest resource budget. Transport
        # only the resulting bounded PNG envelope through the trusted channel.
        path=f'/work/feedback/inspection-{self.sequence:05d}.json'
        code=('import io,contextlib,pathlib,sys\n'
              'sys.argv=["file-tool",'+repr(json.dumps(request))+']\n'
              'out=io.StringIO()\nwith contextlib.redirect_stdout(out):\n exec('+repr(FILE_TOOL)+', {"__name__":"__main__"})\n'
              'p=pathlib.Path('+repr(path)+');p.parent.mkdir(parents=True,exist_ok=True);p.write_text(out.getvalue())\n'
              'print("inspection written")')
        result=await self.guest(['python3','-c',code])
        if result.get('exit_code')!=0 or result.get('error'):return result
        data=await self.read_feedback(path,MAX_IMAGE_BASE64+65536)
        value=json.loads(data)
        if not isinstance(value,dict) or value.get('mime_type')!='image/png' or not isinstance(value.get('data'),str) or len(value['data'])>MAX_IMAGE_BASE64:
            raise ValueError('Invalid inspection envelope')
        return dict(exit_code=0,stdout=json.dumps(value),stderr='')

    async def trusted_media(self,operation,**kwargs):
        seconds=self.remaining()
        if seconds<=0:raise TimeoutError('Development deadline reached')
        destination=f'/work/feedback/media-{self.sequence:05d}'
        job=dict(operation=operation,public=self.backend.rootfs_path+'/public',work=WORK_ROOT,
                 destination=destination,blender=self.blender,render_script=self.render_script,
                 seconds=max(.1,seconds-2),**kwargs)
        media=getattr(self.backend,'d43_media',{})
        job['ffmpeg']=media.get('ffmpeg','ffmpeg')
        job['library_path']=media.get('library_path',TRUSTED_ROOT+'/render-root/usr/lib/x86_64-linux-gnu')
        root=self.backend.rootfs_path
        argv=['/usr/bin/env','PYTHONHOME='+root+'/opt/python','LD_LIBRARY_PATH='+root+'/opt/lib',
              root+'/opt/python/bin/python',self.preview_script,json.dumps(job)]
        # No candidate command can overlap the trusted, same-pod renderer.
        async with self.backend._lock:
            if self.backend.closed or not self.backend.clean:raise BackendError('Sandbox unavailable')
            try:raw=await self.backend._exec(argv,timeout=seconds+2,output_limit=65536)
            except BaseException:
                self.backend.clean=False
                raise
        value=json.loads(raw)
        if value.get('error'):raise ValueError(value['error'])
        return value

    async def preview(self,demo,options=None):
        demo=self.demo(demo)
        if demo not in self.tests:raise ValueError('Run a successful public test first')
        if options not in (None,{}):raise ValueError('Current cloth preview is a numeric output summary; no render options')
        return await self.guest(['python3','/public/c2_tools.py','preview',
            self.tests[demo]['output'],'--output',self.tests[demo]['directory']+'/preview.json'])

    async def video_frame(self,path,frame):
        p=PurePosixPath(path)
        if '..' in p.parts or not p.is_relative_to('/public/demos') or p.suffix!='.mp4' or type(frame) is not int or not 0<=frame<10000:
            raise ValueError('A public demonstration MP4 and bounded frame are required')
        self.demo(p.relative_to('/public/demos').parts[0])
        return await self.trusted_media('frame',video=path,frame=frame)

    async def execute(self,action):
        async with self._lock:
            self.sequence+=1;started=time.monotonic()
            try:
                if self.frozen:raise ValueError('Submission already frozen')
                if self.backend.closed or not self.backend.clean:raise BackendError('Development sandbox unavailable')
                if self.remaining()<=0:raise TimeoutError('Development deadline reached')
                if action.get('type')=='checkpoint':value=await self.public_check(action.get('check_level','package'))
                elif action.get('type')=='exec':
                    argv=action['argv'];compile_action('terminal',{'argv':argv})
                    timeout=action.get('timeout_seconds')
                    if timeout is not None and (type(timeout) not in (int,float) or not math.isfinite(timeout) or timeout<=0):raise ValueError('Positive finite timeout_seconds required')
                    if len(argv)==4 and argv[:3]==['python3','-c',FILE_TOOL]:
                        request=json.loads(argv[3]);kind=request.pop('kind')
                        compiled=compile_action(kind,request)
                        if kind=='inspect_image':
                            return self.record(action,await self.inspect_image({'kind':kind,**request}),started)
                        return self.record(action,await self.guest(compiled['argv'],timeout),started)
                    if argv[0] in ('c2-public-test','d43-public-test','run_demo') and len(argv)==2:value=await self.public_test(argv[1],timeout)
                    elif argv[0]=='d43-preview' and len(argv) in (2,3):value=await self.preview(argv[1],json.loads(argv[2]) if len(argv)==3 else None)
                    elif argv[0]=='d43-video-frame' and len(argv)==3:value=await self.video_frame(argv[1],int(argv[2]))
                    else:return self.record(action,await self.guest(argv,timeout),started)
                else:raise ValueError('Unsupported development action')
                result=dict(exit_code=0,stdout=json.dumps(value,allow_nan=False),stderr='')
            except DevelopmentResourceLimit as exc:
                self.record(action,dict(exc.result,terminal=True),started)
                raise
            except BackendError as exc:
                self.record(action,dict(exit_code=1,stdout='',stderr=str(exc),
                    infrastructure_failure=True,terminal=True),started)
                raise
            except (ValueError,KeyError,TypeError,OSError,RuntimeError,TimeoutError) as exc:
                result=dict(exit_code=1,stdout='',stderr=f'{type(exc).__name__}: {exc}')
                if self.backend.closed or not self.backend.clean:
                    self.record(action,dict(result,infrastructure_failure=True,terminal=True),started)
                    raise BackendError('Development sandbox lost; session cannot continue') from exc
            return self.record(action,result,started)

    def record(self,action,result,started):
        result=dict(result,runtime_seconds=time.monotonic()-started)
        (self.output/f'action-{self.sequence:05d}.json').write_text(json.dumps(dict(action=action,result=result),indent=2)+'\n')
        return result


async def prepare_preview(backend,*,archive=None):
    """Provision pinned rendering-only tools outside the candidate rootfs.

    This is trusted setup, before the active clock. All rendering subsequently
    occurs in this same pod; no controller-side Blender execution is used.
    """
    import hashlib
    import os
    import re
    import shutil
    import subprocess
    from caesrbench.runtime.probes import blender_runtime
    from .cluster_preview import BLENDER_VERSION_LINES
    if getattr(backend,'_agent_started',False):raise ValueError('Renderer provisioning must precede development')
    source=Path(__file__).resolve();repo=source.parents[4]
    root=TRUSTED_ROOT+'/render-root'
    receipts={}
    for local,name in ((source.with_name('cluster_preview.py'),'cluster_preview.py'),
                       (repo/'scripts/d4_3/render_blender.py','render_blender.py'),
                       (Path(blender_runtime.__file__),'blender_runtime.py')):
        receipts[name]=await backend.put_file(local,TRUSTED_ROOT+'/'+name,max_bytes=1024**2)
    candidate=Path(archive) if archive is not None else repo/'.cache/c05v-blender/blender.tar.xz'
    archive_remote=None
    if candidate.is_file():
        h=hashlib.sha256()
        with candidate.open('rb') as stream:
            while block:=stream.read(8*1024**2):h.update(block)
        if h.hexdigest()!=blender_runtime.ARCHIVE_SHA256:raise ValueError('Pinned Blender archive mismatch')
        archive_remote=TRUSTED_ROOT+'/blender.tar.xz'
        receipts['archive']=await backend.put_file(candidate,archive_remote,max_bytes=500*1024**2)
    elif archive is not None:raise ValueError('Requested Blender archive is missing')
    install=('import sys,json,pathlib;sys.path.insert(0,'+repr(TRUSTED_ROOT)+');import blender_runtime;'
             'r=blender_runtime.install('+repr(TRUSTED_ROOT)+','+repr(root)+',archive_path='+repr(archive_remote)+');'
             +( 'pathlib.Path('+repr(archive_remote)+').unlink();' if archive_remote else '')+
             'print(json.dumps(r))')
    receipts['blender']=json.loads(await backend._exec(['/usr/bin/python3','-c',install],timeout=1200))
    ffmpeg=json.loads(await backend._exec(['/usr/bin/python3','-c',
        'import shutil,json;print(json.dumps(shutil.which("ffmpeg")))']))
    ffmpeg_libraries=''
    if ffmpeg is None:
        binary=shutil.which('ffmpeg')
        if not binary:raise RuntimeError('No trusted ffmpeg source is available')
        # Copy one bounded, hash-recorded generic media binary and its ldd
        # closure; none of these files enters the candidate rootfs.
        linked=subprocess.run(['ldd',binary],capture_output=True,text=True,check=True,
                              env={'PATH':'/usr/bin:/bin','LANG':'C'},timeout=30).stdout
        if 'not found' in linked:raise RuntimeError('Incomplete trusted ffmpeg dependencies')
        with tempfile.TemporaryDirectory(prefix='d43-ffmpeg-') as temp:
            tree=Path(temp);(tree/'bin').mkdir();(tree/'lib').mkdir()
            shutil.copy2(binary,tree/'bin/ffmpeg')
            for item in sorted(set(re.findall(r'(?:=>\s+)?(/[^\s()]+)',linked))):
                p=Path(item).resolve();shutil.copy2(p,tree/'lib'/Path(item).name)
            receipts['ffmpeg_bundle']=await backend.put_directory(tree,TRUSTED_ROOT+'/ffmpeg',max_bytes=256*1024**2)
        ffmpeg=TRUSTED_ROOT+'/ffmpeg/bin/ffmpeg';ffmpeg_libraries=TRUSTED_ROOT+'/ffmpeg/lib:'
    libraries=ffmpeg_libraries+root+'/usr/lib/x86_64-linux-gnu:'+root+'/lib/x86_64-linux-gnu'
    # Confirm the real external binaries now, before charging agent time.
    verify=('import json,os,subprocess;env=os.environ.copy();env["LD_LIBRARY_PATH"]='+repr(libraries)+';'
            'b=subprocess.check_output(['+repr(root+'/opt/blender/blender')+',"--version"],env=env,text=True).splitlines()[0];'
            'assert b in '+repr(BLENDER_VERSION_LINES)+',b;'
            'f=subprocess.check_output(['+repr(ffmpeg)+',"-version"],env=env,text=True).splitlines()[0];'
            'print(json.dumps({"blender":b,"ffmpeg":f}))')
    receipts['versions']=json.loads(await backend._exec(['/usr/bin/python3','-c',verify],timeout=60))
    receipts.update(blender_path=root+'/opt/blender/blender',ffmpeg=ffmpeg,library_path=libraries,
                    candidate_access=False,rendering_location='same allocated pod outside candidate rootfs')
    backend.d43_media=receipts
    return receipts
