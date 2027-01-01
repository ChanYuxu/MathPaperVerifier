from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, MagicMock
import gzip
import os

from mathpaperverifier.core.contracts import ContractError
from mathpaperverifier.web.drafts import preview
from mathpaperverifier.components.tex_preview import line_pages
from mathpaperverifier.presentation import page


class ReadingNavigation(TestCase):
    def test_local_physical_pages_only(self):
        with TemporaryDirectory() as td:
            root=Path(td); src=root/"paper.tex"; p=root/"mpv-reading.synctex.gz"
            src.write_text("test")
            with gzip.open(p,"wb") as stream:
                stream.write(b"Input:1:./paper.tex\nInput:2:../system/file.tex\nInput:3:missing.tex\n"
                            b"{1\nx1,12:2200,7700\nh1,13:1,2\nx2,55:1,1\ng3,88:1,1\n}1\n"
                            b"{2\nx1,13:1011,120021\n(1,21:100,200\n}2\n")
            self.assertEqual(line_pages(root,src,["paper.tex"]),{"paper.tex":{"12":1,"21":2}})
            p.write_bytes(b"corrupt")
            self.assertEqual(line_pages(root,src,["paper.tex"]),{})

    def test_live_drafts_excluded_from_publication(self):
        data={"title":"Demo"}
        self.assertIn("/api/draft?",page(data,live=True))
        self.assertNotIn("/api/draft?",page(data))
        self.assertNotIn("/api/draft?",page(dict(data,read_only=True),live=True))

    def test_active_attempt_only_no_hidden_files_links_stale_read_or_path_input(self):
        with TemporaryDirectory() as td, patch("mathpaperverifier.web.drafts.Store") as store:
            run=Path(td)
            attempt="2"*32
            project=run/"work"/attempt/"project"
            (project/"Support").mkdir(parents=True)
            (project/".lake").mkdir()
            source=project/"Support/Body.lean"
            source.write_text("theorem t : True := trivial")
            secret=run/"Outside.lean";secret.write_text("private")
            (project/".lake/Hidden.lean").write_text("private")
            (project/"Secret.lean").symlink_to(secret)
            (project/"Loop").symlink_to(run)
            os.link(secret,project/"Alias.lean")
            obj=store.return_value
            obj.jobs.return_value=[{"id":"primary_draft","state":"running","attempt":attempt}]
            obj.control.return_value="running"
            obj.events.return_value=[{"at":1,"kind":"author_file_check","payload":{
                "attempt":attempt,"job":"primary_draft","file":"Support/Body.lean","ok":False}}]
            index=preview(run,attempt)
            self.assertTrue(index["advisory_only"])
            self.assertIsNone(index["source"])
            self.assertEqual([r["file"] for r in index["files"]],["Support/Body.lean"])
            row=index["files"][0]
            self.assertEqual(row["last_feedback"]["outcome"],"failed")
            obj.events.return_value.append({"at":2,"kind":"author_file_check","payload":{
                "attempt":attempt,"job":"primary_draft","file":"Main.lean","ok":True,
                "import_feedback":[{"file":row["file"],"ok":True,"reused":False}]}})
            refreshed=preview(run,attempt)["files"][0]
            self.assertEqual(refreshed["last_feedback"]["via"],"Main.lean")
            self.assertEqual(refreshed["last_feedback"]["outcome"],"ok")
            self.assertEqual(preview(run,attempt,row["key"])["source"]["text"],source.read_text())
            with self.assertRaises(ContractError):
                preview(run,attempt,"../Outside.lean")
            with self.assertRaises(ContractError):
                preview(run,"0"*32,row["key"])
            source.write_text("changed")
            with self.assertRaises(ContractError):
                preview(run,attempt,row["key"])
            obj.control.return_value="paused"
            with self.assertRaises(ContractError):
                preview(run,attempt)
            obj.control.side_effect=["running","paused"]
            with self.assertRaises(ContractError):
                preview(run,attempt)

    def test_navigation_reads_manifest_size_and_hash_without_absolute_paths(self):
        from mathpaperverifier.core.contracts import digest,write_json
        from mathpaperverifier.core.files import tree_manifest
        from mathpaperverifier.pipeline.navigation import read_candidate,attach_navigation
        with TemporaryDirectory() as td:
            root=Path(td)
            project=root/"project"
            project.mkdir()
            (project/"Paper.lean").write_text("theorem ok : True := by trivial\n")
            index={"ok":dict(source_file="Paper.lean",source_range=[1,0,1,30],is_proof=True)}
            node=dict(id="N",kind="theorem",tex_label="t",source=dict(file="paper.tex"))
            write_json(root/"working-graph.json",dict(version="v",nodes=[node]))
            write_json(root/"candidate-map.json",{"N":["ok"]})
            write_json(root/"declarations.json",index)
            info=dict(project="project",manifest=digest(tree_manifest(project)),index_sha256=digest(index),
                      working_version="v")
            files=tree_manifest(root)
            saved={"candidate_snapshot":dict(artifact=td,result=dict(data=info),manifest=dict(files=files,sha256=digest(files)))}
            target={}
            read_candidate(saved,{"nodes":[node]},target)
            self.assertTrue(target["mappings"][0]["provisional"])
            self.assertEqual(target["mappings"][0]["proof_file"],"Paper.lean")
            (root/"candidate-map.json").write_text('{"N":["no"]}')
            with self.assertRaises(ContractError):
                read_candidate(saved,{},target)
            value=dict(evidence_bindings=dict(tex_preview={"sha256":"x"}),tex_preview={"pdf_sha256":"p"})
            supplement=dict(authority="navigation_only",pdf_sha256="p",preview_sha256="x",line_pages={"paper.tex":{"9":1}})
            attach_navigation(value,supplement)
            self.assertEqual(value["tex_preview"]["line_pages"],supplement["line_pages"])
            for changed in [dict(pdf_sha256="other"),dict(preview_sha256="new"),dict(authority="verified")]:
                with self.assertRaises(ContractError):
                    attach_navigation(value,dict(supplement,**changed))

    @patch("mathpaperverifier.web.drafts.Store")
    def test_independent_sections_and_private_reader_attempts(self, store):
        with TemporaryDirectory() as td:
            root=Path(td)
            db=store.return_value
            db.control.return_value="running"
            rows=[]
            for idx,role in enumerate(("statements","proofs","proof_review","written_proof_review"),1):
                key=str(idx)*32
                rows.append(dict(id="node/test/"+role+":claim",state="running",attempt=key,spec={"role":role}))
                folder=root/"work"/key/"project"
                folder.mkdir(parents=True)
                (folder/"Main.lean").write_text("-- "+role)
            db.jobs.return_value=rows
            db.events.return_value=[dict(kind="author_module_built",at=1,payload={
                "attempt":"2"*32,"module":"Proof","job":rows[1]["id"]})]
            first=preview(root,"1"*32)
            self.assertIsNone(first["recent"])
            second=preview(root,"2"*32)
            self.assertEqual(second["recent"]["module"],"Proof")
            self.assertEqual(preview(root,"2"*32,second["files"][0]["key"])["source"]["text"],"-- proofs")
            with self.assertRaises(ContractError):
                preview(root,"2"*32,first["files"][0]["key"])
            for role in ("3","4"):
                with self.assertRaises(ContractError):
                    preview(root,role*32)
            db.jobs.side_effect=[rows,rows[1:]]
            with self.assertRaises(ContractError):
                preview(root,"1"*32,first["files"][0]["key"])
