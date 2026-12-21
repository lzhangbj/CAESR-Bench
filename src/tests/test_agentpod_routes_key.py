"""routes.read_api_key works without PyYAML (flat NAME: value files only)."""
from __future__ import annotations

import builtins
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from caesrbench.agentpod import routes


class FlatKeyFileTests(unittest.TestCase):
    def test_parser(self):
        p = routes.parse_flat_yaml
        self.assertEqual(p('# c\nA: x\nB: "y z"  # note\nC: \'q\'\n\nD: v # tail\n'),
                         {'A': 'x', 'B': 'y z', 'C': 'q', 'D': 'v'})
        for bad in ('A:\n  - x\n', 'A: |\n  x\n', 'A: "x\\n"\n', 'A: x\nA: y\n', ' A: x\n', 'A: [1]\n'):
            with self.assertRaises(routes.CredentialError) as cm:
                p(bad)
            self.assertNotIn('x', str(cm.exception).replace('fix', ''))   # content never echoed

    def test_read_without_pyyaml(self):
        real_import = builtins.__import__

        def no_yaml(name, *a, **k):
            if name == 'yaml':
                raise ImportError('no yaml')
            return real_import(name, *a, **k)

        base = os.environ.get('TMPDIR') or None
        with tempfile.TemporaryDirectory(dir=base) as d:
            f = Path(d) / 'k.yaml'
            f.write_text('ONE: abc\nTWO: "d e"\nEMPTY:\n')
            with mock.patch('builtins.__import__', no_yaml):
                self.assertEqual(routes.read_api_key(f, 'ONE'), 'abc')
                self.assertEqual(routes.read_api_key(f, 'TWO'), 'd e')
                for missing in ('EMPTY', 'THREE'):
                    with self.assertRaises(routes.CredentialError):
                        routes.read_api_key(f, missing)
            self.assertEqual(routes.read_api_key(f, 'ONE'), 'abc')           # PyYAML path (if installed)


if __name__ == '__main__':
    unittest.main()
