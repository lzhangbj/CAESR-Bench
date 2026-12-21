"""Private D1.4 reference review evidence; never infers scientific acceptance.

Run in Blender's Python with NumPy/SciPy/Pillow installed. Input-camera ray tests
produce a conservative proposed support mask. Held-out photographs never select
geometry alignment or input support. Outputs stay outside the public package.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import binary_erosion
from scipy.spatial import cKDTree

from .data import numeric_npz, _project
from .audit import mask_consistency


POLICY = dict(min_input_views=2, min_parallax_degrees=10., min_incidence_cosine=.25,
              ray_tolerance_m=.001, contact_exclusion_m=.02, mask_erosion_pixels=2)
SAMPLE_ARRAYS = ('points','normals','labels','part_labels')


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def save_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def select_support(visible, rays, contact_distance, seam_distance, *, policy=POLICY):
    """Pure support decision, with rays directed from each sample to each camera."""
    visible = np.asarray(visible, bool)
    rays = np.asarray(rays, float)
    if visible.ndim != 2 or rays.shape != (*visible.shape, 3) or not np.isfinite(rays).all():
        raise ValueError('Invalid visibility/ray arrays')
    for value in (contact_distance,seam_distance):
        value=np.asarray(value)
        if value.shape!=(visible.shape[1],) or np.isnan(value).any() or (value<0).any():
            raise ValueError('Invalid contact/seam distances')
    best = np.zeros(visible.shape[1])
    for a in range(len(visible)):
        for b in range(a):
            angle = np.degrees(np.arccos(np.clip(np.sum(rays[a] * rays[b], axis=1), -1, 1)))
            best = np.maximum(best, np.where(visible[a] & visible[b], angle, 0))
    support = ((visible.sum(axis=0) >= policy['min_input_views'])
               & (best >= policy['min_parallax_degrees'])
               & (np.asarray(contact_distance) > policy['contact_exclusion_m'])
               & (np.asarray(seam_distance) > policy['contact_exclusion_m']))
    return support, best


def overlay(image, masks, output, *, caption):
    rgb = np.asarray(image.convert('RGB')).copy()
    colored = rgb.copy()
    colors = [(240, 50, 70), (40, 180, 255)]
    for mask, color in zip(masks, colors):
        colored[mask] = .6 * rgb[mask] + .4 * np.asarray(color)
    canvas = Image.new('RGB', (rgb.shape[1], rgb.shape[0] + 28), 'white')
    canvas.paste(Image.fromarray(colored), (0, 28))
    ImageDraw.Draw(canvas).text((8, 7), caption, fill='black')
    canvas.save(output)


def reference_packet(case_root, output):
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    root, out = Path(case_root), Path(output)
    out.mkdir(parents=True, exist_ok=True)
    meta = json.loads((root/'private/reference.json').read_text())
    data = numeric_npz(root/'private/reference.npz')
    vertices, faces = data['vertices'], data['triangles']
    points, labels = data['points'], data['labels']
    face_labels = data['face_person_ids']
    tree = BVHTree.FromPolygons(vertices.tolist(), faces.tolist(), all_triangles=True)
    near = [tree.find_nearest(Vector(p)) for p in points]
    normals = np.asarray([tuple(n[1]) for n in near])
    distances = np.asarray([n[3] for n in near])
    matched_labels = face_labels[[n[2] for n in near]]
    contact = np.zeros(len(points))
    for person in (0, 1):
        other = BVHTree.FromPolygons(vertices.tolist(), faces[face_labels != person].tolist(), all_triangles=True)
        contact[labels == person] = [other.find_nearest(Vector(p))[3] for p in points[labels == person]]
    shared = np.intersect1d(np.unique(faces[face_labels == 0]), np.unique(faces[face_labels == 1]))
    seam = cKDTree(vertices[shared]).query(points)[0] if len(shared) else np.full(len(points), np.inf)
    visibility, directions, cameras = [], [], []
    rows = []
    for camera in meta['cameras']['inputs'] + meta['cameras']['hidden']:
        masks = [np.asarray(Image.open(root/f"private/masks/{camera['id']}_{p}.png")) > 0 for p in ('0', '1', 'all')]
        eroded = [binary_erosion(m, iterations=POLICY['mask_erosion_pixels']) for m in masks[:2]]
        Image.fromarray(np.uint8(eroded[0] | eroded[1])*255).save(out/f"{camera['id']}_color_valid.png")
        # Exclude uncertain foreground boundaries but retain background false positives.
        from scipy.ndimage import binary_dilation
        valid = ~(binary_dilation(masks[2], iterations=2) ^ binary_erosion(masks[2], iterations=2))
        Image.fromarray(np.uint8(valid)*255).save(out/f"{camera['id']}_silhouette_valid.png")
        row = dict(id=camera['id'], **mask_consistency(*masks),
                   color_retained_fraction=[float(e.sum()/max(1,m.sum())) for e,m in zip(eroded,masks)],
                   silhouette_valid_fraction=float(valid.mean()))
        image = Image.open(root/camera['image'])
        overlay(image, masks[:2], out/f"{camera['id']}_labels.png", caption=camera['id']+' source labels; contact needs review')
        overlay(image, eroded, out/f"{camera['id']}_support.png", caption=camera['id']+' proposed color support')
        rows.append(row)
        if camera not in meta['cameras']['inputs']:
            continue
        center = np.asarray(camera['world_from_camera'])[:3, 3]
        delta = center - points
        length = np.linalg.norm(delta, axis=1)
        rays = delta/length[:, None]
        uv, z = _project(points, camera)
        pixels = np.floor(uv + .5).astype(int)
        inside = (z > 0) & (pixels[:, 0] >= 0) & (pixels[:, 0] < camera['width']) & (pixels[:, 1] >= 0) & (pixels[:, 1] < camera['height'])
        eligible = np.zeros(len(points), bool)
        for idx in np.flatnonzero(inside):
            eligible[idx] = eroded[int(labels[idx])][pixels[idx, 1], pixels[idx, 0]]
        eligible &= np.abs(np.sum(normals*rays, axis=1)) >= POLICY['min_incidence_cosine']
        eligible &= distances <= POLICY['ray_tolerance_m']
        eligible &= matched_labels == labels
        seen = np.zeros(len(points), bool)
        for idx in np.flatnonzero(eligible):
            hit = tree.ray_cast(Vector(center), Vector(-rays[idx]), float(length[idx] + POLICY['ray_tolerance_m']))
            seen[idx] = hit[0] is not None and abs(hit[3] - length[idx]) <= POLICY['ray_tolerance_m']
        visibility.append(seen); directions.append(rays); cameras.append(camera['id'])
    support, parallax = select_support(visibility, directions, contact, seam)
    retained = [int(np.count_nonzero(support & (labels == person))) for person in (0, 1)]
    np.savez_compressed(out/'support.npz', points=points, labels=labels, supported=support,
                        input_visibility=visibility, parallax_degrees=parallax,
                        other_person_distance=contact, seam_distance=seam)
    selected = np.concatenate([np.flatnonzero(support & (labels == p))[:min(retained)] for p in (0, 1)])
    candidate = {k:(v[selected] if k in SAMPLE_ARRAYS else v) for k,v in data.items()}
    np.savez_compressed(out/'proposed_reference.npz', **candidate)
    people = [dict(person=p, reference_samples=int((labels == p).sum()), supported_samples=retained[p],
                   retained_fraction=float(retained[p]/max(1,(labels == p).sum()))) for p in (0, 1)]
    result = dict(task_id='D1.4', status='review_required', scientific_admission=False,
                  policy=POLICY, input_cameras_used=cameras, hidden_cameras_used_for_support=False,
                  people=people, balanced_candidate_samples_per_person=min(retained), masks=rows,
                  current_scoring_uses_proposed_support=False,
                  source_hashes={name:sha256(root/name) for name in ('private/reference.json','private/reference.npz')},
                  proposal_sha256={name:sha256(out/name) for name in ('support.npz','proposed_reference.npz')},
                  limitations=['Ray visibility and label agreement are necessary, not sufficient, evidence of recoverability.',
                    '20 mm exclusion detects nearby disconnected surfaces as well as shared-label seams; it is not contact ground truth.',
                    'Mask erosion does not repair mislabeled interiors or establish independent scan accuracy.',
                    'Proposed reference/masks require review before replacing active scoring references.'])
    save_json(out/'reference_review.json', result)
    return result


def apply_support(case_root, packet, review):
    """Install an explicitly reviewed proposal, preserving original inputs privately.

    Applying support invalidates any old readiness receipt because reference hashes
    change. Re-run geometry/render/runtime qualification before official admission.
    """
    import shutil
    root,packet=Path(case_root),Path(packet)
    decision=json.loads(Path(review).read_text())
    audit=json.loads((packet/'reference_review.json').read_text())
    if (decision.get('decision')!='approved' or not decision.get('reviewer') or not decision.get('notes')
            or decision.get('reference_review_sha256')!=sha256(packet/'reference_review.json')):
        raise ValueError('Explicit approval of this exact reference proposal is required')
    if audit.get('policy')!=POLICY or audit.get('hidden_cameras_used_for_support') is not False:
        raise ValueError('Unsupported reference support policy')
    if set(audit.get('proposal_sha256',{}))!={'support.npz','proposed_reference.npz'}:
        raise ValueError('Unbound reference proposal')
    for name,expected in audit['proposal_sha256'].items():
        if sha256(packet/name)!=expected:raise ValueError('Reference proposal changed after review')
    for name,expected in audit['source_hashes'].items():
        if name not in ('private/reference.json','private/reference.npz') or sha256(root/name)!=expected:
            raise ValueError('Reference changed since support audit')
    original=numeric_npz(root/'private/reference.npz')
    selection=numeric_npz(packet/'support.npz')
    candidate=numeric_npz(packet/'proposed_reference.npz')
    if not np.array_equal(selection['points'],original['points']) or not np.array_equal(selection['labels'],original['labels']):
        raise ValueError('Support evidence does not describe current reference samples')
    count=min(int(np.count_nonzero(selection['supported'] & (selection['labels']==p))) for p in (0,1))
    if count<32: raise ValueError('Insufficient supported reference samples')
    selected=np.concatenate([np.flatnonzero(selection['supported'] & (selection['labels']==p))[:count] for p in (0,1)])
    for key,value in original.items():
        wanted=value[selected] if key in SAMPLE_ARRAYS else value
        if key not in candidate or not np.array_equal(candidate[key],wanted):
            raise ValueError('Proposal changed data beyond selected reference samples')
    meta=json.loads((root/'private/reference.json').read_text())
    # Recompute image masks instead of trusting an edited PNG in the review packet.
    from scipy.ndimage import binary_dilation
    images={}
    for c in meta['cameras']['hidden']:
        masks=[np.asarray(Image.open(root/f"private/masks/{c['id']}_{p}.png"))>0 for p in ('0','1','all')]
        color=binary_erosion(masks[0],iterations=2)|binary_erosion(masks[1],iterations=2)
        valid=~(binary_dilation(masks[2],iterations=2)^binary_erosion(masks[2],iterations=2))
        for kind,mask in (('color_valid',color),('silhouette_valid',valid)):
            name=f"private/masks/{c['id']}_{kind}.png"
            images[name]=np.uint8(mask)*255
            c['mask' if kind=='color_valid' else 'silhouette_valid']=name
    backup=root/'private/qualification/before_support'
    backup.mkdir(parents=True,exist_ok=False)
    for name in ('reference.json','reference.npz'):shutil.copyfile(root/'private'/name,backup/name)
    for name,pixels in images.items():Image.fromarray(pixels).save(root/name)
    meta['reference_support']=dict(policy=POLICY,qualification='reviewed_conservative_input_support',
        review=decision,audit_sha256=sha256(packet/'reference_review.json'),samples_per_person=count,
        precision_policy='all_submitted_geometry_against_full_union; source gaps are not independent empty-space truth')
    meta['diagnostic_limitations']=['smpl_smplx_mapping_bias_not_qualified']
    meta['blockers']=[b for b in meta['blockers'] if b!='smpl_smplx_mapping_bias_not_qualified']
    shutil.copyfile(packet/'proposed_reference.npz',root/'private/reference.npz')
    save_json(root/'private/reference.json',meta)
    return dict(status='support_applied_requires_requalification',samples_per_person=count,scientific_admission=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--apply-reviewed-support', type=Path, help='Review JSON approving the existing output packet')
    args = parser.parse_args(argv)
    if args.apply_reviewed_support:
        report=apply_support(args.case,args.output,args.apply_reviewed_support)
        print(json.dumps(report),flush=True)
    else:
        report = reference_packet(args.case, args.output)
        print(json.dumps(dict(status=report['status'], people=report['people'])), flush=True)


if __name__ == '__main__':
    main()
