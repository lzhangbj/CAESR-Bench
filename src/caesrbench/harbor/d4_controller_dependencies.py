"""Explicit original numerical closure for standalone D4.1/D4.2 v2 entries."""
import json

from .artifact_backend import ArtifactBackendFactory, RuntimeBundle, C2_KIND
from .c2_controller_dependencies import verify_controller_numerics, MANIFEST
from .schema import ContractError, canonical_bytes, digest

TASKS = ('D4.1', 'D4.2')


def verify_receipt(runtime, task, receipt):
    if (task not in TASKS or type(runtime) is not RuntimeBundle or runtime.kind != C2_KIND
            or runtime.manifest.sha256 != MANIFEST or type(receipt) is not dict):
        raise ContractError('Exact standalone D4 original numerical receipt required')
    current = verify_controller_numerics(runtime, task_id=task)
    if current != receipt:
        raise ContractError('Standalone D4 controller numerical receipt or bytes changed')
    return current


class D4ControllerFactory(ArtifactBackendFactory):
    """Legacy lifecycle, with an explicit immutable v2 dependency identity.

    Only this exact new type opts in. The original factory's default identity
    and all v1 configurations remain unchanged.
    """
    def __init__(self, runtime, *, task_id, controller_numerics, allowed_bindings,
                 launch_check, capture_bytes):
        self.task_id = task_id
        self._numerics = canonical_bytes(verify_receipt(runtime, task_id, controller_numerics)).decode()
        super().__init__(runtime, allowed_bindings=allowed_bindings,
                         launch_check=launch_check, capture_bytes=capture_bytes)
        self.backend_id = 'native-d4-controller-v2:' + digest(dict(
            original_backend_id=self.backend_id, task_id=task_id,
            controller_numerics=self.controller_numerics))

    @property
    def controller_numerics(self):
        return json.loads(self._numerics)

    def verify_controller(self):
        super().verify_controller()
        # Same existing live controller-check position, before allocation and
        # after awaits. No earlier successful snapshot substitutes this check.
        verify_receipt(self.runtime, self.task_id, self.controller_numerics)
