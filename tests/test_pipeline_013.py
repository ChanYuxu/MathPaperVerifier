"""Three milestones share seven acceptance steps. No model, no submitted manuscript."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier.core.contracts import ContractError, Task, digest, load_json, write_json
from mathpaperverifier.core.files import tree_manifest
from mathpaperverifier.core.store import Store
from mathpaperverifier.pipeline import backbone, checkpoints, controller, metrics, planning, navigation
from mathpaperverifier.pipeline.candidate import coverage
from mathpaperverifier.pipeline.bundles import candidate_zip, export_run, public_data
from mathpaperverifier.components.tex_preview import parse_aux, instrument, numbered_nodes
from mathpaperverifier.project import create, normalized_request, inspect_plan, initial_plan, registry_for
from mathpaperverifier.runtime.engine import Engine
from mathpaperverifier.presentation import projection
from zipfile import ZipFile

PAPER = r"""\documentclass{article}
\usepackage{amsthm}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\begin{document}
\section{First}
\begin{theorem}\label{th:main} $n=n$.\end{theorem}
\input{support}
\begin{proof}[Proof of Theorem~\ref{th:main}]
Use Lemma~\ref{lem:test}.
\end{proof}
\end{document}"""
SUPPORT = r"""% \begin{theorem} Ignore comments \end{theorem}
\begin{lemma}\label{lem:test} $1=1$. \end{lemma}
\begin{proof} By reflexivity. \end{proof}
"""


def scaffold(root):
    root.mkdir()
    write_json(root/"task.json",dict(module="Sample",formalization_status="not_started",reused_modules=[],reused_packages=[]))
    (root/"Sample.lean").write_text("import FormalizationBase\n\nnamespace Sample\n\nend Sample\n")
    return root


class Features(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.src = self.base/"src"
        self.src.mkdir()
        (self.src/"paper.tex").write_text(PAPER)
        (self.src/"support.tex").write_text(SUPPORT)
        self.raw = {"source_root":str(self.src),"title":"Synthetic manuscript","entrypoint":"paper.tex",
            "prevent_idle_sleep":False, "files":["support.tex"],"fresh_manuscript":True,
            "lean_project":str(scaffold(self.base/"blank")),"workers":4,"agent_component":"fixture.codex",
            "plugins":[{"factory":"fixture_plugins:agent","options":{}}]}

    def extract(self):
        files=tree_manifest(self.src)
        return backbone.extract(self.src,{"sha256":digest(files),"files":files},"paper.tex")

    def test_three_modes_have_one_bound_plan_and_distinct_boundaries(self):
        for mode in ("sequential","pipelined","external"):
            raw=dict(self.raw,execution=mode,fresh_manuscript=mode!="external",trust_project_build=mode=="external")
            plan=inspect_plan(normalized_request(raw))
            self.assertEqual(len(plan["boundaries"]),2 if mode=="external" else 3)
            self.assertEqual(plan["bindings"]["candidate_snapshot"]["capability"],"pipeline.candidate")
            self.assertEqual(plan["bindings"]["acceptance"]["component"],"policy.accept")
            self.assertEqual(plan["ownership"]["candidate_snapshot"],"verification" if mode=="external" else "formalization")
            self.assertNotIn("literature_draft", plan["dependencies"])
            self.assertEqual(set(plan["dependencies"]["literature"]),{"intake","inventory","inventory_checks"})
            self.assertIn("candidate_snapshot",plan["dependencies"]["delivery"])
            self.assertNotIn("candidate_snapshot",plan["dependencies"].get("backtranslation",[]))
            self.assertEqual(set(plan["steps"]),set("1234567"))
            run=create(raw,self.base/mode)
            self.assertEqual(plan["plan_sha256"],load_json(run/"plan.json")["plan_sha256"])
            self.assertEqual(len(projection(run)["nodes"]),2)
            self.assertFalse(Store(run).attempts())
            self.assertEqual(projection(run)["acceptance"]["status"],"interim")

    def test_untrusted_external_cannot_build_and_sandboxed_preview_cannot_accept(self):
        with self.assertRaisesRegex(ContractError,"trust_project_build"):
            normalized_request(dict(self.raw,execution="external",fresh_manuscript=False))
        with self.assertRaises(ContractError):
            controller.check_target({"execution":"external"},"formalization")
        with self.assertRaises(ContractError):
            initial_plan(normalized_request(dict(self.raw,component_bindings={"policy.accept":"fixture.codex"})))
        config=normalized_request(self.raw)
        self.assertEqual((config["execution"],config["source_mode"],config["novelty_mode"]),("pipelined","tex","research"))
        with self.assertRaises(ContractError):
            normalized_request(dict(self.raw,source_mode="edition"))
        with self.assertRaises(ContractError):
            normalized_request(dict(self.raw,entrypoint="paper.pdf",source_mode="tex"))

    def test_sequential_blocks_early_readers_and_gates_are_not_blind_dependencies(self):
        for mode in ("sequential","pipelined"):
            request=normalized_request(dict(self.raw,execution=mode))
            _,tasks=initial_plan(request)
            names={"inventory","independent_inventory","primary_draft","tex_preview"}
            tasks=[task for task in tasks if task.id in names]
            early=lambda until: {t.id for t in controller.select(tasks,request,{"intake":{}},until)}
            self.assertEqual(early("formalization"),{"primary_draft","tex_preview"})
            self.assertEqual(early("delivery"),names if mode=="pipelined" else {"primary_draft","tex_preview"})
            self.assertNotIn("candidate_snapshot",next(t for t in tasks if t.id=="independent_inventory").dependencies)
            self.assertEqual(set(t.id for t in controller.select(tasks,request,{"candidate_snapshot":{}},"verification")),names)

    def test_invalid_task_graph_rejected_before_dispatch(self):
        r,_=initial_plan(normalized_request(self.raw))
        a=Task("a","source.preview",1,("b",))
        for group in ([a],[a,Task("b","source.preview",1,("a",))],[a,a],[Task("acceptance","source.preview",6)]):
            with self.assertRaises(ContractError):
                planning.validate_tasks(group,r)

    def test_blank_project_and_frozen_plan_are_checked(self):
        run=create(self.raw,self.base/"saved")
        write_json(run/"plan.json",{})
        with self.assertRaises(ContractError):
            Engine(run,registry_for(load_json(run/"request.json"))).verify_bindings()
        (self.base/"blank/Extra.lean").write_text("axiom old : False")
        with self.assertRaisesRegex(ContractError,"existing mathematics"):
            create(self.raw,self.base/"contaminated")

    def test_numbered_recursive_source_and_separated_proof(self):
        g=self.extract()
        a,b=g["nodes"]
        self.assertEqual(a["proof_source"]["start_line"],9)
        self.assertEqual(b["proof_source"]["file"],"support.tex")
        self.assertEqual(a["proof_dependencies"],[b["id"]])
        self.assertEqual(a["statement_dependencies"],[])
        self.assertEqual(g["order"],[b["id"],a["id"]])
        self.assertFalse(g["approval"])
        (self.src/"paper.tex").write_text("\n\n"+PAPER)
        self.assertEqual([n["id"] for n in self.extract()["nodes"]],[a["id"],b["id"]])

    def test_review_is_only_a_working_graph_and_differences_are_scoped(self):
        g=self.extract()
        a,b=g["nodes"]
        answer={"version":g["version"],"main":[a["id"]],"add":[[b["id"],a["id"],"statement"]],
                "remove":[],"notes":"Need source-only independent inventory."}
        review=backbone.confirm(g,answer)
        self.assertFalse(review["approval"])
        self.assertEqual(backbone.delta(g,review)["possibly_affected"],[a["id"]])
        self.assertFalse(a["main_result"])
        with self.assertRaises(ContractError): backbone.confirm(g,{**answer,"version":"old"})
        with self.assertRaises(ContractError): backbone.confirm(g,{**answer,"add":answer["add"]*2})

    def test_aux_duplicate_references_and_unlabelled_formulas(self):
        aux=self.base/"paper.aux"
        aux.write_text(r"""\newlabel{th:main}{{3.4}{6}{Nested {X}}{theorem.4}{}}
