import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from mathpaperverifier.components import catalogue_transport as transport
from mathpaperverifier.core.contracts import ContractError, load_json
from mathpaperverifier.core.files import freeze_tree


class CatalogueTransport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "work"
        self.dir = self.root / "audit"
        self.dir.mkdir(parents=True)
        self.value = {"complete": True, "declarations": [{"type": "∀ x, x = x", "name": "M.lemma"}]}

    def pack(self):
        with patch.object(transport, "THRESHOLD", 1):
            (self.dir / "stdout.jsonl").write_bytes(transport.pack(self.value, self.dir))

    def test_snapshot_and_cache_are_path_independent(self):
        self.pack()
        other = self.root.parent / "receipts"
        freeze_tree(self.root, other)
        self.assertEqual(load_json(transport.catalogue_path(other)), self.value)
        self.assertEqual(load_json(transport.catalogue_path(self.root)), self.value)
        with self.assertRaises(ContractError):
            transport.catalogue_path(self.root, isolated=True)

    def test_reject_mutation_and_wrong_stdout(self):
        self.pack()
        path = transport.catalogue_path(self.root)
        path.write_bytes(path.read_bytes() + b"!")
        with self.assertRaises(ContractError):
            transport.catalogue_path(self.root)
        path.write_bytes(path.read_bytes()[:-1])
        (self.dir / "stdout.jsonl").write_text("{}")
        with self.assertRaises(ContractError):
            transport.catalogue_path(self.root)

    def test_small_and_existing_catalogues(self):
        (self.dir / "stdout.jsonl").write_bytes(transport.pack(self.value, self.dir))
        self.assertEqual(load_json(transport.catalogue_path(self.root, isolated=True)), self.value)
        self.assertFalse((self.dir / transport.NAME).exists())
