"""R2 structural construction, with offline body-local mesh assets."""
import importlib.util
from pathlib import Path
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def style(bpy,scene,bodies,cams):
    load('r1',Path(__file__).with_name('visual_realism.py')).style(bpy,scene,bodies,cams)
    local=Path(__file__).with_name('structural_assets')
    staged=Path(__file__).with_name('assets')/'structural_r2'
    cache=staged if (staged/'manifest.json').exists() else local
    load('r2',Path(__file__).parents[1]/'c3_common'/'d8_structural_art.py').apply_style(bpy,scene,bodies,'d85',cache)
