"""Display documentary scope separately from mathematical applicability."""
import tempfile
from pathlib import Path
from unittest import TestCase

from mathpaperverifier.pipeline.citation_materials import citation_materials
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.components.author_diagnostics import groups


class Scope(TestCase):
    def test_abstract_is_not_a_full_text_or_a_source_verdict(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'ref.json').write_text('{"message":{"abstract":"description"}}')
            (root/'paper.pdf').write_bytes(b'%PDF-1.4\n')
            uses=[dict(id=str(i),external='x',source_locator=locator,source_file=file)
                  for i,(locator,file) in enumerate([('Crossref message.abstract','ref.json'),
                  ('Abstract algebra, Thm 3','paper.pdf'),('§4','paper.pdf')])]
            packet={"ready":True,"inventory_sha256":"A","uses":uses}
            artifact={"result":{"data":packet},"manifest":{"files":tree_manifest(root)},"artifact":folder}
            saved={"citation_sources":artifact,"inventory":{"manifest":{"sha256":"A"},
                   "result":{"data":{"citation_uses":uses}}}}
            value=citation_materials(saved,[])
            self.assertEqual((value["stage"],value["documents"],value["abstract_count"]),("collected",2,1))
            self.assertFalse(value["assessment"])
            self.assertEqual([x["material"] for x in value["rows"]],["abstract","pdf","pdf"])
            packet["inventory_sha256"]="B"
            self.assertEqual(citation_materials(saved,[]),{})
            saved["citations"]=artifact
            checked=citation_materials(saved,uses[1:])
            self.assertEqual((checked["stage"],checked["abstract_count"],checked["documents"]),("recorded",0,1))
            self.assertNotIn("description",str(checked))

    def test_tactic_notation_and_missing_module_are_distinct(self):
        errors=groups(["A.lean:1:0: error: object file 'dir/Omega.olean' of module Example.Omega does not exist",
                       "A.lean:13:2: error: unknown tactic", "A.lean:21:2: error: unknown identifier 'u'"])
        self.assertEqual([e["family"] for e in errors],["module","tactic","name"])
