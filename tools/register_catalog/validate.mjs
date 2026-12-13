import assert from 'node:assert/strict';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {readFile} from 'node:fs/promises';
const [, , file, pkg, expected]=process.argv;
const {chromium}=await import(pathToFileURL(path.join(pkg,'index.mjs')));
const browser=await chromium.launch({headless:true});
try{
 for(const width of [1366,390]){
  const page=await browser.newPage({viewport:{width,height:900},offline:true,acceptDownloads:true});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{if(/^https?:/.test(r.url()))errors.push('unexpected network request')});
  await page.goto(pathToFileURL(file).href);
  await page.locator('#rows tr').first().waitFor({timeout:4000});
  assert.equal(await page.locator('#list button').count(),67);
  assert.equal(await page.locator('#pick option').count(),67);
  assert.equal(await page.locator('#rows tr').count(),121);
  await page.locator('#find').fill('com5_tcp_port');
  assert.equal(await page.locator('#rows tr').count(),1);
  assert.ok((await page.locator('#rows tr').innerText()).includes('54'));
  const check=async()=> {
    const bounds=await page.evaluate(()=>({doc:document.documentElement.scrollWidth,client:innerWidth,
      boxes:['#models','#find','#access','#download','tbody tr'].map(s=>{let b=document.querySelector(s).getBoundingClientRect();return [b.x,b.right,b.width]})}));
    assert.equal(bounds.doc,bounds.client);
    assert.ok(bounds.boxes.every(([left,end,w])=>w>0&&left>=0&&end<=width+1),JSON.stringify(bounds));
  };
  await check();
  await page.locator('#models').fill('wb-mr6c');
  if(width>820)await page.locator('[data-id="wb-mr6c"]').click();
  else await page.locator('#pick').selectOption('wb-mr6c');
  assert.match(await page.locator('#name').innerText(),/MR6C/);
  await page.selectOption('#section','parameters');
  assert.ok(await page.locator('#rows tr').count()>100);
  await check();
  await page.selectOption('#section','channels');
  await page.selectOption('#access','control');
  assert.ok(await page.locator('#rows tr').count()>=1);
  await check();
  const dl=page.waitForEvent('download',{timeout:5000});
  await page.locator('#download').click();
  const received=await dl;
  const content=await readFile(await received.path(),'utf8');
  assert.equal(createHash('sha256').update(content).digest('hex'),expected);
  const profile=JSON.parse(content);
  assert.equal(profile.profile,'wb-mr6c');
  await page.fill('#models','wb-dali');
  await page.fill('#find','4022');
  assert.ok(await page.locator('#rows tr').count()>=1);
  await check();
  await page.fill('#models','СЭ-02м');
  await page.fill('#find','energy_active_import_c');
  assert.ok((await page.locator('#rows tr').innerText()).includes('608'));
  await page.fill('#models','Нет такого изделия');
  assert.ok(await page.locator('#card').isHidden());
  await page.fill('#models','');
  await page.locator('#guide summary').click();
  assert.match(await page.locator('#guide').innerText(),/Применить/);
  assert.deepEqual(errors,[]);
  if(process.env.PREVIEW_SCREENSHOTS)await page.screenshot({path:path.join(process.env.PREVIEW_SCREENSHOTS,width+'.png')});
  await page.close();
  console.log('PASS offline Chromium '+width+'px');
 }
}finally{await browser.close()}
