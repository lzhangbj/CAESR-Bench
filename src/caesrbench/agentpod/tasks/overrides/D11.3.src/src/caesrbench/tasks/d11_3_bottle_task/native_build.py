"""Compile the public force law into writable local storage, never the model tree."""
import fcntl,hashlib,os,subprocess
from pathlib import Path
import mujoco

def native_library():
    if mujoco.__version__!='3.3.2':raise RuntimeError('MuJoCo 3.3.2 required')
    pkg=Path(mujoco.__file__).parent;source=Path(__file__).resolve().with_name('contact_native.cpp')
    digest=hashlib.sha256(source.read_bytes()+str(pkg).encode()).hexdigest()[:20]
    cache=Path(os.environ.get('CAESRBENCH_D113_CACHE',str(Path.cwd()/'.cache/d113-native')));cache.mkdir(parents=True,exist_ok=True)
    library=cache/(digest+'.so')
    with (cache/(digest+'.lock')).open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not library.exists():
            tmp=cache/(digest+'.tmp.so')
            subprocess.run(['g++','-O3','-std=c++17','-ffp-contract=off','-shared','-fPIC','-I'+str(pkg/'include'),str(source),str(pkg/'libmujoco.so.3.3.2'),'-Wl,-rpath,'+str(pkg),'-o',str(tmp)],check=True,capture_output=True)
            tmp.replace(library)
    return library
