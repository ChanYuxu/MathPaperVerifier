// Browser-only exercise of upload -> preflight -> graph -> model-free TeX compilation -> PDF navigation.
import {chromium} from '@playwright/test';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdir,readFile} from 'node:fs/promises';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
const [source,output]=process.argv.slice(2);
const manuscript=source?await readFile(source):Buffer.from(String.raw`\documentclass{article}
\usepackage{amsthm}
\newtheorem{theorem}{Theorem}
\begin{document}
\begin{theorem}\label{test}For each $n$, $n=n$.\end{theorem}
\newpage
\begin{proof}[Proof of Theorem~\ref{test}]By reflexivity.\end{proof}
\end{document}`);
const server=spawn(path.join(root,'.venv/bin/python'),['tests/browser/workbench_fixture.py'],{
  cwd:root,env:{...process.env,PYTHONPATH:'src'+path.delimiter+'tests'},stdio:['pipe','pipe','inherit']});
const lines=createInterface({input:server.stdout})[Symbol.asyncIterator]();
const read=async()=>{let v=await lines.next();assert(!v.done,'Workbench stopped');return JSON.parse(v.value);};
let browser,page;const errors=[],urls=[];
try {
  const {url}=await read();
  browser=await chromium.launch({channel:process.env.MPV_BROWSER||'chrome',headless:true});
  page=await browser.newPage({viewport:{width:1360,height:820}});
  page.setDefaultTimeout(10000);
  page.on('pageerror',error=>errors.push(String(error.stack)));
  page.on('request',req=>urls.push(req.url()));
  page.on('response',resp=>{if(!resp.ok()&&resp.status()!==304)errors.push(resp.status()+' '+resp.url());});
  await page.goto(url);
  await page.getByText('Connected').waitFor();
  await page.locator('#new').click();
  assert.equal(await page.locator('html').getAttribute('lang'),'en');
  const upload=page.locator('.upload .file-input');
  assert.match(await upload.innerText(),/Choose file[\s\S]*No file selected/);
  await page.locator('[name=manuscript]').setInputFiles({name:'paper.tex',mimeType:'application/x-tex',buffer:manuscript});
  assert.match(await upload.innerText(),/paper\.tex/);
  await page.locator('[name=title]').fill('Verification · <sample> & draft');
  const response=page.waitForResponse(r=>r.url().endsWith('/api/prepare'));
  await page.locator('#prepare [type=submit]').click();
  const plan=await (await response).json();
  assert.ok(!plan.error,plan.error);
  assert(plan.nodes>0&&!plan.started);
  assert.equal(plan.execution,'pipelined');
  assert.equal(await page.locator('#confirm li').count(),7);
  await page.getByText('Start later').click();
  const card=page.locator('article.selected');
  await card.waitFor();
  assert.equal(await card.locator('.phase').count(),3);
  await page.locator('[data-group="live"]').click();
  assert.equal(await page.locator('article').count(),0);
  await page.locator('[data-group="waiting"]').click();
  await card.waitFor();
  await page.locator('[data-group="all"]').click();
  if(output){await mkdir(output,{recursive:true});await page.screenshot({path:path.join(output,'workbench.png')});}
  await page.locator('#search').fill('non-match-query');assert.equal(await page.locator('article').count(),0);
  await page.locator('#search').fill('verification');
  await card.locator('button.primary').click();
  await page.locator('#node-list button[data-node]').first().waitFor();
  assert.equal(await page.locator('#node-list button[data-node]').count(),plan.nodes);
  await page.locator('#expand-graph').click();
  assert.equal(await page.locator('#expand-graph').getAttribute('aria-pressed'),'true');
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#expand-graph').getAttribute('aria-pressed'),'false');
  await page.locator('[data-tab="reader"]').click();
  await page.locator('#files button[data-node][aria-pressed=true]').waitFor();
  await page.locator('[data-tab="overview"]').click();
  if(output)await page.screenshot({path:path.join(output,'skeleton.png')});
  await page.locator('#node-list button[data-node]').first().click();
  await page.locator('#paper .tex-panel').waitFor();
  server.stdin.write(plan.id+'\n');
  const result=await read();
  assert.equal(result.compiled,true);
  await page.locator('[data-source-view=pdf]').waitFor({timeout:24000});
  await page.waitForFunction(()=>document.querySelector('#paper math'));
  assert.equal(urls.filter(u=>u.includes('/api/media/')).length,0);
  await page.locator('[data-source-view=text]').click();
  await page.locator('#paper .highlight').first().waitFor();
  await page.locator('[data-source-view=pdf]').click();
  await page.waitForFunction(()=>Array.from(document.querySelectorAll('#paper img')).some(i=>i.naturalWidth>0));
  const pages=await page.locator('#paper img').count();
  assert(pages>0);
  if(output)await page.screenshot({path:path.join(output,'pdf-reading.png')});
  await page.locator('[data-source-view=rendered]').click();
  await page.locator('#paper .tex-panel').waitFor();
  if(output)await page.screenshot({path:path.join(output,'tex-reading.png')});
  await page.setViewportSize({width:390,height:844});
  await page.locator('[data-pane-mode=lean]').click();
  assert.equal(await page.locator('#paper').isVisible(),false);
  await page.locator('[data-pane-mode=paper]').click();
  assert.equal(await page.locator('#lean').isVisible(),false);
  await page.locator('[data-pane-mode=both]').click();
  assert.equal(await page.locator('#lean').isVisible(),true);
  assert.equal(await page.locator('#paper').isVisible(),true);
  await page.locator('[data-tab="overview"]').click();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2));
  await page.setViewportSize({width:1360,height:820});
  await page.locator('#to-tasks').click();
  await card.waitFor();
  // Exercise historical navigation without changing a ledger or invoking a model.
  const held={open:2,total:21,aspects:['prior_statement','prior_proof'],node:'thm:main',
              citation:'cite:Source/144',only_blocker:true};
  await page.route('**/api/tasks', async route=>{
    const response=await route.fetch();
    const data=await response.json();
    Object.assign(data.tasks.find(t=>t.id===plan.id),{held_comparisons:held,state:'blocked',other_controller:true,nodes:32});
    await route.fulfill({response,json:data});
  });
  let stale=false;
  await page.route('**/api/items?*', route=>route.fulfill({json:{eligible:true,binding:'fixture',
      items:[{id:'first'},{id:stale?'removed':'thm:main'}]}}));
  await card.locator('[data-action=supplement]').waitFor();
  assert.equal(await card.locator('[data-action=resume],[data-action=publish]').count(),0);
  assert.match(await card.locator('.waiting-note').innerText(),/Literature checks pending: 2.*Original statement, Proof/);
  await card.locator('[data-action=supplement]').click();
  await page.locator('#review[open]').waitFor();
  assert.equal(await page.locator('#issue [name=node]').inputValue(),'thm:main');
  assert.equal(await page.locator('#issue [name=intent]').inputValue(),'supplement');
  assert.match(await page.locator('#issue [name=question]').inputValue(),/cite:Source\/144/);
  await page.locator('#issue [data-close]').last().click();
  stale=true;
  await card.locator('[data-action=supplement]').click();
  await page.getByText(/Source links changed/).waitFor();
  assert.equal(await page.locator('#review[open]').count(),0);
  await page.setViewportSize({width:390,height:760});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2));
  assert(urls.every(url=>url.startsWith('http://127.0.0.1:')));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({status:'passed',nodes:plan.nodes,pages,steps:7,models:0,errors}));
} catch (e) {
  console.error({errors,details:await page?.locator('body').innerText().then(s=>s.slice(0,500)).catch(()=>null)});
  if(output&&page)await page.screenshot({path:path.join(output,'error.png')}).catch(()=>null);
  throw e;
} finally {
  await browser?.close();
  if(server.exitCode===null){
    server.stdin.end('stop\n');
    await once(server,'exit');
  }
}
