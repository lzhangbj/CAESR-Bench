"""Errors at the public serialization and configuration boundary."""


class ContractError(ValueError):
    """An input violates a declared contract, not an evaluator implementation fault."""
