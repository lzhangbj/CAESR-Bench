"""Public-only single and batch previews with exact observation pairing."""
import json
import math
import subprocess
from pathlib import Path
import time

from .animation_capture import parse_json
from .reconstruction_capture import load_reconstruction, materialize_reconstruction
from .reconstruction_render import camera_at_time, PROFILE
from .animated_scene import evaluate_animation

MAX_REQUESTS = 32


def observation_id(row):
    return row.get('id', row['path'])


def resolve_requests(public, requests):
    public=Path(public)
    manifest=public/'observations.json'
    # Existing explicit camera/time fixtures need no observation inventory.
    observations=parse_json(manifest.read_bytes()) if manifest.is_file() else []
    cameras=parse_json((public/'cameras.json').read_bytes())
    contract=parse_json((public/'scene_contract.json').read_bytes())
    if type(requests) is not list or not 1<=len(requests)<=MAX_REQUESTS:
        raise ValueError('Preview requests must contain 1 to 32 entries')
    inventory={observation_id(row):row for row in observations}
    if len(inventory)!=len(observations):
        raise ValueError('Duplicate observation IDs')
    result=[]
    for request in requests:
        if type(request) is not dict:raise ValueError('Invalid preview request')
        if set(request)=={'observation'}:
            if type(request['observation']) is not str or request['observation'] not in inventory:
                raise ValueError('Unknown public observation ID')
            row=inventory[request['observation']]
        elif set(request)=={'camera','time'}:
            if type(request['camera']) is not str or type(request['time']) not in (int,float) or not math.isfinite(request['time']):
                raise ValueError('Invalid preview camera/time')
            row=next((o for o in observations if o['camera_id']==request['camera'] and o['time']==request['time']),None)
        else:raise ValueError('Use observation or camera/time per request')
        camera_id=row['camera_id'] if row else request['camera']
        timestamp=row['time'] if row else request['time']
        if not contract['interval'][0]<=timestamp<=contract['interval'][1]:
            raise ValueError('Preview time outside contract interval')
        camera=camera_at_time(cameras,camera_id,timestamp)
        reference=None
        if row:
            reference=(public/row['path']).resolve()
            if not reference.is_relative_to(public.resolve()):raise ValueError('Observation path outside public root')
            from PIL import Image
            with Image.open(reference) as im:size=im.size
        else:
            size=contract.get('image_size',[512,512])
        width,height=camera.get('width',size[0]),camera.get('height',size[1])
        if row and (width,height)!=tuple(size):raise ValueError('Observation and camera dimensions differ')
        result.append(dict(observation=observation_id(row) if row else None,camera_id=camera_id,
                           time=timestamp,camera=camera,width=width,height=height,reference=reference))
    return result


def render_one(capture, contract, assets, record, timeout):
    started=time.monotonic()
    state=evaluate_animation(capture['animation'],assets,record['time'],contract=contract)
    timeout -= time.monotonic()-started
    if timeout <= 0:raise TimeoutError('Preview deadline exhausted preparing state')
    profile=contract.get('renderer',PROFILE)
    if profile==PROFILE:
        from .reconstruction_render import render_states
        return render_states([dict(state=state,camera=record['camera'],width=record['width'],height=record['height'],
                                   context=contract.get('context'))],settings=contract.get('render_settings'),timeout=timeout)[0]
    if profile=='cpu-triangle-fixture-v1':
        from .animation_preview import render
        rgb,_,_=render(state,record['camera'],max(record['width'],record['height']),context=contract.get('context'))
        return rgb[:record['height'],:record['width']]
    raise ValueError('Unsupported D2 renderer: '+str(profile))


def prepare(public, capture_path):
    public=Path(public)
    contract=parse_json((public/'scene_contract.json').read_bytes())
    templates=parse_json((public/'assets.json').read_bytes())
    capture=load_reconstruction(capture_path,contract,templates)
    assets,motion,contract=materialize_reconstruction(capture,contract,templates)
    return {**capture,'animation':motion},contract,assets


def single_preview(public,capture_path,camera,timestamp,output,timeout=1200):
    from PIL import Image
    record=resolve_requests(public,[dict(camera=camera,time=timestamp)])[0]
    capture,contract,assets=prepare(public,capture_path)
    rgb=render_one(capture,contract,assets,record,timeout)
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    Image.fromarray(rgb).save(output)


def batch_preview(public,capture_path,requests,output,*,compare=False,overlay=False,timeout=1200):
    """Validate the complete request first; render failures have per-item receipts.

The total deadline includes loading and montage generation. The controller's
outer development deadline remains authoritative. Output must be a new directory.
"""
    from PIL import Image,ImageDraw
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=1200:
        raise ValueError('Batch preview timeout must be in (0,1200] seconds')
    started=time.monotonic();deadline=started+timeout
    records=resolve_requests(public,requests)
    capture,contract,assets=prepare(public,capture_path)
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    report=dict(version='d2-public-preview-v1',task_id=contract['task_id'],timeout_seconds=timeout,
                model_calls=0,hidden_reference_access=False,complete=False,requested_count=len(records),rows=[])
    tiles=[]
    def save_report():
        report['elapsed_seconds']=time.monotonic()-started
        (output/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    for index,record in enumerate(records):
        row={k:record[k] for k in ('observation','camera_id','time','width','height')}
        begin=time.monotonic();remaining=deadline-begin
        if remaining<=0:
            row.update(status='not_run',reason='batch_deadline')
        else:
            try:
                rgb=render_one(capture,contract,assets,record,remaining)
                render=Image.fromarray(rgb);name=f'{index:03}.png';render.save(output/name)
                row.update(status='completed',render=name)
                panels=[]
                if record['reference'] and (compare or overlay):
                    with Image.open(record['reference']) as source:reference=source.convert('RGB')
                    if reference.size!=render.size:raise ValueError('Reference/render dimensions differ')
                    if compare:panels.append(reference.copy())
                    if overlay:
                        overlay_name=f'{index:03}-overlay.png'
                        Image.blend(reference,render,.5).save(output/overlay_name);row['overlay']=overlay_name
                panels.append(render)
                thumbs=[]
                for panel in panels:
                    panel.thumbnail((480,300));thumbs.append(panel)
                tile=Image.new('RGB',(sum(p.width for p in thumbs),max(p.height for p in thumbs)+40),'white')
                x=0
                for panel in thumbs:tile.paste(panel,(x,40));x+=panel.width
                label=f"{index}: {record['camera_id']} t={record['time']:.9g} " + ('input | render' if len(panels)>1 else 'render')
                ImageDraw.Draw(tile).text((5,5),label,fill='black');tiles.append(tile)
            except (ValueError,RuntimeError,OSError,TimeoutError,subprocess.TimeoutExpired) as error:
                row.update(status='failed',reason=str(error))
            except KeyboardInterrupt:
                row.update(status='cancelled',reason='interrupted')
                report['rows'].append(row);save_report()
                raise
        row['elapsed_seconds']=time.monotonic()-begin;report['rows'].append(row);save_report()
    if tiles and time.monotonic()<deadline:
        montage=Image.new('RGB',(max(t.width for t in tiles),sum(t.height for t in tiles)),(220,220,220))
        y=0
        for tile in tiles:montage.paste(tile,(0,y));y+=tile.height
        montage.save(output/'montage.jpg');report['montage']='montage.jpg'
    report['complete']=all(r['status']=='completed' for r in report['rows'])
    save_report()
    return report
