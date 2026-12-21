"""Standalone trusted same-pod media helper. Never executes submitted code.

Provision beside the exact 4.5.3 Blender renderer, outside the guest filesystem.
Only numeric vertex arrays and supplied public videos cross this boundary.
"""
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import zipfile


def safe_read(root,relative,limit):
    parts=PurePosixPath(relative).parts
    if not parts or PurePosixPath(relative).is_absolute() or any(p in ('.','..') for p in parts):raise ValueError('Unsafe relative data path')
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=child
        leaf=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            info=os.fstat(leaf)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>limit:raise ValueError('Invalid data file')
            with os.fdopen(leaf,'rb',closefd=False) as stream:data=stream.read(limit+1)
            if len(data)>limit:raise ValueError('Data byte limit')
            return data
        finally:os.close(leaf)
    finally:os.close(fd)


def publish(root,relative,source):
    """Create only new regular files through no-follow directory descriptors."""
    parts=PurePosixPath(relative).parts
    if not parts or PurePosixPath(relative).is_absolute() or '..' in parts:raise ValueError('Unsafe media destination')
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            try:os.mkdir(part,dir_fd=fd)
            except FileExistsError:pass
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=child
        leaf=os.open(parts[-1],os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644,dir_fd=fd)
        with os.fdopen(leaf,'wb') as stream,Path(source).open('rb') as src:shutil.copyfileobj(src,stream)
    finally:os.close(fd)


def command(argv,deadline,*,log=None):
    seconds=deadline-time.monotonic()
    if seconds<=0:raise TimeoutError('Preview deadline exhausted')
    env=os.environ.copy();env.pop('PYTHONHOME',None);env.pop('PYTHONPATH',None)
    env.update(OMP_NUM_THREADS='8',OPENBLAS_NUM_THREADS='8',MKL_NUM_THREADS='8',OIDN_NUM_THREADS='8')
    process=subprocess.Popen(argv,stdout=log or subprocess.PIPE,stderr=subprocess.STDOUT,env=env,start_new_session=True)
    try:
        out,_=process.communicate(timeout=seconds)
        if process.returncode:raise ValueError('Media command failed with exit '+str(process.returncode))
        return out
    finally:
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        process.wait()


