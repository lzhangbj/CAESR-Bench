"""Bind a task adapter to its effective public contract without changing physics."""


def bind(gateway_type, contract, *, require_identity=False):
    digest = contract.digest
    class BoundGateway(gateway_type):
        def handle(self, request):
            with self._lock:
                if isinstance(request, dict) and any(
                    (require_identity or key in request) and request.get(key) != expected
                    for key, expected in (('protocol_version', contract.protocol_version),
                                          ('contract_sha256', digest))
                ):
                    return dict(ok=False, error=dict(code='contract_mismatch',
                        message='SDK and simulator contract differ; rebuild the public package.'),
                        protocol_version=contract.protocol_version, contract_sha256=digest)
                before_tick = self.tick
                out = super().handle(request)
                if isinstance(request, dict) and request.get("op") in ("step", "execute"):
                    actions = request.get("actions")
                    requested = 1 if request["op"] == "step" else len(actions) if isinstance(actions, list) else 0
                    out.setdefault("requested_actions", requested)
                    out.setdefault("executed_actions", max(0, self.tick-before_tick))
                if contract.mode == "policy" and isinstance(request, dict) and "protocol_version" in request:
                    from .d9_feedback import visible
                    out = visible(out, self.feedback_config)
                out.update(protocol_version=contract.protocol_version, contract_sha256=digest)
                return out
    return BoundGateway
