const {test, before, after} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');

const id = 'a'.repeat(64), revision = 'b'.repeat(64);
const failed = {id, status:'design_failed', title:'圣诞活动方案', reason:'prd_inventory_missing_p3'};
const pin = {id, version:'52', versions:['52'], node:'design'};
const legacy = {available:true, design_node_id:'design', prior_full_lifecycle:false, planning_version_ids:['52']};
const checked = {id, story:'111', status:'checked', expected_version:'52', current_version:'52', current_versions:['52'],
  version_issue:null, design:{status:'active',owner:'assigned'}, review:{status:'waiting',owner:'assigned'},
  recovery:{...legacy, prd_revision:revision, confirmed_notes:['限时活动到期后隐藏入口']}};
const candidate = {heading:'设备异常', canvas:'共享画布', release:'2.0.8', file_key:'file', revision:'c'.repeat(64),
  members:['3:2','3:3'], frames:[{id:'3:2',name:'耗材异常'},{id:'3:3',name:'断网异常'}]};
const other = {...candidate, heading:'装扮', revision:'d'.repeat(64), members:['9:1'],
  frames:[{id:'9:1',name:'机身外观'}]};
const pending = {id, status:'awaiting_design_confirmation', title:'设备异常', design_only_recovery:true,
  confirmation_revision:revision, figma_candidates:[candidate,other]};
const queued = {id,status:'queued',design_only_recovery:true};
const endpoint = '/platform/requirement-design/command/';
let browser;
before(async()=>{browser=await chromium.launch();});
after(()=>browser.close());
async function setup(t, job=failed, info=checked, response=queued) {
  const page=await browser.newPage({viewport:{width:390,height:740}});
  t.after(()=>page.close());
  page.setDefaultTimeout(1800);
  await page.route('**/*',route=>route.fulfill({contentType:'text/html',
    body:'<body id="app" class="ui-simple-active"><div id="editor-area"><main class="ui-simple ui-practice-page" data-workbench-view="home"><section class="ui-practice-tasks"></section></main></div></body>'}));
  await page.goto('http://127.0.0.1/?requirement_command='+id);
  await page.evaluate(({job,info,response})=>{
    Object.assign(window,{job,info,response,writes:[],scheduled:[],hasPermission:()=>true,
      currentAccessProfile:{user_id:'qa',is_superuser:true},canAccessWorkflow:()=>false});
    const later=window.setTimeout.bind(window);
    window.setTimeout=(fn,ms,...args)=>[1200,12000].includes(ms)?scheduled.push(fn):later(fn,ms,...args);
    window.apiRequest=async (url,options)=>{
      if(url.includes('/command?id=')) return window.job;
      if(url.includes('/feishu-status?')) return window.info;
      if(options?.method==='POST') {
        writes.push([url,options.body]);
        if(options.body.preview) return {preview:true,title:'新任务',status:'prepare_cases'};
        if(window.waitForReply) await new Promise(resolve=>{window.reply=resolve;});
        return window.response;
      }
      return {items:[]};
    };
  },{job,info,response});
  for (const name of ['ui-workbench','workbench-layout']) {
    await page.addStyleTag({path:path.resolve(__dirname,'../css/'+name+'.css')});
  }
  for(const file of ['companion','versions','project']) {
    await page.addScriptTag({path:path.resolve(__dirname,'../js/workbench-'+file+'.js')});
  }
  await page.evaluate(()=>{
    const root=document.querySelector('main');
    window.WorkbenchProject.attach(root,()=>true);
    root.dispatchEvent(new CustomEvent('workbench:overview'));
  });
  const area=page.locator('.workbench-command-links');
  const button=name=>area.getByRole('button',{name,exact:true});
  const check=button('重新核对飞书状态'), resume=button('只继续用例设计');
  return {page,area,button,check,resume,open:async()=>{await check.click();await resume.click();},
    confirm:button('确认只继续用例设计'), notes:area.getByLabel('补充验收口径（可选）',{exact:true}),
    writes:()=>page.evaluate(()=>window.writes), poll:()=>page.evaluate(()=>window.scheduled.shift()())};
}
const twice = button=>button.evaluate(el=>{el.click();el.click();});

