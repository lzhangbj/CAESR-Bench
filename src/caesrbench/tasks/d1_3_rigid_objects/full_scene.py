"""Full-scene acquisition/scoring groups; object count does not define scope."""
import numpy as np

STRUCTURE = {'wall', 'floor', 'ceiling', 'false ceiling', 'window', 'window frame',
             'door', 'door frame', 'structure', 'unsegmented surface'}
FURNITURE = {'chair', 'ottoman chair', 'sofa', 'table', 'shelf', 'cabinet', 'desk',
             'bookcase', 'bench', 'stool'}


def object_stratum(label):
    return 'structure' if label in STRUCTURE else 'furniture' if label in FURNITURE else 'small_objects'


def object_weights(labels):
    """Equal mass per present stratum, then per annotated region within it."""
    strata = np.asarray([object_stratum(label) for label in labels])
    if not len(strata):
        raise ValueError('Empty full-scene region inventory')
    unique, counts = np.unique(strata, return_counts=True)
    masses = dict(zip(unique, 1 / (len(unique) * counts)))
    return np.asarray([masses[s] for s in strata])


def appearance_inventory(metadata):
    """Fixed reference eligibility, never selected from a submission's output."""
    all_ids = {o['object_id'] for o in metadata['objects']}
    scope = metadata.get('appearance_scope')
    if scope is None:
        return all_ids, metadata['group_weights']
    ids = scope['region_ids']
    weights = scope['group_weights']
    excluded = {r['object_id'] for r in scope['excluded_regions']}
    if (scope.get('version') != 'fixed-four-view-regions-v1'
            or not ids or len(set(ids)) != len(ids) or not set(ids) <= all_ids
            or excluded != all_ids-set(ids)
            or set(weights) != {str(i) for i in ids}
            or any(not np.isfinite(v) or v <= 0 for v in weights.values())
            or not np.isclose(sum(weights.values()), 1.)):
        raise ValueError('Invalid fixed appearance region inventory')
    return set(ids), weights
