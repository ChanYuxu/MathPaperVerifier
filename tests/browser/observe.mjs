// Observe an existing loopback run without sending any actions to the controller.
import {chromium} from '@playwright/test';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';

const [run, output, follow] = process.argv.slice(2);
const url = follow || JSON.parse(await readFile(path.join(run, 'server.json'), 'utf8')).url;
const base = new URL(url);
assert.equal(base.protocol, 'http:');
assert.equal(base.hostname, '127.0.0.1');
const binding = JSON.parse(await readFile(path.join(run, 'bindings.json'), 'utf8'));
await mkdir(output, {recursive:true});
const errors = [];
const browser = await chromium.launch({channel: 'chrome'});
try {
  const page = await browser.newPage({viewport:{width:1440, height:960}});
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const req = route.request();
    const u = new URL(req.url());
    if ((u.origin === base.origin && req.method() === 'GET') || ['data:', 'blob:'].includes(u.protocol))
      return route.continue();
    errors.push('Unexpected network request: '+req.method()+' '+u.origin);
    return route.abort();
  });
  await page.goto(url, {waitUntil:'domcontentloaded'});
  const status = await page.evaluate(async () => (await fetch('/api/status')).json());
  assert.equal(status.request_sha256, binding.request_sha256);
  await page.locator('#node-list button[data-node]').first().waitFor();
  const steps = await page.locator('#stages .stage').count();
  const phases = await page.locator('#phase-strip .phase').count();
  const nodes = await page.locator('#node-list button[data-node]').count();
  assert.equal(steps, 7);
  assert.equal(phases, 3);
  assert(nodes > 0);
  const state = await page.locator('#state').innerText();
  const titles = await page.locator('#phase-strip .phase').allInnerTexts();
  await page.screenshot({path:path.join(output, 'progress.png')});
  if(await page.locator('a[download="review-source.zip"]').count()){
    const endpoint=await page.locator('a[download="review-source.zip"]').getAttribute('href');
    const sample=await page.evaluate(async url=>{
      const zip=await fetch(url);
      const size=(await zip.arrayBuffer()).byteLength;
      const stale=await fetch(url.replace(/binding=.*/, 'binding=stale'));
      return {status:zip.status,size,stale:stale.status}
    },endpoint);
    assert.equal(sample.status,200);
    assert.ok(sample.size>0);
    assert.equal(sample.stale,409);
  }
  if(status.literature_hold) {
    assert.equal(status.delivery_available, false);
    await page.locator('[data-show-hold]').click();
    const hold = page.locator('#prior-hold');
    await hold.waitFor();
    assert.match(await hold.innerText(), /whole-paper review remain open/);
    assert.equal(await hold.locator('details > summary').filter({hasText:'· Pending'}).count(), status.literature_hold.pending.length);
    await hold.locator('details > summary').first().click();
    await hold.locator('details[open] p').first().waitFor();
    await page.screenshot({path:path.join(output,'hold.png')});
    await page.locator('[data-tab="overview"]').first().click();
  }
  if (follow && status.jobs.some(j=>j.state==='running'&&(['primary_draft','working_draft'].includes(j.id)||['statements','proofs'].includes(j.role)))) {
    const draft=page.locator('#author-preview');
    await draft.locator('summary').click();
    await draft.locator('pre:not(:empty)').waitFor();
    const count=await draft.locator('.draft-list button').count();
    assert(count>0);
    const target=draft.locator('.draft-list button').last();
    const filename=await target.evaluate(el=>el.firstChild.textContent);
    await target.click();
    await page.waitForFunction(file=>{
      const pre=document.querySelector('.draft-text pre');
      return document.querySelector('.draft-list button[aria-current=true]')?.firstChild?.textContent===file &&
        pre?.dataset.file===file && pre?.textContent && /^[0-9a-f]{64}$/.test(pre.dataset.hash);
    },filename);
    const expected=await draft.locator('pre').evaluate(async el=>{
      const bytes=new TextEncoder().encode(el.textContent);
      const sha=new Uint8Array(await crypto.subtle.digest('SHA-256',bytes));
      return Array.from(sha,b=>b.toString(16).padStart(2,'0')).join('');
    });
    assert.equal(await draft.locator('pre').getAttribute('data-hash'),expected);
    assert.match(await draft.innerText(), /Unreviewed/);
    await page.screenshot({path:path.join(output,'draft.png')});
    await draft.locator('summary').click();
  }
  await page.locator('#node-list button[data-node]').first().click();
  await page.locator('#paper .tex-panel, #paper .highlight').first().waitFor();
  await page.screenshot({path:path.join(output, 'reading.png')});
  let pages = null;
  if (await page.locator('[data-source-view=pdf]').count()) {
    await page.locator('[data-source-view=pdf]').click();
    await page.waitForFunction(()=>[...document.querySelectorAll('#paper img')].some(i=>i.naturalWidth>0));
    pages = await page.locator('#paper img').count();
    await page.screenshot({path:path.join(output, 'pdf.png')});
  }
  const result = {request:status.request_sha256, sequence:status.sequence, steps, phases, nodes, pages,
                  state, titles, control:status.control, verdict:status.acceptance.status, errors};
  await writeFile(path.join(output,'observation.json'), JSON.stringify(result,null,2));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify(result));
} finally {
  await browser.close();
}