\newlabel{dup}{{2}{1}}
\newlabel{dup}{{3}{2}}
\newlabel{aux@cref}{{5}{7}}
""")
        labels,ambiguous=parse_aux([aux])
        self.assertEqual(labels,{"th:main":{"number":"3.4","page":6}})
        self.assertEqual(ambiguous,["dup"])
        g=self.extract()
        shown=numbered_nodes(g["nodes"],{"labels":labels})
        self.assertEqual(shown[0]["printed_number"],"3.4")
        (self.src/"support.tex").write_text(SUPPORT+r"\begin{equation}x=x\end{equation}")
        refs=instrument(self.src,self.extract())
        self.assertTrue(any(r['part']=="equation" and not r["authored"] for r in refs.values()))
        self.assertEqual(sum(r["part"]=="proof" for r in refs.values()),2)

    def test_partial_and_synthetic_evidence_cannot_become_a_completed_paper(self):
        saved={"candidate_snapshot":{"attempt":"a","result":{"data":{"status":"partial"}},"manifest":{"sha256":"x"}}}
        self.assertFalse(checkpoints.describe(saved,"formalization")["ready"])
        self.assertIsNone(checkpoints.describe(saved,"verification"))
        self.assertEqual(checkpoints.transition(saved,"external"),{})
        a,b=self.extract()["nodes"]
        row={"kind":"theorem","axioms":["Classical.choice"],"is_proof":True}
        pins={a["id"]:"thm",b["id"]:["lem"]}
        self.assertEqual(coverage([a,b],pins,{"thm":row,"lem":row})["unmatched"],[])
        for changed in ({"unsafe":True},{"partial":True},{"kind":"axiom"},{"axioms":["sorryAx"]},{"is_proof":False}):
            self.assertEqual(coverage([a,b],pins,{"thm":row,"lem":{**row,**changed}})["unmatched"],[b["id"]])

    def test_autocapture_exact_tex_label_never_overwrites_explicit_incomplete(self):
        from mathpaperverifier.pipeline.candidate import author_map
        graph=self.extract()
        a,b=graph["nodes"]
        root=self.base/"author"
        (root/"project").mkdir(parents=True)
        (root/"project/Paper.lean").write_text("-- mpv:node @label:th:main\ntheorem main : True := by trivial\n"
            "-- mpv:node @label:lem:test\ndef L : Prop := True\n-- mpv:proof @label:lem:test\ntheorem l : L := by trivial\n")
        mapped, captured=author_map(root,graph)
        self.assertEqual(mapped,{a["id"]:["main"],b["id"]:["L","l"]})
        self.assertEqual(len(captured),2)
        write_json(root/"candidate-map.json",{b["id"]:[]})
        mapped,captured=author_map(root,graph)
        self.assertEqual(mapped[b["id"]],[])
        self.assertEqual(captured,[a["id"]])

    def test_reader_binds_only_unique_matching_labels_and_compiler_ranges(self):
        n=self.extract()["nodes"][0]
        row={"source_file":"Sample.lean","source_range":[1,2,2,0],"is_proof":True}
        locate=lambda inv: navigation.locate([n],{n["id"]:"q"},{"q":row},inv,{"Sample.lean":"example : True := by trivial\n"})
        self.assertEqual(locate([])[0]["end_line"],1)
        self.assertTrue(locate([])[0]["provisional"])
        self.assertEqual(locate([{**n,"id":"N"}])[0]["node"],"N")
        self.assertFalse(locate([n,n]))
        row["source_range"]=[1,1,99,1]
        self.assertFalse(locate([]))

    def test_public_export_boundaries(self):
        self.assertEqual(public_data({"session_id":"secret","math":{"api_key":"secret","claim":"x=x"}}),{"math":{"claim":"x=x"}})
        run=create(self.raw,self.base/"saved")
        with self.assertRaisesRegex(ContractError,"committed delivery"):
            export_run(run,self.base/"release")
        with self.assertRaises(ContractError): export_run(run,run/"books",snapshot=True)
        out=self.base/"snapshot"
        receipt=export_run(run,out,snapshot=True)
        self.assertEqual((receipt["kind"],receipt["verdict"],receipt["interim"]),("snapshot","interim",True))
        self.assertEqual(load_json(out/"snapshot.json")["kind"],"interim")
        self.assertFalse((out/"report.html").exists())
        self.assertTrue(list(out.glob("*.html")))
        with self.assertRaises(ContractError): export_run(run,out,snapshot=True)

    def test_candidate_zip_is_explicitly_unreviewed(self):
        source=scaffold(self.base/"project")
        (source/"scratch.json").write_text("internal")
        info={"manifest":digest(tree_manifest(source))}
        candidate_zip(self.base,info)
        with ZipFile(self.base/"candidate.zip") as archive:
            self.assertNotIn("project/scratch.json",archive.namelist())
            import json
            self.assertFalse(json.loads(archive.read("candidate.json"))["independent_review"])

    def test_overlap_suspension_and_partial_usage(self):
        jobs=[{"id":"primary_draft","spec":{"stage":3},"state":"done"},{"id":"inventory","spec":{"stage":2},"state":"done"}]
        turns=[{"id":"p","job":"primary_draft","stage":3,"started":1,"ended":7,"session_id":"one","usage":{"input_tokens":8}},
               {"id":"q","job":"inventory","stage":2,"started":3,"ended":10,"synthetic":True,"usage":{"input_tokens":222}}]
        events=[{"at":t,"payload":{"clock_session":"id","clock":{"elapsed":t,"awake":a}}} for t,a in ((2,2),(6,4))]
        result=metrics.overview(jobs,turns,10,events,"pipelined")
        self.assertAlmostEqual(result["active_seconds"],7)
        self.assertEqual(result["phases"]["formalization"]["unsettled"],1)
        self.assertIsNone(result["phases"]["verification"]["input_tokens"])
        self.assertEqual(result["phases"]["formalization"]["input_tokens"],8)
        self.assertAlmostEqual(result["overlap_seconds"],2.5)
