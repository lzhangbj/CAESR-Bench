"""Pinned private simulator dependencies, distinct from the public GPU runtime."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil

ROOT=Path(__file__).resolve().parents[4]
DEFAULT=ROOT/'data/c3/runtime/simulator'
PACKAGES={'mujoco':('mujoco','3.3.2'),'glfw':('glfw','2.11.0'),
          'OpenGL':('PyOpenGL','3.1.10'),'etils':('etils','1.14.0'),'absl':('absl-py','2.5.1')}
# Wave-1 simulator (Blender bridge decodes rendered PNG frames with Pillow); the manylinux wheel ships pillow.libs.
WAVE1=ROOT/'data/c3/runtime/simulator'
PACKAGES_WAVE1={**PACKAGES,'PIL':('pillow','10.4.0'),'pillow.libs':('pillow','10.4.0')}

def inventory(root):
    result={}
    for p in sorted(Path(root).rglob('*')):
        if '__pycache__' in p.parts or p.suffix=='.pyc':continue
        if p.is_symlink():raise ValueError('Linked simulator dependency')
        if p.is_file():result[str(p.relative_to(root))]=hashlib.sha256(p.read_bytes()).hexdigest()
    return result

def build(source_site,destination=DEFAULT,*,packages=PACKAGES_WAVE1,extra_sites=()):
    """Copy the pinned packages from source_site (or one of extra_sites) after checking their versions."""
    sites=[Path(source_site),*map(Path,extra_sites)];destination=Path(destination)
    distributions={}
    for site in sites:
        for d in importlib.metadata.distributions(path=[str(site)]):
            distributions.setdefault(d.metadata['Name'].lower(),d.version)
    for _,(distribution,version) in packages.items():
        if distributions.get(distribution.lower())!=version:raise ValueError('Wrong dependency version: '+distribution)
    destination.mkdir(parents=True,exist_ok=False)
    for name in packages:
        source=next((site/name for site in sites if (site/name).is_dir()),None)
        if source is None:raise FileNotFoundError('package directory missing: '+name)
        shutil.copytree(source,destination/'site-packages'/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    result={'schema':'c3-simulator-runtime-v1','python_abi':'cp312','packages':packages,
            'files':inventory(destination/'site-packages')}
    (destination/'manifest.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

def simulator_packages(root=DEFAULT,packages=PACKAGES_WAVE1):
    root=Path(root);receipt=json.loads((root/'manifest.json').read_text())
    if receipt['packages']!={k:list(v) for k,v in packages.items()} or receipt['files']!=inventory(root/'site-packages'):
        raise ValueError('Private simulator runtime differs from pin')
    return [(name,root/'site-packages'/name) for name in packages]

def main():
    p=argparse.ArgumentParser();p.add_argument('--source-site',type=Path,required=True)
    p.add_argument('--output',type=Path,default=None);p.add_argument('--wave1',action='store_true',help='build the wave-1 runtime (adds Pillow)')
    p.add_argument('--extra-site',type=Path,action='append',default=[],help='additional site directory (for example a staged manylinux Pillow)')
    a=p.parse_args()
    packages=PACKAGES_WAVE1
    r=build(a.source_site,a.output or (WAVE1 if a.wave1 else DEFAULT),packages=packages,extra_sites=a.extra_site)
    print(json.dumps({'packages':r['packages'],'files':len(r['files'])}))

if __name__=='__main__':main()


def wave1_packages(profile):
    result=simulator_packages(WAVE1,PACKAGES_WAVE1)
    from .wave1_profiles import task_module
    mod=task_module(profile)
    for root,packages in getattr(mod,'SIMULATOR_DEPENDENCIES',()):
        result.extend(simulator_packages(root,packages))
    return result
