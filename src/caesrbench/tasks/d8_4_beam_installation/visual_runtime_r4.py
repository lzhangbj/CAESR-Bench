"""Accepted r4 native-camera finish, using a packaged immutable geometry library."""
import importlib.util
from pathlib import Path


def style(bpy, scene, bodies, cams):
    root = Path(__file__).resolve().parent
    staged = root / 'assets' / 'clarity_r4'
    cache = staged if staged.is_dir() else root / 'clarity_assets'
    spec = importlib.util.spec_from_file_location('d84_clarity', root / 'visual_clarity_r4.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.style(bpy, scene, bodies, cams, cache, variant='crisp')
