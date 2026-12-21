"""Private visible-person silhouettes under one fixed scene-level assignment."""
import numpy as np
from caesrbench.tasks.d1_common.render_metrics import compare_silhouette


def compare_people(capture,instance_index,reference_masks,matches,valid_mask=None):
    """Use the body dimension's fixed person matches, never per-view matching.

    ``reference_masks`` maps stringified reference IDs to source visible masks.
    ``matches`` is the body diagnostic's person_id/reference_index record list.
    IndexOB encodes 1-based sorted submitted person IDs. It comes from the full
    scene, so another person's surface or unassigned geometry can occlude it.
    Missing reference people score zero; unmatched submitted people contribute
    explicit false-positive rows. No isolated-person render is accepted here.
    """
    human=capture.get('human')
    links=human.get('mesh_person_ids') if type(human) is dict else None
    if type(links) is not list or len(links)!=len(capture['meshes']) or any(x is not None and (type(x) is not str or not 1<=len(x)<=128) for x in links):
        return dict(status='unavailable',reason='invalid_mesh_person_links')
    people=sorted({x for x in links if x is not None})
    if not people or len(people)>32767:
        return dict(status='unavailable',reason='unsupported_person_index_count')
    indices=np.asarray(instance_index)
    if indices.ndim!=2 or not np.isfinite(indices).all() or not np.equal(indices,np.floor(indices)).all() or indices.min()<0 or indices.max()>len(people):
        raise ValueError('Invalid trusted visible-person index pass')
    assignments={};used=set()
    for match in matches:
        person=match['person_id'];reference=str(match['reference_index'])
        if person not in people or person in assignments or reference in used or reference not in reference_masks:
            raise ValueError('Invalid fixed person correspondence')
        assignments[person]=reference;used.add(reference)
    if not assignments:
        return dict(status='unavailable',reason='fixed_person_correspondence_unavailable')
    rows=[];zero=np.zeros(indices.shape,bool)
    for reference,mask in reference_masks.items():
        person=next((p for p,r in assignments.items() if r==reference),None)
        prediction=zero if person is None else indices==people.index(person)+1
        rows.append(dict(reference_index=reference,person_id=person,**compare_silhouette(mask,prediction,valid_mask)))
    extras=[]
    for person in people:
        if person not in assignments:
            prediction=indices==people.index(person)+1
            diagnostic=compare_silhouette(zero,prediction,valid_mask)
            # An unmatched person must never gain empty/empty agreement credit
            # merely by remaining outside this camera or behind another person.
            diagnostic['silhouette_iou']=0.
            extras.append(dict(person_id=person,**diagnostic))
    return dict(status='diagnostic',reference_people=rows,unmatched_predicted_people=extras,
                person_balanced_iou=float(np.mean([r['silhouette_iou'] for r in rows+extras])),
                qualification='source_instance_segmentation_diagnostic_contact_seams_not_audited',
                assignment_policy='fixed_body_dimension_correspondence',visibility_policy='full_scene_object_index_occlusion')
