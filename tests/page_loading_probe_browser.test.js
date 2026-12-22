// Exercise the workbench entry and idempotent retry with isolated HTTP fixtures.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');

test('requirement design submits a QA comparison and opens its original batch report', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage();
  const sid = 'a'.repeat(64), rid = 'b'.repeat(32), batch = 'uib_'+'c'.repeat(32);
  const source = {id:sid,app:'com.kfb.model',title:'全局加载',version:'2.0.6',clauses:[],prototypes:[],
    requirement_ref:{source:'feishu-project:67a45d4c1b9ba3fa23a3ca0a',app_id:'com.kfb.model',requirement_id:'7169491764'}};
  const run = {id:rid,status:'completed',created:1,result:{cases:[],points:[],checks:{}}};
  const report = '/task-manager.html?ui_batch='+batch;
  const sent=[];
  await page.route('http://127.0.0.1/**',async route=>{
    const url=new URL(route.request().url());
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:`<!doctype html><meta charset="utf-8"><main id="editor-area"></main><script>
      window.currentAccessProfile={user_id:'a',scope:{ui_apps:'*'}};window.activeWorkflow='ai_practice';
      window.sessionToken=()=>'t';window.authHeaders=x=>({...x,Authorization:'Bearer fixture'});
      window.hasPermission=p=>['platform.configure','ui.view','ui.execute'].includes(p);
      window.canAccessWorkflow=()=>true;window.toggleLibrary=()=>{};window.nativeFetch=window.fetch.bind(window);
      </script><script src="/js/ui-simple-entry.js"></script><script>showAiPractice()</script>`});
    if(url.pathname==='/js/ui-simple-entry.js')return route.fulfill({path:path.join(__dirname,'../js/ui-simple-entry.js')});
    assert.equal(route.request().headers().authorization,'Bearer fixture');
    if(url.pathname.endsWith('/page-loading-probe')){
      sent.push(route.request().postDataJSON());
      if(sent.length===1)return route.fulfill({status:503,json:{ok:false}});
      return route.fulfill({json:{ok:true,batch:{ui_batch_id:batch,report_url:report,
        comparison_only:true,version_name:'2.0.5',version_code:'58'}}});
    }
    if(url.pathname==='/api/platform/requirement-design')return route.fulfill({json:{ok:true,source,sources:[source],runs:[run]}});
    return route.fulfill({status:404,json:{ok:false}});
  });
  await page.goto('http://127.0.0.1/');
  await page.getByRole('navigation',{name:'工作台栏目'}).getByRole('button',{name:'需求与发版',exact:true}).click();
  await page.getByText('需求生成测试设计',{exact:true}).click();
  const start=page.getByRole('button',{name:'运行 16 页加载测量'});
  await page.getByLabel('QA 测试机').selectOption('ios');
  await start.click();
  await page.getByText('提交结果待确认，再次点击可核对同一批次。').waitFor();
  await start.click();
  const link=page.getByRole('link',{name:'查看本次运行与原始报告'});
  await link.waitFor();
  assert.equal(await link.getAttribute('href'),report);
  assert.match(await link.locator('..').innerText(),/对照批次.*2.0.5/);
  assert.deepEqual(sent[0],sent[1]);
  assert.deepEqual(Object.keys(sent[0]).sort(),['design_id','operation_id','platform','source_id']);
  assert.equal(sent[0].platform,'ios');
});
