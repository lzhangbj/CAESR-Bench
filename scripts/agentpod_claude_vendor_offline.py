#!/usr/bin/env python3
"""Offline check of Claude Code on vendor endpoints; see
``src/caesrbench/agentpod/claude_vendor_offline.py``. No key, no network (``unshare -rnm``).

    python3 scripts/agentpod_claude_vendor_offline.py --work-dir DIR [--model M ...]
        [--answers tool,ok] [--then ok] [--no-resume]

Prints one summary per model (requests: model, effort fields, tools; hosts tried via proxy, DNS,
connect). Exit 0 when every request names the model and no host other than the stub was tried.
"""
import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from caesrbench.agentpod import claude_vendor_offline as o, cli_adapters as ca, routes  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--work-dir', type=Path, required=True)
    ap.add_argument('--model', action='append', choices=sorted(ca.CLAUDE_VENDOR_ENDPOINTS))
    ap.add_argument('--answers', default='tool,ok', help=f'stub answers in order: {sorted(o.TOOL_CALLS)} '
                    f'ok {sorted(o.ERRORS)}')
    ap.add_argument('--then', default='ok', help='answer after the list')
    ap.add_argument('--no-resume', action='store_true')
    a = ap.parse_args(argv)
    a.work_dir.mkdir(parents=True, exist_ok=True)
    bundle = routes.bundle_root() / routes.ROUTES['claude'].bundle
    ok = True
    for i, model in enumerate(a.model or list(ca.CLAUDE_VENDOR_ENDPOINTS)):
        r = o.check(model, a.work_dir.resolve() / f'{i}-{model.replace("/", "_")}', bundle,
                    answers=tuple(x for x in a.answers.split(',') if x), then=a.then, resume=not a.no_resume)
        good = (all(q['model'] == model for q in r['requests']) and not r['proxy_requests']
                and not r['dns_names'] and r['connect_addrs'] == [f'127.0.0.1:{o.STUB_PORT}'])
        ok &= good
        print(json.dumps({'model': model, 'ok': good, 'inner': r['inner'],
                          'requests': [{k: q[k] for k in ('model', 'max_tokens', 'thinking', 'output_config', 'answer')}
                                       for q in r['requests']],
                          'tools': sorted({t for q in r['requests'] for t in q['tools']}),
                          'proxy': r['proxy_requests'], 'dns': r['dns_names'], 'connect': r['connect_addrs']}))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
