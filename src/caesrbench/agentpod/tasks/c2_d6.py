"""D6 evaluation on the shared C2 chain (D6.1, D6.3).

:class:`D6InvocationsEvaluation` is :class:`c2_stages.InvocationsEvaluation` with the two
things the D6 packages need that the D4-shaped chain lacks:

* ``load``: D6 publication packages carry no ``binding.json``; the binding identity is the
  canonical digest of the prepared ``static-input.json`` ``binding`` (and the profile's of its
  ``profile``), the same values the recorded ``invocations.json`` and the old acceptance hold.
* ``case``: the D6 judge config (``/stage/d6-judge.json``) reads
  ``accepted_inventory_sha256`` from the accepted receipt (``receipt_value`` with source
  ``accepted``), which ``c2_stages.resolve_template`` refuses. Here the value is computed on
  the host from the prevalidated, link-free copy of the submission
  (``harbor.schema.digest({path: sha256})``, the acceptance receipt's own definition) and put
  into a copy of the judge row as a literal before the unchanged chain runs.

:func:`decode` is the D6 consumer (``evaluate_c2.decode_d6`` = ``D6ArtifactAdapter._decode_row``)
with a host-built execution record in place of the old authenticated receipts.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from caesrbench.agentpod import evaluate_c2 as ec
from caesrbench.agentpod.evaluate_common import sha256_file
from caesrbench.agentpod.tasks.c2_stages import InvocationsEvaluation, inventory


def accepted_literals(row: dict, accepted: dict) -> dict:
    """Copy of ``row`` with every config ``receipt_value`` node of source ``accepted``
    replaced by a literal looked up in ``accepted``."""
    row = copy.deepcopy(row)

    def walk(node):
        kind = node.get('type')
        if kind == 'receipt_value' and node.get('source') == 'accepted':
            value = accepted
            for key in node['key']:
                value = value[key]
            return {'type': 'literal', 'value': value}
        if kind in ('object', 'array'):
            items = node['value'].items() if kind == 'object' else enumerate(node['value'])
            new = dict(node['value']) if kind == 'object' else list(node['value'])
            for k, v in items:
                new[k] = walk(v)
            return dict(node, value=new)
        return node
    for cfg in row['data_plan']['configs']:
        cfg['template'] = walk(cfg['template'])
    return row


def submission_receipt_values(submission: Path) -> dict:
    """``{'inventory_sha256': ...}`` of a host copy (regular files only, links refused)."""
    from caesrbench.harbor.schema import digest
    files = {rel: v['sha256'] for rel, v in inventory(Path(submission)).items()}
    return {'inventory_sha256': digest(files)}


def decode(task_id: str, report: dict, case: str, record: dict) -> dict:
    """D6 per-case consumer on one host-re-read ``native.json``."""
    if report.get('task_id') != task_id or report.get('case', report.get('case_id')) != case:
        raise ValueError('report task/case identity mismatch')
    evidence = [{'stage_id': 'execution', 'host_record': True, 'status': record['status'],
                 'capture_failures': record.get('capture_failures')}]
    data = ec.decode_d6(task_id, case, report, record['status'], evidence)
    return {'valid': data['status'] == 'evaluated', 'status': data['status'],
            'scores': {k: v['value'] for k, v in data['scores'].items()},
            'score_percent': report.get('score_percent'), 'evidence': evidence}


class D6InvocationsEvaluation(InvocationsEvaluation):
    def load(self) -> dict:
        from caesrbench.harbor.schema import digest
        si = json.loads(self.path('static_input').read_bytes())
        inv = json.loads(self.path('invocations').read_bytes())
        if inv.get('schema') != ec.INVOCATIONS_SCHEMA:
            raise ValueError('unexpected invocations schema')
        binding_sha = digest(si['binding'])
        if inv['binding_sha256'] != binding_sha:
            raise ValueError('invocations belong to another binding')
        if inv['profile_sha256'] != digest(si['profile']):
            raise ValueError('invocations belong to another profile')
        return {'static_input': si, 'invocations': inv, 'binding_sha256': binding_sha}

    async def case(self, case: str, rows: dict, ctx: dict) -> dict:
        values = submission_receipt_values(ctx['submission'])
        rows = dict(rows, judge=accepted_literals(rows['judge'], values))
        return await super().case(case, rows, ctx)


def old_accepted_matches(ev: InvocationsEvaluation) -> bool:
    """The recorded invocations belong to the recorded old acceptance (receipt sha256)."""
    inv = json.loads(ev.path('invocations').read_bytes())
    return inv['accepted_receipt_sha256'] == sha256_file(ev.path('old_accepted') / 'acceptance.json')
