'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const path = require('node:path');

test('发包卡片区分仅冒烟通过、回归通过、已中断和正在执行',async t=>{
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage();
  await page.setContent('<main></main>');
  await page.addScriptTag({path:path.resolve(__dirname,'../js/ui-builds.js')});
  await page.evaluate(async ()=>{
    const builds=['smoke_passed','passed','interrupted','smoke_running'].map((status,n)=>({
      created:1700000000000,platform:'ios',version:'2',build:String(n),message_id:'m'+n,
      acceptance:{status,requirement_id:'42',smoke_batch:'s'+n,remaining_batch:n===1||n===2?'r'+n:null}
    }));
    const request=async url=>url.endsWith('device-preflight')?{ok:true,preflight:{devices:[]}}:{ok:true,workflow:{builds,channels:[]}};
    window.UiBuilds.mount(document.querySelector('main'),{request,identity:()=>'qa'});
  });
  assert.deepEqual(await page.locator('.build-status').allTextContents(),
    ['QA 验收 · 冒烟通过，暂无回归记录','QA 验收 · 通过','QA 验收 · 已中断','QA 验收 · 冒烟执行中']);
  assert.equal(await page.locator('.build-status.passed').count(),1);
  assert.equal(await page.locator('.build-record').first().locator('a').count(),1);
});

test('版本冲突保留收包值，明确分支和说明，普通更新文案不误报',async t=>{
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage();
  await page.setContent('<main></main>');
  await page.addScriptTag({path:path.resolve(__dirname,'../js/ui-builds.js')});
  await page.evaluate(()=>{
    const builds=['2.0.8','与 2.0.5 对比回归','2.0.6'].map((release_note,i)=>({
      created:1700000000000,platform:'ios',version:'2.0.6',code:'80',build:String(250+i),message_id:'m'+i,
      release_note, branch:i===0?'origin/feature/2.0.8':'release/2.0.6',status:'awaiting_qa_environment'
    }));
    const request=async url=>url.endsWith('device-preflight')?{ok:true,preflight:{devices:[]}}:{ok:true,workflow:{builds,channels:[]}};
    window.UiBuilds.mount(document.querySelector('main'),{request,identity:()=>'qa'});
  });
  await page.locator('.build-record').first().waitFor();
  assert.equal(await page.getByText(/版本信息不一致/).count(),1);
  const record=page.locator('.build-record').first();
  assert.match(await record.innerText(),/2.0.6 · Build 250/);
  await record.locator('summary').click();
  assert.match(await record.innerText(),/构建分支：origin\/feature\/2.0.8/);
  assert.match(await record.innerText(),/等待 QA 环境核验/);
});
