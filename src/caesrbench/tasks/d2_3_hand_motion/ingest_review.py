"""Validate human packet responses; keep unresolved masks outside scoring truth."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import shutil
from PIL import Image
from caesrbench.tasks.d2_common.real_case import read_json


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_response(packet, response, packet_root):
    if response.get('version') != packet['version'] or not isinstance(response.get('reviewer'), str) or not response['reviewer'].strip():
        raise ValueError('Packet version and named reviewer required')
    if len(response['views']) != len(packet['views']):
        raise ValueError('View count mismatch')
    counts = Counter()
    for original, reviewed in zip(packet['views'], response['views']):
        for key in ('episode', 'camera_id', 'time', 'image', 'image_sha256'):
            if reviewed.get(key) != original[key]:
                raise ValueError('View identity mismatch: ' + key)
        root = Path(packet_root).resolve()
        def verify(relative, sha):
            path = (root / relative).resolve()
            path.relative_to(root)
            if digest(path) != sha:
                raise ValueError('Evidence hash mismatch')
            return path
        image = verify(original['image'], original['image_sha256'])
        with Image.open(image) as im:
            width, height = im.size
        for field, identity in [('points', ('target', 'joint_index', 'original_xy')),
                                ('mask_records', ('target', 'foreground', 'support', 'foreground_sha256', 'support_sha256', 'boundary_uncertainty_px'))]:
            if len(reviewed[field]) != len(original[field]):
                raise ValueError('Record count mismatch')
            for before, after in zip(original[field], reviewed[field]):
                if any(before.get(k) != after.get(k) for k in identity):
                    raise ValueError('Record identity mismatch')
                if 'notes' in after and not isinstance(after['notes'], str):
                    raise ValueError('Review notes must be text')
                decision = after.get('decision')
                if decision not in {'pending', 'accept', 'correct', 'exclude', 'needs-correction'}:
                    raise ValueError('Unknown decision')
                counts[field + ':' + decision] += 1
                if field == 'mask_records':
                    for f in ('foreground', 'support'):
                        verify(before[f], before[f + '_sha256'])
                    # A text-only correction is not an edited mask.
                    if decision == 'correct':
                        counts['mask_corrections_without_pixels'] += 1
                elif decision in {'accept', 'correct'}:
                    xy = after.get('xy', [])
                    u = after.get('uncertainty_px')
                    if len(xy) != 2 or not all(type(v) in (int, float) and math.isfinite(v) for v in [*xy, u]):
                        raise ValueError('Invalid landmark numbers')
                    if not (0 <= xy[0] < width and 0 <= xy[1] < height and 0 <= u <= 5):
                        raise ValueError('Landmark exceeds image or declared uncertainty budget')
                    if after.get('visibility') != 'visible':
                        raise ValueError('Accepted landmark must be visible')
                    if xy != before['xy']:
                        counts['edited_landmark_coordinates'] += 1
        if not original['points'] and not original['mask_records']:
            counts['context_only_views'] += 1
    return dict(counts)


def ingest(packet_root, response_path, output):
    packet_root, response_path, output = map(Path, (packet_root, response_path, output))
    packet = read_json(packet_root / 'records.json')
    response = read_json(response_path)
    counts = validate_response(packet, response, packet_root)
    output.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(response_path, output / 'original-response.json')
    (output / 'images').mkdir()
    bundles = {}
    blockers = []
    for view in response['views']:
        bundle = bundles.setdefault(view['episode'], dict(version='d2-image-annotations-v1', origin='image_only',
            review_status='reviewed', reviewer=response['reviewer'],
            review_notes='Human-reviewed records only; rejected/pending mask proposals omitted. Partial annotation bundle does not grant case admission.', views=[]))
        item = dict(camera_id=view['camera_id'], time=view['time'], image_path=view['image'],
                    image_sha256=view['image_sha256'], landmarks={}, masks={})
        for point in view['points']:
            if point['decision'] in {'accept', 'correct'}:
                item['landmarks'].setdefault(point['target'], []).append({k: point[k] for k in ('joint_index', 'xy', 'uncertainty_px', 'visibility')})
        for mask in view['mask_records']:
            if mask['decision'] == 'accept':
                item['masks'][mask['target']] = {k: mask[k] for k in ('foreground', 'support', 'boundary_uncertainty_px')}
                for key in ('foreground', 'support'):
                    shutil.copyfile(packet_root / mask[key], output / mask[key])
            else:
                blockers.append(dict(episode=view['episode'], camera_id=view['camera_id'], time=view['time'],
                    target=mask['target'], decision=mask['decision'], notes=mask.get('notes', ''),
                    status='not approved; original proposal excluded from reviewed annotations'))
        if item['landmarks'] or item['masks']:
            bundle['views'].append(item)
            shutil.copyfile(packet_root / view['image'], output / view['image'])
    for episode, bundle in bundles.items():
        (output / (episode + '-reviewed-annotations.json')).write_text(json.dumps(bundle, indent=2))
    report = dict(version='d2-3-review-ingestion-v1', reviewer=response['reviewer'], qualified=False,
        packet_sha256=digest(packet_root / 'records.json'), response_sha256=digest(response_path),
        counts=counts, mask_blockers=blockers, status='partial human annotation applied; masks unresolved')
    (output / 'ingestion-report.json').write_text(json.dumps(report, indent=2))
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--packet', required=True); p.add_argument('--response', required=True); p.add_argument('--output', required=True)
    a = p.parse_args(); print(json.dumps(ingest(a.packet, a.response, a.output)['counts'], indent=2))
