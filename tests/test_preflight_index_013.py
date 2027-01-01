from copy import deepcopy
from unittest import TestCase
from mathpaperverifier.components.source_author import review_index, review_items


class Docket(TestCase):
    def test_same_location_is_not_same_obligation(self):
        src = dict(file="manuscript.tex", start_line=21, end_line=22, excerpt="abc")
        compare = [{"source":src, "item":name, "independent_risks":[name]} for name in ("A","B")]
        report={"ok":True,"independent_census_preview":{"compare":compare,
                "passage_questions":{"compare":[{"file":src["file"],"lines":[21,22],
                "claim":"C","nearby_checks":[["D", "E"]]}]}}}
        original=deepcopy(report)
        index=review_index(report)
        self.assertTrue(index["advisory_only"])
        self.assertEqual(len(index["groups"]),1)
        resolved=review_items(report,index,[0])
        self.assertEqual(len(resolved),3)
        self.assertEqual([r[-1] for r in resolved[:2]],compare)
        self.assertEqual(resolved[-1][-1]["nearby_checks"],[["D", "E"]])
        self.assertEqual(report,original)
        with self.assertRaises(ValueError):
            review_items(report,index,[-1])
        with self.assertRaises(ValueError):
            review_items({**report,"ok":False},index,[0])
        index["groups"][0]["items"].pop()
        with self.assertRaises(ValueError):
            review_items(report,index,[0])

    def test_same_words_at_different_anchors_keep_separate_review_sites(self):
        rows=[{"claim":"A","file":name,"start_line":3,"end_line":4} for name in ("a.tex","b.tex")]
        report={"first_pass":{"items":rows},"nonfatal":[]}
        index=review_index(report)
        self.assertEqual(len(index["groups"]),2)
        self.assertEqual(review_items(report,index,[1]),[["first_pass.items",1,rows[1]]])
