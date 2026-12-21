"""Exact Blender version checks for local preparation, tests and diagnostics."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess

from .probes.blender_runtime import VERSION


def verify_executable(binary):
    """Resolve and check a binary before executing any Blender workload."""
    candidate=Path(binary).expanduser()
    resolved=str(candidate.resolve()) if candidate.is_file() else shutil.which(str(binary))
    if not resolved:
        raise ValueError('Blender executable not found: '+str(binary))
    result=subprocess.run([resolved,'--version'],capture_output=True,text=True,timeout=15)
    match=re.match(r'^Blender (\d+\.\d+\.\d+)(?: LTS)?(?:\s|$)',result.stdout)
    observed=match.group(1) if match else 'unknown'
    if result.returncode or observed!=VERSION:
        raise ValueError(f'CaesrBench requires Blender {VERSION} LTS; found {observed} at {resolved}')
    return resolved


def require_runtime(version):
    """Check bpy.app.version without importing bpy into terminal Python."""
    if tuple(version)!=tuple(map(int,VERSION.split('.'))):
        raise ValueError(f'CaesrBench requires Blender {VERSION} LTS; found {tuple(version)}')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('--binary',help='Explicit Blender executable; overrides automatic selection')
    args,remaining=parser.parse_known_args(argv)
    from caesrbench.tasks.d1_common.oracle_scene import blender_executable
    binary=blender_executable(args.binary)
    if remaining[:1]==['--']:
        remaining=remaining[1:]
    os.execv(binary,[binary,*remaining])


if __name__=='__main__':
    main()
