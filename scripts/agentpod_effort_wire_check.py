#!/usr/bin/env python3
"""Model-free wire check of model and effort for the scored models; see
``src/caesrbench/agentpod/effort_wire.py``. No real key, no network: each CLI runs in an
``unshare -rn`` namespace against a local stub.

    python3 scripts/agentpod_effort_wire_check.py --work-dir DIR --out RESULT.json [--model-slug S ...]
        [--effort LEVEL ... | --all-efforts]

Default effort high. Exit 0 only when every launched (model, level) PASSes (the wire shows the
requested model and level); a level the CLI does not define for a model is NOT-SUPPORTED (not launched).
"""
import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from caesrbench.agentpod import effort_wire, routes  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--work-dir', type=Path, required=True, help='new directory for per-model logs')
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--model-slug', action='append', choices=sorted(routes.MODELS))
    ap.add_argument('--bundle-root', type=Path, default=None, help='default: routes.bundle_root()')
    ap.add_argument('--parallel', type=int, default=4, choices=(1, 2, 3, 4))
    lv = ap.add_mutually_exclusive_group()
    lv.add_argument('--effort', action='append', choices=list(routes.EFFORTS), help='level (repeatable; default high)')
    lv.add_argument('--all-efforts', action='store_true', help='every level any route defines')
    a = ap.parse_args(argv)
    if a.work_dir.exists() and any(a.work_dir.iterdir()):
        ap.error(f'{a.work_dir} is not empty')
    a.work_dir.mkdir(parents=True, exist_ok=True)
    out = effort_wire.run_all(a.model_slug or list(routes.MODELS), a.work_dir.resolve(),
                              (a.bundle_root or routes.bundle_root()).resolve(), a.parallel,
                              None if a.all_efforts else (a.effort or [effort_wire.WANT_EFFORT]))
    a.out.write_text(json.dumps(out, indent=1, default=list) + '\n')
    for r in out['rows']:
        if r['result'] == 'NOT-SUPPORTED':
            print(f"{r['result']:13} {r['slug']:26} {r['requested_effort']:6} (CLI defines {r['supported_efforts']})")
            continue
        print(f"{r['result']:13} {r['slug']:26} {r['requested_effort']:6} wire {r['wire_main']} side {r['wire_side']} "
              f"record {r['cli_record']['status']} {r['cli_record']['efforts']}")
    print(json.dumps({'ok': out['ok'], 'out': str(a.out)}))
    return 0 if out['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
