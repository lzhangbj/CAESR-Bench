"""Public structural self-check. Contains no response, private score or contact law."""
import argparse
import json
from pathlib import Path
import sys
import zipfile
import numpy as np

if (Path(__file__).parent / 'support/validation.py').is_file():
    from support.validation import validate_observables
    from support.output_io import load_observables
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
    from caesrbench.tasks.d5_3_chain.validation import validate_observables
    from caesrbench.tasks.d5_3_chain.output_io import load_observables


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    try:
        validate_observables(load_observables(args.output), np.arange(385) / 48, 58)
    except (ValueError, KeyError, OSError, EOFError, zipfile.BadZipFile) as error:
        print(json.dumps(dict(structurally_valid=False, correctness_feedback=False,
                              reason=str(error))))
        return 1
    print(json.dumps(dict(structurally_valid=True, correctness_feedback=False)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
