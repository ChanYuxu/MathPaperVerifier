// Read only a generated local profile. No service and no requests to a model.
import {chromium} from '@playwright/test';
import {pathToFileURL} from 'node:url';
import {resolve,join} from 'node:path';
import {mkdir} from 'node:fs/promises';
import assert from 'node:assert/strict';
const [file,folder]=process.argv.slice(2);
const browser=await chromium.launch({channel:process.env.MPV_BROWSER||'chrome',headless:true});
try {
  await mkdir(folder,{recursive:true});
  const page=await browser.newPage({viewport:{width:1380,height:1000}});
  page.setDefaultTimeout(5000);
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('request',request=>{if(!request.url().startsWith('file:'))errors.push(request.url());});
  await page.goto(pathToFileURL(resolve(file)).href);
  assert.equal(await page.locator('#steps .line:not(.labels)').count(),7);
  assert.equal(await page.locator('.tile').count(),4);
  await page.screenshot({path:join(folder,'profile.png')});
  const schedule=page.locator('#concurrency details');
  await schedule.locator('summary').click();
  assert((await schedule.locator('li').count())>0,'Expected an observed dependency chain');
  await schedule.locator('summary').click();
  const item=page.locator('#steps details').first();
  await item.locator('summary').click();
  await item.locator('table').waitFor();
  const rows=await page.locator('details table tbody tr').count();
  assert(rows>0);
  for(const width of [850,390,320]){
    await page.setViewportSize({width,height:855});
    for (const expanded of [false,true]){
      const ok=await page.evaluate(on=>{
        for(const e of document.querySelectorAll('details'))e.open=on;
        return document.documentElement.scrollWidth<=innerWidth+1;
      },expanded);
      assert(ok,'Horizontal overflow at '+width);
    }
  }
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({sections:7,rows,errors,widths:[1380,850,390,320]}));
}finally{await browser.close();}
