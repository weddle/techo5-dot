import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

import radar


class ModelInventoryTest(unittest.TestCase):
    def test_bundle_binds_paths_sidecars_and_graphs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'encoder').mkdir()
            graph = root / 'encoder/primed_encoder.int8-streaming.onnx'
            config = root / 'encoder/pryon.config'
            manifest = root / 'pryon.manifest'
            graph.write_bytes(b'graph' * 10000)
            config.write_bytes(b'original')
            manifest.write_bytes(b'manifest')
            inventory = hashlib.sha256()
            for path in (graph, config, manifest):
                inventory.update(path.relative_to(root).as_posix().encode() + b'\0')
                inventory.update(hashlib.sha256(path.read_bytes()).digest())

            def archive():
                stream = io.BytesIO()
                with tarfile.open(fileobj=stream, mode='w|') as dst:
                    radar._add_models(dst, root, inventory.hexdigest())
                stream.seek(0)
                return stream

            with tarfile.open(fileobj=archive()) as slot:
                for path in (graph, config, manifest):
                    name = 'usr/share/techo5/odyssey/' + path.relative_to(root).as_posix()
                    self.assertEqual(slot.extractfile(name).read(), path.read_bytes())
                    self.assertEqual(slot.getmember(name).mode, 0o600)

            for path in (graph, config, manifest):
                original = path.read_bytes()
                path.write_bytes(original + b'x')
                with self.assertRaisesRegex(ValueError, 'bundle SHA-256'):
                    archive()
                path.write_bytes(original)
            moved = config.rename(root / 'pryon.config')
            with self.assertRaisesRegex(ValueError, 'bundle SHA-256'):
                archive()
            config.symlink_to(moved)
            with self.assertRaisesRegex(ValueError, 'model link'):
                archive()
