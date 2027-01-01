"""Exercise the real offline dependency view on a synthetic, non-verdict page."""
from pathlib import Path
from shutil import which
from subprocess import run
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from fixture_support import inventory, PAPER
from mathpaperverifier.presentation import page


BROWSER = Path(__file__).resolve().parent / "browser"


class InterfaceLanguage(TestCase):
    def test_english_interface_preserves_manuscript_text(self):
        assets = BROWSER.parents[1] / 'src/mathpaperverifier/assets'
        for asset in assets.iterdir():
            if asset.suffix in {".html", ".css", ".js", ".mjs"}:
                with self.subTest(asset=asset.name):
                    self.assertNotRegex(asset.read_text(), r"[\u4e00-\u9fff]")
        self.assertIn('lang="en"', (assets / 'workbench.html').read_text())
        manuscript = "原文定理"
        report = page({"title": manuscript})
        self.assertIn("lang='en'", report)
        import json
        initial = json.loads(report.split("id='initial'>")[1].split("</script>")[0])
        self.assertEqual(initial["title"], manuscript)


@skipUnless(which("node") and (BROWSER / "node_modules/playwright").is_dir(), "Optional browser runtime")
class DependencyReader(TestCase):
    def test_open_dependencies_and_follow_step_without_reinterpreting_evidence(self):
        source = inventory()
        dep = {"status": "review_required", "alignment": {
            "expected": ["statement", "proof"], "observed": ["statement_type", "proof_annotation"],
            "paths": {"statement_type": ["theorem", "admissible"],
                      "proof_annotation": ["theorem", "support", "admissible"]}, "issues": ["missing_proof"]}}
        value = {
            "title": "Synthetic display fixture only", "request_sha256": "synthetic", "nodes": source["nodes"],
            "registry": source, "usage": {"synthetic_sessions": 1}, "stages": {},
            "timing":{"processes":{"peak":7},"proof_windows":[{"protected":3}],
                      "author_flow":{"native_launches":{"core_proof":0}},
                      "work_cost":{"repeat_totals":{"attempt_count":2,"finished_agent_calls":1,
                          "agent_occupied_seconds":9,"uncached_input_tokens":731,"cached_input_tokens":411,"output_tokens":32},
                          "repeat_by_role":{"graph_review":{"finished_agent_calls":1,"agent_occupied_seconds":9,
                           "uncached_input_tokens":731,"cached_input_tokens":411,"output_tokens":32}}},
                      "handoffs":[{"core":{"peak":0,"parallel_seconds":0},
                                   "local_during_lead":45,"lead_to_join_seconds":93,"longest_slot_wait":1.1}],
                      "graph_rounds":[{"required":14,"fresh":3,"retained":11,"independence":1,
                                       "arguments":2,"joint_answers":1,"joint_checks":2,
                                       "indexed_checks":14,"prior_basis_reads":12,
                                       "edited_facts":3,"linked_facts":4,"stable_facts":23,
                                       "individual_answers":1,"explicit_answers":2,"answered_checks":3,
                                       "findings":2,"repeated":0,"same_site_only":1}]},
            "node_progress": {"D": {"statement_code": True}, "T": {"statement_code": True, "proof_code": True,
                              "proof_compiled": True, "proof_semantics": "review_required"}}, "jobs": [],
            "source_files": {"paper.tex": PAPER}, "lean_files": {"Sample.lean": "-- proof\n-- step\n"},
            "proof_steps": [{"node": "T", "step": "s1", "file": "Sample.lean", "start_line": 2, "end_line": 2}],
            "acceptance": {"status": "interim", "dimensions": {"dependency_fidelity": False},
                           "dependency_fidelity": {"status": "open", "different_routes": ["T"],
                                                   "counts": {"edges": 2, "differences": 2, "open": 1}}},
            "dependency_comparison": {"T": {"D": dep}},
            "revision_history":[{"action":"adjudicated","job":"proof_review","attempt":"test",
                "issues":1,"returns":2,"details":[{"id":"x","target":["T","s1"],"consecutive":2,
                    "objections":["Synthetic <b>objection</b>"]}],
                "decisions":[{"id":"x","decision":"confirmed_finding","evidence":"test page 1",
                              "effect":"Synthetic effect only","reason":"Synthetic reasoning"}]},
                {"action":"hold","job":"graph_review","attempt":"held","issues":2,"returns":4,
                 "trigger":"unresolved_site","site_changes":{"new":1,"changed":0,"unchanged":1},
                 "sites":[{"owner":"T","lane":"inference","step":"s1","file":"paper.tex","first":4,"last":4},
                          {"owner":"T","lane":"citation","use":"u","file":"paper.tex","first":3,"last":4}]}],
            "proof_impact":[{"nodes":["T"],"complete":True,"paths":{"T":["T"]}}],
            "step_dependency_comparison": {"T/s1": {"D": {**dep, "owner": "Sample", "scope": "owning_declaration"}}},
            "reviews": {
                "graph_review": {"checks": [{"aspect": "dependencies", "item": "T", "decision": "unresolved",
                                              "reason": "Synthetic graph <b>check</b>"}]},
                "proof_review": {"proof_assessments": [{"node": "T", "original_proof": "gap", "route": "alternative"}],
                                 "checks": [{"aspect": "step_dependency_difference", "item": "T/s1/D",
                                              "decision": "different", "reason": "Synthetic step only."}]},
            },
        }
        with TemporaryDirectory() as room:
            report = Path(room) / "report.html"
            value["recovery"] = {"events":[{"job":"<unsafe>", "action":"review_return", "count":4},
                                          {"job":"graph_review", "action":"preflight_restored"}],
                                 "seconds":3, "usage":{"input_tokens":45,"output_tokens":12}}
            report.write_text(page(value))
            value.pop("recovery")
            retry_only = report.with_name('retry-only.html')
            value['timing']['input_counters'] = {'partition_retries':[{'preserved':2,'retried':['g3']}]}
            value['timing']['work_cost'] = {'repeat_totals':{'attempt_count':0}}
            value["node_progress"]["T"]["upstream"] = {"status": "waiting", "path": ["D","T"], "prior_merge": True}
            value["node_progress"]["T"]["upstream"]["prior"] = {"proof_compiled": True, "proof_semantics":"passed"}
            value["node_progress"]["T"]["proof_compiled"] = False
            value["registry"]["citation_uses"] = [dict(id=k, node="T", role="background") for k in ("u","v")]
            value["citations"] = [
                {"id":"u","external":"book","source_locator":"§2","source_status":"unavailable",
                 "decision":"background","reason":"Synthetic limit.","edition_access":{
                     "selected":"unavailable","note":"Publisher <b>unavailable</b>."}},
                {"id":"v","external":"prior","source_locator":"§1","source_status":"verified",
                 "decision":"background","reason":"Synthetic text.","edition_access":{
                     "selected":"preprint","note":"Preprint only."}}]
            value["citation_materials"] = {"stage":"recorded","rows":[
                {"id":"u","external":"book","sha256":"example1","material":"access_log","locator":"§2"},
                {"id":"v","external":"prior","sha256":"example2","material":"document","locator":"§1"}]}
            retry_only.write_text(page(value))
            confirmed = report.with_name("confirmed.html")
            value["source_reviews"] = [dict(item="v", aspect="citation_source", decision="consistent",
                                            reason="Independent fixture reading.")]
            confirmed.write_text(page(value))
            limited = report.with_name("abstract.html")
            value["citation_materials"]["rows"][1].update(material="abstract", text_available=False)
            value["node_progress"]["T"].pop("upstream")
            value["node_progress"]["T"]["background_warnings"] = ["D"]
            limited.write_text(page(value))
            result = run(["node", "-e", r"""
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
(async () => {
  const browser=await chromium.launch({channel:'chrome'}).catch(e=>{console.error(e.message);process.exit(77);});
  try {
    const page=await browser.newPage({offline:true});
    page.setDefaultTimeout(3500);
    const errors=[];
    page.on('pageerror', e=>errors.push(e.stack||e.message));
    await page.goto(process.argv[1]);
    assert.match(await page.locator('#recovery summary').innerText(),/Preflight restored.*45.*12/);
    await page.locator('#recovery summary').click();
    assert.match(await page.locator('#recovery table').innerText(),/Missing submission data.*4 items/);
    assert.equal(await page.locator('#recovery unsafe').count(),0);
    await page.locator('#recovery summary').click();
    const timing=await page.locator('#run-timing').textContent();
    assert.match(timing,/Coverage 14 · Reassessed 3 \(Independence conflicts 1\) · Arguments and scope 2/);
    assert.match(timing,/Grouped responses 1 · Items covered 2 · Individual responses 1 · Total 2 responses covering 3 items/);
    assert.match(timing,/Index 14 items · Previous evidence read 12 items · Changed arguments 3 · Linked 4 · No recorded impact path 23 · Reused 11/);
    assert.match(timing,/Core proof capacity 3 slots · Started 0 times/);
    assert.match(timing,/Peak concurrent proofs 0 workers/);
    assert.match(timing,/Overlap with lead author/);
    assert.match(timing,/Time to merge/);
    assert.match(timing,/Revision cost · Completed calls 1 · Uncached input 731 · Output 32/);
    assert.match(timing,/Graph review/);
    assert.equal(await page.locator('#checks-summary .measure').count(),5);
    assert.match(await page.locator('[data-chart="statement_code"]').innerText(),/2\s*\/\s*2/);
    assert.match(await page.locator('[data-chart="proof_compiled"]').innerText(),/1\s*\/\s*1/);
    assert.match(await page.locator('[data-chart="proof_semantics"]').innerText(),/0\s*\/\s*1/);
    await page.locator('.segments button[data-bucket=alternative]').click();
    assert.match(await page.locator('.check-rows').innerText(),/Alternative proof/);
    assert.equal(await page.locator('.check-rows [data-node=D]').count(),0);
    await page.locator('.check-rows [data-pin=T]').click();
    assert.equal(await page.locator('.focus-node[data-node=T]').count(),1);
    assert.equal(await page.locator('.before-node[data-node=D]').count(),1);
    await page.locator('[data-trace=down]').click();
    assert.equal(await page.locator('#graph .node.dim').count(),1);
    await page.locator('#graph svg').click({position:{x:6,y:6}});
    assert.equal(await page.locator('#graph .dim').count(),0);
    await page.locator('#graph-search').fill('Definition 1');
    await page.locator('#graph-search').press('Enter');
    assert.equal(await page.locator('.after-node[data-node=T]').count(),1);
    const size=Number(await page.locator('#graph svg').getAttribute('width'));
    await page.locator('[data-zoom=in]').click();
    assert.ok(Number(await page.locator('#graph svg').getAttribute('width'))>size);
    await page.locator('[data-zoom=reset]').click();
    assert.equal(Number(await page.locator('#graph svg').getAttribute('width')),size);
    await page.locator('[data-close-check]').click();
    assert.equal(await page.locator('#summary-toggle').getAttribute('aria-expanded'),'false');
    await page.locator('#summary-toggle').click();
    assert.match(await page.locator('#summary').innerText(),/Dependencies · Pending/);
    await page.locator('[data-tab="reviews"]').click();
    assert.match(await page.locator('[data-dependency-comparison]').innerText(),/2 comparisons · 2 differences · 1 open/);
    assert.match(await page.locator('[data-dependency-comparison]').innerText(),/Different proof route · T/);
    const adjudication=page.locator('[data-revision-decisions]');
    await adjudication.locator(':scope > summary').click();
    await adjudication.locator('article summary').click();
    assert.match(await adjudication.innerText(),/Repeated evidence 2 times/);
    assert.match(await adjudication.innerText(),/Local issue unresolved\. Overall assessment held/);
    assert.match(await adjudication.innerText(),/New location 1 · Evidence changed 0 · Evidence unchanged 1/);
    assert.match(await adjudication.innerText(),/Inference · T · s1 · paper.tex L4/);
    assert.match(await adjudication.innerText(),/Applicability · T · u · paper.tex L3–4/);
    assert.match(await adjudication.innerText(),/Synthetic <b>objection<\/b>/);
    assert.match(await adjudication.innerText(),/Closed with findings/);
    assert.match(await adjudication.innerText(),/Synthetic effect only/);
    assert.match(await adjudication.innerText(),/Source and Lean paths/);
    const panel=page.locator('[data-dependency-node="T"]');
    assert.equal(await panel.locator('[data-dependency-target]').count(),0);
    await panel.locator('summary').click();
    const step=panel.locator('[data-dependency-step="s1"]');
    await step.waitFor();
    assert.equal(await panel.locator('[data-dependency-target="D"]').count(),2);
    assert.match(await panel.innerText(),/Synthetic graph <b>check<\/b>/);
    assert.match(await step.innerText(),/Declaration only Sample/);
    assert.match(await step.innerText(),/Missing proof dependency/);
    assert.match(await step.innerText(),/theorem → support → admissible/);
    assert.match(await step.innerText(),/Synthetic step only/);
    assert.doesNotMatch(await panel.innerText(),/Final explanation attached/);
    await step.locator('[data-step="s1"]').click();
    assert.match(await page.locator('#paper').innerText(),/Apply reflexivity/);
    assert.match(await page.locator('#lean .highlight').innerText(),/step/);
    await page.locator('[data-tab="reviews"]').click();
    await step.locator('[data-node="D"]').click();
    assert.match(await page.locator('#reader-heading').innerText(),/Definition 1/);
    await page.goto(process.argv[2]);
    assert.deepEqual(errors,[]);
    const only=await page.locator('#run-timing [data-rework-cost]').textContent();
    assert.match(only,/Revision cost · Final review rounds 1/);
    assert.match(only,/Groups retained: 2/);
    await page.locator('[data-tab="overview"]').click();
    assert.match(await page.locator('#graph .node[data-node="T"] .sub').textContent(),/Prior review kept · Awaiting upstream repair/);
    await page.locator('[data-tab="literature"]').click();
    assert.match(await page.locator('#node-list').textContent(), /Previously compiled/);
    assert.doesNotMatch(await page.locator('#node-list').textContent(), /Previously reviewed/);
    assert.match(await page.locator('#counts').textContent(),/0\/2 Sources/);
    assert.match(await page.locator('[data-citation-card="v"]').textContent(),/Source retrieved · Review pending/);
    const notice=page.locator('#literature [data-source-access]');
    assert.match(await notice.innerText(),/Preprints 1 · Missing texts 1/);
    await notice.locator('summary').click();
    assert.match(await notice.innerText(),/Full text unavailable\. Source check skipped/);
    assert.equal(await notice.locator("b").count(),0);
    assert.match(await page.locator('[data-source-inventory] summary').textContent(),/Documents 1 · Citation sites 1 · Retrieval logs only 1/);
    await page.locator('[data-tab="reviews"]').click();
    await page.locator('#reviews [data-source-access] summary').click();
    assert.match(await page.locator('#reviews [data-source-access]').innerText(),/Preprint only/);
    await page.goto(process.argv[3]);
    assert.match(await page.locator('#counts').textContent(),/1\/2 Sources/);
    assert.match(await page.locator('[data-citation-card="v"]').textContent(),/Preprint · Source verified/);
    await page.goto(process.argv[4]);
    assert.match(await page.locator('#counts').textContent(),/0\/2 Sources/);
    assert.match(await page.locator('[data-citation-card="v"]').textContent(),/Checked only the abstract/);
    assert.match(await page.locator('#literature [data-source-access]').textContent(),/Abstract or metadata only 1/);
    assert.match(await page.locator('#reviews [data-source-access]').textContent(),/Only the abstract/);
    await page.locator('[data-tab="overview"]').click();
    await page.locator('#graph .node[data-node="T"]').click();
    assert.match(await page.locator('#reader-heading').innerText(),/Background issue, no effect here D/);
    assert.doesNotMatch(await page.locator('#reader-heading').innerText(),/Dependency blocked/);
    assert.deepEqual(errors,[]);
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
""", report.resolve().as_uri(),retry_only.resolve().as_uri(),confirmed.resolve().as_uri(),
                 limited.resolve().as_uri()], cwd=BROWSER, capture_output=True, text=True, timeout=30)
        if result.returncode == 77:
            self.skipTest(result.stderr.splitlines()[0])
        self.assertEqual(result.returncode, 0, result.stderr)
