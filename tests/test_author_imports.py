"""Local navigation has no authority over the Lean audit."""
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.components.author_imports import imports_for, import_advice
from mathpaperverifier.components.author_library import find_declarations
from mathpaperverifier.cli import parser


@unittest.skipUnless(shutil.which("rg"), "ripgrep required for local source navigation")
class NarrowImports(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.plan = {
            "lockfile_sha256": "lock",
            "toolchain": "lean",
            "libraries": [
                {"name":"project", "kind":"working_project", "path":str(self.root / "shadow")},
                {"name":"forms", "kind":"git", "path":str(self.root), "revision":"abc"},
                {"name":"optional", "kind":"path", "available":False, "revision":None}
            ]}
        (self.root / "Base.lean").write_text(
            "namespace P\n@[simp] protected theorem lift₂' : True := trivial\nend P\n"
            "theorem _root_.X.full : True := trivial\nlemma X.full' : True := trivial\n"
            "def ok? := true\nexample : True := trivial\n")
        (self.root / "Other.lean").write_text("lemma Q.lift₂' : True := trivial\n")
        self.idx = self.root / ".lake/build/lib/lean/Base.ilean"
        self.idx.parent.mkdir(parents=True)
        self.index = {"module":"Base", "version":5, "decls":{"P.lift₂'":[0,0,0,0,1,10,1,15]}}
        self.idx.write_text(json.dumps(self.index))

    def test_exact_names_and_one_scan(self):
        import subprocess
        original = subprocess.run
        with patch("mathpaperverifier.components.author_imports.subprocess.run", wraps=original) as run:
            result = imports_for(self.plan, "P.lift₂' X.full,ok? X.full none")
            self.assertEqual(run.call_count,1)
        self.assertEqual(result["authority"], "local-source-candidates")
        self.assertTrue(result["requires_lean_check"])
        self.assertEqual(result["not_located"],["none"])
        self.assertEqual(result["unavailable"],["optional"])
        self.assertEqual(result["matches"]["P.lift₂'"][0]["evidence"],"source_and_index")
        self.assertEqual(result["matches"]["P.lift₂'"][0]["module_hint"],"Base")
        self.assertEqual([q["line"]for q in result["matches"]["X.full"]],[4])
        self.assertEqual(result["matches"]["ok?"][0]["revision"],"abc")

    def test_disambiguation_and_metadata_fail_closed(self):
        result = imports_for(self.plan,"lift₂'", "forms")
        self.assertEqual(result["ambiguous"],["lift₂'"])
        self.assertEqual([a["module_hint"]for a in result["matches"]["lift₂'"]],["Base","Other"])
        for value in ({**self.index,"module":"Other"},{**self.index,"version":4},
                      {**self.index,"decls":{"P.lift₂'":[0]*8}},None):
            with self.subTest(meta=value):
                self.idx.write_text(json.dumps(value) if value else "{")
                self.assertEqual(imports_for(self.plan,"P.lift₂'")["not_located"],["P.lift₂'"])

    def test_no_user_pattern_or_unpinned_library(self):
        for query in ["", "  ", ".*", "../path", "Foo;ls", "A.B|C", " ".join(f"x{n}" for n in range(17))]:
            with self.subTest(query=query), self.assertRaises(ContractError):
                imports_for(self.plan,query)
        for lib in ("project","not-installed"):
            with self.assertRaises(ContractError):
                imports_for(self.plan,"ok?",lib)

    def test_not_a_complete_index(self):
        for i in range(14):
            (self.root / ("M"+str(i)+".lean")).write_text("def clash := True\n")
        result = imports_for(self.plan,"clash")
        self.assertEqual(result["truncated"],["clash"])
        self.assertEqual(len(result["matches"]["clash"]),8)

    def test_request_requires_an_active_author(self):
        args = parser().parse_args(["find-author-declarations",str(self.root),"attempt","--imports","ok? X.full"])
        self.assertTrue(args.imports)
        with patch("mathpaperverifier.components.author_library.active_author",side_effect=ContractError("expired")):
            with self.assertRaisesRegex(ContractError,"expired"):
                find_declarations(self.root,"attempt",args.query,imports=True)
        with patch("mathpaperverifier.components.author_library.active_author",return_value=(None,self.root)), \
             patch("mathpaperverifier.components.author_library.library_plan",return_value=self.plan):
            self.assertEqual(set(find_declarations(self.root,"attempt",args.query,imports=True)["matches"]),{"ok?","X.full"})

    def test_only_stable_positive_import_hits_are_reused(self):
        import subprocess
        self.plan["libraries"][1]["revision"]="a"*40
        def hints():
            return imports_for(self.plan,"X.full","forms",work=self.root)
        with patch("mathpaperverifier.components.author_imports.subprocess.run",wraps=subprocess.run) as search:
            original=hints()
            self.assertTrue(original["matches"]["X.full"])
            self.assertEqual(hints(),original)
            self.assertEqual(search.call_count,1)
            self.plan["lockfile_sha256"]="changed-lock"
            hints()
            self.assertEqual(search.call_count,2)
            (self.root/"Base.lean").write_text("def unrelated := 1\n")
            self.assertEqual(hints()["not_located"],["X.full"])
            hints()
            self.assertEqual(search.call_count,4)

    def test_advice_bound_to_actual_importing_module(self):
        request = SimpleNamespace(project=self.root.resolve(), direct=True, modules={"A":"A.lean","B":"B.lean"})
        rec = {"argv":["lean", "A.lean"],"elapsed_seconds":30}
        (self.root / "B.lean").write_text("import Mathlib\n")
        (self.root / "A.lean").write_text("-- import Mathlib\nimport Mathlib.Data.Finset.Basic\n")
        self.assertEqual(import_advice(request,rec),{})
        (self.root / "A.lean").write_text("import Mathlib\n")
        self.assertEqual(import_advice(request,rec)["wide_import"]["file"],"A.lean")
        self.assertEqual(import_advice(request,{**rec,"elapsed_seconds":1}),{})
        self.assertEqual(import_advice(request,{**rec,"argv":["lean","Unknown.lean"]}),{})
        request.project = self.root/"project"
        request.project.mkdir()
        (self.root/".runtime").mkdir(exist_ok=True)
        (self.root/".runtime/AuthorFrontend.lean").touch()
        (request.project/"B.lean").write_text("import Mathlib.Algebra.Group.Basic\n")
        feedback = import_advice(request,{**rec, "argv":["lean","B.lean"]})
        self.assertNotIn("wide_import", feedback)
        self.assertEqual(feedback["draft_feedback"]["argv"], ["python3","mpv_probe.py","--once","B.lean"])
        self.assertTrue(feedback["draft_feedback"]["advisory_only"])
        request.direct = False
        self.assertEqual(import_advice(request,rec),{})
