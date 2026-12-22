const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
require('../js/workbench-companion.js');
const wb = globalThis.WorkbenchCompanion;
const task = {id:'a'.repeat(64), status:'design_failed', title:'节日活动'};
const story = {id:'123', title:task.title, link:'https://project.feishu.cn/qa/story/detail/123', status:'todo',
  steps:[{label:'测试用例设计', phase:'design', mine:true, status:'todo'}]};
const release = {id:'23', title:'应用 V2.0.8', project:'qa', status:'in_progress'};

test('design failures identify stage and source on the version card without exposing raw errors', () => {
  for (const [reason, expected] of [
    ['invalid_sources',/提取.*格式/], ['incomplete_prd_inventory', /提取.*不完整/],
    ['prd_inventory_invalid_v10',/提取.*V10/], ['prd_inventory_missing_p7',/提取.*P7/],
    ['model_timeout',/生成.*超时/], ['invalid_steps',/生成.*步骤/], ['prd_audit_incomplete',/审计/],
  ]) {
    const design_cases = {...task,reason};
    const check = wb.assessment({...story,commands:{design_cases}},release,false);
    assert.match(check.next,expected);
    assert.match(check.next,/本次未同步/);
    assert.ok(!check.next.includes(reason));
  }
});

test('a stale reason never replaces the next action or the scope notice', () => {
  for (const reason of ['private', 'constructor', 'prd_inventory_invalid_v1_private', 'prd_inventory_missing_p0',
      'prd_inventory_invalid_p85473344', ['model_timeout'], 'model_timeout\n']) {
    const label = wb.designFailure({...task,reason});
    assert.match(label,/本次未同步/);
    assert.doesNotMatch(label,/private|constructor|P0|85473344|超时/);
  }
  for (const status of ['queued','completed','awaiting_materials','design_running','api_failed']) {
    assert.equal(wb.designFailure({...task,status,reason:'invalid_sources'}),'');
  }
  const receipt = {...task,lifecycle_status:'version_design_scope_changed',reason:'design_owner_mismatch'};
  assert.equal(wb.assessment({...story,commands:{design_cases:receipt}},release,false).next,wb.scopeNotice(receipt));
});

test('the command and the expanded version show the same safe failure',async t=>{
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage();
  page.setDefaultTimeout(2500);
  await page.route('**/*',route => route.fulfill({contentType:'text/html',
    body:'<main><section class="ui-practice-tasks"></section></main>'}));
  for(const [status,reason] of [['design_failed','prd_inventory_missing_p3'],['design_failed','message private'],
                                ['design_running','prd_inventory_missing_p3']]) {
    await page.goto('http://127.0.0.1/?requirement_command='+task.id);
    const job={...task,status,reason};
    const version={...release,requirements:[{...story,commands:{design_cases:job}}]};
    await page.evaluate(({job,version})=>{
      window.hasPermission=()=>true;
      window.currentAccessProfile={user_id:'qa',is_superuser:true};
      window.canAccessWorkflow=()=>false;
      window.apiRequest=async url=>url.endsWith('/my-versions') ? {status:'ready',versions:[version]} :
        url.includes('/command?id=') ? job : {items:[]};
    },{job,version});
    for(const file of ['companion','versions','project']) {
      await page.addScriptTag({path:path.resolve(__dirname,'../js/workbench-'+file+'.js')});
    }
    await page.evaluate(()=>{
      const root=document.querySelector('main');
      window.WorkbenchProject.attach(root,()=>true);
      root.dispatchEvent(new CustomEvent('workbench:overview'));
    });
    const command=await page.locator('.workbench-command-status').innerText();
    const next=await page.locator('.workbench-version-next').innerText();
    for(const label of [command,next]) {
      assert.doesNotMatch(label,/private|prd_inventory|design_failed/);
      if (status==='design_running') assert.doesNotMatch(label,/未同步|P3/);
      else assert.match(label,reason.includes('missing')?/提取.*P3.*本次未同步/:/本次未同步/);
    }
  }
});
