// Check all statement/proof anchors of an exported reader without a server.
import {chromium} from '@playwright/test';
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';
const [file, destination, expected] = process.argv.slice(2);
const data=JSON.parse((await readFile(file,'utf8')).match(/<script type='application\/json' id='initial'>(.*?)<\/script>/s)[1]);
const anchors = expected ? JSON.parse(await readFile(expected,'utf8')) : null;
if (anchors) {
  assert.equal(anchors.request_sha256,data.request_sha256);
  assert.equal(anchors.pdf_sha256,data.tex_preview.pdf_sha256);
}
await mkdir(destination,{recursive:true});
const browser=await chromium.launch({channel:'chrome'});
const results=[], errors=[], stepLinks=[];
try {
  const page=await browser.newPage({viewport:{width:1520,height:1000}});
  page.setDefaultTimeout(5000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>{
    const url=route.request().url();
    if (['file:','data:','blob:'].includes(new URL(url).protocol))return route.continue();
    errors.push('external network request');return route.abort();
  });
  await page.goto(pathToFileURL(path.resolve(file)).href);
  await page.locator('#node-list button[data-node]').first().waitFor();
  const written=Object.values(data.node_progress||{}).map(n=>n.written_preview).filter(Boolean);
  if(written.length&&!data.acceptance?.manuscript_review?.nodes?.length){
    const sum=key=>written.reduce((v,r)=>v+r[key],0);
    assert.ok((await page.locator('#graph-version').textContent()).includes('Source preview received '+sum('reported')+' / '+sum('expected')));
    const each=Object.values(data.node_progress);
    if(each.every(p=>p.active_axes?.length===1&&p.active_axes[0]==='statement_code')){
      assert.equal(await page.locator('#checks-summary [data-chart=proof_compiled] [data-bucket=running]').count(),0);
      assert.equal(await page.locator('#checks-summary [data-chart=statement_code] [data-bucket=running]').count(),1);
    }
  }
  await page.screenshot({path:path.join(destination,'overview.png')});
  if (data.review_source) {
    assert.equal(data.review_source.acceptance,false);
    assert.equal(data.review_source.reader_binding,data.reader_binding);
    assert.equal(data.review_source.lean_files,Object.keys(data.lean_files).length);
    assert.match(await page.locator('.review-source-info').innerText(),/review-source.zip/);
  }
  const stepRecords=data.candidate_only ? data.candidate_steps||[] : data.proof_steps||[];
  for(const n of data.nodes) {
    await page.locator('[data-tab=overview]').click();
    const button=page.locator('#node-list button[data-node]').filter({visible:true});
    const i=(await button.evaluateAll(nodes=>nodes.map(e=>e.dataset.node))).indexOf(n.id);
    assert.ok(i>=0, 'missing registered node '+n.id);
    await button.nth(i).click();
    const mapping=data.mappings?.find(m=>m.node===n.id);
    for(const part of ['source','proof_source']) {
      if(!n[part]) continue;
      if(part==='proof_source') await page.locator('#reader-heading button[data-part=proof]').first().click();
      const link=page.locator('[data-source-view=pdf]');
      const label=await link.innerText(), target=Number(label.match(/PDF p\.\s*(\d+)\b/)?.[1]||0);
      const lookup=anchors?.links.find(x=>x.id===n.id&&x.part===part);
      if(anchors)assert.ok(lookup,'missing test anchor '+n.id+' '+part);
      if(lookup?.page) assert.equal(target,lookup.page, n.id+' '+part);
      if(lookup && !lookup.page) assert.match(label,/nearby line|Unmapped/);
      if (!await link.evaluate(el=>el.classList.contains('selected'))) await link.click();
      assert.equal(await page.locator('#paper .pdf-page').count(),data.pdf_pages['reading-copy.pdf'].length);
      if(target)await page.waitForFunction(num=>{
        const pane=document.getElementById('paper').getBoundingClientRect();
        const row=document.querySelector('#paper [data-page="'+num+'"]');
        if(!row || !row.querySelector('img').naturalWidth)return false;
        const r=row.getBoundingClientRect();
        return r.top<pane.bottom&&r.bottom>pane.top;
      },target);
      const prefix=part==='source'?'':'proof_';
      if(mapping?.[prefix+'file']) {
        const first=page.locator('#lean .line.highlight').first();
        assert.equal(await first.getAttribute('data-lean-file'),mapping[prefix+'file'],n.id);
        assert.equal(Number(await first.getAttribute('data-line')),mapping[prefix+'start_line'],n.id);
        if(mapping.provisional) assert.match(await page.locator('#reader-heading').innerText(),/Independent review pending/);
        await page.waitForFunction(()=>{
          const pane=document.querySelector('#lean').getBoundingClientRect();
          const line=document.querySelector('#lean .line.highlight')?.getBoundingClientRect();
          return line&&line.top>=pane.top-1&&line.top<pane.bottom-2;
        });
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'horizontal document overflow');
        if(!mapping.binding || results.length<2) await page.screenshot({path:path.join(destination,'linked-'+results.length+'.png')});
      }
      results.push({id:n.id,part,target,nearby:label.includes('nearby line'),file:mapping?.[prefix+'file']??null});
    }
    for(const step of stepRecords.filter(t=>t.node===n.id)) {
      const buttons=page.locator('#reader-heading button[data-step]');
      const index=(await buttons.evaluateAll(rows=>rows.map(e=>e.dataset.step))).indexOf(step.step);
      assert.ok(index>=0,'missing step '+n.id+' / '+step.step);
      await buttons.nth(index).click();
      const code=page.locator('#lean .line.highlight');
      assert.equal(await code.first().getAttribute('data-lean-file'),step.file,n.id);
      assert.equal(Number(await code.first().getAttribute('data-line')),step.start_line,n.id);
      assert.equal(Number(await code.last().getAttribute('data-line')),step.end_line,n.id);
      if(data.candidate_only)assert.match(await page.locator('#reader-heading').innerText(),/Author location within verified declaration/);
      await code.first().click();
      const fromCode=page.locator('#reader-heading button[data-step][aria-pressed=true]');
      assert.equal(await fromCode.getAttribute('data-node'),n.id);
      assert.equal(await fromCode.getAttribute('data-step'),step.step);
      if(!stepLinks.length)await page.screenshot({path:path.join(destination,'step.png')});
      stepLinks.push({node:n.id,step:step.step,file:step.file,start:step.start_line,end:step.end_line});
    }
  }
  assert.equal(stepLinks.length,stepRecords.length);
  if(data.candidate_only)assert.equal(data.proof_steps?.length||0,0);
  await writeFile(path.join(destination,'steps.json'),JSON.stringify(stepLinks,null,2));
  if(data.math_returns?.length){
    await page.locator('[data-tab=reviews]').click();
    const rows=page.locator('[data-math-returns] details');
    assert.equal(await rows.count(),data.math_returns.length);
    const entry=rows.first(), last=data.math_returns.at(-1);
    assert.equal(await entry.locator('li').count(),last.mathematical_items.length);
    if(!await entry.evaluate(el=>el.open))await entry.locator('summary').first().click();
    assert.ok((await entry.innerText()).includes(last.affected_tasks.toLocaleString()+' scheduled tasks'));
    const link=entry.locator('button[data-node]').first();
    if(await link.count()){
      const id=await link.getAttribute('data-node');
      await link.click();
      await page.waitForFunction(key=>window.mpvReader.context().node===key,id);
    }
  }
  if(data.citation_hold?.pending?.length){
    await page.locator('[data-show-source-hold]').click();
    const open=page.locator('#source-hold [data-pending-source]');
    assert.equal(await open.count(),data.citation_hold.pending.length);
    for (const [i,use] of data.citation_hold.pending.entries()){
      const entry=open.nth(i);
      await entry.locator('summary').click();
      if(!await entry.evaluate(el=>el.open))await entry.locator('summary').first().click();
    assert.ok((await entry.innerText()).includes(use.source.file||use.item));
      const jump=entry.locator('button[data-citation-use]');
      assert.equal(await jump.getAttribute('data-citation-use'),use.item);
      await jump.click();
      await page.waitForFunction(node=>window.mpvReader.context().node===node,use.node);
      await page.locator('[data-show-source-hold]').click();
    }
  }
  await page.locator('[data-tab=literature]').click();
  if(data.citation_materials?.abstract_count)assert.match(await page.locator('details[data-source-inventory]').textContent(),/Abstract evidence/);
  assert.deepEqual(errors,[]);
  if(anchors)assert.equal(anchors.links.length,results.length);
  await writeFile(path.join(destination,'positions.json'),JSON.stringify(results,null,2));
  console.log(JSON.stringify({nodes:data.nodes.length,inputs:results.length,unlocated:results.filter(r=>!r.target).length,
    writtenItems:written.length,adjacent:results.filter(r=>r.nearby).length,stepLinks:stepLinks.length,leanLinks:results.filter(r=>r.file).length,pages:data.pdf_pages['reading-copy.pdf'].length,errors}));
} finally {
  await browser.close();
}
