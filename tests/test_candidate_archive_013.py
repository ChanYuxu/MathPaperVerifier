from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import importlib.util
from zipfile import ZipFile

from mathpaperverifier.core.contracts import ContractError, digest
from mathpaperverifier.core.files import tree_manifest, file_binding
from mathpaperverifier.pipeline.bundles import candidate_zip


def diagnostic():
    file = Path(__file__).resolve().parents[1] / "scripts/check_candidate_snapshot.py"
    spec = importlib.util.spec_from_file_location("check_candidate_snapshot",file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CandidateArchive(TestCase):
    def test_source_identity_and_private_file_boundary(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            (project / "Main.lean").write_text("example : True := trivial\n")
            (project / "internal.txt").write_text("omit")
            receipt = {"manifest":digest(tree_manifest(project))}
            receipt["zip_sha256"] = candidate_zip(root, receipt)
            dst = root / "copy"
            self.assertEqual(diagnostic().unpack(root,receipt,dst), ["internal.txt"])
            self.assertEqual(list(dst.iterdir()),[dst / "Main.lean"])
            with ZipFile(root/"candidate.zip","a") as z:
                z.writestr("project/../extra","forbidden")
            with self.assertRaisesRegex(ContractError,"Different"):
                diagnostic().unpack(root,receipt,root/"invalid")
            receipt["zip_sha256"] = file_binding(root/"candidate.zip")["sha256"]
            with self.assertRaisesRegex(ContractError,"foreign"):
                diagnostic().unpack(root,receipt,root/"invalid")
            self.assertFalse((root/"extra").exists())

