'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const path=require('node:path');
const root=path.resolve(__dirname,'..'), base='http://127.0.0.1';
const batch='uib_'+'a'.repeat(32), second='uib_'+'c'.repeat(32), retry='uib_'+'d'.repeat(32);
const attempt='1'.repeat(32), source='e'.repeat(64), api='12345678-aaaa-bbbb-cccc-123456789012';
async function start(t,{width=1376,debug=false,mode='history',apiAccess=true,broken=false,closed=false,raw=false,dual=false,knowledgeApp='com.kfb.model',scope}={}){
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width,height:842}});
  const errors=[], writes=[], calls=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(3600);
  await page.addInitScript(()=>{sessionStorage.setItem('sessionToken','workflow-test');sessionStorage.setItem('midscene_active_workflow','ai_practice')});
  let denied=false;
  const entry={required_platforms:scope,id:'101',title:'打印设置',status:'blocked',steps:[{phase:'smoke',label:'冒烟',mine:true,status:'done'},{phase:'design',label:'用例设计',mine:true,status:'done'}],
    link:'https://project.feishu.cn/example/story/detail/101',
    commands:{design_cases:{id:source,status:'completed'},run_api_tests:{...(debug ? {api_execution_type:'debug',api_execution_source:'online_debug',
      api_evidence_verified:false,api_environment:'智小白测试环境',updated_at:1796191200}:{}),status:'api_passed',api_execution_id:api,api_cases:[{status:'PASSED'}]}},
    runs:[{version:'2.0.6',platform:'android',build:60,installed:true,batches:{regression:{id:batch,status:'failed',defects:[350]},smoke:{id:second,status:dual?'failed':'passed',defect_review:dual?'no_failed_attempts':null}}},
      {version:'2.0.5',platform:'ios',build:77,batches:{smoke:{id:'uib_'+'9'.repeat(32),status:'passed'}}}]};
  const versions=[{project:'example',id:'23',title:'智小白3D-V2.0.6',status:'in_progress',requirements:[entry]},
    {project:'example',id:'22',title:'智小白3D-V2.0.5',status:'done',requirements:[{...entry,commands:{},runs:[],status:'done'}]}];
  await page.route('**/*', async r=>{
    let u=new URL(r.request().url()),p=u.pathname;
    if(u.origin!==base)return r.abort();
    if(p==='/task-manager.html'||/^\/(js|css|assets)\//.test(p))return r.fulfill({path:path.join(root,p)});
    calls.push(p+u.search);
    if(r.request().method()!=='GET')writes.push(p);
    const ok=body=>r.fulfill({json:{ok:true,...body}});
    const perms=['ui.view','platform.configure','ui.execute','ui.edit',...(apiAccess?['api.view']:[])];
    if(p.endsWith('/knowledge'))return ok({apps:[{id:'com.kfb.model',name:'智小白3D'}]});
    if(p.endsWith('/knowledge/search')){
      assert.deepEqual(r.request().postDataJSON(),{app_id:'com.kfb.model',question:'设置变更断言',method:'vector'});
      return ok({result:{status:'cited',answer:'该页面有保存提示',document_count:1,paragraph_count:1,
        results:[{title:'历史用例',document_id:'cases',paragraph_id:'p1',version:'r1',locator:'步骤 3',excerpt:'原文示例'}]}});
    }
    if(p==='/api/modules')return r.fulfill({json:{}});
    if(p==='/api/auth/me')return ok({user:'test',profile:{username:'test',user_id:'test',permissions:perms,scope:{ui_apps:'*'}}});
    if(p.endsWith('/my-versions'))return denied?r.fulfill({status:403,json:{ok:false}}):ok({status:'ready',versions,checked_at:Date.now()});
    if(p.endsWith('/availability'))return ok({enabled:true});
    if(p.endsWith('/intake/mobile-builds'))return ok({workflow:{builds:[{platform:'android',version:'2.0.6',build:61,
      defect_retests:[{issue_id:350,status:closed?'defect_closed':'defect_retest_evidence_pending',batch_id:retry}]}],channels:[]}});
    if(p==='/api/ui-executions')return ok({items:[
      {ui_batch_id:batch,status:'failed',case_names:['不应重复的原批次'],execution_settled:true},
      {ui_batch_id:'uib_'+'f'.repeat(32),status:'failed',case_names:['独立测试'],devices:[{platform:'android',app_version:'2.0.6 (60)'}],execution_settled:true}]});
    if(p.endsWith('/patrol/status'))return ok({data:{items:[{job_name:'共享巡检',state:'completed',summary:'通过 10，失败 0',case_count:10,execution_id:'00000000-aaaa-bbbb-cccc-123456789012'}]}});
    if(p.endsWith('/ui-schedules'))return ok({schedules:[{platform:'ios',last_run:{state:'restricted',reason:'不可展示的回执',date:'2026-12-06'}}]});
    if(p.endsWith('/intake/recent'))return ok({items:[
       {requirement_id:'101',batches:[{platform:'android',ui_batch_id:second,defect_review:{attempts:[{attempt_id:attempt,status:'submitted',issue_id:999}]}}]},
       {requirement_id:'101',batches:[{platform:'android',ui_batch_id:batch,defect_review:{attempts:[{attempt_id:attempt,status:'submitted',issue_id:350}]}}]}]});
    if(p.endsWith('/retests'))return ok({retests:[{ui_batch_id:retry,status:'passed',created_ns:1e18}]});
    if(p.endsWith('/failure-analysis/tasks'))return ok({task:{status:'completed',case_id:attempt,source:'ui',run_id:batch}});
    if(dual&&p.endsWith('/'+second+'/report'))return ok({report:{status:'ready',snapshot:{ui_batch_id:second,attempts:[
      {attempt_id:'2'.repeat(32),platform:'android',status:'failed',metadata:{task_name:'登录失败'}},
      {attempt_id:'3'.repeat(32),platform:'android',status:'failed',metadata:{task_name:'预检没有通过'},result:{business_executed:false}}]}}});
    if(raw&&p.endsWith('/report'))return ok({report:{status:'not_requested'}});
    if(raw&&p.endsWith('/'+batch))return ok({batch:{ui_batch_id:batch,case_attempts:[
      {snapshot_id:'snap',attempt_id:attempt,platform:'android',status:'failed'}],snapshots:[{snapshot_id:'snap',metadata:{task_name:'原始执行证据'}}]}});
    if(p.endsWith('/workspace'))return ok({data:{workspace:{project_id:'abcd0000-aaaa-bbbb-cccc-123456789012'}}});
    if(p.endsWith('/executions'))return ok({data:{executions:[api,'bbbb0000-aaaa-bbbb-cccc-123456789012'].map(id=>({
        id,project_id:'abcd0000-aaaa-bbbb-cccc-123456789012',task_name:id===api?'已关联的重复接口':'独立接口执行',execution_type:'regression',
        case_statuses:['PASSED','FAILED'],case_results:[{execution_case_id:'aaaa0000-aaaa-bbbb-cccc-123456789012',case_name:'查询订单',
        status:'FAILED',failure_analysis:{analysis:{summary:'实际返回数据与预期不一致'}}}],state:'COMPLETED'}))}});
    if(p.endsWith('/report'))return ok({report:{status:'ready',snapshot:{app_id:knowledgeApp,ui_batch_id:broken?second:batch,attempts:[
      {attempt_id:attempt,platform:'android',status:'failed',metadata:{task_name:'设置变更断言'},steps:[{status:'failed',label:'校验变更'}]}]}}});
    return ok({items:[],runners:[],devices:[],tasks:[],applications:[],modules:[]});
  });
  await page.goto(base+'/task-manager.html?workbench_view='+mode);
  await page.getByRole('button',{name:'我的工作台',exact:true}).first().waitFor();
  const pane=page.locator('.trace-desk:visible');
  return {page,pane,writes,calls,errors,revoke(){denied=true}};
}
test('release scope survives duplicates, API and independent device tests stay distinct',async t=>{
  const {pane,page,writes,errors}=await start(t);
  await page.getByRole('heading',{name:'查看执行记录'}).waitFor();
  assert.equal(await pane.count(),1,'a joined history should precede shortcuts');
  await pane.getByText('打印设置',{exact:true}).first().waitFor();
  assert.equal(await pane.locator('.trace-row').filter({hasText:'打印设置'}).count(),2);
  assert.equal(await pane.getByText('不应重复的原批次').count(),0);
  await pane.getByLabel('按版本筛选').selectOption('example:23');
  assert.equal(await pane.locator('.trace-row').count(),1);
  const row=pane.locator('.trace-row');
  assert.match(await row.innerText(),/回归.*失败/);
  assert.doesNotMatch(await row.innerText(),/77|独立测试/);
  await row.click();
  const detail=pane.locator('.trace-detail');
  const smoke=detail.locator('.trace-rail li').filter({hasText:'冒烟'});
  assert.equal(await smoke.getAttribute('data-tone'),'neutral');
  assert.match(await smoke.innerText(),/Android 通过.*iOS 暂无本版记录/);
  await detail.getByText('设置变更断言',{exact:true}).waitFor();
  assert.equal(await detail.locator('a[href*="'+api+'"]').count(),1);
  assert.equal(await detail.locator('a[href*="'+source+'"]').count(),1);
  assert.equal(await detail.locator('a[href*="ui_attempt='+attempt+'"]').count(),1);
  await detail.getByText(/复验通过/).first().waitFor();
  assert.match(await detail.innerText(),/待.*报告/);
  assert.doesNotMatch(await detail.innerText(),/已确认关闭/);
  assert.match(page.url(),/trace=/);
  await page.reload();
  await pane.locator('.trace-detail').getByText('设置变更断言',{exact:true}).waitFor();
  await pane.getByRole('button',{name:'返回列表'}).click();
  await pane.getByRole('button',{name:/定时回归/}).click();
  await pane.getByText('共享巡检',{exact:true}).waitFor();
  assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);
});
test('failure tracking requires a closure receipt and does not expose forbidden API data on mobile',async t=>{
  const {page,pane,writes,errors,calls,revoke}=await start(t,{mode:'issues',closed:true,width:390,apiAccess:false});
  await pane.getByText('打印设置',{exact:true}).first().click();
  await pane.getByText(/已确认关闭/).first().waitFor();
  assert.equal(await pane.locator('a[href*="api-test"]').count(),0);
  assert(!calls.some(p=>p.includes('/patrol/status')));
  assert(await pane.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  revoke();await pane.getByRole('button',{name:'刷新记录'}).click();
  await pane.getByText(/无权|无法访问|权限/).first().waitFor();
  assert(!((await pane.textContent()).includes('打印设置')));
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
});
test('mismatched batch cannot contribute an attempt, a retest or closure',async t=>{
  const {pane,calls}=await start(t,{mode:'issues',broken:true});
  await pane.getByText('打印设置',{exact:true}).first().click();
  await pane.getByText(/报告与.*不匹配/).first().waitFor();
  assert.equal(await pane.getByText('设置变更断言').count(),0);
  assert(!calls.some(p=>p.endsWith('/retests')));
});
test('legacy page shells share the light workbench palette without changing the code block',async t=>{
  const {page}=await start(t,{mode:'home'});
  await page.getByRole('button',{name:'更多工具',exact:true}).first().click();
  await page.getByRole('button',{name:'脚本编辑',exact:true}).click();
  const shell=page.locator('#app[data-desk-workflow="yaml_edit"] #editor-area');
  await shell.waitFor();
  assert.match(await shell.evaluate(e=>getComputedStyle(e).backgroundColor),/^rgb\(24[0-9], 24[0-9], 2[45]/);
});
test('no requested report uses the original batch, retaining the return path to the same task',async t=>{
  const {page,pane,writes,errors}=await start(t,{mode:'issues',raw:true});
  await pane.getByText('打印设置',{exact:true}).first().click();
  await pane.getByText('原始执行证据',{exact:true}).waitFor();
  assert.match(await pane.innerText(),/未生成正式报告/);
  await pane.getByRole('link',{name:'查看证据、分析或复验'}).click();
  const back=page.getByRole('button',{name:/返回问题跟进/});
  await back.waitFor();
  await back.click();
  await pane.getByText('原始执行证据',{exact:true}).waitFor();
  assert.match(page.url(),/workbench_view=issues&trace=/);
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
});
test('API workspace failures deep link to the exact case, already linked runs excluded',async t=>{
  const {pane,writes,errors}=await start(t,{mode:'issues'});
  await pane.getByText('独立接口执行',{exact:true}).click();
  await pane.getByText('实际返回数据与预期不一致',{exact:true}).waitFor();
  assert.equal(await pane.locator('a[href*="executionCaseId=aaaa0000-"]').count(),1);
  await pane.getByText('返回列表',{exact:true}).click();
  assert.equal(await pane.getByText('已关联的重复接口').count(),0);
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
});
test('an execution returns to the exact requirement and can reopen its trace',async t=>{
  const {page,pane,writes,errors}=await start(t);
  await pane.getByText('打印设置',{exact:true}).first().click();
  await pane.getByText('查看需求和下一步',{exact:true}).click();
  await page.getByRole('button',{name:'查看测试全程',exact:true}).first().click();
  await pane.getByText('设置变更断言',{exact:true}).waitFor();
  assert.match(await pane.innerText(),/2\.0\.6/);
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
});
test('QA intake joins on the exact original attempt and omits hidden schedule evidence',async t=>{
  const {pane,calls,errors,writes}=await start(t);
  await pane.getByText('独立接口执行',{exact:true}).waitFor();
  assert.doesNotMatch(await pane.innerText(),/不可展示的回执/);
  await pane.getByText('打印设置',{exact:true}).first().click();
  await pane.locator('.trace-attempt').getByText('飞书缺陷 #350',{exact:true}).waitFor();
  assert.doesNotMatch(await pane.innerText(),/#999/);
  assert(!calls.some(p=>p.endsWith('/project-defects')));
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
});
test('mobile navigation can close using the same visible toggle',async t=>{
  const {page}=await start(t,{width:390});
  const toggle=page.getByRole('button',{name:'全部导航',exact:true});
  await toggle.click();
  assert.equal(await toggle.getAttribute('aria-expanded'),'true');
  await toggle.click();
  assert.equal(await toggle.getAttribute('aria-expanded'),'false');
});
test('a failed smoke cannot hide the later failed regression, explicit selection survives a round trip',async t=>{
  const {page,pane,errors,writes}=await start(t,{mode:'issues',dual:true});
  await pane.getByText('打印设置',{exact:true}).first().click();
  await pane.getByText('设置变更断言',{exact:true}).waitFor();
  await pane.getByRole('button',{name:/Android · 冒烟/}).click();
  await pane.getByText('登录失败',{exact:true}).waitFor();
  assert.doesNotMatch(await pane.innerText(),/未发现待跟进的失败/);
  const menu=pane.getByLabel('选择要跟进的尝试');
  assert.match(await menu.innerText(),/预检没有通过.*预检受阻/);
  await menu.selectOption('3'.repeat(32));
  await pane.getByRole('link',{name:'核对环境和步骤'}).click();
  await page.getByRole('button',{name:/返回问题跟进/}).click();
  await pane.getByText('预检没有通过',{exact:true}).waitFor();
  assert.equal(await menu.inputValue(),'3'.repeat(32));
  assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);
});
test('loaded patrol, side cards and asset panels retain light surfaces on legacy screens',async t=>{
  const {page}=await start(t,{mode:'home'});
  const tool=async name=>{await page.getByRole('button',{name:'更多工具',exact:true}).first().click();await page.getByRole('button',{name,exact:true}).click()};
  const light=async loc=>{
    await loc.waitFor();
    assert.ok(await loc.evaluate(el=>{
      const channels=getComputedStyle(el).backgroundColor.match(/[\d.]+/g).map(Number);
      return channels.slice(0,3).every(v=>v>=225)&&(channels[3]??1)===1;
    }),await loc.evaluate(el=>[el.className,el.id,getComputedStyle(el).backgroundColor].join(' ')));
  };
  await tool('Agent 调试');
  await light(page.locator('#regression-patrol').first());
  await light(page.locator('.agent-side-card').first());
  await tool('用例资产');
  await light(page.locator('.assets-table-panel').first());
  await light(page.locator('.assets-summary > div').first());
});

test('return from an API assertion preserves the exact trace without leaking unrelated parameters',async t=>{
  const {pane,writes}=await start(t,{mode:'issues'});
  await pane.getByText('独立接口执行',{exact:true}).click();
  const a=pane.locator('a[href*="executionCaseId=aaaa0000-"]');
  const params=new URLSearchParams((await a.getAttribute('href')).split('?')[1]);
  assert.equal(params.get('trace_area'),'issues');
  assert.match(params.get('from_trace'),/^a:/);
  assert.equal(params.get('trace_run'),params.get('executionId'));
  assert.deepEqual(writes,[]);
});


test('飞书节点完成时缺失运行证据仍不可标绿',async t=>{
  const {pane}=await start(t);
  await pane.getByLabel('按版本筛选').selectOption('example:22');
  await pane.locator('.trace-row').click();
  const smoke=pane.locator('.trace-rail li').filter({hasText:'冒烟'});
  assert.equal(await smoke.getAttribute('data-tone'),'neutral');
  assert.match(await smoke.innerText(),/暂无本版记录/);
});


test('失败详情按原批次应用查询历史材料，需主动检索且展示出处',async t=>{
  const {pane,writes,calls}=await start(t);
  await pane.getByText('打印设置',{exact:true}).first().click();
  const panel=pane.locator('.trace-knowledge');
  await panel.locator('summary').first().click();
  const question=panel.getByRole('textbox',{name:'测试问题'});
  assert.equal(await question.inputValue(),'设置变更断言');
  assert.equal(calls.some(path=>path.endsWith('/search')),false);
  await panel.getByRole('button',{name:'检索',exact:true}).click();
  await panel.getByText('该页面有保存提示',{exact:true}).waitFor();
  await panel.getByText('历史用例 · cases / p1',{exact:true}).click();
  assert.match(await panel.innerText(),/原文位置 · 步骤 3/);
  for (const el of await panel.locator('details summary, blockquote').all()) {
    const rgb=await el.evaluate(e=>getComputedStyle(e).color.match(/\d+/g).slice(0,3).map(Number));
    assert.ok(rgb[0]*.21+rgb[1]*.72+rgb[2]*.07 < 125, '引用原文和标题应使用深色文字');
  }
  assert.deepEqual(writes,['/api/platform/requirement-design/knowledge/search']);
});

test('其他应用的失败不借用默认知识库',async t=>{
  const {pane,writes}=await start(t,{knowledgeApp:'another.app'});
  await pane.getByText('打印设置',{exact:true}).first().click();
  const panel=pane.locator('.trace-knowledge');
  await panel.locator('summary').first().click();
  await panel.getByText(/本应用暂无可检索的资料/).waitFor();
  assert.equal(await panel.locator('form').count(),0);
  assert.deepEqual(writes,[]);
});

test('单端需求的全程视图按配置展示，不额外列出 iOS 缺口',async t=>{
  const {pane}=await start(t,{scope:['android']});
  await pane.getByText('打印设置',{exact:true}).first().click();
  const detail=pane.locator('.trace-detail');
  await detail.getByText('设置变更断言',{exact:true}).waitFor();
  assert.doesNotMatch(await detail.innerText(),/iOS/);
  assert.equal(await detail.locator('.trace-rail li').filter({hasText:'冒烟'}).getAttribute('data-tone'),'pass');
});

test('需求进入详情可回到原需求，保留选中版本和焦点',async t=>{
  const {page,pane,errors,writes}=await start(t,{mode:'requirements'});
  const source=page.getByRole('button',{name:'查看测试全程',exact:true}).first();
  await source.click();
  await pane.locator('.trace-detail').getByText('设置变更断言',{exact:true}).waitFor();
  await pane.getByRole('button',{name:'返回原需求'}).click();
  await source.waitFor();
  assert.equal(await source.evaluate(e=>e===document.activeElement),true);
  assert.equal(await pane.count(),0);
  assert.deepEqual(writes,[]);
  assert.deepEqual(errors,[]);
});

test('需求跟进单列调试来源、冻结环境与更新时间，无法确认的结果不得显示通过',async t=>{
  const {pane}=await start(t,{debug:true});
  const row=pane.locator('.trace-row').filter({hasText:'打印设置'}).first();
  assert.match(await row.innerText(),/在线调试/);
  assert.doesNotMatch(await row.innerText(),/在线调试 通过/);
  await row.click();
  assert.match(await pane.locator('.trace-detail').innerText(),/智小白测试环境/);
});