def preview_options(options,count):
    if not isinstance(options,dict) or set(options)-{'indices','views','video'}:raise ValueError('Invalid preview options')
    video=options.get('video',False)
    if type(video) is not bool:raise ValueError('video must be boolean')
    indices=options.get('indices',list(range(count)) if video else sorted(set([0,count//2,count-1])))
    if type(indices) is not list or not indices or len(indices)>1000 or any(type(i) is not int or not 0<=i<count for i in indices):raise ValueError('Invalid preview indices')
    views=options.get('views',['oblique_1'])
    if type(views) is not list or not views or any(v not in ('oblique_1','side','rear') for v in views):raise ValueError('Invalid views')
    return sorted(set(indices)),list(dict.fromkeys(views)),video


BLENDER_VERSION_LINES=('Blender 4.5.3','Blender 4.5.3 LTS')


def validate_blender_version(output):
    lines=output.splitlines()
    if not lines or lines[0] not in BLENDER_VERSION_LINES:
        raise ValueError('Exact Blender 4.5.3 is required')
    return lines[0]


def validated_states(path,public):
    import numpy as np
    with zipfile.ZipFile(path) as archive:
        entries=archive.infolist();names=[item.filename for item in entries]
        if len(names)!=len(set(names)) or set(names) not in ({'times_s.npy','positions.npy'}, {'times_s.npy','positions.npy','velocities.npy'}):
            raise ValueError('Unexpected state array entries')
        if sum(item.file_size for item in entries)>128*1024**2:raise ValueError('Oversized state arrays')
        # A tiny compressed member can claim an enormous shape. Validate NPY
        # headers and expected payload sizes before any NumPy allocation.
        for item in entries:
            with archive.open(item) as stream:
                version=np.lib.format.read_magic(stream)
                if version==(1,0):shape,_,dtype=np.lib.format.read_array_header_1_0(stream)
                elif version==(2,0):shape,_,dtype=np.lib.format.read_array_header_2_0(stream)
                else:raise ValueError('Unsupported state array format')
                if dtype.kind not in 'fiu' or dtype.hasobject or any(type(n) is not int or n<0 for n in shape):
                    raise ValueError('Invalid state array dtype/shape')
                size=math.prod(shape)*dtype.itemsize
                if size>128*1024**2 or stream.tell()+size!=item.file_size:
                    raise ValueError('Invalid or oversized state array header')
    with np.load(path,allow_pickle=False) as data:
        times=np.array(data['times_s'],dtype=float);positions=np.array(data['positions'],dtype=float)
    with np.load(public/'cloth_rest.npz',allow_pickle=False) as mesh:count=len(mesh['positions'])
    if times.ndim!=1 or not 1<=len(times)<=1000 or not np.isfinite(times).all() or (np.diff(times)<=0).any():raise ValueError('Invalid state times')
    if positions.shape!=(len(times),count,3) or not np.isfinite(positions).all() or (abs(positions)>100).any():raise ValueError('Invalid state positions')
    # Re-encode numeric arrays; Blender never consumes candidate objects/pickles.
    np.savez(path,times_s=times,positions=positions)
    return times


def run(job):
    seconds=job['seconds']
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=86400:raise ValueError('Invalid media budget')
    deadline=time.monotonic()+seconds
    if job.get('library_path'):os.environ['LD_LIBRARY_PATH']=job['library_path']
    public=Path(job['public']);work=Path(job['work']);target=PurePosixPath(job['destination'])
    if '..' in target.parts or not target.is_relative_to('/work/feedback'):raise ValueError('Invalid output path')
    relative=target.relative_to('/work')
    # Keep transient inputs outside guest access, within the same pod allocation.
    with tempfile.TemporaryDirectory(prefix='media-',dir=Path(__file__).parent) as tmp:
        temp=Path(tmp);files=[];result=dict(images=[],videos=[],dynamics_provided=False)
        if job['operation']=='preview':
            source=PurePosixPath(job['states'])
            if '..' in source.parts or not source.is_relative_to('/work/feedback'):raise ValueError('Invalid state path')
            state=temp/'states.npz';state.write_bytes(safe_read(work,source.relative_to('/work'),128*1024**2))
            times=validated_states(state,public)
            indices,views,video=preview_options(job.get('options',{}),len(times))
            version=command([job['blender'],'--version'],deadline).decode()
            validate_blender_version(version)
            out=temp/'render';out.mkdir()
            spec=temp/'job.json';spec.write_text(json.dumps(dict(public=str(public),states=str(state),output=str(out),indices=indices,views=views,width=600,samples=8)))
            with (temp/'render.log').open('wb') as log:
                command([job['blender'],'--background','--factory-startup','--disable-autoexec','--threads','8','--python-exit-code','1','--python',job['render_script'],'--',str(spec)],deadline,log=log)
            devices=json.loads((out/'renderer_devices.json').read_text())
            if devices.get('enabled_cuda_device_count')!=1:raise ValueError('Preview requires exactly the allocated GPU')
            result.update(blender='4.5.3',renderer_devices=devices)
            for view in views:
                for index in indices:files.append((out/view/f'{index:04}.png',view+f'/{index:04}.png','images'))
                if video:
                    listing=temp/(view+'.txt');lines=[]
                    for k,index in enumerate(indices):
                        lines.append("file '"+str(out/view/f'{index:04}.png')+"'")
                        if k+1<len(indices):lines.append('duration '+str(float(times[indices[k+1]]-times[index])))
                    listing.write_text('\n'.join(lines)+'\n');dest=temp/(view+'.mp4')
                    command([job.get('ffmpeg','ffmpeg'),'-v','error','-y','-threads','8','-f','concat','-safe','0','-i',str(listing),'-vsync','vfr','-c:v','libx264','-threads','8','-pix_fmt','yuv420p',str(dest)],deadline)
                    files.append((dest,dest.name,'videos'))
        elif job['operation']=='frame':
            source=PurePosixPath(job['video']);frame=job['frame']
            if '..' in source.parts or not source.is_relative_to('/public/demos') or source.suffix!='.mp4' or type(frame) is not int or not 0<=frame<10000:raise ValueError('Invalid public video frame')
            video=temp/'source.mp4';video.write_bytes(safe_read(public,source.relative_to('/public'),128*1024**2))
            dest=temp/'frame.png'
            command([job.get('ffmpeg','ffmpeg'),'-v','error','-y','-threads','8','-i',str(video),'-vf',f'select=eq(n\\,{frame})','-frames:v','1','-threads','8','-pix_fmt','rgb24',str(dest)],deadline)
            files.append((dest,'frame.png','images'))
        else:raise ValueError('Unknown media operation')
        for source,name,kind in files:
            if not source.is_file():raise ValueError('Missing media output')
            publish(work,str(relative/name),source);result[kind].append(str(target/name))
        return result


def main():
    try:result=run(json.loads(sys.argv[1]))
    except Exception as exc:result=dict(error=f'{type(exc).__name__}: {exc}')
    print(json.dumps(result))

if __name__=='__main__':main()
