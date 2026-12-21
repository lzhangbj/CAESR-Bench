"""Resource and server-clock queue audit for current native construction."""
import json
from pathlib import Path
from caesrbench.runtime import d1_1_stages as shared


def resource_audit(task_id):
    if task_id.startswith('D3.5'):return shared.RESOURCE_AUDIT
    begin="subprocess.run(['/usr/bin/nvidia-smi'"
    start=shared.RESOURCE_AUDIT.index(begin);end=shared.RESOURCE_AUDIT.index('.stdout.strip()',start)+len('.stdout.strip()')
    return shared.RESOURCE_AUDIT[:start]+"None"+shared.RESOURCE_AUDIT[end:]

def queue_wait_seconds(root):
    """Server-clock queue duration; unavailable evidence stays None, not zero."""
    from datetime import datetime
    try:
        created=json.loads((Path(root)/'backend/created.json').read_text())
        running=json.loads((Path(root)/'backend/running.json').read_text())
        timestamp=next(c['lastTransitionTime'] for c in running['status']['conditions'] if c['type']=='PodScheduled' and c['status']=='True')
        parse=lambda value:datetime.fromisoformat(value.replace('Z','+00:00'))
        return max(0.,(parse(timestamp)-parse(created['metadata']['creationTimestamp'])).total_seconds())
    except (OSError,KeyError,ValueError,StopIteration,TypeError):return None
