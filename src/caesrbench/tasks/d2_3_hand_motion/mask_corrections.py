"""Photograph-only mask correction proposals and hash-bound human review.

Seeded segmentation is a proposal tool, never an automatic annotation approval.
Accepted landmark decisions remain unchanged. Source photographs are not edited.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_dilation, binary_erosion, binary_fill_holes, label

from caesrbench.tasks.d2_common.file_digest import digest


def polygon(shape, polygons):
    image = Image.new('L', (shape[1], shape[0]))
    draw = ImageDraw.Draw(image)
    for points in polygons:
        draw.polygon([tuple(point) for point in points], fill=255)
    return np.asarray(image) > 0


def refine(rgb, seed, *, positive=(), negative=None, thumb_line=None):
    import cv2
    cv2.setNumThreads(2)
    y, x = np.where(seed)
    if not len(x):
        raise ValueError('Empty photograph mask seed')
    x0, x1 = max(0, int(x.min())-25), min(rgb.shape[1], int(x.max())+26)
    y0, y1 = max(0, int(y.min())-25), min(rgb.shape[0], int(y.max())+26)
    roi = rgb[y0:y1, x0:x1].copy()
    mask = seed[y0:y1, x0:x1].astype('uint8')
    expanded = cv2.dilate(mask, np.ones((21,21), np.uint8)) > 0
    core = cv2.erode(mask, np.ones((7,7), np.uint8)) > 0
    classes = np.full(mask.shape, cv2.GC_BGD, np.uint8)
    classes[expanded] = cv2.GC_PR_BGD
    classes[mask > 0] = cv2.GC_PR_FGD
    classes[core] = cv2.GC_FGD
    for px, py in positive:
        cv2.circle(classes, (round(px)-x0, round(py)-y0), 2, cv2.GC_FGD, -1)
    if thumb_line:
        a, b = thumb_line
        cv2.line(classes, (round(a[0])-x0, round(a[1])-y0),
                 (round(b[0])-x0, round(b[1])-y0), cv2.GC_FGD, 5)
    if negative is not None:
        classes[negative[y0:y1, x0:x1]] = cv2.GC_BGD
    cv2.setRNGSeed(123)
    cv2.grabCut(cv2.cvtColor(roi, cv2.COLOR_RGB2BGR), classes, None,
                np.zeros((1,65)), np.zeros((1,65)), 5, cv2.GC_INIT_WITH_MASK)
    fg = binary_fill_holes((classes == cv2.GC_FGD) | (classes == cv2.GC_PR_FGD))
    if negative is not None:
        fg &= ~negative[y0:y1, x0:x1]
    components, count = label(fg)
    for index in range(1, count+1):
        if (components == index).sum() < 12:
            fg[components == index] = False
    full = np.zeros(seed.shape, bool)
    full[y0:y1, x0:x1] = fg
    return full


def support_for(mask, *, seam=None, uncertainty=3):
    support = ~(binary_dilation(mask, iterations=uncertainty) ^ binary_erosion(mask, iterations=uncertainty))
    if seam:
        x0, y0, x1, y1 = seam
        support[max(0,y0):y1, max(0,x0):x1] = False
    if not (mask & support).any() or not ((~mask) & support).any():
        raise ValueError('Correction requires supported foreground and background')
    return support


def build(packet_root, response_path, seed_path, output):
    packet_root, response_path, seed_path, output = map(Path, (packet_root,response_path,seed_path,output))
    from .ingest_review import validate_response
    original = json.loads((packet_root/'records.json').read_text())
    response = json.loads(response_path.read_text())
    validate_response(original, response, packet_root)
    seeds = json.loads(seed_path.read_text())
    output.mkdir(parents=True, exist_ok=False)
    (output/'images').mkdir()
    (output/'masks').mkdir()
    shutil.copyfile(seed_path, output/'photo-mask-seeds.json')
    records = []
    for vi, view in enumerate(original['views']):
        if not view['mask_records']:
            continue
        path = packet_root/view['image']
        rgb = np.asarray(Image.open(path).convert('RGB'))
        shutil.copyfile(path, output/view['image'])
        foregrounds = {}
        previous = {}
        for record in view['mask_records']:
            tid = record['target']
            old = np.asarray(Image.open(packet_root/record['foreground'])) > 0
            previous[tid] = old
            seed = old
            negative = None
            if str(vi) in seeds['camera02_outer'] and tid == 't_object':
                seed = polygon(old.shape, seeds['camera02_outer'][str(vi)])
                negative = polygon(old.shape, seeds['camera02_occluders'][str(vi)])
                seed &= ~negative
            points = [p['xy'] for p in response['views'][vi]['points'] if p['target'] == tid]
            thumb_line = None
            if 5 <= vi <= 9 and tid == 't_left':
                tip = next(p['xy'] for p in response['views'][vi]['points'] if p['target'] == tid and p['joint_index'] == 16)
                thumb_line = [tip, [tip[0]+30, tip[1]+34]]
            foregrounds[tid] = refine(rgb, seed, positive=points, negative=negative, thumb_line=thumb_line)
        if 't_object' in foregrounds:
            for tid in ('t_left','t_right'):
                if tid in foregrounds:
                    foregrounds['t_object'] &= ~foregrounds[tid]
        for record in view['mask_records']:
            tid = record['target']
            mask = foregrounds[tid]
            old = previous[tid]
            yy, xx = np.where(old)
            seam = None
            if tid != 't_object':
                # Photograph/model wrist junction is uncertain: retain a bounded,
                # local exclusion, not an entire image-height stripe.
                cutoff = int(xx.max())
                seam = [cutoff-15, int(yy.min())-15, cutoff+16, int(yy.max())+16]
            uncertainty = record['boundary_uncertainty_px']
            support = support_for(mask, seam=seam, uncertainty=uncertainty)
            stem = f'{vi:02d}-{tid}'
            names = {'foreground': f'masks/{stem}-foreground.png',
                     'support': f'masks/{stem}-support.png', 'previous': f'masks/{stem}-previous.png'}
            for key, array in [('foreground',mask),('support',support),('previous',old)]:
                Image.fromarray(array.astype('uint8')*255).save(output/names[key])
            y, x = np.where(mask | old)
            crop = [max(0,int(x.min())-35), max(0,int(y.min())-35),
                    min(rgb.shape[1],int(x.max())+36), min(rgb.shape[0],int(y.max())+36)]
            records.append(dict(id=stem, episode=view['episode'], camera_id=view['camera_id'], time=view['time'],
                target=tid, image=view['image'], image_sha256=view['image_sha256'], crop=crop,
                **names, **{key+'_sha256':digest(output/name) for key,name in names.items()},
                boundary_uncertainty_px=uncertainty, wrist_exclusion=seam,
                changed_pixels=int(np.count_nonzero(mask != old)), foreground_pixels=int(mask.sum()),
                supported_foreground_pixels=int((mask & support).sum()),
                supported_background_pixels=int((~mask & support).sum()),
                decision='pending', launch_scope=view['episode']=='original-expanded'))
    packet = dict(version='d2.3-mask-corrections-v1', origin='assistant_image_only_proposals',
        admission='pending_human_review', source_packet_sha256=digest(packet_root/'records.json'),
        landmark_response_sha256=digest(response_path), seed_sha256=digest(seed_path),
        implementation_sha256=digest(__file__), records=records,
        method='Photo-seeded deterministic GrabCut; reviewed fingertip seeds; manual photo-only occluder/lid polygons; joint target occlusion subtraction',
        preserved_landmarks=[deepcopy(v['points']) for v in response['views']])
    (output/'records.json').write_text(json.dumps(packet,indent=2)+'\n')
    from .mask_review_page import write_page
    write_page(output)
    return packet


def validate_decisions(root, response):
    from caesrbench.tasks.d2_common.real_case import source_path
    root = Path(root)
    packet = json.loads((root/'records.json').read_text())
    if (response.get('version') != packet['version']
            or not isinstance(response.get('reviewer'), str) or not response['reviewer'].strip()
            or response.get('packet_sha256') != digest(root/'records.json')):
        raise ValueError('Named reviewer and exact correction-packet hash required')
    if len(response.get('records',[])) != len(packet['records']):
        raise ValueError('Correction record count changed')
    for expected, actual in zip(packet['records'], response['records']):
        for key in ('id','foreground_sha256','support_sha256'):
            if actual.get(key) != expected[key]:
                raise ValueError('Correction evidence identity changed')
        for key in ('foreground','support','image'):
            if digest(source_path(root,expected[key])) != expected[key+'_sha256']:
                raise ValueError('Correction pixels changed after review')
        if actual.get('decision') not in ('pending','accept','needs-correction','exclude'):
            raise ValueError('Unknown correction decision')
    return packet


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--packet',required=True);p.add_argument('--response',required=True)
    p.add_argument('--seeds',required=True);p.add_argument('--output',required=True)
    a = p.parse_args()
    packet = build(a.packet,a.response,a.seeds,a.output)
    print(json.dumps({'records':len(packet['records']), 'launch_records':sum(r['launch_scope'] for r in packet['records']),
                      'admission':packet['admission']}))


if __name__ == '__main__':
    main()
