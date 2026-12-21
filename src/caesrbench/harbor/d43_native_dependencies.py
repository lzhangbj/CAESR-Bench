"""Explicit D4.3 ownership of the shared original C2 numerical closure."""
from .c2_controller_dependencies import MANIFEST
from . import c2_controller_dependencies as shared


def numerical_inventory(runtime):
    return shared.numerical_inventory(runtime,task_id='D4.3')


def install_controller_numerics(runtime,destination):
    return shared.install_controller_numerics(runtime,destination,task_id='D4.3')


def verify_controller_numerics(runtime):
    return shared.verify_controller_numerics(runtime,task_id='D4.3')