test('生成失败从原任务重新核对并补充口径，同一回执轮询不清空输入，失败后可再次核对', async t=>{
  const {open,area,notes,poll,confirm,writes,page}=await setup(t);
  await open();
  assert.match(await area.innerText(),/不修改.*原文/);
  assert.equal(await notes.inputValue(),'限时活动到期后隐藏入口');
  await notes.fill(' 输入第一条  \n\n 第二条 ');
  await poll();
  assert.equal(await notes.inputValue(),' 输入第一条  \n\n 第二条 ');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await twice(confirm);
  await area.getByText(/已按原任务排队/).waitFor();
  assert.deepEqual(await writes(),[[endpoint+'resume-design-only',
    {...pin,prd_revision:revision,confirmed_notes:['输入第一条','第二条']}]]);
  await poll(); // 已失效的旧轮询
  await poll();
  await page.evaluate(()=>{window.info.recovery.confirmed_notes=[];});
  await open();
  await notes.fill(' ');
  await confirm.click();
  assert.deepEqual((await writes())[1][1],{...pin,prd_revision:revision,confirmed_notes:[]});
});

test('已有补充口径时禁止误清空，设计依据变化时仅为原设计任务提供核对入口',async t=>{
  const changed={...failed,status:'design_inputs_changed'};
  const {page,area,open,notes,confirm,writes}=await setup(t,{...changed,design_only_recovery:true});
  assert.match(await page.locator('.workbench-command-status').innerText(),/已变更.*重新核对.*本次未同步/);
  await open();
  await notes.fill('');
  await confirm.click();
  assert.match(await area.getByRole('alert').innerText(),/已有.*口径/);
  assert.deepEqual(await writes(),[]);
  await notes.fill('已核实的验收标准');
  await confirm.click();
  assert.deepEqual((await writes())[0][1].confirmed_notes,['已核实的验收标准']);
  const normal=await setup(t,changed);
  assert.match(await normal.page.locator('.workbench-command-status').innerText(),/正在重新核对/);
  assert.equal(await normal.check.count(),0);
});

test('口径重复、超长、超过段落上限时本地提示，不发任务',async t=>{
  const {open,notes,confirm,writes,area}=await setup(t);
  await open();
  for(const [input,reason] of [['甲\n 甲 ',/重复/],['甲'.repeat(881),/880/],
    [Array.from({length:101},(_,i)=>String(i)).join('\n'),/100/]]) {
    await notes.fill(input);
    await confirm.click();
    assert.match(await area.getByRole('alert').innerText(),reason);
  }
  assert.deepEqual(await writes(),[]);
  await notes.fill('💡'.repeat(880));
  await confirm.click();
  assert.equal((await writes()).length,1);
});

test('范围变化兼容旧回执，新回执可填写补充口径，生成失败不降级为无版本续办',async t=>{
  const scope={...failed,status:'version_design_scope_changed'};
  const old=await setup(t,scope,{...checked,recovery:legacy});
  await old.open();
  assert.equal(await old.notes.count(),0);
  await old.confirm.click();
  assert.deepEqual(await old.writes(),[[endpoint+'resume-design-only',pin]]);
  const current=await setup(t,scope);
  await current.open();
  assert.equal(await current.notes.inputValue(),checked.recovery.confirmed_notes[0]);
  const {page,check,resume,area,writes}=await setup(t);
  for(const recovery of [legacy,...[{available:1},{confirmed_notes:[false]},{prd_revision:'x'},
      {confirmed_notes:['a\nb']}].map(x=>({...checked.recovery,...x}))]) {
    await page.evaluate(data=>{window.info.recovery=data;},recovery);
    await check.click();
    await area.getByText(/飞书当前状态/).waitFor();
    assert.equal(await resume.count(),0);
  }
  assert.deepEqual(await writes(),[]);
});

