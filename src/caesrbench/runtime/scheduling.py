"""Queue policy of the cluster harness (public release: one queue, no cluster).

The Docker release runs every container on one host without a scheduler. These names stay for the
modules that import them; the helpers are pure and only shape Pod manifests that this release
never sends to a cluster.
"""
import os

POD_QUEUE_SECONDS = 24 * 60 * 60
QUEUE_FALLBACK_SECONDS = 300
QUEUE_PRIORITIES = {'training': 'default'}
QUEUE_PRIORITY_VALUES = {'training': 0}
QUEUE_ORDER = tuple(QUEUE_PRIORITIES)


def selected_queue_order(start=None):
    start = os.environ.get('CAESRBENCH_QUEUE_START', 'training') if start is None else start
    if not isinstance(start, str) or start not in QUEUE_PRIORITIES:
        raise ValueError('Unsupported benchmark starting queue: ' + str(start))
    return QUEUE_ORDER[QUEUE_ORDER.index(start):]


def apply_queue(pod, queue):
    priority = QUEUE_PRIORITIES[queue]
    pod['metadata'].setdefault('labels', {})['kueue.x-k8s.io/queue-name'] = queue
    pod['spec']['priorityClassName'] = priority
    pod['spec']['preemptionPolicy'] = 'Never'
    return pod


def queue_window(queue_seconds, index, queue_count=len(QUEUE_ORDER)):
    if index == queue_count - 1:
        return queue_seconds
    return min(QUEUE_FALLBACK_SECONDS, queue_seconds / len(QUEUE_ORDER))


def scheduling_errors(pod, *, expected_queue=None):
    queue = pod.get('metadata', {}).get('labels', {}).get('kueue.x-k8s.io/queue-name')
    spec = pod.get('spec', {})
    errors = []
    if queue not in QUEUE_PRIORITIES:
        errors.append('queue')
    elif spec.get('priorityClassName') != QUEUE_PRIORITIES[queue]:
        errors.append('priority')
    if expected_queue is not None and queue != expected_queue:
        errors.append('queue changed')
    if spec.get('preemptionPolicy') != 'Never':
        errors.append('preemption')
    return errors
