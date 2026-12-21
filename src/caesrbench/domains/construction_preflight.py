"""Blender-side public checks. Run only in the development isolation boundary."""
import json
from pathlib import Path
import tempfile

VERSION='d3-native-preflight-v1'


def check(package, spec, *, full=False):
    import bpy
    import numpy as np
    from .construction_artifact import inspect_package
    from .construction_worker import audit_native,prepare_query,export_surfaces
    from .construction_jobs import check_queries
    receipt,mapping=inspect_package(package,spec)
    scene_path=str(Path(package).resolve()/'scene.blend')
    try:bpy.ops.wm.open_mainfile(filepath=scene_path,load_ui=False,use_scripts=False)
    except RuntimeError as error:raise ValueError('Cannot open scene.blend: '+str(error)) from error
    audit=audit_native(bpy.context.scene,mapping,spec)
    if spec['task_id']=='D3.4' and not audit['dress_print']['passed']:
        raise ValueError('Dress packed print/cylindrical neutral UV requirement failed')
    queries=check_queries(spec,full);checks=[];base=None
    for query in queries:
        try:
            bpy.ops.wm.open_mainfile(filepath=scene_path,load_ui=False,use_scripts=False)
            scene=bpy.context.scene;prepare_query(scene,mapping,spec,query)
            # Recheck public native restrictions after control/time evaluation.
            from .construction_worker import audit_scene
            audit_scene(scene,spec)
            with tempfile.TemporaryDirectory(prefix='d3-preflight-') as temp:
                folder=Path(temp)/'geometry'
                if spec['task_id']=='D3.5' and query['id']=='rest':
                    from .construction_horse import export_rest
                    regions,counts=export_rest(mapping,folder)
                    if any(counts[k]>spec['limits'][k] for k in counts):raise ValueError('Evaluated geometry budget')
                else:regions,counts=export_surfaces(scene,mapping,spec,folder)
                if spec['task_id']=='D3.2' and spec.get('category_scoring'):
                    from .construction_support import measure_support
                    from caesrbench.tasks.d3_construction.workshop_interior import objects
                    state={}
                    for name,record in regions.items():
                        with np.load(folder/record['file']) as data:
                            state[name]={k:data[k] for k in ('vertices','triangles')}
                    support=measure_support(state,objects())
                    checks.append(dict(name='support_footprint',status='passed' if all(r['quality']>=.5 for r in support) else 'failed',
                        query=query,rows=support,diagnostic=True))
                if spec['task_id']=='D3.4':
                    from .construction_topology import boundary_loops
                    from .construction_dress import print_signature
                    with np.load(folder/regions['dress']['file']) as data:
                        mesh={k:data[k] for k in ('vertices','triangles')}
                    if base is None:
                        boundary_loops(mesh);base=(mesh['vertices'].shape,mesh['triangles'].copy())
                    elif base[0]!=mesh['vertices'].shape or not np.array_equal(base[1],mesh['triangles']):
                        raise ValueError('Dress triangle connectivity changed; triangulate before baking')
                    if print_signature(mapping)!=audit['dress_print']['signature']:
                        raise ValueError('Dress UV/material assignment changed across checked states')
                if spec['task_id']=='D3.5':
                    from .construction_horse import audit as horse_audit
                    current=horse_audit(mapping,spec)
                    if current['components']!=audit['horse']['components']:
                        raise ValueError('Horse mesh/material/skin identity changed across checked states')
            checks.append(dict(name='native_and_mapping',status='passed',query=query,counts=counts))
        except ValueError as error:
            raise ValueError(f"{query['id']} (time={query['time']}, controls={query['controls']}): {error}") from error
    if inspect_package(package,spec)[0]!=receipt:raise ValueError('Package changed during native preflight')
    return dict(version=VERSION,status='native_scene_valid',package=receipt,quality_scored=False,
        mode='schedule' if full else 'quick',checks=checks,
        layers=dict(package_format='passed',native_scene='passed',public_constraints='partial',quality='not_checked'),
        coverage=dict(queries=queries,all_public_states=full,rendered_images=0),
        not_checked=['private reference match','visual review','rendered appearance','numerical quality/physical gates']+
                    ([] if full else ['remaining time/control states']))


def main():
    import argparse,sys
    p=argparse.ArgumentParser();p.add_argument('--public',required=True);p.add_argument('--submission',required=True)
    p.add_argument('--full',action='store_true');p.add_argument('--report')
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
    from caesrbench.tasks.d3_construction.contract import validate_contract
    spec=validate_contract(json.loads((Path(a.public)/'scene_contract.json').read_text()))
    try:
        result=check(a.submission,spec,full=a.full);code=0
    except (ValueError,KeyError,TypeError,OSError) as error:
        result=dict(status='invalid',reason=str(error),quality_scored=False);code=1
    except Exception as error:
        result=dict(status='infrastructure_error',reason=type(error).__name__+': '+str(error),quality_scored=False);code=3
    if a.report:
        Path(a.report).write_text(json.dumps(result,allow_nan=False)+'\n')
    else:print('D3_PREFLIGHT_RESULT='+json.dumps(result,allow_nan=False),flush=True)
    if code:raise SystemExit(code)


if __name__=='__main__':
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    from caesrbench.domains.construction_preflight import main as run
    run()
