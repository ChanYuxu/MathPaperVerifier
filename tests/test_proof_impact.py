"""Exact proof and citation invalidation. No manuscripts or paid workers."""
from copy import deepcopy
from unittest import TestCase

from mathpaperverifier.components.final_delta import citation_basis, citation_rechecks
from mathpaperverifier.components.scheduled_review import POSITIVE_DECISIONS
from mathpaperverifier.core.disputes import issues, transition
from mathpaperverifier.core.proof_impact import consumers
from mathpaperverifier.core.pending_repairs import dependency_flags
from mathpaperverifier.core.review_reuse import rework_review_scope


class DependencyCone(TestCase):
    def setUp(self):
        self.inventory = {"nodes":[{"id":"A"},{"id":"B","proof_steps":[{"id":"s"}]},
                                   {"id":"C","context_dependencies":["B"]},{"id":"D"}]}
        self.checked = {"ok":True,"dependency_receipt":{"counts":{"nodes":4,"deferred":0}},
                        "source_dependency_comparison":dict.fromkeys("ABCD",{}),
                        "step_dependency_comparison":{"B/s":{"A":{"alignment":{"observed":["proof"]}}}}}

    def test_reading_context_does_not_force_proof_review(self):
        impact = consumers(self.inventory,["A"],self.checked)
        self.assertNotIn("C",impact["paths"])
        self.assertEqual(impact["source_paths"],{"A":["A"]})
        self.assertEqual(impact["lean_paths"],{"A":["A"],"B":["A","B"]})
        self.assertNotIn("D",impact["nodes"])
        event = [{"review":{"proof_impact":impact,"mathematical_rework_nodes_by_category":{"proof":["A"]}}}]
        self.assertEqual(rework_review_scope(event,"proof_review"),(set("AB"),[]))
        self.assertEqual(rework_review_scope(event,"statement_review"),(set(),[]))

    def test_observed_lean_dependency_overrides_reading_context(self):
        self.checked["source_dependency_comparison"]["C"]={"B":{"alignment":{"observed":["proof"]}}}
        impact = consumers(self.inventory,["A"],self.checked)
        self.assertEqual(impact["paths"]["C"],["A","B","C"])
        self.assertEqual(impact["nodes"],list("ABC"))

    def test_missing_step_or_pending_edges_widen_scope(self):
        for key in ("step_dependency_comparison","dependency_receipt","source_dependency_comparison"):
            audit = deepcopy(self.checked)
            del audit[key]
            impact = consumers(self.inventory,["A"],audit)
            self.assertFalse(impact["complete"])
            self.assertEqual(impact["nodes"],list("ABCD"))
            job = dict(id="author", state="running", spec=dict(role="proofs", options={"target_nodes":["A"]}))
            event = {"payload":{"target":"author","review":{"proof_impact":impact}}}
            self.assertNotIn("C",dependency_flags(self.inventory["nodes"],[job],[event]))

    def test_application_binds_reachable_certificates_and_falls_back_on_legacy_records(self):
        item = {"id":"u","node":"C"}
        check = {"review_inputs":{"schema":"compiled-review-inputs/1","build_config":"config",
                 "nodes":{k:{"interface":k,"context":k,"proof":k,"status":"proved","repairs":{}} for k in "ABCD"},
                 "citation_uses":{"u":"proof-tree"}},
                 "signature":{"environment":{"imports":"version"}}}
        def basis(c, extra=0):
            return citation_basis(self.inventory,{"unrelated":extra},c)(item)
        original = basis(check)
        check["review_inputs"]["nodes"]["D"]["context"]="different"
        self.assertEqual(original,basis(check,1))
        for field in ("interface","proof","context"):
            changed = deepcopy(check)
            changed["review_inputs"]["nodes"]["B"][field]="different"
            self.assertNotEqual(original,basis(changed))
        check["review_inputs"]["citation_uses"]["u"]="changed"
        self.assertNotEqual(original,basis(check))
        del check["review_inputs"]["citation_uses"]
        self.assertNotEqual(basis(check),basis(check,1))

    def test_application_objections_and_document_objections_have_different_scopes(self):
        units = {k:{"nodes":[node],"evidence":{"document":{"sha256":doc},
                   "occurrence":{"external":ref}}} for k,node,doc,ref in
                 [("a","A","book","def"),("b","A","two","thm"),("c","C","book","other"),("d","D","three","other")]}
        finding = {"scope":"citation","kind":"citation","node":"A","use":"a"}
        review = {"checks":[],"findings":[finding]}
        self.assertEqual(citation_rechecks(units,review,POSITIVE_DECISIONS,"citation_application"),{"a"})
        self.assertEqual(citation_rechecks(units,review,POSITIVE_DECISIONS,"citation_sources"),set("acd"))
        finding["scope"]="source"
        self.assertEqual(citation_rechecks(units,review,POSITIVE_DECISIONS,"citation_application"),set("ab"))
        self.assertEqual(citation_rechecks(units,review,POSITIVE_DECISIONS,"citation_sources"),set("acd"))
        finding.pop("use")
        self.assertEqual(citation_rechecks(units,review,POSITIVE_DECISIONS,"citation_sources"),set("abcd"))


class RepeatIssue(TestCase):
    def test_a_renamed_finding_and_rephrased_objection_cannot_reset_a_return(self):
        def entries(name):
            finding = {"id":name,"kind":"proof","scope":"proof_step","node":"A","step":"x","claim":name}
            return issues("review",{"findings":[finding,{**finding,"id":"other"}]},evidence={"A":"compiled"})
        prior = entries("first")
        self.assertEqual(len(prior),1)
        self.assertEqual(transition(prior,{},review=True),"revise")
        self.assertEqual(transition(entries("second"),{"issues":prior,"returns":1},review=True),"adjudicate")

    def test_repeated_technical_fault_blocks_without_inventing_an_agent(self):
        last = {}
        for count,action in enumerate(["revise","revise","hold"],1):
            rows = issues("check",{"controller_error":"oops"},evidence={"*":"fixed"})
            self.assertEqual(transition(rows,last,review=False),action)
            last = {"issues":rows,"returns":count}

    def test_document_basis_changes_with_a_new_locator_not_a_rephrased_summary(self):
        value = {"checks":[{"item":"C/P","aspect":"prior_proof","decision":"gap","reason":"issue"}]}
        unit = {"prior":{"proof_source":{"locator":"page 1","excerpt":"old"}},"files":{"proof_source":{"sha256":"bytes"}}}
        def key():
            return issues("review",value,packet={"units":{"C/P":{"evidence":unit}}})[0]["basis"]
        initial = key()
        unit["prior"]["proof_source"]["excerpt"]="reworded"
        self.assertEqual(key(),initial)
        unit["prior"]["proof_source"]["locator"]="page 2"
        self.assertNotEqual(key(),initial)
