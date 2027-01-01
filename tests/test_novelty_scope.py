from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from mathpaperverifier.components.final_delta import contribution_rechecks
from mathpaperverifier.components.inventory_assembly import section_load
from mathpaperverifier.components.scheduled_review import contribution_sources, POSITIVE_DECISIONS
from mathpaperverifier.core.contracts import ContractError, Context
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.policy import historical_limits, validate_literature_evidence
from mathpaperverifier.core.schemas import SCHEMAS, validate


class PriorEffects(TestCase):
    def setUp(self):
        self.claim = {"decision":"not_found","id":"A","reason":"Synthetic","limits":"Two named sources",
                      "priors":[],"adequacy":"supported","comparison":None}
        self.search = {"date":"2020-01-01","query":"example", "source":"library","url":"https://example.invalid"}
        self.limit = {"limitation":"Only a question was printed.","reason":"Used for problem wording only.",
                      "priority":"unaffected","correctness":"unaffected"}

    def test_historical_limit_cannot_supply_a_material_result(self):
        prior = {"proof_status":"not_available","statement_status":"partial","relation":"unclear"}
        self.assertTrue(list(historical_limits(self.claim,prior)))
        prior["impact"] = self.limit
        self.assertFalse(list(historical_limits(self.claim,prior)))
        for field in ("priority","correctness"):
            for status in ("material","unresolved"):
                self.assertTrue(list(historical_limits(self.claim,{**prior,"impact":{**self.limit,field:status}})))
        self.assertTrue(list(historical_limits(self.claim,{**prior,"relation":"same_result"})))
        self.assertTrue(list(historical_limits(self.claim,{**prior,"proof_status":"reviewed"})))

    def test_scoped_search_validation_and_primary_binding(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"prior").write_text("Question")
            doc = {"file":"prior","locator":"p. 2","excerpt":"Question"}
            prior = {"proof_status":"not_available","proof_source":None,"date_source":doc,"statement_source":doc,
                     "publication_date":"1999","edition":"First","url":"https://example.invalid","title":"P",
                     "id":"old","statement_status":"partial","relation":"unclear","impact":self.limit}
            claims = [{**self.claim,"priors":[prior]},{**self.claim,"id":"B"}]
            record = {"searches":[{**self.search,"claims":["A"]}],"claims":claims,"comparisons":[],"problem_reviews":[]}
            inv = {"contributions":[{"id":k,"kind":"result"} for k in "AB"],"nodes":[],"problems":[]}
            inputs = {"inventory":{"result":{"data":inv}}, "literature":{"result":{"data":record},
                      "artifact":str(root),"manifest":{"files":tree_manifest(root)}}}
            context = Context(root,root,"test",{"check_novelty":True},inputs,lambda:False,lambda *_:None)
            validate(record,SCHEMAS["literature"])
            with self.assertRaisesRegex(ContractError,"Every contribution"):
                validate_literature_evidence(record,context)
            record["searches"].append(self.search)
            validate_literature_evidence(record,context)
            a,b = [contribution_sources(inputs,r) for r in claims]
            self.assertEqual(len(a["searches"]),2)
            self.assertEqual(b["searches"],[self.search])
            (root/"prior").write_text("Different question")
            inputs["literature"]["manifest"]["files"]=tree_manifest(root)
            self.assertNotEqual(a,contribution_sources(inputs,claims[0]))
            self.assertEqual(b,contribution_sources(inputs,claims[1]))
            record["searches"][0]["claims"]=["unregistered"]
            with self.assertRaisesRegex(ContractError,"unregistered"):
                validate_literature_evidence(record,context)

    def test_open_contribution_propagates_only_to_related_evidence(self):
        def value(key):
            evidence = {"author_claim":{"id":key},"assessment":{"priors":[]},
                        "primary_files":{"source":{"statement":{"sha256":key}}},"historical_bridges":{},
                        "searches":[{"claims":[key]}]}
            return {"evidence":evidence,"nodes":[key]}
        units = {key:value(key) for key in "ABCD"}
        units["B"]["evidence"]["primary_files"] = deepcopy(units["A"]["evidence"]["primary_files"])
        units["C"]["nodes"]=["B"]
        review = {"checks":[{"aspect":"contribution","item":"A","decision":"unresolved"}]}
        self.assertEqual(contribution_rechecks(units,review,POSITIVE_DECISIONS),set("ABC"))
        review["findings"]=[{"scope":"source"}]
        self.assertEqual(contribution_rechecks(units,review,POSITIVE_DECISIONS),set("ABCD"))

    def test_inventory_load_is_lexical_and_counts_cross_section_references_once(self):
        value = section_load(r"\section{A}\label{one}\section{B}\begin{proof}\ref{one} \ref{one}\end{proof}")
        self.assertEqual(value["cross_section_links"],1)
        self.assertGreater(value["proof_characters"],0)
