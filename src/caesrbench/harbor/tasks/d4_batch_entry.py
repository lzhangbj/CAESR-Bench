"""D4.3/4 argv bridge. The shared executor owns isolation and the deadline.

No sandbox, retry, timer or child process is created here: exec replaces this
process with the accepted program. This file is not an execution admission.
"""
import argparse
import json
import os
from pathlib import Path
import sys


def command(task, submission, input_path, output_path):
    submission = Path(submission)
    if task == 'D4.3':
        argv = [sys.executable, str(submission / 'main.py')]
    elif task == 'D4.4':
        argv = json.loads((submission / 'submission.json').read_text())['command']
        if not isinstance(argv, list) or not argv or any(not isinstance(s, str) or not s or '\0' in s for s in argv):
            raise ValueError('Invalid accepted command')
        argv = [str(submission / s[len('/submission/'):]) if s.startswith('/submission/') else s for s in argv]
    else:
        raise ValueError('Expected D4.3 or D4.4')
    return [*argv, '--input', str(input_path), '--output', str(output_path)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('task', 'submission', 'input', 'output'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    argv = command(args.task, args.submission, args.input, args.output)
    os.chdir(args.submission)
    os.execvp(argv[0], argv)


if __name__ == '__main__':
    main()
