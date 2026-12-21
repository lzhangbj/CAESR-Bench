from .interface import PROFILE, public_spec
from caesrbench.tasks.c3_common.d9_shared import aggregate as aggregate_cases


def final_case_names():
    return ["dev_1", "dev_2", "dev_3", "heldout_1", "heldout_2", "heldout_3"]


def aggregate(rows):
    return aggregate_cases(
        PROFILE, rows, final_case_names(), public_spec()["family"]["development_cases"]
    )
