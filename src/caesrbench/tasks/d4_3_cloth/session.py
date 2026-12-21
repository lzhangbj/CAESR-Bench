"""Public development guide and submission/provider helpers for D4.3.

Execution belongs to scripts/d4_3_pilot and the shared Kubernetes/gVisor
backend. This module provides no local runner, GPU lease or fallback path.
"""

from pathlib import Path
from caesrbench.tasks.d4_1_rigid_collision.session import create_agent

DEVELOPMENT_TOOL_GUIDE = """Read /public/TASK.md. Build main.py --input PATH --output PATH
under /work/submission; validate public demo outputs with /public/protocol.py.
Use terminal/file/inspect_image tools, public_check for packaging, then explicit
submit. No hidden numeric feedback or historical d43-preview/JSONL interface.
"""


def tool_guide():
    return DEVELOPMENT_TOOL_GUIDE


def validate_submission(root):
    """Validate the batch ABI with the common complete-package allowance."""
    from caesrbench.tasks.c2_common.submission import check, MAX_SUBMISSION_BYTES
    receipt = check(Path(root), max_bytes=MAX_SUBMISSION_BYTES, kind='python_batch')
    return dict(receipt, status='structurally_valid', physics_tested=False,
                hidden_feedback=False)
