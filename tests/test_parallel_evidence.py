"""Synthetic proposals exercise mechanical joins, never issue manuscript acceptance."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from fixture_support import inventory
from mathpaperverifier.components import author_index, evidence_work as evidence, graph_author
from mathpaperverifier.components.review_transport import checklist, expand
from mathpaperverifier.core.contracts import Context, ContractError, Result, digest, load_json, write_json
from mathpaperverifier.core.files import freeze_tree, tree_manifest


def helper(path):
    spec = importlib.util.spec_from_file_location("fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class IndependentBindings(TestCase):
    def test_last_successful_prefix_is_still_considered_after_an_all_build_started(self):
        from types import SimpleNamespace
        from mathpaperverifier.components import advance_evidence as advance
        built = SimpleNamespace(manifest={"sha256":"last"})
        prefix = SimpleNamespace(ready=[built], tried={"partial","all"})
        helper = advance.Advance(self.context, prefix, None)
        self.addCleanup(helper.close)
        scope = SimpleNamespace()
        with (patch.object(helper.stop, "wait", side_effect=[False, False, False, True]),
              patch.object(helper, "prepare", return_value=True) as prepare,
              patch.object(advance, "launch_scope") as launch):
            launch.get.return_value = (scope,)
            slots = iter([0,1])
            scope.spare_native = lambda:next(slots)
            helper.monitor()
        prepare.assert_called_once_with(built,1)
        self.assertEqual(helper.tried, {"last"})
        self.assertEqual(helper.announced, {"last"})

    def test_two_single_slots_can_use_one_prefix_and_must_keep_the_same_registry(self):
        from dataclasses import replace
        from mathpaperverifier.components import advance_evidence as advance, lead_cache
        from mathpaperverifier.core.files import freeze_files
        ctx = replace(self.context, inputs={"intake":{"manifest":{"sha256":"same"}}},
                      config={"local_evidence_workers":3})
        files = ["PaperOrder/Section0%d.lean" % i for i in (1,2,3)]
        (self.root/"project"/files[2]).write_text("def other := 3\n")
        prefix = self.root/"ready"
        manifest = freeze_files(self.root/"project", prefix, [*lead_cache.CONTROLS, *files])
        built = lead_cache.Built(prefix, manifest, "test", tuple(f[:-5].replace("/",".") for f in files), "")
        helper = advance.Advance(ctx, None, None)
        self.addCleanup(helper.close)
        helper.propose = lambda plan, index, source: (Result({},session_id=str(index)),{},None)
        source = dict(self.source, attempt="source")
        def plan(inventory, editable, targets, basis, captured):
            return dict(nodes=[dict(statement_file=editable[0],proof_file=None)],
                        goals=[{}]*8,steps=[],editable=editable,basis=basis)
        with (patch.object(evidence,"latest_basis",return_value=(source,{"attempt":"checked"})) as latest,
              patch.object(evidence,"partition",return_value=[([f],[]) for f in files]),
              patch.object(evidence,"plan_for",side_effect=plan) as calls):
            self.assertFalse(helper.prepare(built, 1))
            self.assertEqual(set(helper.jobs), {1})
            latest.return_value = source, {"attempt":"different"}
            self.assertTrue(helper.prepare(built,1))
            self.assertEqual(set(helper.jobs), {1})
            latest.return_value = source, {"attempt":"checked"}
            self.assertTrue(helper.prepare(built,1))
            self.assertEqual(set(helper.jobs), {1,2})
            self.assertEqual(calls.call_count, 3)

    def advance_fixture(self):
        from dataclasses import replace
        from mathpaperverifier.components import advance_evidence as advance, lead_cache
        from mathpaperverifier.core.files import freeze_files
        context = replace(self.context, inputs={"intake":{"manifest":{"sha256":"edition"}}},
                          config={"local_evidence_workers":3})
        prefix = self.root / "compiled"
        manifest = freeze_files(self.root / "project", prefix,
                                [*lead_cache.CONTROLS, "PaperOrder/Section01.lean"])
        entry = lead_cache.Built(prefix, manifest, "no-products", ("PaperOrder.Section01",), "")
        author = advance.Advance(context, None, None)
        self.addCleanup(author.close)
        source = dict(self.source, attempt="joined")
        checks = {"attempt":"checked"}
        basis = evidence.dispatch_basis(context, source, checks, self.frozen)
        plans = [evidence.plan_for(self.paper, files, targets, basis, author_index.starter())
                 for files, targets in evidence.partition(self.paper, 3)]
        def proposal(plan, index, held_source):
            self.assertEqual(source, held_source)
            self.assertEqual(plan["editable"], ["PaperOrder/Section01.lean"])
            root = author.pins[index][1]
            folder = root / f"team-{index:02d}"
            freeze_tree(root / "base", folder / "project")
            write_json(folder / "evidence-plan.json", plan)
            return Result({}, synthetic=True, usage={"output_tokens":8}, session_id="early"), {}, None
        author.propose = proposal
        with (patch.object(evidence, "latest_basis", return_value=(source, checks)),
              patch.object(advance, "choices", return_value=[2])):
            self.assertTrue(author.prepare(entry, 1))
        return author, plans

    def test_early_dispatch_permutation_matches_checked_assignment_only(self):
        author, plans = self.advance_fixture()
        plans[0], plans[1] = plans[1], plans[0]
        self.assertEqual(author.attach(plans,self.frozen), {1:2})
        self.assertEqual(author.attached, {2})
        self.assertFalse(author.abort[2].is_set())
        self.assertEqual(author.receive(2)[0].session_id,"early")
        summary={"sessions":["early"],"usage":{"output_tokens":13},"summary":{"available":True}}
        self.assertEqual(author.account(summary,"primary",{})["usage"]["output_tokens"],13)

    def test_early_dispatch_ambiguous_scope_cannot_choose_by_position(self):
        author, plans = self.advance_fixture()
        self.assertEqual(author.attach([*plans, plans[1]],self.frozen), {})
        self.assertTrue(author.abort[2].is_set())

    def test_early_proposal_can_join_only_the_same_section_and_inputs(self):
        author, plans = self.advance_fixture()
        self.assertEqual(author.attach(plans, self.frozen), {2:2})
        self.assertEqual(author.receive(2)[0].session_id, "early")
        self.assertEqual(plans[1]["basis"]["lean_sha256"], author.pins[2][0].manifest["sha256"])
        self.assertNotEqual(plans[1]["basis"]["lean_sha256"], self.frozen["sha256"])
        summary = {"sessions":["early"], "usage":{"output_tokens":13}, "summary":{"available":True}}
        observed = author.account(summary, "primary", {"output_tokens":5})
        self.assertEqual(observed["usage"]["output_tokens"], 13)
        self.assertEqual(observed["sessions"], ["early"])
        (author.pins[2][1]/"team-02/project/PaperOrder/Section01.lean").write_text("-- changed")
        with self.assertRaises(ContractError):
            author.receive(2)

    def test_pinned_prefix_is_discarded_on_lean_change_and_cost_remains(self):
        author, plans = self.advance_fixture()
        with (self.root/"project/PaperOrder/Section01.lean").open("a") as f:
            f.write("-- new\n")
        changed = freeze_tree(self.root / "project", self.root / "newer")
        self.assertEqual(author.attach(plans, changed), {})
        self.assertTrue(author.abort[2].is_set())
        summary = author.account(None, "primary", {"output_tokens":5})
        self.assertEqual(summary["usage"]["output_tokens"], 13)
        self.assertEqual(summary["sessions"], ["early"])
        self.assertFalse(summary["summary"]["available"])
        with self.assertRaisesRegex(ContractError, "shared"):
            author.account(None, "early", {"output_tokens":5})

    def superseded_section(self):
        from concurrent.futures import Future
        from mathpaperverifier.core.contracts import Interrupted
        author, plans = self.advance_fixture()
        plan, old = author.jobs[2]
        old.result(timeout=5)
        failed = Future()
        failed.set_exception(Interrupted("superseded prefix"))
        author.jobs[2] = (plan, failed)
        work = author.pins[2][1] / "team-02"
        file = "PaperOrder/Section01.lean"
        with (self.root / "project" / file).open("a") as f:
            f.write("-- new version\n")
        changed = freeze_tree(self.root / "project", self.root / "newer")
        plans[1]["basis"]["lean_sha256"] = changed["sha256"]
        plans[1]["basis_sha256"] = digest({k:v for k,v in plans[1].items() if k != "basis_sha256"})
        self.assertEqual(author.attach(plans, changed), {})
        write_json(work / "execution/receipt.json",
                   {"interrupted":True, "timeout":False, "ended":12, "cwd":str(work)})
        write_json(work / "usage-observation.json", {"synthetic":False, "completed":False,
                   "session_id":"early","sessions":["early"],"usage":{}})
        (work / "execution/stdout.jsonl").write_text('{"type":"thread.started","thread_id":"early"}\n')
        (work / "response.json").touch()
        with (work / "project" / file).open("a") as f:
            f.write("example : True := by\n")
        return author, plans[1], work, file

    def test_only_text_and_producer_survive_confirmed_interruption(self):
        author, current, work, file = self.superseded_section()
        note = author.handoff(current)
        self.assertEqual(note["prior_append_text"], {file:"example : True := by\n"})
        self.assertFalse(note["options"])
        self.assertFalse(note["acceptance_inherited"])
        self.assertTrue(note["advisory_only"])
        self.assertEqual(note["current_assignment"], current["basis_sha256"])
        self.assertNotIn("example", (self.root / "project" / file).read_text())
        self.assertEqual(author.account(None, "primary", {"output_tokens":5})["sessions"], ["early"])
        receipt = load_json(author.root / "receipt.json")["proposals"][0]
        self.assertEqual(receipt["text_only_sha256"], digest(note))
        self.assertFalse(receipt["included_in_dispatch"])
        write_json(work / "usage-observation.json", {"session_id":"someone-else"})
        with self.assertRaisesRegex(ContractError, "producer changed"):
            author.account(None, "primary", {})

    def test_untrusted_incomplete_work_is_never_recovered_if_scope_or_origin_differs(self):
        author, current, work, file = self.superseded_section()
        self.assertIsNone(author.handoff(dict(current,editable=[self.file])))
        self.assertIsNone(author.handoff(dict(current,basis_sha256="other")))
        other = dict(current, basis=dict(current["basis"],intake="other"))
        other["basis_sha256"] = digest({k:v for k,v in other.items() if k != "basis_sha256"})
        self.assertIsNone(author.handoff(other))
        for name,bad in [("execution/receipt.json",{"timeout":True}),
                         ("execution/receipt.json",{"cwd":"different"}),
                         ("usage-observation.json",{"synthetic":True}),
                         ("usage-observation.json",{"session_id":"different"}),
                         ("evidence-plan.json",{"editable":[]})]:
            before = load_json(work / name)
            write_json(work / name, {**before,**bad})
            self.assertIsNone(author.handoff(current), str(bad))
            write_json(work / name, before)
        response = work / "response.json"
        response.write_text("partial result")
        self.assertIsNone(author.handoff(current))
        response.write_text("")
        control = work / "project/lean-toolchain"
        control.write_text(control.read_text() + "\n")
        self.assertIsNone(author.handoff(current))
        self.assertEqual(author.interrupted_advice, {})

    def test_cross_section_proof_must_be_in_built_set_and_change_reopens_assignment(self):
        from mathpaperverifier.components.advance_evidence import choices
        plans = deepcopy(self.plans)
        plans[0]["goals"] *= 10
        self.assertEqual(choices(plans, ["PaperOrder.Section02"], 3), [1])
        plans[0]["nodes"][0]["proof_file"] = "PaperOrder/Section01.lean"
        self.assertEqual(choices(plans, ["PaperOrder.Section02"], 3), [])
        self.assertEqual(choices(plans, ["PaperOrder.Section01", "PaperOrder.Section02"], 0), [])
        author, plans = self.advance_fixture()
        plans[1]["basis"]["inventory_sha256"] = "revised"
        plans[1]["basis_sha256"] = digest({k:v for k,v in plans[1].items() if k!="basis_sha256"})
        self.assertEqual(author.attach(plans, self.frozen), {})

    def test_second_wave_selects_only_new_files_and_preserves_one_late_writer(self):
        from mathpaperverifier.components.advance_evidence import choices
        def assignment(i):
            file = f"PaperOrder/Section0{i}.lean"
            return {"nodes":[{"statement_file":file,"proof_file":file}],
                    "goals":[{}]*(8+i), "steps":[], "editable":[file]}
        plans = [assignment(i) for i in range(1,5)]
        first = ["PaperOrder.Section01","PaperOrder.Section02"]
        self.assertEqual(choices(plans, first, 1), [2])
        taken = {2:(plans[1], None)}
        extended = first + ["PaperOrder.Section03"]
        self.assertEqual(choices(plans, extended, 4, taken=taken.items()), [3])
        self.assertEqual(choices(plans[:2], first, 1, taken=taken.items()), [])
        taken[3] = plans[2], None
        self.assertEqual(choices(plans, extended, 4, taken=taken.items()), [])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.paper = inventory()
        self.paper["sections"].append(dict(self.paper["sections"][0], id="2", ordinal=2))
        self.paper["nodes"][1]["section"] = "2"
        self.file = "PaperOrder/Section02.lean"
        project = self.root / "project"
        (project / "PaperOrder").mkdir(parents=True)
        (project / "lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
        write_json(project / "lake-manifest.json", {"version": "1.1.0", "packagesDir": ".lake/packages",
                                                     "packages": [], "name": "BindingSample", "lakeDir": ".lake"})
        (project / "lakefile.toml").write_text('name = "BindingSample"\n[[lean_lib]]\nname = "PaperOrder"\n')
        (project / "PaperOrder.lean").write_text("import PaperOrder.Section02\n")
        (project / "PaperOrder/Section01.lean").write_text("def admissible (n : Nat) : Prop := n = n\n")
        (project / self.file).write_text("import PaperOrder.Section01\ntheorem admitSelf (n : Nat) : admissible n := by rfl\n")
        self.folder = folder = self.root / "local-evidence"
        self.frozen = freeze_tree(project, folder / "base")
        self.basis = {"inventory_sha256": digest(self.paper), "lean_sha256": self.frozen["sha256"]}
        self.plans = [evidence.plan_for(self.paper, files, targets, self.basis, author_index.starter())
                      for files, targets in evidence.partition(self.paper, 3)]
        self.context = Context(self.root, self.root, "fixture", {"command_timeout_seconds": 60}, {}, lambda: False, lambda *_: None)
        self.source = {"result": {"data": self.paper}, "manifest": {"sha256": "synthetic-fixture"}}
        write_json(self.root / "inventory.json", self.source["result"])

    def team(self, i, plan):
        work = self.folder / ("team-" + str(i))
        freeze_tree(self.folder / "base", work / "project")
        write_json(work / "evidence-plan.json", plan)
        request = {"instructions": "", "inputs": {"inventory": {"result_file": str(self.root / "inventory.json")}}}
        evidence.configure(work, request)
        write_json(work / "request.json", request)
        b = helper(work / "mpv_bind.py").Bind()
        if self.file in plan["editable"]:
            with (work / "project" / self.file).open("a") as f:
                f.write("theorem localFact (n : Nat) : n = n := by rfl\n")
            b.theorem(1, "admitSelf")
            b.goal("G1", "localFact")
            b.lines(1, "admitSelf", 2, 2, "Reflexivity from the definition.")
        else:
            b.node(1, "admissible")
        b.save("Synthetic scope.", preflight=False)
        result = evidence.preview(work, "candidate.json")
        self.assertFalse(result["publication"])
        self.assertFalse(result["compiled"])
        self.assertFalse(result["missing_steps"] or result["unproved_goals"] or result["missing_nodes"])
        return work, load_json(work / "candidate.json")

    def test_superseded_section_only_offers_reconsideration_to_another_writer(self):
        from copy import deepcopy
        from mathpaperverifier.components.earlier_section import advice
        def resign(p):
            p.pop("basis_sha256",None)
            p["basis_sha256"] = digest(p)
            return p
        old = deepcopy(next(p for p in self.plans if self.file in p["editable"]))
        old["basis"]["intake"] = "test-intake"
        work, value = self.team(1,resign(old))
        result = Result(value,session_id="fixture-author", message="Check the clause again.")
        new = deepcopy(old)
        new["basis"]["lean_sha256"] = "new-edition"
        new["goals"][0]["claim"] = "A broader local clause."
        resign(new)
        changes = {self.file:b"theorem suggestion : True := by trivial\n"}
        hint = advice(old,new,result,changes)
        self.assertFalse(hint["acceptance_inherited"])
        self.assertIn("N1",hint["options"])
        self.assertNotIn("G1",hint["options"])
        self.assertEqual(hint["objections"],result.message)
        other = self.folder/"new-assignment"
        freeze_tree(self.folder/"base",other/"project")
        write_json(other/"evidence-plan.json",new)
        write_json(other/"prior-section.json",hint)
        request={"instructions":""}
        evidence.configure(other,request)
        self.assertIn("prior-section.json",request["instructions"])
        writer=helper(other/"mpv_bind.py").Bind()
        self.assertEqual(writer.index["nodes"],{})
        with self.assertRaises(ValueError):
            writer.reconsider("N1","G1")
        self.assertEqual(writer.index["nodes"],{})
        writer.reconsider("N1")
        self.assertEqual(writer.index["nodes"],value["index"]["nodes"])
        self.assertNotIn("suggestion",(other/"project"/self.file).read_text())
        with self.assertRaises(ValueError):
            writer.reconsider("N1")
        with self.assertRaises(ContractError):
            advice(old,new,result,{"Other.lean":b"unrelated"})
        new["basis"]["intake"]="other"
        with self.assertRaises(ContractError):
            advice(old,resign(new),result,changes)

    def examples(self):
        for i, plan in enumerate(self.plans):
            work, value = self.team(i, plan)
            yield Result(value, synthetic=True), evidence.additions(work, self.folder / "base", plan), None

    def test_only_designated_additions_and_explicit_ownership_survive(self):
        self.assertEqual(len(self.plans), 2)
        plan = self.plans[0]
        work, packet = self.team(1, plan)
        bad = deepcopy(packet)
        bad["index"]["nodes"]["D"] = "admissible"
        with self.assertRaisesRegex(ContractError, "assigned"):
            evidence.check_payload(work, plan, self.paper, bad)
        with self.assertRaisesRegex(ContractError, "different source"):
            evidence.check_payload(work, dict(plan, editable=[]), self.paper, packet)
        with self.assertRaisesRegex(ContractError, "Overlapping"):
            evidence.joined_index([(plan, packet)] * 2)
        path = work / "project" / self.file
        path.write_text(path.read_text().replace("by rfl", "by sorry"))
        with self.assertRaisesRegex(ContractError, "append"):
            evidence.additions(work, self.folder / "base", plan)
        (work / "project" / "PaperOrder/Section01.lean").write_text("def foreign := 1")
        with self.assertRaisesRegex(ContractError, "unassigned"):
            evidence.additions(work, self.folder / "base", plan)

    def test_coauthor_can_compile_before_binding_without_touching_another_module(self):
        from mathpaperverifier.components import author_compiler
        plan = next(p for p in self.plans if self.file in p["editable"])
        self.team(1,plan)
        work = self.folder/"team-1"
        author_compiler.prepare(work,work/"project",30,lambda:False)
        builder = helper(work/"mpv_bind.py").Bind()
        builder.build()
        checked = evidence.check_module(work,self.file)
        self.assertTrue(checked["ok"] and checked["reused"] and checked["advisory_only"])
        self.assertFalse(checked["publication"])
        self.assertEqual(checked["compiler"], "lean-direct")
        with self.assertRaises(ValueError):
            evidence.check_module(work,"PaperOrder/Section01.lean")
        with (work/"project"/self.file).open("a") as f:
            f.write("def bad : Nat := missingDetail\n")
        checked = evidence.check_module(work,self.file)
        self.assertFalse(checked["ok"])
        self.assertIn("missingDetail",checked["diagnostics"][0])

    def test_current_author_choices_and_private_lead_paths_give_advice_only(self):
        plan = next(p for p in self.plans if self.file in p["editable"])
        work, packet = self.team(2, plan)
        builder = helper(work/"mpv_bind.py").Bind()
        owner = plan["nodes"][0]["id"]
        builder.theorem(1, "admitSelf")
        builder.goal(1, "localFact")
        builder.plan["goals"][0].update(kind="proof_step", allowed_dependencies=["second"])
        self.assertEqual(builder.paths("admitSelf"), {"admitSelf": None})
        self.assertEqual(builder.conflicts(), [])
        path = self.folder / ".runtime/initial/lead-paths.json"
        graph = {"localFact": ["aux"], "aux": ["secondProof"], "secondProof": ["other"],
                 "admitSelf": ["admissible"], "other": ["aux"]}
        marker = {"advisory_only": True, "lean_sha256": self.basis["lean_sha256"], "declarations": graph,
                  "selections": {"second": "secondProof", "other": "other", owner: "oldProof"}}
        write_json(path, marker)
        self.assertEqual(builder.paths("admitSelf"), {"admitSelf": ["admissible"]})
        self.assertEqual(builder.conflicts(), [])
        graph["secondProof"].append("admitSelf")
        write_json(path, marker)
        snapshot = deepcopy(builder.index)
        self.assertEqual(builder.conflicts(), [{"item":"G1", "lead_path":["localFact","aux","secondProof","admitSelf"],
                                               "compare":[owner]}])
        self.assertEqual(builder.index, snapshot)
        builder.plan["goals"][0]["allowed_dependencies"] = []
        self.assertEqual(builder.conflicts()[0]["compare"], ["second"])
        builder.plan["nodes"][0]["kind"] = "construction"
        self.assertEqual(builder.conflicts()[0]["item"], "N1")
        builder.index["nodes"][owner] = {"statement":"admitSelf","proof":"admitSelf","construction":"localFact"}
        builder.index["steps"] = [{"node":owner,"step":"s","owner":"admissible",
                                   "declarations":["aux","secondProof"]}]
        self.assertEqual(builder.conflicts()[0]["unreached_witness"], "localFact")
        self.assertEqual(builder.conflicts()[1]["outside_lead_proof"], ["aux","secondProof"])
        graph["admissible"]=["localFact"]
        write_json(path,marker)
        self.assertFalse(any("unreached_witness" in v or "outside_lead_proof" in v for v in builder.conflicts()))
        write_json(path, {**marker, "lean_sha256": "wrong"})
        with self.assertRaisesRegex(ValueError, "different draft"):
            builder.conflicts()

    def test_compiler_catches_wrong_proposition_in_a_single_section(self):
        plan = next(p for p in self.plans if self.file in p["editable"])
        work, packet = self.team(2, plan)
        good = evidence.preview(work, "candidate.json", compiled=True)
        self.assertTrue(good["ok"], good)
        self.assertTrue(good["compiled"] and good["advisory_only"])
        self.assertFalse(good["publication"])
        with (work / "project" / self.file).open("a") as f:
            f.write("theorem trueOnly : True := True.intro\n")
        packet["index"]["goals"][plan["goals"][0]["id"]] = {"statement": "localFact", "proof": "trueOnly"}
        write_json(work / "candidate.json", packet)
        bad = evidence.preview(work, "candidate.json", compiled=True)
        self.assertFalse(bad["ok"])
        self.assertTrue(any(x.get("proof") == "trueOnly" for x in bad["errors"]))

    def test_only_same_attempt_confirmed_modules_are_prefetched(self):
        from mathpaperverifier.components.lead_cache import targets
        from mathpaperverifier.components.early_author import primary_sources
        source = self.root / "project"
        files = primary_sources(source, self.file)
        event = {"payload": {"module":"PaperOrder.Section02", "attempt":"current", "intake_sha256":"edition",
                             "manifest":{"files":files,"sha256":digest(files)}}}
        self.assertEqual(targets(source,[event],"current","edition"), {"PaperOrder.Section02":files})
        self.assertFalse(targets(source,[event],"current","other"))
        self.assertFalse(targets(source,[event],"old","edition"))
        (source / "PaperOrder/Section01.lean").write_text("def changed := 1\n")
        self.assertFalse(targets(source,[event],"current","edition"))

    def test_background_prefix_is_private_source_bound_and_still_builds_full_root(self):
        from mathpaperverifier.components import evidence_cache, lead_cache
        from mathpaperverifier.components.early_author import primary_sources
        project = self.root/"project"
        # A writer's modified binary cannot become a controller build product.
        lead = project/".lake/build/lib/lean/PaperOrder/Section01.olean"
        lead.parent.mkdir(parents=True)
        lead.write_bytes(b"writer-output")
        eligible = {"PaperOrder.Section01":primary_sources(project,"PaperOrder/Section01.lean")}
        partial = lead_cache.compile_modules(self.context,self.root/"prefix",eligible,lambda:False)
        early = self.root/"scratch-input"
        freeze_tree(partial.folder,early/"base")
        self.assertTrue(evidence_cache.scratch_prefix(self.context,early,partial))
        self.assertFalse(evidence_cache.scratch_prefix(self.context,early,partial))
        self.assertFalse((early/".runtime/initial").exists())
        ready = load_json(early/".runtime/scratch/ready.json")
        self.assertEqual(ready["prefix_modules"],["PaperOrder.Section01"])
        self.assertEqual(ready["products_sha256"],partial.products)
        self.assertTrue(ready["advisory_only"])
        self.assertNotEqual((partial.folder/".lake/build/lib/lean/PaperOrder/Section01.olean").read_bytes(),
                            lead.read_bytes())
        eligible.update({"PaperOrder.Section02":primary_sources(project,self.file)})
        all_files = lead_cache.compile_modules(self.context,self.root/"extended",eligible,lambda:False,partial)
        built = evidence_cache.build(self.context,self.folder,self.frozen,lambda:False,prefixes=(all_files,))
        self.assertTrue(built["advisory_only"])
        self.assertEqual(built["early_modules"],["PaperOrder.Section01","PaperOrder.Section02"])
        self.assertTrue((self.folder/".runtime/initial/project/.lake/build/lib/lean/PaperOrder.olean").is_file())
        self.assertEqual(load_json(self.folder/"baseline-build/receipt.json")["exit_code"],0)
        copy = self.root/"revised"
        freeze_tree(project,copy)
        (copy/self.file).write_text("import PaperOrder.Section01\n")
        self.assertFalse(all_files.seed(copy,tree_manifest(copy)))
        self.assertTrue(partial.seed(copy,tree_manifest(copy)))
        fresh = self.root/"unchanged"
        freeze_tree(project,fresh)
        (all_files.folder/".lake/build/lib/lean/PaperOrder/Section02.olean").write_bytes(b"corrupt")
        self.assertFalse(all_files.seed(fresh,tree_manifest(fresh)))
        self.assertFalse((fresh/".lake/build").exists())

    @skipUnless((Path.home()/".elan/toolchains/leanprover--lean4---v4.32.0/bin/lake").is_file(), "Lean 4.32")
    def test_controller_prewarm_checks_lake_and_never_uses_an_author_binary(self):
        from mathpaperverifier.components import lead_cache, author_prewarm, incremental
        from mathpaperverifier.components.early_author import primary_sources
        from dataclasses import replace
        from mathpaperverifier.core.files import tree_manifest
        prefix = self.root/"private"/"controller"
        prefix.mkdir(parents=True)
        history = lead_cache.ObservationHistory(prefix)
        self.addCleanup(history.close)
        project = self.root/"project"
        events = []
        ctx = replace(self.context,work=self.root,emit=lambda name,payload: events.append((name,payload)))
        selected={"PaperOrder.Section02":primary_sources(project,self.file)}
        built=lead_cache.compile_modules(ctx,prefix/"first",selected,lambda:False)
        history.retain(built.folder,built.manifest,list(built.modules))
        self.assertTrue(history.entries)
        rel=Path(".lake/build/lib/lean/PaperOrder/Section02.olean")
        (project/rel).parent.mkdir(parents=True)
        (project/rel).write_bytes(b"not a controller binary")
        author_prewarm.prime(ctx,history)
        self.assertEqual(events[-1][0],"controller_cache_primed",events)
        self.assertFalse(events[-1][1]["acceptance_inherited"])
        self.assertEqual(load_json(self.root/"prebuild-check/receipt.json")["exit_code"],0)
        with incremental.build_workspace(replace(ctx,audit_workspace="paper:batch"),project) as target:
            self.assertEqual((target/rel).read_bytes(),(built_path:=history.entries[0][0].folder/rel).read_bytes())
            self.assertNotEqual((target/rel).read_bytes(),(project/rel).read_bytes())
        (project/self.file).write_text("-- another edition\n")
        self.assertIsNone(author_prewarm.best(history.entries,project,tree_manifest(project)))
        self.assertTrue(built_path.is_file())

    def test_observer_history_uses_largest_same_source_ancestor_after_an_edit(self):
        from mathpaperverifier.components import lead_cache
        from mathpaperverifier.components.early_author import primary_sources
        prefix = self.root/"private"/"observer"
        prefix.mkdir(parents=True)
        history = lead_cache.ObservationHistory(prefix)
        self.addCleanup(history.close)
        project = self.root/"project"
        selected = {"PaperOrder.Section01":primary_sources(project,"PaperOrder/Section01.lean")}
        small = lead_cache.compile_modules(self.context,prefix/"small",selected,lambda:False)
        history.retain(small.folder,small.manifest,list(small.modules))
        selected.update({"PaperOrder.Section02":primary_sources(project,self.file)})
        large = lead_cache.compile_modules(self.context,prefix/"large",selected,lambda:False,history.entries[0][0])
        history.retain(large.folder,large.manifest,list(large.modules))
        def check(tag):
            branch = self.root/tag
            source = freeze_tree(project,branch)
            return history.seed(branch,source)
        self.assertEqual(check("unchanged"),large.manifest["sha256"])
        (project/self.file).write_text("import PaperOrder.Section01\ndef newClaim := 1\n")
        self.assertEqual(check("revised"),small.manifest["sha256"])
        self.assertFalse((self.root/"revised/.lake/build/lib/lean/PaperOrder/Section02.olean").exists())
        with (project/"lakefile.toml").open("a") as settings:
            settings.write("# revised\n")
        self.assertIsNone(check("control-change"))
        (project/"lakefile.toml").write_text((self.root/"unchanged/lakefile.toml").read_text())
        (history.entries[0][0].folder/".lake/build/lib/lean/PaperOrder/Section01.olean").write_bytes(b"tampered")
        self.assertIsNone(check("invalid-seed"))
        self.assertFalse((self.root/"invalid-seed/.lake/build").exists())
        self.assertTrue((project/self.file).is_file())
        history.close()
        self.assertFalse(list(prefix.iterdir()))

    def test_revised_prefix_only_refreshes_with_an_existing_observer_build(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from mathpaperverifier.components import lead_cache
        ctx = replace(self.context, inputs={"intake":{"manifest":{"sha256":"edition"}}})
        runner = lead_cache.Prefix(ctx,self.root/"history")
        runner.tried.add("all")
        previous = {"sha256":"old"}
        runner.ready.append(SimpleNamespace(manifest=previous))
        eligible = {f"PaperOrder.Section0{i}":{f"PaperOrder/Section0{i}.lean":str(i)} for i in (1,2)}
        files = {k:v for closure in eligible.values() for k,v in closure.items()}
        previous["files"] = files
        revised = {"sha256":"current","files":files}
        with (patch.object(lead_cache,"Store"), patch.object(lead_cache,"targets",return_value=eligible),
              patch.object(lead_cache,"compile_modules",side_effect=AssertionError("unexpected extra build")),
              patch.object(lead_cache,"from_observer",return_value=SimpleNamespace(manifest=revised)) as use):
            runner.poll()
            runner.poll(observed=(None,previous,[]))
            use.assert_not_called()
            runner.poll(observed=(None,revised,[]))
            runner.poll(observed=(None,revised,[]))
            self.assertEqual(use.call_count, 1)
            self.assertEqual(runner.reobserved,1)
            self.assertEqual(len(runner.ready),2)
            self.assertEqual(runner.ready[-1].manifest,revised)

    def test_only_whole_paper_sections_count_for_prefix_and_isolated_observations(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from mathpaperverifier.components import lead_cache
        project = self.root/"project"
        for name in ("Section01Consequences","Section02Coordinates","Section03","Section04","Section05"):
            (project/f"PaperOrder/{name}.lean").write_text("def helper : Nat := 1\n")
        self.assertEqual(lead_cache.sections(project), {f"PaperOrder.Section0{i}" for i in range(1,6)})
        eligible = {f"PaperOrder.Section0{i}":{f"PaperOrder/Section0{i}.lean":str(i),"Help.lean":"same"}
                    for i in (1,2)}
        one = {"sha256":"one","files":dict(eligible["PaperOrder.Section02"])}
        selected = lead_cache.observed_targets(eligible,one)
        self.assertEqual(set(selected),{"PaperOrder.Section02"})
        changed = deepcopy(one)
        changed["files"]["Help.lean"] = "different"
        self.assertEqual(lead_cache.observed_targets(eligible,changed),{})
        ctx = replace(self.context, inputs={"intake":{"manifest":{"sha256":"source"}}})
        runner = lead_cache.Prefix(ctx,self.root/"history")
        with (patch.object(lead_cache,"Store"), patch.object(lead_cache,"targets",return_value=eligible),
              patch.object(lead_cache,"compile_modules",side_effect=AssertionError("unexpected extra build")),
              patch.object(lead_cache,"from_observer",return_value=SimpleNamespace(manifest=one)) as use):
            runner.poll()
            runner.poll(observed=(None,changed,[]))
            use.assert_not_called()
            runner.poll(observed=(None,one,[]))
            self.assertEqual(use.call_count,1)
            self.assertEqual(use.call_args.args[2],selected)
            self.assertEqual(runner.tried,{"initial"})

    def test_isolated_observation_can_supply_only_the_exact_section_prefix(self):
        from mathpaperverifier.components import lead_cache
        from mathpaperverifier.components.early_author import primary_sources
        project = self.root/"project"
        eligible = {"PaperOrder.Section01":primary_sources(project, "PaperOrder/Section01.lean")}
        with TemporaryDirectory() as tmp:
            shadow = Path(tmp).resolve()/"project"
            real = lead_cache.compile_modules(self.context,shadow,eligible,lambda:False)
            receipt = load_json(next((self.root/"lead-module-builds").glob("*/receipt.json")))
            target = self.root/"prefix"
            def transfer(folder=shadow, record=receipt, selected=eligible):
                return lead_cache.from_observer(self.context,target,selected,folder,real.manifest,[record])
            with self.assertRaisesRegex(ContractError, "author folder"):
                transfer(project)
            with self.assertRaisesRegex(ContractError, "not successful"):
                transfer(record={**receipt,"exit_code":1})
            self.assertIsNone(transfer(selected={**eligible,"PaperOrder.Section02":primary_sources(project,self.file)}))
            with patch("mathpaperverifier.runtime.process.execute", side_effect=AssertionError("Duplicate build")):
                retained = transfer()
            self.assertEqual(retained.products,real.products)
        self.assertFalse(shadow.exists())
        fresh = self.root/"for-next-stage"
        freeze_tree(project,fresh)
        self.assertTrue(retained.seed(fresh,tree_manifest(fresh)))
        (project/"PaperOrder/Section01.lean").write_text("def changed := 1\n")
        self.assertFalse(retained.compatible(project,tree_manifest(project)))

    def test_try_only_the_append_never_issues_a_full_module_receipt(self):
        from mathpaperverifier.components import author_compiler, evidence_cache
        from mathpaperverifier.components.lean import link_packages
        packages = self.root/"shared"
        packages.mkdir()
        self.context.config["packages_dir"] = str(packages)
        plan = next(p for p in self.plans if self.file in p["editable"])
        work, packet = self.team(2, plan)
        project = work/"project"
        link_packages(project, self.context.config)
        author_compiler.prepare(work, project, 30, lambda:False)
        with self.assertRaisesRegex(ContractError, "Baseline is unavailable"):
            evidence.check_append(work, self.file)
        evidence_cache.build(self.context, self.folder, self.frozen, lambda:False)
        output = evidence.check_append(work, self.file)
        self.assertTrue(output["ok"] and output["advisory_only"], output)
        self.assertFalse(output["whole_file_checked"] or output["publication"])
        self.assertFalse((project/".lake/build/lib/lean/PaperOrder/Section02.olean").exists())
        self.assertIn("--stdin", load_json(work / output["receipt"])["argv"])
        self.assertFalse(output["timeout"])
        from mathpaperverifier.runtime.process import execute
        def at_deadline(*args, **kwargs):
            self.assertEqual(kwargs["timeout"], 45)
            return dict(execute(*args, **kwargs), timeout=True)
        with patch("mathpaperverifier.runtime.process.execute", at_deadline):
            timeout = evidence.check_append(work, self.file)
        self.assertEqual(timeout["status"], "probe_timeout")
        self.assertFalse(timeout["ok"] or timeout["whole_file_checked"] or timeout["publication"])
        self.assertIn("b.save()", timeout["next"])
        with (project/self.file).open("a") as stream:
            stream.write("example : False := by exact noSuchFact\n")
        failed = evidence.check_append(work, self.file)
        self.assertFalse(failed["ok"])
        self.assertIn(":4:", failed["diagnostics"][0])
        self.assertIn("noSuchFact", failed["diagnostics"][0])
        (self.folder/".runtime/initial/project/.lake/build/lib/lean/PaperOrder/Section02.olean").write_bytes(b"wrong")
        with self.assertRaisesRegex(ContractError, "baseline changed"):
            evidence.check_append(work, self.file)

    def test_controller_warm_build_is_isolated_and_rejected_when_modified(self):
        from mathpaperverifier.components import evidence_cache
        ready = evidence_cache.build(self.context, self.folder, self.frozen, lambda: False)
        plan = next(p for p in self.plans if self.file in p["editable"])
        work, packet = self.team(2, plan)
        self.assertFalse(evidence_cache.seed(self.folder, work / "project", "wrong-source"))
        result = evidence.preview(work, "candidate.json", compiled=True)
        self.assertTrue(result["ok"] and result["initial_products_copied"])
        self.assertFalse(evidence_cache.seed(self.folder, work / "project", self.frozen["sha256"]))
        shared = self.folder / ".runtime/initial/project/.lake/build/lib/lean/PaperOrder.olean"
        private = work / "project/.lake/build/lib/lean/PaperOrder.olean"
        self.assertFalse(shared.samefile(private))
        shared.write_bytes(b"incorrect")
        self.assertFalse(evidence_cache.seed(self.folder, self.root / "project", self.frozen["sha256"], observed=ready))
        self.assertFalse((self.root / "project/.lake/build").exists())

    def test_changed_clause_can_only_offer_intact_local_goals_and_steps_for_explicit_selection(self):
        from mathpaperverifier.components import draft_rebase,author_remaining
        old = next(p for p in self.plans if self.file in p["editable"])
        work,payload = self.team(2,old)
        draft = evidence.check_payload(work,old,self.paper,payload)
        revised = deepcopy(self.paper)
        revised["nodes"][1]["clauses"][0]["claim"] = "Different clause needing a new reading."
        impact = {"statement":[{"node":"T","trigger":"T"}],"proof":[]}
        draft_rebase.offer(work,self.paper,revised,impact,draft,work/"project",lambda _:True,{"T"})
        self.assertFalse((work/"reopened-bindings.json").exists())
        plan = deepcopy(old)
        plan["completion"] = {"goal_names":["G1"],"steps":["S1"]}
        plan.pop("basis_sha256")
        plan["basis_sha256"] = digest(plan)
        write_json(work/"evidence-plan.json",plan)
        offered = author_remaining.local_menu(work,revised,plan)
        self.assertEqual(set(offered),{"G1","S1"})
        b = helper(work/"mpv_bind.py").Bind()
        self.assertFalse(b.index["goals"] or b.index["steps"])
        with self.assertRaises(ValueError):
            b.reconsider("N1")
        b.reconsider("G1","S1")
        self.assertFalse(b.index["nodes"])
        self.assertEqual(b.index["steps"][0]["node"],"T")
        with self.assertRaises(ValueError):
            b.reconsider("G1")
        with self.assertRaises(ContractError):
            author_remaining.local_menu(work,self.paper,plan)
        revised["nodes"][1]["proof_steps"][0]["claim"] = "Different argument."
        options = []
        draft_rebase.suggestions(self.paper,revised,{"T":{}},draft,work/"project",lambda _:True,fragments=options)
        self.assertFalse(options)
        options = []
        draft_rebase.suggestions(self.paper,self.paper,{"T":{}},draft,work/"project",lambda _:False,fragments=options)
        self.assertFalse(options)

    def test_changed_dependencies_offer_selectable_names_but_never_seed_a_verdict(self):
        from mathpaperverifier.components import draft_rebase
        plan = next(p for p in self.plans if self.file in p["editable"])
        work, payload = self.team(2, plan)
        draft = evidence.check_payload(work, plan, self.paper, payload)
        original = deepcopy(draft)
        revised = deepcopy(self.paper)
        revised["nodes"][1]["proof_dependencies"] = []
        paths = {"proof": [{"node": "T", "trigger": "D"}], "statement": []}
        def get():
            return draft_rebase.suggestions(self.paper, revised, {"T": paths["proof"][0]},
                                            draft, work / "project", lambda file: True)
        self.assertEqual(len(get()), 1)
        draft_rebase.offer(work, self.paper, revised, paths, draft, work / "project", lambda file: True, {"T"})
        initial = author_index.starter()
        write_json(work / "lean-index-template.json", initial)
        choose = helper(work / "mpv_resume.py").pick
        self.assertEqual(choose(1)["nodes"].keys(), {"T"})
        self.assertEqual(initial, load_json(work / "lean-index-template.json"))
        with self.assertRaises(ValueError):
            choose(1, 1)
        with self.assertRaises(ValueError):
            choose()
        self.assertFalse(draft_rebase.suggestions(self.paper, revised, {"T": {}}, draft,
                                                  work / "project", lambda file: False))
        revised["nodes"][1]["proof_steps"][0]["claim"] = "New proof route"
        self.assertFalse(get()[0]["proposed"]["steps"])
        self.assertFalse(get()[0]["proposed"]["goals"])
        self.assertNotIn("proof", get()[0]["proposed"]["nodes"]["T"])
        revised["nodes"][1]["clauses"][0]["claim"] = "Different assertion"
        self.assertFalse(get())
        self.assertEqual(original, draft)

    def test_failed_build_does_not_replace_mathematics(self):
        outcomes = list(self.examples())
        with patch("mathpaperverifier.components.lean.tools_for", return_value=("lean", "lake")), \
             patch("mathpaperverifier.runtime.process.execute", side_effect=ContractError("build failed")):
            with self.assertRaisesRegex(ContractError, "build failed"):
                evidence._assemble(self.context, self.folder, self.source, self.plans, outcomes, self.frozen)
        self.assertEqual(tree_manifest(self.root / "project"), self.frozen["files"])
        self.assertFalse((self.root / "working-statements.json").exists())

    def test_partial_coauthor_keeps_its_objection_and_demands_confirmation(self):
        from dataclasses import replace
        from mathpaperverifier.components.evidence_recovery import assemble, draft_questions
        records = []
        for i,plan in enumerate(self.plans):
            work,packet = self.team(i,plan)
            r = Result(packet, session_id="fixture-" + str(i))
            if self.file in plan["editable"]:
                r = replace(r, outcome="needs_revision", rework_category="proof", message="Recheck G1 and S1.")
                def read(response, stopped=False):
                    return evidence.draft_branch(work, self.folder/"base", plan, self.source,
                                                 response, lambda:stopped, self.context.emit)
                for bad in (replace(r, outcome="blocked", rework_category=None), replace(r, synthetic=True),
                            replace(r, retry_self=True), replace(r, message=" "), replace(r, rework_category="inventory"),
                            replace(r, data={**packet,"basis_sha256":"other"})):
                    with self.assertRaises(ContractError):
                        read(bad)
                with self.assertRaises(ContractError):
                    read(r,True)
                branch = read(r)
                self.assertEqual(branch[0].outcome,"needs_revision")
                self.assertEqual(list(branch[1]),[self.file])
                pending = plan
            else:
                branch = evidence.draft_branch(work,self.folder/"base",plan,self.source,r,lambda:False,self.context.emit)
            records.append(branch)
        summary = assemble(self.context,self.folder,self.source,self.plans,records,self.frozen)
        self.assertFalse(summary["acceptance_inherited"])
        self.assertEqual(summary["requires_author_confirmation"],[pending["basis_sha256"]])
        question, = draft_questions(self.plans,records,summary)
        self.assertTrue(question["joined_as_text"])
        self.assertEqual(question["outcome"],"needs_revision")
        self.assertEqual(question["reason"],"Recheck G1 and S1.")
        self.assertEqual(question["items"]["G1"],pending["goals"][0]["id"])
        self.assertEqual(question["items"]["S1"],pending["steps"][0]["id"])

    def test_saved_index_after_timeout_stays_an_unaccepted_draft(self):
        from dataclasses import replace
        from mathpaperverifier.components.evidence_recovery import timed_proposal
        p = next(plan for plan in self.plans if self.file in plan["editable"])
        work, value = self.team("pending", p)
        c = replace(self.context, work=work)
        log = {"synthetic": False, "session_id": "native-fixture", "sessions": ["native-fixture"]}
        r = dict(cwd=str(work), timeout=True, interrupted=False, ended=12)
        path = work / "execution/receipt.json"
        write_json(path, r)
        def read(info=log, cancelled=False):
            return timed_proposal(c, p, self.source, info, lambda: cancelled)
        self.assertIsNone(read({**log, "synthetic": True}))
        self.assertIsNone(read(cancelled=True))
        self.assertIsNone(read({**log, "sessions": []}))
        write_json(path, {**r, "interrupted": True})
        self.assertIsNone(read())
        write_json(path, {**r, "timeout": False})
        self.assertIsNone(read())
        write_json(path, r)
        result, edits, error = read()
        self.assertEqual((result.outcome, result.data, list(edits), error), ("blocked", value, [self.file], None))
        self.assertFalse(load_json(work / "draft-only-recovery.json")["acceptance_inherited"])
        stale = deepcopy(value)
        old = stale["index"]["steps"][0]
        old["fragment"] = "exact does_not_exist"
        write_json(work/"candidate.json", stale)
        draft, edits, error = read()
        self.assertIsNone(error)
        self.assertEqual(draft.outcome,"blocked")
        self.assertIn(old["step"],draft.message)
        self.assertEqual(draft.data["index"]["steps"],[])
        self.assertEqual(draft.data["index"]["goals"],value["index"]["goals"])
        self.assertEqual(load_json(work/"candidate.json"),stale)
        detail = load_json(work/"draft-only-recovery.json")
        self.assertFalse(detail["author_complete"] or detail["acceptance_inherited"])
        self.assertEqual(detail["unresolved_fragments"][0]["original"],old)
        stale["index"]["steps"].append(deepcopy(old))
        write_json(work/"candidate.json", stale)
        with self.assertRaisesRegex(ContractError, "Duplicate or unassigned"):
            read()
        write_json(work/"candidate.json", value)
        (work / "response.json").touch()
        self.assertEqual(read()[0].outcome, "blocked")
        (work / "response.json").write_text("{")
        self.assertIsNone(read())
        (work / "response.json").write_bytes(b"")
        write_json(work / "candidate.json", {**value, "basis_sha256": "wrong"})
        with self.assertRaises(ContractError):
            read()
        write_json(work / "response.json", {"outcome": "blocked"})
        self.assertIsNone(read())

    def test_reselect_exact_lead_markers_does_not_inherit_review(self):
        p = next(plan for plan in self.plans if self.file in plan["editable"])
        work, value = self.team("selector", p)
        i = value["index"]
        expanded, _ = author_index.expand(i, work, self.paper)
        captured = {**i, "steps": expanded["proof_steps"]}
        plan = evidence.plan_for(self.paper, [self.file], ["T"], self.basis, captured)
        write_json(work / "evidence-plan.json", plan)
        selector = helper(work / "mpv_bind.py").Bind()
        self.assertEqual(selector.index, author_index.starter())
        self.assertIsInstance(selector.warnings(), str)
        feedback = work.parent/".runtime"/"initial"/("hints-" + plan["basis_sha256"] + ".json")
        write_json(feedback, {"basis_sha256": "changed", "advisory_only": True, "warnings": []})
        with self.assertRaises(ValueError):
            selector.warnings()
        write_json(feedback, {"basis_sha256": plan["basis_sha256"], "advisory_only": True, "warnings": [{"item": "G1"}]})
        self.assertEqual(selector.warnings(), [{"item": "G1"}])
        with self.assertRaises(ValueError):
            selector.use("N99")
        with self.assertRaises(ValueError):
            selector.use("N1", "N1")
        selector.use("N1","G1","S1")
        with self.assertRaises(ValueError):
            selector.use("S1")
        selector.save("Recheck the candidate only.", preflight=False)
        saved = load_json(work / "candidate.json")
        result = evidence.check_payload(work, plan, self.paper, saved)
        self.assertEqual(expanded["proof_steps"], result["proof_steps"])
        self.assertNotIn("verdict", saved)
        self.assertNotIn("warnings", saved)

    def test_compact_assignment_retains_all_mathematical_claims(self):
        from mathpaperverifier.components.native_brief import evidence_overview
        from mathpaperverifier.components.continuous import author_brief
        self.assertIn("original argument", author_brief(delegated=True))
        self.assertNotIn("working-statements.json", author_brief(delegated=True))
        for plan in self.plans:
            actual = evidence_overview(plan)
            for field in ("nodes", "goals", "steps", "premises"):
                group = actual[field]
                results = [dict(zip(group["columns"], row, strict=True)) for row in group["rows"]]
                for current, original in zip(results, plan[field], strict=True):
                    for key in ("key","owner","kind","claim","clauses","allowed_dependencies","uses"):
                        self.assertEqual(current.get(key), original.get(key))
                    for loc in ("at", "source"):
                        if loc in original:
                            self.assertEqual(current[loc][:3], original[loc][:3])

    @skipUnless((Path.home()/".elan/toolchains/leanprover--lean4---v4.32.0/bin/lake").is_file(), "Lean 4.32")
    def test_real_failure_in_a_shared_module_rebuilds_without_only_the_bad_suffix(self):
        from mathpaperverifier.components.evidence_recovery import assemble
        extra = deepcopy(self.paper["nodes"][1])
        extra.update(id="U",label="Theorem 3")
        extra["source"] = dict(extra["source"],start_line=6,end_line=6)
        extra["required_checks"][0]["id"]="local:other"
        self.paper["nodes"].append(extra)
        basis={**self.basis,"inventory_sha256":digest(self.paper)}
        plans=[]
        outcomes=[]
        for nid,name,append in [
            ("U","otherProp",b"theorem otherProp : True := trivial\ntheorem broken : True := unknownLemma\n"),
            ("D","admissible",None),("T","admitSelf",b"theorem extraFact : True := trivial\n")]:
            file=self.file if nid!="D" else "PaperOrder/Section01.lean"
            plan=evidence.plan_for(self.paper,[file],[nid],basis,author_index.starter())
            plans.append(plan)
            index=author_index.starter()
            index["nodes"][nid]=name if nid=="D" else {"proved":name}
            outcomes.append((Result({"basis_sha256":plan["basis_sha256"],"index":index}),
                             {file:append} if append else {},None))
        receipt=assemble(self.context,self.folder,self.source,plans,outcomes,self.frozen)
        self.assertEqual(receipt["deferred_branches"],[plans[0]["basis_sha256"]])
        self.assertFalse(receipt["acceptance_inherited"])
        self.assertEqual(load_json(self.folder/"joined-retry-01/combined-build/receipt.json")["exit_code"],0)
        module=(self.root/"project"/self.file).read_text()
        self.assertIn("extraFact",module)
        self.assertNotIn("otherProp",module)
        self.assertEqual(set(load_json(self.root/"working-statements.json")["candidate"]["nodes"]),{"D","T"})

    @skipUnless((Path.home()/".elan/toolchains/leanprover--lean4---v4.32.0/bin/lake").is_file(), "Lean 4.32")
    def test_real_lean_failure_in_only_one_addition_retains_successful_sibling(self):
        from mathpaperverifier.components.evidence_recovery import assemble
        outcomes = list(self.examples())
        bad = next(i for i, (_, edits, _) in enumerate(outcomes) if self.file in edits)
        outcomes[bad][1][self.file] += b"theorem invalidExtension : 1 = 2 := by rfl\n"
        good = 1 - bad
        ok_file = self.plans[good]["editable"][0]
        outcomes[good][1][ok_file] = b"theorem okExtension : 2 = 2 := by rfl\n"
        receipt = assemble(self.context, self.folder, self.source, self.plans, outcomes, self.frozen)
        self.assertEqual(receipt["deferred_branches"], [self.plans[bad]["basis_sha256"]])
        self.assertTrue((self.folder/"joined/deferred-branches.json").is_file())
        self.assertEqual(load_json(self.folder/"joined-retry-01/combined-build/receipt.json")["exit_code"], 0)
        self.assertEqual(receipt["changed"], [ok_file])
        self.assertFalse(receipt["acceptance_inherited"])
        self.assertIn("okExtension", (self.root/"project"/ok_file).read_text())
        self.assertNotIn("localFact", (self.root/"project"/self.file).read_text())
        self.assertEqual(tree_manifest(self.folder / "lead"), self.frozen["files"])
        self.assertNotIn("T", load_json(self.root/"working-statements.json")["candidate"]["nodes"])

    @skipUnless((Path.home()/".elan/toolchains/leanprover--lean4---v4.32.0/bin/lake").is_file(), "Lean 4.32")
    def test_timed_addition_checked_alone_and_returned_as_untrusted_text(self):
        from dataclasses import replace
        from mathpaperverifier.components import evidence_cache, evidence_precheck as guard
        from mathpaperverifier.components.evidence_recovery import assemble, draft_questions
        ready = evidence_cache.build(self.context, self.folder, self.frozen, lambda: False)
        outcomes = list(self.examples())
        bad = next(i for i, (_, edits, _) in enumerate(outcomes) if self.file in edits)
        result, edits, err = outcomes[bad]
        edits[self.file] += b"theorem brokenDraft : 1 = 2 := by rfl\n"
        proposal = (replace(result, outcome="blocked"), edits, err)
        def check(outcome, receipt):
            return guard.precheck(self.context, self.folder, 9, self.plans[bad], outcome,
                                  self.frozen, receipt, lambda: False)
        self.assertIs(check(proposal, None), proposal)
        self.assertIs(check(outcomes[bad], ready), outcomes[bad])
        outcomes[bad] = check(proposal, ready)
        self.assertIn("Compiler error", outcomes[bad][2])
        receipt = assemble(self.context, self.folder, self.source, self.plans, outcomes, self.frozen, warmed=ready)
        self.assertTrue(receipt["available"])
        self.assertEqual(receipt["build_folder"], "joined")
        self.assertFalse((self.folder / "joined-retry-01").exists())
        self.assertNotIn("brokenDraft", (self.root / "project" / self.file).read_text())
        pending = draft_questions(self.plans, outcomes, receipt)
        guard.keep_text(self.folder, self.plans, outcomes, pending)
        target = self.root / "author"
        target.mkdir()
        saved = {"artifact": str(self.root)}
        exposed = guard.transfer_text(saved, target, pending)
        ref = exposed[0]["deferred_proposal"]
        text = load_json(target / ref["file"])
        self.assertFalse(text["acceptance_inherited"] or exposed[0]["joined_as_text"])
        self.assertEqual(text["additions"][self.file].encode(), edits[self.file])
        self.assertEqual(text["candidate"], result.data)
        pending[0]["deferred_proposal"]["sha256"] = "altered"
        with self.assertRaisesRegex(ContractError, "changed"):
            guard.transfer_text(saved, target, pending)

    def test_failed_original_source_is_not_a_local_extension(self):
        from mathpaperverifier.components.evidence_recovery import failed_additions
        outcomes = list(self.examples())
        work = self.folder/"joined"
        build = work/"combined-build"
        freeze_tree(self.folder / "base", work / "project")
        r = dict(cwd=str(work / "project"), timeout=False, interrupted=False, ended=23, exit_code=1)
        write_json(build/"receipt.json", r)
        (build/"stderr.txt").write_text("")
        (build/"stdout.jsonl").write_text("error: " + self.file + ":2:1: original failed\n")
        suffix = next(edits[self.file] for _, edits, _ in outcomes if self.file in edits)
        with (work / "project" / self.file).open("ab") as stream:
            stream.write(suffix)
        self.assertFalse(failed_additions(work, outcomes))
        (build/"stdout.jsonl").write_text("error: " + self.file + ":3:1: append failed\n")
        self.assertEqual(failed_additions(work, outcomes), {self.file})
        write_json(build/"receipt.json", {**r, "timeout": True})
        self.assertFalse(failed_additions(work, outcomes))

    @skipUnless((Path.home()/".elan/toolchains/leanprover--lean4---v4.32.0/bin/lake").is_file(), "Lean 4.32")
    def test_real_lean_build_rejoins_disjoint_extensions_with_no_verdict(self):
        receipt = evidence._assemble(self.context, self.folder, self.source, self.plans, list(self.examples()), self.frozen)
        self.assertEqual([receipt[k] for k in ("nodes", "goals", "steps", "acceptance_inherited")], [2, 1, 1, False])
        self.assertEqual(tree_manifest(self.folder / "lead"), self.frozen["files"])
        submitted = load_json(self.root / "working-statements.json")
        value, _ = author_index.expand(submitted["candidate"], self.root, self.paper)
        self.assertEqual(value["proof_steps"][0]["file"], self.file)
        self.assertEqual(value["local_checks"][0]["proof"], "localFact")
        self.assertNotIn("verdict", receipt)

    def test_premise_selector_cannot_expand_to_another_team(self):
        plan = {"basis_sha256": "D", "premises": [{"id": "x", "uses": ["G1", "G2"]}],
                "goals": [{"key": "G1", "id": "a", "owner": "N1"}, {"key": "G2", "id": "b", "owner": "N2"}],
                "nodes": [{"id": "T", "key": "N1"}, {"id": "D", "key": "N2"}]}
        record = {"proposition": "H", "proof": "h", "premise": "x", "goals": "all_assigned_uses"}
        packet = {"basis_sha256": "D", "index": {"nodes": {"T": "T"}, "premises": [record]}}
        self.assertEqual(evidence.joined_index([(plan, packet)])["premises"][0]["goals"], ["a"])
        self.assertEqual(record["goals"], "all_assigned_uses")


class ReadingTransport(TestCase):
    def test_explicit_decisions_only_and_exact_owner(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = checklist({("T", "inventory"), ("census:A", "coverage")})
            write_json(root/"review-index.json", rows)
            write_json(root/"request.json", {"task": {"role": "graph_review"}})
            write_json(root/"census-matching.json", {"observations": {"A": {"node": "A", "mandatory": True}},
                                                    "checks_by_node": {"T": ["proof.one"]}})
            write_json(root/"graph-review-evidence.json", {"independent_nodes": [{"id": "A", "claim": "A"}]})
            (root/"graph-review-passages.jsonl").write_text(json.dumps({"passage": "P001", "excerpt": "a"}) + "\n")
            py = root / "mpv_review.py"
            py.write_bytes(Path(graph_author.__file__).read_bytes())
            graph_author.navigation(root, rows)
            r = helper(py).Review()
            with self.assertRaises(ValueError):
                r.match(2, "valid", "ambiguous", 1, [0])
            r.match(2, "valid", "synthetic one", 1, [1])
            with self.assertRaises(ValueError):
                r.save("passed", "omitted", preflight=False)
            r.check(1, "different", "synthetic two")
            with self.assertRaises(ValueError):
                r.check(1, "consistent", "overwrite")
            r.find("x", 1, "disagreement", "P001")
            r.save("needs_revision", "synthetic", preflight=False)
            payload = expand(load_json(root/"candidate.json"), rows)
            self.assertEqual(payload["checks"][0]["decision"], "different")
            self.assertEqual(payload["findings"][0]["source"], {"excerpt": "a"})
            self.assertEqual(payload["matches"][0]["checks"], ["proof.one"])
