"""Materialize repository-authored private controls before packaging.

This is a maintainer data-preparation utility, never an accepted-submission
execution path. Callers pass only fixed source constants shipped with the
repository. Agent programs must never be passed to this helper.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def blender_executable(value=None):
    """Resolve a configured installation and reject a different Blender version."""
    from caesrbench.runtime.blender_version import verify_executable
    selected = value or os.environ.get('CAESRBENCH_BLENDER')
    if selected:
        path = Path(selected).expanduser()
        found = str(path.resolve()) if path.is_file() else shutil.which(str(selected))
        if not found:
            raise ValueError('Blender executable not found: pass --blender or CAESRBENCH_BLENDER')
        return verify_executable(found)
    for candidate in ('/opt/blender/blender', '.cache/c05v-blender-final/rootfs/opt/blender/blender'):
        if Path(candidate).is_file():
            return verify_executable(candidate)
    found = shutil.which('blender')
    if not found:
        raise ValueError('Blender is required to materialize the private scene; pass --blender or CAESRBENCH_BLENDER')
    return verify_executable(found)


def materialize_authored_scene(builder_source, assets, destination, *, blender=None, timeout=1200):
    """Run a fixed maintainer oracle constructor and save a direct scene package.

    The constructor itself is held in a temporary maintainer script outside the
    final package. Neither build_scene.py nor setup_build.py is accepted/copied.
    """
    package = Path(__file__).resolve().parents[2]
    destination = Path(destination).resolve()
    assets = Path(assets).resolve()
    script = (
        'import sys\nfrom pathlib import Path\n'
        f'sys.path.insert(0, {str(package.parent)!r})\n'
        f'sys.path.insert(0, {str(package / "domains")!r})\n'
        'from caesrbench.domains import scene_sdk, mesh_renderer\n'
        'sys.modules["scene_sdk"]=scene_sdk\n'
        'sys.modules["mesh_renderer"]=mesh_renderer\n'
        + builder_source + '\n'
        + f'build_scene(Path({str(assets)!r}))\n'
        + f'scene_sdk.save_submission({str(destination)!r})\n'
    )
    with tempfile.TemporaryDirectory(prefix='caesrbench-private-oracle-') as directory:
        path = Path(directory)/'materialize.py'
        path.write_text(script)
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                           BLENDER_USER_RESOURCES=str(Path(directory)/'blender-user'))
        result = subprocess.run([blender_executable(blender), '--background', '--factory-startup',
                                 '--disable-autoexec', '--python-exit-code', '2', '--python', str(path)],
                                env=environment, capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError('Private oracle materialization failed:\n' + (result.stdout+result.stderr)[-6000:])
    if not all((destination/name).is_file() for name in ('scene.blend','scene.json')):
        raise RuntimeError('Private oracle materialization produced no completed scene')
