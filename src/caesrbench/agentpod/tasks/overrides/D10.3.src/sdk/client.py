"""Public local replay/render client. No changed-world connection."""
import argparse,importlib,importlib.util,json,sys
from pathlib import Path
import numpy as np


def load_sim(directory):
    """Import the simulator package in ``directory`` as the package ``sim`` (the same way the evaluation does)."""
    directory=Path(directory).resolve()
    spec=importlib.util.spec_from_file_location('sim',directory/'__init__.py',submodule_search_locations=[str(directory)])
    module=importlib.util.module_from_spec(spec);sys.modules['sim']=module;spec.loader.exec_module(module)
    return importlib.import_module('sim.model')


def main():
    p=argparse.ArgumentParser();p.add_argument('--package',type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument('--sim',type=Path,help='Simulator package directory (default: <package>/sim), e.g. your edited copy')
    p.add_argument('--experiment',default='seq_01')
    p.add_argument('--experiments',type=Path,help='Alternative local experiments with disclosed reset/command format')
    p.add_argument('--output',type=Path,default=Path('local_trial'));p.add_argument('--render',action='store_true')
    p.add_argument('--frames',default='0,50,100',help='Comma-separated frame indices to render from the onboard camera')
    a=p.parse_args()
    model=load_sim(a.sim or a.package/'sim')
    experiments=json.loads((a.experiments or a.package/'experiments.json').read_text())
    exp=next(e for e in experiments if e['id']==a.experiment)
    world=model.World();result=world.run(exp);a.output.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(a.output/'local_trajectory.npz',**result)
    if a.render:
        from .blender_bridge import BlenderRenderer
        from PIL import Image
        mj=model.mj
        with BlenderRenderer(world.model,{c:(model.WIDTH,model.HEIGHT) for c in model.CAMERAS},
                             style=Path(__file__).with_name('style.py'),depth_mode='none',
                             eevee_samples=16,render_threads=4,process_threads=4) as renderer:
            for i in map(int,a.frames.split(',')):
                world.data.qpos[:]=result['qpos'][i];mj.mj_forward(world.model,world.data);renderer.sync(world.data)
                for cam,(rgb,_) in renderer.render().items():Image.fromarray(rgb).save(a.output/f'{cam}_{i:04d}.png')
    print(json.dumps({'local_only':True,'output':str(a.output),'frames':len(result['times'])}))

if __name__=='__main__':main()
