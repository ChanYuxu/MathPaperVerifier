// Standalone replay report must work over file:// without a server.
import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {writeFile} from 'node:fs/promises';

const dir=path.resolve(process.argv[2]);
const browser=await chromium.launch({channel:'chrome',headless:true});
const checks=[];
try {
  for (const width of [390,1280]) {
    const page=await browser.newPage({viewport:{width,height:900},offline:true});
    const errors=[];
    page.on('pageerror',error=>errors.push(String(error)));
    page.on('request',r=>{if (!r.url().startsWith('file://')) errors.push(r.url());});
    await page.goto(pathToFileURL(path.join(dir,'report.html')).href);
    assert.equal(await page.locator('section').count(),5);
    assert.equal(await page.locator('details').count(),2);
    const noOverflow=async()=>assert.ok(await page.evaluate(
      ()=>document.documentElement.scrollWidth <= window.innerWidth &&
          [...document.querySelectorAll('.wide')].every(e=>e.scrollWidth<=e.clientWidth+1)));
    await noOverflow();
    await page.screenshot({path:path.join(dir,'report-'+width+'.png'),fullPage:true});
    for (const summary of await page.locator('summary').all()) await summary.click();
    assert.equal(await page.locator('details[open]').count(),2);
    assert.equal(await page.locator('table:visible').count(),4);
    await noOverflow();
    assert.deepEqual(errors,[]);
    checks.push({width,offline:true,expanded:true,overflow:false});
    await page.close();
  }
} finally {
  await browser.close();
}
const result=JSON.stringify({ok:true,checks},null,2);
await writeFile(path.join(dir,'report-browser.json'),result);
console.log(result);
