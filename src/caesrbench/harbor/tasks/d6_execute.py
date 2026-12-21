"""Expand D6.4 command from shared-authenticated, read-only accepted bytes.

This worker belongs inside the admitted execution guest. It adds no clock,
resource policy, shell or child supervisor; exec preserves the shared deadline.
The runtime provider must set the original working directory to /work.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path


def command(*, validator, public, submission, controls, output):
    spec = importlib.util.spec_from_file_location('_d64_original_validator', validator)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    contract = json.loads((Path(public)/'contract.json').read_text())
    if contract.get('task_id') != 'D6.4':
        raise ValueError('D6.4 public contract required')
    result = module.check(Path(submission), **contract['submission']['check_policy'])
    return (*result['command'], '--controls', str(controls), '--output', str(output))


def main():
    parser = argparse.ArgumentParser()
    for name in ('validator', 'public', 'submission', 'controls', 'output'):
        parser.add_argument('--'+name, required=True)
    argv = command(**vars(parser.parse_args()))
    os.execvp(argv[0], argv)


if __name__ == '__main__':
    main()
