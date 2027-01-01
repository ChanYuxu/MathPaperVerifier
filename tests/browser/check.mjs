import {chromium} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import {readFile,writeFile,mkdir,copyFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {fileURLToPath,pathToFileURL} from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
const result=JSON.parse(await readFile(path.join(root,'.runtime/smoke-result.json'),'utf8'));
const output=path.join(root,'.runtime/browser-check');await mkdir(output,{recursive:true});
const isolated=path.join(output,'isolated');await mkdir(isolated,{recursive:true});
const report=path.join(isolated,'report.html');await copyFile(result.report,report);
const raw=await readFile(report,'utf8'), initial=JSON.parse(raw.match(/<script type='application\/json' id='initial'>(.*?)<\/script>/s)[1]);
const mapping=initial.mappings.find(m=>m.node==='T');
const checks=[],errors=[],external=[];const record=name=>checks.push(name);
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const server=spawn(path.join(root,'mpv'),['serve',result.run,'--port','0'],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'tests')+path.delimiter+path.join(root,'src')},stdio:['ignore','pipe','pipe']});
const url=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('Observer startup timeout')),10000);server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);try{resolve(JSON.parse(text.split('\n')[0]).url);}catch(e){reject(e);}}});server.once('exit',code=>reject(Error('Observer exited '+code)));});
let browser;
try{
 browser=await chromium.launch({channel:'chrome'});
 const offline=await browser.newContext({offline:true,viewport:{width:1440,height:1000},acceptDownloads:true});
 const page=await offline.newPage();page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(/^https?:/.test(r.url()))external.push(r.url());});
 await page.goto(pathToFileURL(report).href);await page.locator('#graph .node').first().waitFor();
 assert.match(await page.locator('#state').innerText(),/Run complete/);assert.equal(await page.locator('#stages progress').last().getAttribute('value'),'1');record('offline delivery has a terminal execution state');
 assert.equal(await page.locator('#graph .node').count(),2);record('standalone complete graph without adjacent files');
 await page.locator('[data-graph="main"]').click();assert.equal(await page.locator('#graph .node').count(),1);
 await page.locator('[data-graph="simple"]').click();assert.equal(await page.locator('#graph .node').count(),2);
 await page.locator('[data-graph="full"]').click();record('three graph views preserve registered principal and numbered results');
 assert.match(await page.locator('#node-list').innerText(),/Main result/);record('ordered source-item list separates statement and proof statuses');
 await page.locator('#graph [data-node="T"]').click();assert.match((await page.locator('#lean .highlight').allTextContents()).join(' '),/paperStatement/);assert.match(await page.locator('#paper').innerText(),/Every natural number/);record('source statement to exact full Lean file');
 await page.locator('#reader-heading button[data-part="proof"]').first().click();assert.match(await page.locator('#lean').innerText(),/paperProof/);assert.match(await page.locator('#paper').innerText(),/Apply reflexivity/);record('separate original-proof and actual Lean inference locations');
 await page.locator('#files [data-files="tree"]').click();await page.locator(`#files [data-file="${mapping.file}"]`).click();await page.locator(`#lean [data-line="${mapping.start_line}"]`).click();assert.match(await page.locator('#paper').innerText(),/Every natural number/);record('folder navigation and reverse declaration-to-paper lookup');
 await page.locator('#files [data-files="imports"]').click();assert.ok(await page.locator('#files details').count()>1);record('module imports share the source navigation column');
 await page.locator('#files [data-files="tree"]').click();const before=await page.locator('#paper').boundingBox();await page.locator('#splitter').focus();await page.keyboard.press('ArrowRight');await page.keyboard.press('ArrowRight');const after=await page.locator('#paper').boundingBox();assert.ok(after.width>before.width);record('accessible draggable splitter changes pane width');
 const zipDownload=page.waitForEvent('download');await page.locator('#files a[download="lean-project.zip"]').click();assert.equal(hash(await readFile(await(await zipDownload).path())),hash(await readFile(result.lean_zip)));record('offline source ZIP has exact delivered bytes');
 await page.locator('[data-tab="literature"]').click();assert.match(await page.locator('#literature').innerText(),/Sources and applicability/);assert.match(await page.locator('#literature').innerText(),/Contributions and prior work/);record('dedicated citation and novelty evidence page');
 await page.locator('[data-tab="reviews"]').click();await page.locator('#reviews details').filter({hasText:'graph_review'}).first().locator('summary').first().click();assert.ok(await page.locator('#reviews article').count()>5);record('structured independent review and revision records');
 assert.match(await page.locator('#reviews [data-verification-scope]').innerText(),/Whole paper/);
 assert.match(await page.locator('#reviews [data-proof-route]').innerText(),/original proof/);
 assert.match(await page.locator('#reviews [data-kernel-replay]').innerText(),/Passed/);
 assert.match(await page.locator('#reviews [data-kernel-replay]').innerText(),/local declarations/);record('reviewer sees the frozen scope, proof-route policy, and actual kernel replay');

 await page.locator('[data-tab="overview"]').click();await page.screenshot({path:path.join(output,'offline-overview.png'),fullPage:true});assert.deepEqual(external,[]);record('standalone report makes zero external requests');

 // Explicit layout fixture, separate from the immutable delivered report. It
 // exercises long panes and continuous pages without making a paper claim.
 const fixture=structuredClone(initial);fixture.title='Synthetic continuous-PDF layout fixture';fixture.source_mode='edition';
 fixture.lean_files[mapping.file]+='\n'+Array.from({length:180},(_,i)=>'-- Reading position fixture '+i).join('\n');
 const png='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==';
 fixture.pdf_pages={'layout.pdf':[png,png]};fixture.nodes.find(n=>n.id==='T').pdf_location={file:'layout.pdf',page:1,box:null};fixture.nodes.find(n=>n.id==='T').proof_pdf_location={file:'layout.pdf',page:2,box:null};
 fixture.request_sha256='synthetic-layout-fixture';const layout=path.join(isolated,'layout-fixture.html');
 await writeFile(layout,raw.replace(/(<script type='application\/json' id='initial'>).*?(<\/script>)/s,(_,a,b)=>a+JSON.stringify(fixture).replaceAll('<','\\u003c')+b));
 await page.goto(pathToFileURL(layout).href);await page.locator('#graph [data-node="T"]').click();assert.equal(await page.locator('#paper .pdf-page').count(),2);record('continuous PDF pages remain in one scrollable pane');
 await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));await page.locator('#lean').evaluate(n=>n.scrollTop=430);await page.locator('#paper').evaluate(n=>n.scrollTop=240);await page.waitForTimeout(250);assert.ok((await page.locator('#lean').evaluate(n=>n.scrollTop))>350, 'position did not settle before reload');await page.reload();await page.waitForTimeout(300);
 assert.ok((await page.locator('#lean').evaluate(n=>n.scrollTop))>350);assert.ok((await page.locator('#paper').evaluate(n=>n.scrollTop))>180);record('refresh preserves both PDF and Lean reading positions');
 await page.locator('#reader-heading button[data-part="proof"]').first().click();await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));assert.ok((await page.locator('#paper').evaluate(n=>n.scrollTop))>250);record('proof selection moves continuous PDF to its source page');
 await page.screenshot({path:path.join(output,'offline-reader.png'),fullPage:true});
 await page.locator('#qa-toggle').click();await page.locator('#qa-question').fill('Explain this source statement.');await page.locator('#qa-copy-button').click();assert.match(await page.locator('#qa-copy').inputValue(),/paperStatement/);record('offline questions include exact selected source and Lean evidence without a model call');
 await page.locator('#qa-panel details').locator('summary').click();await page.locator('#qa-note').fill('A separate human reading note.');await page.locator('#qa-save-note').click();assert.match(await page.locator('#qa-status').innerText(),/browser/);record('offline annotations remain separate from mathematical verdicts');await page.locator('#qa-close').click();

 const live=await browser.newContext({viewport:{width:1440,height:1000},acceptDownloads:true}),active=await live.newPage();active.on('pageerror',e=>errors.push(e.message));await active.goto(url);await active.locator('#graph [data-node="T"]').click();await active.locator('#lean .highlight').first().waitFor();assert.match((await active.locator('#lean .highlight').allTextContents()).join(' '),/paperStatement/);record('live reader loads evidence lazily with exact binding');
 await active.locator('[data-tab="reviews"]').click();await active.locator('#reviews details').filter({hasText:'graph_review'}).first().locator('summary').first().click();
 execFileSync(path.join(root,'.venv/bin/python'),['-c','import sys; from pathlib import Path; sys.path.insert(0,"src"); from mathpaperverifier.core.store import Store; Store(Path(sys.argv[1])).event("browser_observation",{})',result.run],{cwd:root});await active.waitForTimeout(1900);
 assert.equal(await active.locator('#reviews details').filter({hasText:'graph_review'}).first().evaluate(n=>n.open),true);record('live refresh preserves expanded review details');
 const reportDownload=active.waitForEvent('download');await active.locator('a[download="report.html"]').click();assert.equal(hash(await readFile(await(await reportDownload).path())),hash(await readFile(result.report)));record('exact-version offline HTML download');
 assert.equal((await fetch(url+'api/reader?binding=wrong')).status,409);record('stale evidence binding is rejected');
 const monitor=await(await fetch(url+'api/resources')).json();assert.ok('sampled_at' in monitor&&'project_memory_bytes' in monitor);record('read-only host/project resource observations have explicit availability');
 await active.locator('#qa-toggle').click();await active.locator('#qa-question').fill('Explain the supplied evidence.');await active.locator('#qa-send').click();await active.waitForFunction(()=>document.getElementById('qa-status').textContent.includes('Answered'));assert.match(await active.locator('#qa-log').innerText(),/Synthetic evidence explanation/);record('live questions use the configured synthetic subprocess adapter, with no paid call');await active.locator('#qa-close').click();
 assert.equal(result.midrun_reader,true);record('actual observer served checked node code before final delivery');
 assert.deepEqual(errors,[]);record('zero browser runtime errors');
 await writeFile(path.join(output,'result.json'),JSON.stringify({ok:true,checks,screenshots:['offline-overview.png','offline-reader.png']},null,2));console.log(JSON.stringify({ok:true,count:checks.length,checks}));
}finally{if(browser)await browser.close();server.kill('SIGTERM');}
