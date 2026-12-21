"""Manufactured realism candidate, measured against the prior native renderer."""
import importlib.util
from pathlib import Path

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def style(bpy,scene,bodies,cams):
    load('prior_visual',Path(__file__).with_name('blender_style_v4.py')).style(bpy,scene,bodies,cams)
    load('manufactured_finish',Path(__file__).parents[1]/'c3_common'/'d8_manufactured_finish.py').lift(bpy,scene,bodies)