test('共享画布仅提交所选分区中的画板，切换分区取消旧勾选，同一轮询保留已选画板',async t=>{
  const {page,area,button,poll,writes}=await setup(t,pending);
  const submit=button('确认所选画板并继续用例设计');
  assert.ok(await submit.isDisabled());
  assert.ok(await button('先按需求文档生成').isVisible());
  const first=area.getByRole('checkbox',{name:/耗材异常.*3:2/});
  const second=area.getByRole('checkbox',{name:/断网异常.*3:3/});
  const last=area.getByRole('checkbox',{name:/机身外观.*9:1/});
  await last.check();
  await second.check();
  assert.equal(await last.isChecked(),false);
  await poll();
  assert.ok(await second.isChecked());
  assert.equal(await first.isChecked(),false);
  await first.check();
  assert.match(await area.innerText(),/共享画布/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await twice(submit);
  await area.getByText(/已按原任务排队/).waitFor();
  assert.deepEqual(await writes(),[[endpoint+'confirm-figma-section',
    {id,revision,section_revision:candidate.revision,frames:candidate.members}]]);
});

test('候选漂移后清空旧勾选，回执包含评审时不认作设计已排队，PRD 单独确认保持独立',async t=>{
  const {area,page,button,poll,writes}=await setup(t,pending,checked,{...queued,review_requested:true});
  await area.getByRole('checkbox').first().check();
  await page.evaluate(()=>{window.job.figma_candidates.shift();});
  await poll();
  const submit=button('确认所选画板并继续用例设计');
  assert.ok(await submit.isDisabled());
  await area.getByRole('checkbox').first().check();
  await submit.click();
  assert.deepEqual(await writes(),[[endpoint+'confirm-figma-section',
    {id,revision,section_revision:other.revision,frames:['9:1']}]]);
  assert.doesNotMatch(await area.innerText(),/已按原任务排队/);
  const alt=await setup(t,pending,checked,{...pending,prd_only_revision:revision});
  await alt.button('先按需求文档生成').click();
  assert.deepEqual(await alt.writes(),[[endpoint+'confirm-prd-only',{id,revision}]]);
  assert.equal(await alt.area.getByRole('checkbox').count(),0);
});

test('共享画布仅支持设计任务，不接受无效候选，旧请求不能覆盖新任务',async t=>{
  const version={...pending,design_only_recovery:false,selection:{version_case_design:true}};
  for(const job of [{...version,full_lifecycle:true},{...version,review_requested:true},
    {...pending,design_only_recovery:false},{...pending,figma_candidates:[{...candidate,members:['4:1']}]},
    {...pending,figma_candidates:[{...candidate,revision:'bad'}]}]) {
    const {area}=await setup(t,job);
    assert.equal(await area.getByRole('checkbox').count(),0);
  }
  const {area,page,button}=await setup(t,version);
  await page.evaluate(()=>{window.waitForReply=true;});
  await area.getByRole('checkbox').first().check();
  await button('确认所选画板并继续用例设计').click();
  assert.ok(await button('先按需求文档生成').isDisabled());
  await page.getByLabel('输入需求测试指令').fill('帮我生成新的需求');
  await page.getByRole('button',{name:'预览计划'}).click();
  await page.evaluate(()=>window.reply());
  assert.match(await page.locator('.workbench-command-status').innerText(),/新任务/);
  assert.doesNotMatch(await area.innerText(),/已按原任务排队/);
});

test('原文已占 99 段时只接受 1 条补充口径，任务心跳不清空编辑',async t=>{
  const info={...checked,recovery:{...checked.recovery,prd_clause_count:99}};
  const {area,page,open,poll,notes,confirm,writes}=await setup(t,failed,info);
  await open();
  await notes.fill('一\n二');
  await page.evaluate(()=>{window.job.updated_at=123;});
  await poll();
  await confirm.click();
  assert.match(await area.getByRole('alert').innerText(),/最多可补充 1 条/);
  assert.deepEqual(await writes(),[]);
  await notes.fill('一');
  await confirm.click();
  assert.deepEqual((await writes())[0][1].confirmed_notes,['一']);
});

test('核对结果版本与原任务所选版本不同、回执属于其他任务时不允许继续',async t=>{
  const drift=await setup(t,{...failed,selection:{version_case_design:true,planning_version_id:'81'}});
  await drift.check.click();
  assert.equal(await drift.resume.count(),0);
  const mismatch=await setup(t,{...pending,id:'7'.repeat(64)});
  assert.equal(await mismatch.area.getByRole('checkbox').count(),0);
  assert.deepEqual(await mismatch.writes(),[]);
});

test('已确认按 PRD 继续的原任务保留处理进度，不提示再选画板',async t=>{
  const {area,page}=await setup(t,{...pending,prd_only_revision:revision});
  await area.getByText(/已确认按需求文档生成/).waitFor();
  assert.doesNotMatch(await page.locator('.workbench-command-status').innerText(),/请核对对应的共享画布分区|待确认是否/);
  assert.equal(await area.getByRole('checkbox').count(),0);
});

test('版本卡仅指向原任务核对入口，生成失败不另行提交全流程',async t=>{
  const {page}=await setup(t);
  await page.evaluate(job=>{
    const steps=['design','review'].map(phase=>({label:phase==='design'?'测试用例设计':'测试用例评审',
      phase,mine:true,status:'todo'}));
    const story={id:'111',title:job.title,link:'https://project.feishu.cn/qa/story/detail/111',status:'todo',
      steps,commands:{design_cases:job}};
    const version={id:'52',title:'智小白 V2.0.8',project:'qa',status:'in_progress',requirements:[story]};
    const request=window.apiRequest;
    window.apiRequest=(url,options)=>url.endsWith('/my-versions')?Promise.resolve({status:'ready',versions:[version]}):request(url,options);
    const root=document.querySelector('main');
    root.replaceChildren(Object.assign(document.createElement('section'),{className:'ui-practice-tasks'}));
    window.WorkbenchProject.attach(root,()=>true);
    root.dispatchEvent(new CustomEvent('workbench:overview'));
  },failed);
  const section=page.locator('.workbench-version-next');
  assert.match(await section.getByRole('link',{name:'打开原任务核对飞书状态'}).getAttribute('href'),new RegExp('requirement_command='+id));
  assert.equal(await section.getByRole('button',{name:'提交需求全流程'}).count(),0);
});

const closed = {...failed, status:'completed', selection:{version_case_design:true, planning_version_id:'52'},
  design_node:'completed', design:{status:'design_failed',reason:'invalid_refs'}};
const closedInfo = {...checked,design:{status:'completed',owner:'assigned'},review:{status:'completed',owner:'assigned'}};
const caseUrl = 'https://qa-agiletc.gongfudou.com/caseManager/1/3765/undefined/0';
const ready = {status:'ready',confirmation:revision,existing_links:[caseUrl],field_count:2,case_count:21,
  design_id:'a'.repeat(32),source_id:'c'.repeat(64)};
const delivered = {status:'delivered',case_count:21,agiletc_url:caseUrl};
const previewLabel = '核对并更正用例链接', updateLabel = '仅更新用例链接，保留节点状态';

test('飞书节点已完成时不把失败的设计计为平台交付，版本卡与原任务均区分',async t=>{
  const {page,area,check,button}=await setup(t,closed,closedInfo,ready);
  const status=await page.locator('.workbench-command-status').innerText();
  assert.match(status,/飞书.*已完成.*用例.*待核实/);
  assert.doesNotMatch(status,/任务已完成/);
  const checks=await page.evaluate(() => {
    const command={id:job.id,status:'completed',delivery_unverified:true,design_node:'completed'};
    const story={commands:{design_cases:command},steps:[{phase:'design',status:'done',mine:true}]};
    const wb=window.WorkbenchCompanion;
    return [wb.assessment(story,{title:'V2.0.8'},false).next,
      wb.designFailure({...job,selection:{},status:'completed'}),
      wb.designFailure({...job,design:{status:'design_completed'},case_count:1,agiletc_url:'javascript:alert(1)'})];
  });
  assert.match(checks[0],/飞书.*已完成.*待核实/);
  assert.equal(checks[1],'');
  assert.match(checks[2],/待核实/);
  assert.equal(await button(previewLabel).count(),0);
  await check.click();
  assert.ok(await button(previewLabel).isVisible());
  assert.doesNotMatch(await area.innerText(),/只继续用例设计/);
});

test('飞书核对与只读预览分离，仅显式确认才交付最新用例且防双击',async t=>{
  const {page,area,check,button,writes}=await setup(t,{...closed,status:'design_inputs_changed',design_only_recovery:true},closedInfo,ready);
  await check.click();
  assert.deepEqual(await writes(),[]);
  await twice(button(previewLabel));
  assert.deepEqual(await writes(),[[endpoint+'completed-design-preview',{id}]]);
  assert.match(await area.innerText(),/21 条用例/);
  assert.match(await area.innerText(),/2 个/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.evaluate(reply=>{window.response=reply;},delivered);
  await twice(button(updateLabel));
  await area.getByRole('link',{name:'查看 AgileTC 用例',exact:true}).waitFor();
  assert.deepEqual(await writes(),[[endpoint+'completed-design-preview',{id}],
    [endpoint+'completed-design-deliver',{id,confirmation:revision}]]);
  assert.equal(await area.getByRole('link',{name:'查看 AgileTC 用例',exact:true}).getAttribute('href'),caseUrl);
  assert.equal(await button(updateLabel).count(),0);
  assert.equal(await button(previewLabel).count(),0);
  assert.doesNotMatch(await page.locator('.workbench-command-status').innerText(),/本次未同步|待核实/);
});

test('只允许当前版本原任务的已结束且本人负责节点预览，已补交不重复提交',async t=>{
  for (const [job,info] of [[{...closed,selection:{}},closedInfo],[closed,{...closedInfo,id:'b'.repeat(64)}],
    [closed,{...closedInfo,expected_version:'72'}], [closed,{...closedInfo,version_issue:'planning_version_mismatch'}],
    [closed,{...closedInfo,design:{status:'completed',owner:'other'}}],[closed,checked],
    [{...closed,completed_design_delivery:true,design:{status:'design_completed'},case_count:21,agiletc_url:caseUrl},closedInfo]]) {
    const {check,button,writes}=await setup(t,job,info,ready);
    await check.click();
    assert.equal(await button(previewLabel).count(),0);
    assert.deepEqual(await writes(),[]);
  }
});

test('多规划版本含原版本时可预览，显示将替换的字段，权限收回后禁止确认',async t=>{
  const info={...closedInfo,current_version:null,version_issue:'planning_version_ambiguous',current_versions:['52','53']};
  const {page,check,area,button,writes}=await setup(t,closed,info,{...ready,hidden_count:1});
  await check.click();
  await button(previewLabel).click();
  assert.match(await area.innerText(),/1 个字段已有其他内容/);
  await page.evaluate(()=>{window.hasPermission=()=>false;});
  await button(updateLabel).click();
  assert.deepEqual(await writes(),[[endpoint+'completed-design-preview',{id}]]);
});

test('预览阻塞、冲突或确认凭据无效时不显示写入操作，复查使旧预览失效',async t=>{
  const {page,check,area,button,writes}=await setup(t,closed,closedInfo,ready);
  await check.click();
  await button(previewLabel).click();
  await page.evaluate(label=>{window.stale=[...document.querySelectorAll('button')].find(b=>b.textContent===label);},updateLabel);
  await check.click();
  await page.evaluate(()=>window.stale.click());
  for(const response of [{...ready,status:'blocked',reason:'prd_design_coverage_pending',review_gaps:[{code:'scope_uncovered'}]},
      {...ready,confirmation:'bad'}, {...ready,case_count:0}, {...ready,existing_links:['javascript:private']},
      {...ready,status:'blocked',reason:'private'}]) {
    await page.evaluate(data=>{window.response=data;},response);
    await check.click();
    await button(previewLabel).click();
    if(response.review_gaps) assert.match(await area.innerText(),/场景未覆盖/);
    assert.doesNotMatch(await area.innerText(),/private/);
    assert.equal(await button(updateLabel).count(),0);
  }
  assert.ok((await writes()).every(([url])=>url===endpoint+'completed-design-preview'));
});

test('更正时版本漂移、数量不符或回执无效均不报成功，不重发旧确认',async t=>{
  const {page,area,check,button}=await setup(t,closed,closedInfo,ready);
  for(const response of [{...delivered,case_count:22},{...delivered,agiletc_url:'javascript:private'},
      {status:'blocked',reason:'design_candidate_changed'}]) {
    await page.evaluate(data=>{window.response=data;},ready);
    await check.click();
    await button(previewLabel).click();
    await page.evaluate(data=>{window.response=data;},response);
    await button(updateLabel).click();
    assert.equal(await area.getByRole('link',{name:'查看 AgileTC 用例',exact:true}).count(),0);
    assert.equal(await button(updateLabel).count(),0);
    assert.match(await area.innerText(),/重新核对|核实/);
    assert.doesNotMatch(await area.innerText(),/private|链接已更新/);
  }
});

test('切换任务后忽略迟到的预览或更正回执',async t=>{
  for(const delivering of [false,true]) {
    const {page,area,check,button}=await setup(t,closed,closedInfo,ready);
    await check.click();
    if(delivering) await button(previewLabel).click();
    await page.evaluate(data=>{window.waitForReply=true;window.response=data;},delivering?delivered:ready);
    await button(delivering?updateLabel:previewLabel).click();
    await page.getByLabel('输入需求测试指令').fill('帮我生成新的需求');
    await page.getByRole('button',{name:'预览计划'}).click();
    await page.evaluate(()=>window.reply());
    assert.match(await page.locator('.workbench-command-status').innerText(),/新任务/);
    assert.doesNotMatch(await area.innerText(),/更新用例链接|查看 AgileTC/);
  }
});

test('QA 报告仅替换本人原单的已确认报告字段，不经过用例提交和节点操作',async t=>{
  const url='https://qa-workbench.gongfudou.com/task-manager.html?workbench_view=home&qa_evidence_report='+revision;
  const plan={id,status:'ready',title:'活动',confirmation:revision,field_name:'测试报告',old_origin:'已填',report_url:url};
  const {page,check,button,area,writes}=await setup(t,closed,closedInfo,plan);
  await check.click();
  await button('核对已归档的替换报告').click();
  const action=button('仅替换报告链接，保留节点状态');
  assert.equal(await area.getByText('打开替换报告，核对实测范围与缺口').getAttribute('href'),url);
  assert.deepEqual(await writes(),[[endpoint+'report-correction-preview',{id}]]);
  await page.evaluate(value=>{window.response=value;},{id,status:'corrected',report_url:url});
  await action.click();
  await area.getByText('飞书报告链接已回读确认，节点状态未变。').waitFor();
  assert.deepEqual((await writes())[1],[endpoint+'report-correction-apply',{id,confirmation:revision}]);
});
test('更正报告遇到旧值冲突、错误任务和无效链接均不开放确认',async t=>{
  for(const plan of [{status:'blocked',reason:'qa_report_field_missing'}, {status:'ready',id:revision},
    {status:'ready',id,report_url:'https://other.example/',confirmation:revision}]) {
    const {check,button,area,writes}=await setup(t,closed,closedInfo,plan);
    await check.click();
    await button('核对已归档的替换报告').click();
    assert.equal(await button('仅替换报告链接，保留节点状态').count(),0);
    assert.equal((await writes()).length,1);
  }
});

test('已完成的多版本设计原任务核对负责人后可重读生成，双击只排一次，未自动提交', async t=>{
  const job={...closed,status:'design_inputs_changed',design_only_recovery:true,design_pin:['111','52','design',['52','53']]};
  delete job.design;
  const info={...closedInfo,current_version:null,version_issue:'planning_version_ambiguous',current_versions:['52','53']};
  const {check,button,writes,area}=await setup(t,job,info,{...job,material_refresh:{status:'queued',repair_draft:true}});
  const refresh=button('重新读取 PRD/Figma 并生成草稿');
  assert.equal(await refresh.count(),0);
  await check.click();
  await refresh.waitFor();
  await twice(refresh);
  await area.getByText(/正在重新读取 PRD/).waitFor();
  assert.deepEqual(await writes(),[[endpoint+'refresh-materials',{id}]]);
});

test('同时有画板和 PRD 时注明来源及确认范围，不把图文设计标为无设计稿',async t=>{
  const {area,button,writes}=await setup(t,{id,status:'prd_only_design_ready',title:'桌面端一期',
    figma_frame_count:3,prd_image_count:34,case_count:81,prd_sync_confirmation_revision:revision});
  assert.equal(await button('确认无设计稿并同步').count(),0);
  assert.match(await area.innerText(),/Figma 画板 3 张/);
  assert.match(await area.innerText(),/内嵌图片 34 张/);
  assert.equal(await button('仅同步用例并完成设计').count(),1);
  await button('同步并核对飞书用例评审').click();
  assert.deepEqual(await writes(),[[endpoint+'confirm-prd-sync',{id,revision,finish_review:true}]]);
});
test('超出旧图片数量的错误保留实际图片编号',async t=>{
  const {page}=await setup(t,{...failed,reason:'prd_inventory_missing_v34'});
  assert.match(await page.locator('main').innerText(),/遗漏了图片 V34/);
});
test('关联设计文件无权访问时提示核实链接和查看权限',async t=>{
  const {area}=await setup(t,{id,status:'awaiting_materials',title:'桌面端一期',
    materials:[{source:'figma',status:'blocked',reason:'figma_file_inaccessible'}]});
  assert.match(await area.innerText(),/文件链接.*查看权限/);
});
