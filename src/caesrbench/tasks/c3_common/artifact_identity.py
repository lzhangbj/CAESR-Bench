"""Contract identity for newly frozen artifacts; legacy receipts stay readable."""


def identity(profile, *, context=None):
    from .effective_contract import resolve
    contract = resolve(profile) if context is None else resolve(profile, context=context)
    return dict(protocol_version=contract.protocol_version, contract_sha256=contract.digest)


def validate(receipt, profile, *, context=None):
    expected = identity(profile) if context is None else identity(profile, context=context)
    present = set(expected) & set(receipt)
    if (context is not None or present) and any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError('Frozen artifact contract does not match the evaluator')
