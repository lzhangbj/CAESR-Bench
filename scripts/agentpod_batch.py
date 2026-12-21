#!/usr/bin/env python3
"""Batch launcher for the scored agent-in-Pod runs; logic in caesrbench.agentpod.batch.

    PYTHONPATH=src python3 -B scripts/agentpod_batch.py plan --name N [--categories C1,C2] [--tasks ...]
        [--model-slugs ...] [--budgets 1800,3600] [--phase all|dev|eval] [--commit C]
    PYTHONPATH=src python3 -B scripts/agentpod_batch.py run --plan .cache/harbor/agentpod/batch/N/plan.json \\
        --commit C --max-gpus G --max-pods P --max-cells K --max-per-model M [--max-per-route R] \\
        --max-cost-usd X --max-unpriced U [--recover-stale] [--order model-round-robin|budget|task] [--dry] \\
        [--provider-loss-seconds 300 | --no-provider-throttle] [--assumed-cost SLUG=USD ...]
    PYTHONPATH=src python3 -B scripts/agentpod_batch.py status --state-dir .cache/harbor/agentpod/batch/N

Provider throttle: a finished cell whose run.json ``session`` shows more than
--provider-loss-seconds lost to provider errors, or ``early_exit_reason = provider_error_limit``,
caps its model at 1 concurrent cell for new launches; a second such cell of that model launched
after the cap took effect stops the model. --no-provider-throttle switches this off.

Assumed cost: --assumed-cost SLUG=USD counts USD per finished cell without a cost figure of
that model toward --max-cost-usd (not toward --max-unpriced); a measured figure always wins.

Credential entries: plan, run --dry and run check per model that the credential file has the entry its
launch uses (names only, never values); a model without it gets a CREDENTIAL line and its cells the verdict
credential_entry_missing (plan still exits 0, as for other non-runnable cells); run launches none of them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from caesrbench.agentpod.batch import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
