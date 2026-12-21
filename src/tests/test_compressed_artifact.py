import gzip
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from caesrbench.runtime import artifact_transport as transfer
from caesrbench.runtime import compressed_artifact as codec


class CompressedArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        (self.source / 'empty').touch()
        (self.source / 'large').write_bytes(b'abc' * codec.CHUNK_BYTES)
        (self.source / 'nested').mkdir()
        (self.source / 'nested/asset').write_bytes(bytes(range(256)) * 3000)
        self.manifest = transfer.snapshot(self.source)
        self.wire = self.root / 'wire.gz'
        self.receipt = codec.pack(self.source, self.wire, self.manifest)

    def test_streaming_roundtrip_and_receipt(self):
        self.assertLess(self.receipt['bytes'], self.receipt['expanded_bytes'] // 20)
        received = self.root / 'received.gz'
        received.touch()
        with self.wire.open('rb') as stream:
            offset = 0
            while block := stream.read(codec.CHUNK_BYTES):
                codec.append_wire(received, self.receipt, offset, block)
                offset += len(block)
        codec.unpack(received, self.root / 'output', self.manifest, self.receipt)
        self.assertEqual(transfer.snapshot(self.root / 'output'), self.manifest)

    def test_inventory_and_wire_hashes(self):
        changed = {**self.manifest, 'empty': {'bytes': 0, 'sha256': '0' * 64}}
        with self.assertRaisesRegex(ValueError, 'receipt'):
            codec.unpack(self.wire, self.root / 'bad', changed, self.receipt)
        raw = bytearray(self.wire.read_bytes())
        raw[-10] ^= 1
        self.wire.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, 'wire hash'):
            codec.unpack(self.wire, self.root / 'bad', self.manifest, self.receipt)

    def assert_bad_stream(self, raw, message):
        path = self.root / ('malformed-' + str(len(list(self.root.iterdir()))))
        path.write_bytes(raw)
        receipt = {**self.receipt, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
        with self.assertRaisesRegex(ValueError, message):
            codec.unpack(path, Path(str(path) + '-out'), self.manifest, receipt)

    def test_truncation_trailing_data_and_second_member(self):
        raw = self.wire.read_bytes()
        self.assert_bad_stream(raw[:-3], 'truncated')
        self.assert_bad_stream(raw + b'extra', 'trailing')
        self.assert_bad_stream(raw + gzip.compress(b''), 'trailing')

    def test_bomb_wrong_file_bytes_and_missing_bytes(self):
        self.assert_bad_stream(gzip.compress(b'x' * (self.receipt['expanded_bytes'] + 1)),
                               'file hash|expanded byte')
        data = b''.join((self.source / name).read_bytes() for name in sorted(self.manifest))
        self.assert_bad_stream(gzip.compress(data + b'x'), 'expanded byte')
        self.assert_bad_stream(gzip.compress(data[:-1]), 'missing|size mismatch')
        self.assert_bad_stream(gzip.compress(b'z' * len(data)), 'file hash')

    def test_empty_package_content(self):
        source = self.root / 'only-empty'
        source.mkdir()
        (source / 'empty').touch()
        manifest = transfer.snapshot(source)
        wire = self.root / 'empty.gz'
        receipt = codec.pack(source, wire, manifest)
        codec.unpack(wire, self.root / 'empty-output', manifest, receipt)
        self.assertEqual(transfer.snapshot(self.root / 'empty-output'), manifest)

    def test_no_overwrite_or_out_of_order_append(self):
        with self.assertRaises(FileExistsError):
            codec.pack(self.source, self.wire, self.manifest)
        with self.assertRaises(ValueError):
            codec.append_wire(self.wire, self.receipt, 0, b'x')
        with self.assertRaises(FileExistsError):
            codec.unpack(self.wire, self.source, self.manifest, self.receipt)

    def test_mutated_source_not_packed(self):
        (self.source / 'large').write_bytes(b'z' * self.manifest['large']['bytes'])
        with self.assertRaisesRegex(ValueError, 'changed'):
            codec.pack(self.source, self.root / 'changed.gz', self.manifest)

    def test_incompressible_multichunk_and_expanded_budget(self):
        source=self.root/'random'
        source.mkdir()
        (source/'bytes').write_bytes(os.urandom(codec.CHUNK_BYTES*2+37))
        manifest=transfer.snapshot(source)
        wire=self.root/'random.gz'
        receipt=codec.pack(source,wire,manifest)
        self.assertGreater(receipt['bytes'],receipt['expanded_bytes'])
        codec.unpack(wire,self.root/'random-output',manifest,receipt)
        self.assertEqual(transfer.snapshot(self.root/'random-output'),manifest)
        with self.assertRaisesRegex(ValueError,'receipt'):
            codec.unpack(wire,self.root/'invalid-budget',manifest,
                         {**receipt,'expanded_bytes':receipt['expanded_bytes']+1})

    def test_empty_inventory_bomb_and_unsafe_inventory(self):
        manifest={'empty':{'bytes':0,'sha256':hashlib.sha256(b'').hexdigest()}}
        wire=self.root/'bomb.gz'
        data=gzip.compress(b'x'*(codec.CHUNK_BYTES*3))
        wire.write_bytes(data)
        receipt=dict(codec=codec.CODEC,bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),
                     inventory_sha256=codec.inventory_hash(manifest),expanded_bytes=0)
        with self.assertRaisesRegex(ValueError,'expanded byte limit'):
            codec.unpack(wire,self.root/'bomb-output',manifest,receipt)
        unsafe={'../outside':manifest['empty']}
        with self.assertRaisesRegex(ValueError,'path'):
            codec.unpack(wire,self.root/'escape',unsafe,receipt)
        self.assertFalse((self.root/'outside').exists())


if __name__ == '__main__':
    unittest.main()
