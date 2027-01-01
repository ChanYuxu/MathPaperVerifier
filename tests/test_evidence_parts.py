"""The complete graph and verifier receive one paper module per section."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from fixture_support import inventory
from mathpaperverifier.components import author_index, evidence_parts as parts, evidence_work as evidence
from mathpaperverifier.core.contracts import ContractError, Result, digest, load_json
from mathpaperverifier.core.files import freeze_tree


class SectionParts(TestCase):
    def setUp(self):
        self.paper = inventory()
        self.paper["sections"].append(dict(self.paper["sections"][0],id="2",ordinal=2))
        definition,theorem = self.paper["nodes"]
        theorem["section"]="2"
        theorem["source"]["start_line"]=theorem["source"]["end_line"]=3
        other = deepcopy(theorem)
        other.update(id="U",label="Theorem 3")
        other["source"] = dict(theorem["source"],start_line=5,end_line=5)
        other["required_checks"][0]["id"]="local:other"
        other["proof_steps"][0]["id"]="s2"
        self.paper["nodes"].append(other)
        work=TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root=Path(work.name).resolve()
        self.folder=self.root/"joined"
        self.target=self.folder/"project"
        self.file="PaperOrder/Section02.lean"
        self.defs="PaperOrder/Section01.lean"
        base=self.root/"base"
        (base/"PaperOrder").mkdir(parents=True)
        (base/self.file).write_text("import PaperOrder.Section01\n")
        (base/self.defs).write_text("\n\n\n\ntheorem earlier : True := trivial\n")
        self.frozen=freeze_tree(base,self.target)
        stamp={"inventory_sha256":digest(self.paper),"lean_sha256":self.frozen["sha256"]}
        def plan(nid):
            name = self.defs if nid=="D" else self.file
            return evidence.plan_for(self.paper,[name],[nid],stamp,author_index.starter())
        self.plans=[plan(n) for n in ("U","D","T")]
        def packet(plan):
            nid=plan["nodes"][0]["id"]
            data=dict(basis_sha256=plan["basis_sha256"],index=author_index.starter())
            data["index"]["nodes"][nid]=nid
            if nid=="D":
                return Result(data),{},None
            stem=plan["block"]["namespace"]
            name=stem+"."+nid
            body="namespace "+stem+"\ntheorem "+nid+" : True := trivial\nend "+stem
            data["index"]["steps"].append(dict(owner=name,node=nid,step="s",fragment="trivial",
                                              explanation="Introduction",at_line=3))
            if nid=="U":
                data["index"]["steps"].append(dict(owner="earlier",node=nid,step="prev",fragment="trivial",
                                                  explanation="Prior proof",at_line=5))
            return Result(data),{self.file:body.encode()},None
        self.results=[packet(plan) for plan in self.plans]

    def join(self):
        return parts.append(self.target,self.paper,self.plans,self.results,self.frozen,self.folder/"extension-map.json")

    def test_balances_large_sections_with_whole_nodes_only(self):
        self.assertEqual(len(evidence.partition(self.paper,5)),2)
        for item in self.paper["nodes"][1:]:
            item["required_checks"]*=40
        groups=evidence.partition(self.paper,3)
        self.assertEqual(sorted(y for _,y in groups),[["D"],["T"],["U"]])
        self.assertEqual(len(evidence.partition(self.paper,2)),2)
        self.paper["nodes"][-1]["source"]=self.paper["nodes"][1]["source"]
        self.assertEqual(len(evidence.partition(self.paper,4)),2)

    def test_steps_shift_only_inside_their_own_appended_declaration(self):
        files, assignments=self.join()
        self.assertEqual(files,{self.file})
        rows=evidence.joined_index(assignments)["steps"]
        self.assertEqual([r["at_line"] for r in rows],[6,5,3])
        self.assertEqual(self.results[0][0].data["index"]["steps"][0]["at_line"],3)
        names=author_index.catalogue(self.target)
        for row in rows:
            self.assertEqual(author_index._step(names,row)["start_line"],row["at_line"])
        self.assertFalse(load_json(self.folder/"extension-map.json")["acceptance_inherited"])
        expected=[None,2,2,2,0,0,0]
        self.assertEqual([parts.owner_at(self.folder,self.file,i,self.plans,self.results)for i in range(1,8)],expected)
        with (self.target/self.file).open("a") as f:
            f.write("-- changed\n")
        self.assertIsNone(parts.owner_at(self.folder,self.file,6,self.plans,self.results))

    def test_partial_retry_leaves_sibling_and_recalculates_anchors(self):
        self.results[2]=(self.results[2][0],{},"failed")
        files,assignments=self.join()
        self.assertEqual(files,{self.file})
        self.assertNotIn("theorem T",(self.target/self.file).read_text())
        self.assertEqual(assignments[0][1]["index"]["steps"][0]["at_line"],3)

    def test_collision_identifies_later_source_block_independent_of_dispatch_order(self):
        for i in (0,2):
            self.results[i][1][self.file] += b"\ntheorem accidental : True := trivial\n"
        with self.assertRaises(parts.BlockConflict) as exc:
            self.join()
        self.assertEqual(exc.exception.indices,[0])
        self.assertEqual(exc.exception.name,"accidental")
        self.assertEqual(exc.exception.file,self.file)
        self.assertFalse(load_json(self.folder/"extension-map.json")["acceptance_inherited"])

    def test_overlapping_or_changed_plans_fail_closed(self):
        for invalid in [self.plans[:-1],self.plans+[self.plans[0]]]:
            with self.assertRaises(ContractError):
                parts.verify_partition(self.paper,invalid)
        plan=self.plans[0]
        plan["block"]["first"]=1
        plan["basis_sha256"]=digest({k:v for k,v in plan.items() if k!="basis_sha256"})
        with self.assertRaises(ContractError):
            self.join()

    def test_wrong_file_and_anchor_cannot_move_into_a_sibling(self):
        self.results[0][1][self.defs]=b"def changed := true\n"
        with self.assertRaises(ContractError):
            self.join()
        del self.results[0][1][self.defs]
        self.results[0][0].data["index"]["steps"][0]["owner"]=self.results[2][0].data["index"]["steps"][0]["owner"]
        with self.assertRaisesRegex(ContractError,"proof anchor"):
            self.join()

    @skipUnless((Path.home()/".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean").is_file(), "Lean 4.32")
    def test_lean_compiles_both_extensions_in_one_paper_section(self):
        import os, subprocess
        lean=Path.home()/".elan/toolchains/leanprover--lean4---v4.32.0/bin/lean"
        self.join()
        env={**os.environ,"LEAN_PATH":str(self.target)}
        for file in (self.defs,self.file):
            r=subprocess.run([str(lean),"-o",file[:-5]+".olean",file],cwd=self.target,env=env,
                             capture_output=True,timeout=45,text=True)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        proof="import PaperOrder.Section02\n#check Section02Local01.T\n#check Section02Local02.U\n"
        r=subprocess.run([str(lean),"--stdin"],input=proof,cwd=self.target,env=env,capture_output=True,timeout=45,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
