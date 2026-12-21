from pathlib import Path
import tempfile
import unittest

from caesrbench.runtime.local_archive import LocalArchive


class StreamedArchiveTests(unittest.TestCase):
    def test_select_collected_directory_and_freeze(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = LocalArchive(Path(temporary), max_submission_bytes=512*1024**2, max_files=4096)
            source = archive.path/'snapshot'
            source.mkdir()
            (source/'build_scene.py').write_text('def build_scene(asset_dir): pass\n')
            selected = archive.select_directory(source)
            self.assertEqual(selected['directory'], 'snapshot')
            self.assertEqual(archive.freeze(), selected)
            with self.assertRaises(ValueError):
                archive.select_directory(source)
            archive.write_results({'status': 'diagnostic'})

    def test_external_and_linked_sources_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = LocalArchive(root)
            source = root/'external'
            source.mkdir()
            (source/'data').write_text('never followed')
            with self.assertRaises(ValueError):
                archive.select_directory(source)
            (archive.path/'alias').symlink_to(source, target_is_directory=True)
            with self.assertRaises((OSError, ValueError)):
                archive.select_directory(archive.path/'alias')

    def test_size_policy_applies_to_streamed_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = LocalArchive(Path(temporary), max_submission_bytes=1)
            source = archive.path/'snapshot'
            source.mkdir()
            (source/'data').write_bytes(b'oversized')
            with self.assertRaises(ValueError):
                archive.select_directory(source)
