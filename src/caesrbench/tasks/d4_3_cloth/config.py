"""Current vigorous batch contract. All coordinates are public Z-up SI values."""

import numpy as np

DEMO_NAMES = ("D1_common", "D2_stretch", "D3_shear", "D4_bend")
GROUPS = ("ordinary", "challenge")
CASE_NAMES = tuple(f"{group}_{i:02d}" for group in GROUPS for i in range(1, 13))
CONFIRMATION_CASES = (
    "ordinary_02",
    "ordinary_07",
    "ordinary_12",
    "challenge_02",
    "challenge_05",
    "challenge_07",
    "challenge_12",
)
REFERENCE_CAP = 600
CONFIRMATION_CAP = 900
LINEAR_TOLERANCE = 1e-7
LINE_SEARCH_LIMIT = 40
DEVELOPMENT_SECONDS = 6000
CASE_SECONDS = 180


def material_points():
    """17 x 17 analytic rest-domain grid, x-major then z; never initial state."""
    return np.array(
        [
            [x, 0.0, z]
            for x in np.linspace(-0.6, 0.6, 17)
            for z in np.linspace(0.4, 1.6, 17)
        ]
    )


def material_ids(rest):
    """Private reference mapping by material coordinates, independent of row order."""
    from scipy.spatial import cKDTree

    distance, ids = cKDTree(rest).query(material_points())
    if distance.max() >= 1e-6 or len(set(ids)) != 289:
        raise ValueError("Reference rest mesh does not contain the material grid")
    return ids
