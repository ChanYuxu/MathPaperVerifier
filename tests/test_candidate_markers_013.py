from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from mathpaperverifier.components.marker_feedback import misplaced, inspect
from mathpaperverifier.core.contracts import write_json
from mathpaperverifier.pipeline.navigation import step_links


class CandidateMarkerNavigation(TestCase):
    def test_comment_and_kind(self):
        text = ("/-\n-- mpv:step n fake comment\n-/\n-- mpv:step n separate explain the map\n"
                "def f := 1\n-- mpv:step n fact identity\ntheorem t : True := by trivial\n")
        self.assertEqual(misplaced(text),{"proof_marker_on_definition":[4]})

    def test_fresh_import_once(self):
        with TemporaryDirectory() as td:
            work=Path(td)
            root=work/"project"
            root.mkdir()
            (root/"Root.lean").write_text("import A")
            (root/"A.lean").write_text("-- mpv:certificate case1\ndef f := 1\n")
            write_json(work/"receipt.json",{"exit_code":0,"argv":["lean","A.lean"]})
            self.assertFalse(inspect(work,root,"Root.lean",[{"path":"receipt.json","reused":True}]))
            info=inspect(work,root,"Root.lean",[{"path":"receipt.json","reused":False}]*2)
            self.assertTrue(info["advisory_only"])
            self.assertEqual(info["by_file"]["A.lean"],{"proof_marker_on_definition":[1]})

    def test_compiler_bounds_and_current_id(self):
        entry={"node":"N","step":"s","declarations":["t"],"file":"T.lean","start_line":2,"end_line":2}
        dec={"is_proof":True,"source_range":[1,0,3,0],"source_file":"T.lean"}
        inventory={"nodes":[{"id":"N","proof_steps":[{"id":"s"}]}]}
        def links(*args,decl=dec,provisional=True):
            return step_links(list(args),{"t":decl},inventory,[{"node":"N","provisional":provisional}],
                              {"T.lean":"theorem t : True := by\n  trivial\n"})
        self.assertEqual(links(entry),[dict(entry,provisional=True)])
        self.assertFalse(links(entry,entry))
        self.assertFalse(links(entry,provisional=False))
        for bad in (dict(entry,node="X"),dict(entry,step="other"),dict(entry,end_line=3),dict(entry,file="X.lean")):
            self.assertFalse(links(bad))
        for bad in (dict(dec,is_proof=False),dict(dec,partial=True),dict(dec,unsafe=True)):
            self.assertFalse(links(entry,decl=bad))

