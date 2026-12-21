"""Independent Blender judge entrypoint; submission Python never enters here."""
import argparse,json
from pathlib import Path
from caesrbench.domains.mesh_scene import parse_capture,MAX_BYTES
from .evaluation import evaluate,appearance

def main():
    p=argparse.ArgumentParser();p.add_argument('--case',required=True);p.add_argument('--capture',required=True);p.add_argument('--output',required=True);p.add_argument('--samples',type=int,default=2000);p.add_argument('--render-samples',type=int,default=128);p.add_argument('--device',choices=('CPU','CUDA'),default='CPU');p.add_argument('--lpips-weights');p.add_argument('--geometry-only',action='store_true');p.add_argument('--model-dir');p.add_argument('--accepted-body-sha256');p.add_argument('--require-body-binding',action='store_true');a=p.parse_args()
    root=Path(a.case);out=Path(a.output);out.mkdir(parents=True,exist_ok=True)
    profile=json.loads((root/'public/task_profile.json').read_text());obs=json.loads((root/'public/observations.json').read_text())
    try:
        with open(a.capture,'rb') as f:capture=parse_capture(f.read(MAX_BYTES+1),[o['id'] for o in obs],shared_intrinsics=profile['shared_intrinsics'],image_sizes=profile['image_sizes'])
        from caesrbench.domains.texture_assets import read_texture
        for t in capture.get('textures',[]):read_texture(Path(a.capture).parent,t)
    except (ValueError,KeyError,TypeError) as error:
        report=dict(status='invalid_submission',error=str(error),official_run=False)
        if profile.get('task_id')=='D1.4':
            from caesrbench.tasks.d1_4_multi_human.scoring import summarize
            report.update(task_id='D1.4',scientific_admission=False)
            summarize(report,[])
    else:
        report=evaluate(capture,root,sample_count=a.samples,model_dir=a.model_dir,accepted_body_sha256=a.accepted_body_sha256,require_body_binding=a.require_body_binding)
        if not a.geometry_only:report['appearance']=appearance(capture,root,report['alignment'],out/'renders',samples=a.render_samples,texture_root=Path(a.capture).parent,device=a.device,lpips_weights=a.lpips_weights,person_matches=report.get('body',{}).get('matches',[]))
        if report['task_id']=='D1.2':
            from caesrbench.tasks.d1_2_complex_object.scoring import summarize
            reference=json.loads((root/'private/reference.json').read_text())
            summarize(report,[c['id'] for c in reference['cameras']['hidden']])
        if report['task_id']=='D1.4':
            from caesrbench.tasks.d1_4_multi_human.scoring import summarize
            reference=json.loads((root/'private/reference.json').read_text())
            summarize(report,[c['id'] for c in reference['cameras']['hidden']])
    from caesrbench.tasks.c1_scoring_adapters import apply_d1
    apply_d1(report, root, report.get('task_id',profile.get('task_id')))
    (out/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
if __name__=='__main__':main()
