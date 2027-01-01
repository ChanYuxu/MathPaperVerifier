"""Candidate scheduling never supplies an approval or closes a writer's objection."""
from dataclasses import asdict
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

from mathpaperverifier.components.author_scope import held_nodes,listed_nodes,releasable
from mathpaperverifier.components.evidence_recovery import draft_questions
from mathpaperverifier.components.section_statements import OUTCOMES,continuing_groups,waiting_author_wave
from mathpaperverifier.core.contracts import ContractError,Result


class PartialScope(TestCase):
    def setUp(self):
        self.plan = {"nodes":[{"key":"N1","id":"A"},{"key":"N2","id":"B"}],
                     "steps":[],"premises":[],"editable":["Sec.lean"],"basis_sha256":"scope",
                     "goals":[{"key":"G1","id":"clause-A","owner":"N1"}]}
        self.index = {"nodes":{"A":"a","B":"b"},"goals":{"clause-A":"q"}}
        self.partial = {"index":self.index,"guide":"B has an open step",
                        "ready_for_checks":{"nodes":["N1"],"reason":"No inference depends on B."}}
        self.result = Result(self.partial,outcome="needs_revision",session_id="writer",
                             rework_category="proof",message="Recheck the proof of B")
        self.summary = {"available":True,"requires_author_confirmation":["scope"],"acceptance_inherited":False}

    def questions(self,error=None):
        rows=draft_questions([self.plan],[(self.result,{},error)],self.summary)
        return dict(self.summary,open_author_questions=rows)

    def test_partial_release_is_a_strict_anchored_subset(self):
        self.assertEqual(listed_nodes(self.plan,self.partial),["A"])
        for keys in ([],["N3"],["N1","N1"],["N1","N2"],["G1"]):
            with self.assertRaises(ContractError):
                listed_nodes(self.plan,dict(self.partial,ready_for_checks={"nodes":keys,"reason":"test"}))
        for field in ("nodes","goals"):
            with self.assertRaises(ContractError):
                listed_nodes(self.plan,dict(self.partial,index=dict(self.index,**{field:{}})))
        subset=self.questions()
        self.assertEqual(held_nodes(subset),{"B"})
        self.assertEqual(subset["requires_author_confirmation"],["scope"])
        self.assertFalse(subset["open_author_questions"][0]["early_checks"]["approval"])
        self.assertIsNone(held_nodes(self.questions("failed build")))
        self.assertIsNone(held_nodes(dict(subset,requires_author_confirmation=["scope","unlocated"])))
        self.assertIsNone(held_nodes(dict(subset,deferred_branches=["scope"])))
        self.result.data.pop("ready_for_checks")
        self.assertEqual(held_nodes(self.questions()),{"A","B"})

    def test_real_prerequisite_closure_and_author_identity_are_both_required(self):
        saved={"result":asdict(Result({"local_evidence":self.questions()},session_id="lead",
                                      additional_sessions=["writer"]))}
        ctx=SimpleNamespace(run="preview",inputs={"node_plan":{"attempt":"current"},
            "inventory":{"result":{"data":{"nodes":[{"id":"A"},{"id":"B"}]}}}})
        task=SimpleNamespace(role="statements",options={"early_statement_section":"s",
                             "target_nodes":["A"],"input_aliases":{"node_plan":"plan"}})
        scope={"closure":["A"],"targets":["A"],"blockers":[],"ready":True}
        bound={"task":{"id":"plan","options":{"clearance":scope}}}
        with patch("mathpaperverifier.components.section_statements.bound_json",return_value=bound), \
            patch("mathpaperverifier.core.store.Store") as db:
            db.return_value.completed.return_value={"plan":{"attempt":"current"}}
            self.assertTrue(releasable(task,ctx,saved))
            for key,value in (("targets",["B"]),("closure",["A","B"]),("closure",[]),
                              ("ready",False),("blockers",["unverified"])):
                with patch.dict(scope,{key:value}):
                    self.assertFalse(releasable(task,ctx,saved))
            with patch.dict(task.options,{"early_proof":True}):
                self.assertFalse(releasable(task,ctx,saved))
            with patch.dict(saved["result"],{"additional_sessions":["someone-else"]}):
                self.assertFalse(releasable(task,ctx,saved))
            db.return_value.completed.return_value={"plan":{"attempt":"stale"}}
            self.assertFalse(releasable(task,ctx,saved))

    def test_split_never_cancels_an_active_or_compiled_group(self):
        prefix="early-statement/paired/"
        packet={"statement_fingerprints":{"A":"a","B":"b"},"review_rows":[]}
        active={prefix+"plan":{"spec":{"options":{"clearance":packet}}},
                prefix+"author":{"state":"pending"},prefix+"check":{"state":"pending"}}
        rows=[dict(packet,ready=True)]
        self.assertEqual(continuing_groups(active,rows,final=False,ready_nodes={"A"}),(set(),[]))
        for state in ("running","done"):
            active[prefix+"author"]["state"]=state
            self.assertEqual(continuing_groups(active,rows,final=False,ready_nodes={"A"}),({"A","B"},[prefix]))

    def test_partial_proof_requires_a_separate_current_proof_closure(self):
        from mathpaperverifier.core.contracts import Task
        saved = {"result": asdict(Result({"local_evidence": self.questions()}, session_id="lead",
                                         additional_sessions=["writer"]))}
        scope = {"schema":"mpv-proof-source-clearance/1", "closure":["A"], "targets":["A"],
                 "ready":True, "node_fingerprints":{"A":"a"}, "review_rows":[{"decision":"valid"}]}
        plan = Task("plan","nodes.plan",4,options={"early_proof":True,"clearance":scope})
        task = Task("capture","agent",4,role="proofs",options={"early_statement_section":"s","early_proof":True,
                    "target_nodes":["A"],"statement_owners":{"A":"branch"},"input_aliases":{"node_plan":"plan"}})
        ctx = SimpleNamespace(run="preview",inputs={"node_plan":{"attempt":"current"},
            "inventory":{"result":{"data":{"nodes":[{"id":"A"},{"id":"B"}]}}}})
        with (patch("mathpaperverifier.components.section_statements.bound_json",return_value={"task":plan.json()}) as packet,
              patch("mathpaperverifier.components.section_statements.validate_clearance") as check,
              patch("mathpaperverifier.components.author_scope.ready_for_early_checks",return_value={"A"}) as eligible,
              patch("mathpaperverifier.core.store.Store") as db):
            db.return_value.completed.return_value={"plan":{"attempt":"current"}}
            self.assertTrue(releasable(task,ctx,saved))
            check.assert_called_once()
            eligible.return_value=set()
            self.assertFalse(releasable(task,ctx,saved))
            eligible.return_value={"A"}
            clearance=packet.return_value["task"]["options"]["clearance"]
            with patch.dict(clearance,{"closure":["A","B"]}), patch.dict(task.options["statement_owners"],{"B":"late"}):
                self.assertFalse(releasable(task,ctx,saved))
            with patch.dict(clearance,{"schema":"mpv-section-source-clearance/1"}):
                self.assertFalse(releasable(task,ctx,saved))
            db.return_value.completed.return_value={"plan":{"attempt":"superseded"}}
            self.assertFalse(releasable(task,ctx,saved))

    def test_only_complete_steps_and_proved_local_certificates_can_be_offered(self):
        from fixture_support import inventory
        from mathpaperverifier.components.author_scope import submitted_proofs

        value = {"repairs":[], "mappings":[{"node":"T","status":"proved","proof":"p"}],
                 "proof_steps":[{"node":"T","step":"s1"}], "local_goals":[{"id":"local:reflexivity"}],
                 "local_checks":[{"id":"local:reflexivity","outcome":"proved"}],
                 "local_contexts":[{"id":"local:reflexivity","premises":[]}]}
        self.assertEqual(submitted_proofs(inventory(),value),{"T"})
        for field in ("proof_steps","local_checks","local_goals","local_contexts","mappings"):
            self.assertFalse(submitted_proofs(inventory(),dict(value,**{field:[]})))
        self.assertFalse(submitted_proofs(inventory(),dict(value,proof_steps=value["proof_steps"]*2)))
        value["local_contexts"][0]["premises"]=[{"mode":"open"}]
        self.assertFalse(submitted_proofs(inventory(),value))

    def test_author_joins_while_a_graph_objection_is_being_repaired(self):
        s = Mock()
        rev = {"id":"wave","state":"needs_revision"}
        s.attempts.return_value = [rev]
        graph = {"attempt":"wave","manifest":{"files":{OUTCOMES:{}},"sha256":"graph"},
                 "result":asdict(Result({},outcome="needs_revision"))}
        s.revision_submission.return_value = graph
        prefix = "early-statement/paired/"
        opts = {"graph_wave":{"attempt":"wave","manifest_sha256":"graph"},"target_nodes":["A","B"]}
        author = {"id":prefix+"author","state":"pending"}
        inv = {"id":"inventory","attempt":None,"state":"running"}
        s.jobs.return_value = [author,{"id":prefix+"plan","spec":{"options":opts}},inv]
        with patch("mathpaperverifier.components.section_statements.wave_inputs",
                   return_value={"inventory":{"attempt":"source"}}):
            self.assertEqual(waiting_author_wave(s),graph)
            s.attempts.return_value = [rev,{"id":"later","state":"running"}]
            self.assertIsNone(waiting_author_wave(s))
            s.attempts.return_value = [rev]
            author["state"]="running"
            self.assertIsNone(waiting_author_wave(s))
            author["state"]="pending"
            inv.update(state="done",attempt="replacement")
            self.assertIsNone(waiting_author_wave(s))
            inv["attempt"]="source"
            opts["graph_wave"]["manifest_sha256"]="changed"
            self.assertIsNone(waiting_author_wave(s))
        s.update_early_statement_jobs.assert_not_called()
