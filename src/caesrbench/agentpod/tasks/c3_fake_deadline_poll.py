"""Model-free deadline probe run by the fake agent inside the agent Pod.

``python3 /opt/caesrbench/cli/fake/c3_fake_deadline_poll.py [d8|d9]`` -- calls ``observe``
through the public low-level client (``/public/c3_rpc.py``, over the network, with the
identity fields of ``/public/task.json`` as the SDK sends them) until the process
is killed: every 5 s, every 0.25 s once less than 20 s are left before the session deadline
(``/work/.caesrbench/deadline.json``). Each call appends one JSON line to ``/work/poll.jsonl`` (and ``/logs/agent/poll.jsonl``):
local send/receive time, ``ok``, error code, the front's ``time_left_s``, the server's own
remaining seconds when the observation carries them (``observation.budget.remaining_seconds``),
and the session's remaining seconds by the deadline file. ``d8`` asks for no images. Never exits
on its own (a connection error is recorded and the loop continues).
"""
import json
import sys
import time
from datetime import datetime

sys.path.insert(0, '/public')

OUT = '/work/poll.jsonl'
COPY = '/logs/agent/poll.jsonl'          # pulled with the agent logs
SLOW, FAST, FAST_BELOW = 5.0, 0.25, 20.0


def session_deadline():
    with open('/work/.caesrbench/deadline.json') as fh:
        d = json.load(fh)
    if 'deadline_epoch' in d:
        return float(d['deadline_epoch'])
    return datetime.fromisoformat(d['deadline_utc'].replace('Z', '+00:00')).timestamp()


def server_remaining(reply):
    obs = reply.get('observation') if isinstance(reply, dict) else None
    budget = obs.get('budget') if isinstance(obs, dict) else None
    if isinstance(budget, dict):
        return budget.get('remaining_seconds')
    return None


def main(argv):
    import c3_rpc
    mode = argv[1] if len(argv) > 1 else 'd9'
    extra = {'include_images': False} if mode == 'd8' else {}
    deadline = session_deadline()
    with open('/public/task.json') as fh:      # identity fields, as the SDK sends them
        task = json.load(fh)
    extra.update({k: task[k] for k in ('protocol_version', 'contract_sha256')})
    client = None
    n = 0
    with open(OUT, 'a') as fh, open(COPY, 'a') as copy:
        while True:
            n += 1
            t_send = time.time()
            row = {'n': n, 't_send': t_send, 'session_left_s': round(deadline - t_send, 3)}
            try:
                if client is None:
                    client = c3_rpc.Client(retries=1)
                r = client.call('observe', **extra)
                err = r.get('error')
                row.update(ok=r.get('ok'), error=err.get('code') if isinstance(err, dict) else err,
                           time_left_s=r.get('time_left_s'), server_remaining_s=server_remaining(r))
            except Exception as exc:  # noqa: BLE001 - recorded, loop continues
                row.update(ok=None, exception='%s: %s' % (type(exc).__name__, str(exc)[:200]))
                if client is not None:
                    try:
                        client.close()
                    except Exception:  # noqa: BLE001
                        pass
                client = None
            row['t_recv'] = time.time()
            line = json.dumps(row, sort_keys=True) + '\n'
            for f in (fh, copy):
                f.write(line)
                f.flush()
            left = deadline - time.time()
            time.sleep(FAST if left < FAST_BELOW else min(SLOW, max(FAST, left - FAST_BELOW)))


if __name__ == '__main__':
    main(sys.argv)
