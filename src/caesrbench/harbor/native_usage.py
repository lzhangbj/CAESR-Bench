"""Bounded numeric accounting from Claude's native stream, without transcripts.

An interrupted CLI may never emit its aggregate result. In that case message
usage is explicitly partial, never an estimate of API calls or billing.
"""
from __future__ import annotations

import math
import re


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


def _cost(value):
    return value if type(value) in (int, float) and 0 <= value <= 10**30 and math.isfinite(value) else None


def _model(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", value) else None


def _usage(value, *, camel=False):
    if not isinstance(value, dict):
        return None
    names = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens") if camel else (
        "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    counts = [_count(value.get(key, 0) if i >= 2 else value.get(key)) for i, key in enumerate(names)]
    if any(v is None for v in counts):
        return None
    inputs, outputs, read, created = counts
    return dict(n_input_tokens=inputs + read + created, n_cache_tokens=read,
                n_output_tokens=outputs, cache_creation_input_tokens=created)


def _sum(rows):
    return {key: sum(row[key] for row in rows) for key in (
        "n_input_tokens", "n_cache_tokens", "n_output_tokens", "cache_creation_input_tokens")}


class NativeUsage:
    def __init__(self):
        self.messages = {}
        self.result = None
        self.result_models = None
        self.cost = None
        self.issues = set()

    def observe(self, event):
        if not isinstance(event, dict):
            return
        if event.get("type") == "assistant":
            message = event.get("message")
            if not isinstance(message, dict) or "usage" not in message:
                return
            identity, model = message.get("id"), _model(message.get("model"))
            usage = _usage(message.get("usage"))
            if not isinstance(identity, str) or not 0 < len(identity) <= 256 or not model or usage is None:
                self.issues.add("invalid_message_usage")
                return
            if identity not in self.messages and len(self.messages) >= 10000:
                self.issues.add("message_accounting_limit")
                return
            previous = self.messages.get(identity)
            if previous and previous[0] != model:
                self.issues.add("message_model_changed")
                return
            # Multiple assistant chunks for one message contain updated usage.
            self.messages[identity] = (model, usage)
        elif event.get("type") == "result":
            usage = _usage(event.get("usage"))
            if usage is None:
                self.issues.add("missing_or_invalid_result_usage")
                return
            if self.result is not None:
                self.issues.add("duplicate_result_usage")
                return
            self.result = usage
            self.cost = _cost(event.get("total_cost_usd"))
            models = event.get("modelUsage")
            if isinstance(models, dict) and 0 < len(models) <= 64:
                parsed = {}
                for name, value in models.items():
                    row = _usage(value, camel=True)
                    if not _model(name) or row is None:
                        self.issues.add("invalid_result_model_usage")
                        break
                    parsed[name] = dict(row, cost_usd=_cost(value.get("costUSD")))
                else:
                    # A breakdown is authoritative only if it reconciles.
                    if _sum(list(parsed.values())) == usage:
                        self.result_models = parsed
                    else:
                        self.issues.add("result_model_usage_mismatch")

    def receipt(self):
        complete = self.result is not None
        models = self.result_models
        if not complete:
            grouped = {}
            for name, usage in self.messages.values():
                grouped.setdefault(name, []).append(usage)
            models = {name: dict(_sum(rows), cost_usd=None) for name, rows in grouped.items()}
        totals = self.result if complete else (_sum([row for _, row in self.messages.values()]) if self.messages else None)
        return dict(schema="harbor-native-usage-v1", complete=complete,
                    source="cli_result" if complete else "observed_assistant_messages",
                    totals=totals, model_usage=models or None, cost_usd=self.cost,
                    observed_message_count=len(self.messages), provider_api_calls=None,
                    issues=sorted(self.issues))


def apply_context(context, receipt):
    """Copy measured values; missing observations remain null in Harbor."""
    usage = receipt.get("usage") if isinstance(receipt, dict) else None
    if not isinstance(usage, dict):
        return
    context.metadata = {**(context.metadata or {}), "caesrbench_native_usage": usage,
                        "caesrbench_native_route": receipt.get("route")}
    totals = usage.get("totals")
    if totals is not None:
        for key in ("n_input_tokens", "n_cache_tokens", "n_output_tokens"):
            setattr(context, key, totals[key])
    context.cost_usd = usage.get("cost_usd")
    if usage.get("model_usage"):
        from harbor.models.agent.context import ModelUsage
        context.model_usage = {name: ModelUsage(**{k: row[k] for k in (
            "n_input_tokens", "n_cache_tokens", "n_output_tokens", "cost_usd")})
            for name, row in usage["model_usage"].items()}
