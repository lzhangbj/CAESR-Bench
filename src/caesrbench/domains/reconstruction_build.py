"""Untrusted program exporter. Run only inside the development sandbox.

The independent judge consumes the exported numeric reconstruction, never this
module or the submitted Python. The existing legacy animation exporter is intact.
"""
import argparse
import importlib.util
from pathlib import Path
import sys

from .animation_capture import canonical_bytes, parse_json
from .reconstruction_capture import MAX_BYTES, validate_reconstruction


def build(submission, public, output):
    submission, public, output = Path(submission).resolve(), Path(public).resolve(), Path(output)
    program = submission / 'build_reconstruction.py'
    if not program.is_file():
        raise ValueError('Missing build_reconstruction.py')
    templates = parse_json((public / 'assets.json').read_bytes())
    contract = parse_json((public / 'scene_contract.json').read_bytes())
    # Deliberately executes only on the untrusted side of the stage boundary.
    # Returning apparently valid data here does not replace independent judging.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(submission))
    spec = importlib.util.spec_from_file_location('_submitted_reconstruction', program)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        result = module.build_reconstruction(public)
        if hasattr(result, 'to_capture'):
            result = result.to_capture()
        validate_reconstruction(result, contract, templates)
        data = canonical_bytes(result)
        if len(data) > MAX_BYTES:
            raise ValueError('Export exceeds 512 MiB')
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
    finally:
        sys.path.pop(0)
    return output


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--submission', required=True, type=Path)
    p.add_argument('--public', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    args = p.parse_args(argv)
    build(args.submission, args.public, args.output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
