// One view of the authenticated user's existing receipts. No title / date based joins.
window.WorkflowTrace = (() => {
  'use strict';
  const pages = new WeakMap();
  const batchId = /^uib_[a-f0-9]{32}$/;
  const attemptId = /^[A-Za-z0-9_-]{1,128}$/;
  const commandId = /^[a-f0-9]{64}$/;
  const apiId = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
  const issueId = /^[1-9]\d{0,19}$/;
  const feishu = /^https:\/\/project\.feishu\.cn\/[\w-]+\/[\w-]+\/detail\/[1-9]\d*$/;
  const platform = {android:'Android',ios:'iOS',pad:'Pad',api:'API',web:'Web',windows:'Windows'};
  const statuses = {reference:'仅供参考',not_applicable:'不适用',unverified:'证据待核对',passed:'通过',failed:'失败',preflight_blocked:'预检受阻',blocked:'受阻',running:'执行中',
    queued:'排队中',interrupted:'已中断',cancelled:'已取消',stopped:'提前结束',pending:'待执行',missed:'未启动',
    overdue:'已超时',completed:'执行完成',disabled:'已停用',unlinked:'暂无报告',conflict:'需核对安装包'};
  const reviews = {submitted:'缺陷已提交',draft:'等待确认草稿',receipt_unknown:'飞书回执待核对',
    rejected:'飞书未接受提交',needs_evidence:'需补齐失败证据',configuration_required:'待配置缺陷关联',
    permission_required:'等待缺陷登记权限',owner_unresolved:'开发负责人待确认',mixed:'各尝试处理进度不同',
    no_failed_attempts:'没有自动登记的缺陷，原失败仍需核对',ineligible:'未满足登记条件',report_not_ready:'报告尚未就绪'};
  const phases = [['smoke','冒烟'],['regression','回归']];
  const problems = new Set(['failed','unverified','blocked','preflight_blocked','stopped','interrupted','missed','overdue','conflict']);
  const reviewStates = {
    defect_closed:'飞书已确认关闭',defect_waiting_for_resolution:'等待开发修复并转测',
    defect_retest_binding_missing:'缺少原用例关联',defect_retest_running:'新包复测执行中',
    defect_reproduction_not_verified:'原失败断言尚未验证通过',defect_retest_evidence_pending:'等待复测报告和证据',
    defect_close_mapping_required:'等待配置关闭条件',defect_close_unverified:'待核对飞书关闭回执',
    defect_evidence_writeback_pending:'等待飞书证据回执',defect_fix_install_unverified:'修复包安装待确认',
    defect_report_link_unconfigured:'等待配置报告链接',defect_scope_unverified:'缺陷归属待确认',
  };
  const names = {requirement:'需求',daily:'定时回归',other:'其他执行'};
  const state = value => Object.hasOwn(statuses,value) ? statuses[value] : '待核对';
  const nameOf = key => Object.hasOwn(platform,key) ? platform[key] : '真机';
  const versionKey = v => v.project+':'+v.id;
  const storyKey = (v,item) => 'r:'+versionKey(v)+':'+item.id;
  const asList = v => Array.isArray(v)?v:[];
  const time = value => Number.isFinite(value) && value>0 ? new Intl.DateTimeFormat('zh-CN',{
    timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(value) : '';
  const dayTime = value => time(Date.parse(value));
  const isTrace = s => typeof s==='string' && /^(r:[\w-]{1,128}:\d{1,20}:\d{1,20}|u:uib_[a-f0-9]{32}|[da]:[\w-]{1,128}(:[\w-]{1,32})?)$/.test(s);
  const route = params => ['issues','history'].includes(params.get('workbench_view')) &&
    isTrace(params.get('trace')) && [...params.keys()].every(k=>['workbench_view','trace','trace_run','trace_try'].includes(k)&&params.getAll(k).length===1)&&
    (!params.has('trace_run')||batchId.test(params.get('trace_run'))||apiId.test(params.get('trace_run')))&&
    (!params.has('trace_try')||(batchId.test(params.get('trace_run'))&&attemptId.test(params.get('trace_try'))));
  function remember(entry,attempt){
    const q=new URLSearchParams(location.search);
    if(location.hash||!route(q))return;
    if(q.get('trace_run')!==entry.id)q.delete('trace_try');
    if(apiId.test(entry.id)||batchId.test(entry.id))q.set('trace_run',entry.id);
    else q.delete('trace_run');
    if(attempt&&attemptId.test(attempt)&&batchId.test(entry.id))q.set('trace_try',attempt);
    history.replaceState(history.state,'',location.pathname+'?'+q);
  }
  function reportOrigin() {
    const params=new URLSearchParams(location.search);
    const trace=params.get('from_trace'),view=params.get('trace_area');
    if(!batchId.test(params.get('ui_batch'))||!isTrace(trace)||!['history','issues'].includes(view))return;
    const back=new URLSearchParams({workbench_view:view,trace});
    for(const k of ['trace_run','trace_try'])if(params.has(k)){
      back.set(k,params.get(k));params.delete(k);
    }
    if(!route(back))return;
    params.delete('from_trace');params.delete('trace_area');
    history.replaceState(history.state,'',location.pathname+'?'+params+location.hash);
    return {view,href:'?'+back};
  }
  const origin=reportOrigin();
  function text(parent,tag,label='',cls='') {
    const e=document.createElement(tag);
    if(cls)e.className=cls;
    if(label!==null)e.textContent=label;
    parent.append(e);
    return e;
  }
  function button(parent,label,action,cls='') {
    const e=text(parent,'button',label,cls);
    e.type='button';e.onclick=action;return e;
  }
  function link(parent,label,href) {
    const a=text(parent,'a',label);
    if(href.startsWith('?ui_batch=')){
      const current=new URLSearchParams(location.search);
      if(route(current)){
        const args=new URLSearchParams({from_trace:current.get('trace'),trace_area:current.get('workbench_view')});
        for (const k of ['trace_run','trace_try'])if(current.has(k))args.set(k,current.get(k));
        href+='&'+args;
      }
    }
    a.href=href;
    if(href.startsWith('https:')||href.startsWith('http:')){a.rel='noopener noreferrer';a.target='_blank';}
    return a;
  }
  function tag(parent,label,tone='neutral') {
    const b=text(parent,'span',label,'trace-tag');b.dataset.tone=tone;
    return b;
  }
  const tone = s => s==='passed'?'pass':s==='failed'?'fail':problems.has(s)?'hold':
    ['queued','running'].includes(s)?'active':'neutral';
  function apiResult(command) {
    const rows=asList(command.api_cases);
    const status=command.joint?WorkbenchCompanion.apiStatus(command):'reference';
    const summary=status==='reference'?'独立记录，不计入需求联测':
      status==='unverified'?'核对执行、用例和环境':rows.length?'通过 '+rows.filter(c=>c.status==='PASSED').length+' / '+rows.length+' 项':'';
    const stamp=time(command.updated_at*1000);
    return {kind:'api',key:'api',label:WorkbenchCompanion.apiLabel(command),status,id:command.api_execution_id,
      note:[command.api_environment,stamp?'更新于 '+stamp:'',summary].filter(Boolean).join(' · '),command};
  }
  function story(v,item,canApi) {
    const runs=asList(item.runs);
    const assessment=WorkbenchCompanion.assessment(item,v,canApi);
    const matched=assessment.current;
    const entries=[];
    for(const run of matched) {
      for(const [phase,label] of phases) {
        const batch=WorkbenchCompanion.checkedBatch(run,phase);
        if(!batchId.test(batch?.id||''))continue;
        entries.push({key:run.platform,kind:'ui',phase,label,id:batch.id,status:batch.status,
          note:run.build?'Build '+run.build:'',batch,run});
      }
    }
    // The trace and the version card must point to the same requirement run.
    const standalone=canApi && item.commands?.run_api_tests;
    if(assessment.api)entries.push(apiResult(assessment.api));
    else if(standalone)entries.push(apiResult({...standalone,joint:false}));
    return {kind:'requirement',key:storyKey(v,item),v,item,entries,matched,assessment,
      title:item.title,subtitle:v.title,other:runs.length-matched.length};
  }
  function makeRows(info,data,canApi) {
    const rows=[],seen=new Set(),stories=new Set(),seenApi=new Set();
    for(const v of asList(info?.versions)) for(const item of asList(v.requirements)) {
      const row=story(v,item,canApi);
      if(!isTrace(row.key)||stories.has(row.key))continue;
      stories.add(row.key);
      for(const e of row.entries)if(e.kind==='ui')seen.add(e.id);else seenApi.add(e.id);
      rows.push(row);
    }
    for(const task of asList(data.daily?.schedules)) {
      const run=task.last_run;
      if(!run||run.state==='restricted'||!['android','ios'].includes(task.platform))continue;
      const entries=[];
      for(const b of asList(run.batches)) {
        if(!batchId.test(b.batch_id))continue;
        seen.add(b.batch_id);
        const bad=asList(run.failures).filter(f=>f.batch_id===b.batch_id && attemptId.test(f.attempt_id||''));
        const status=bad.length?bad.every(f=>f.status==='blocked')?'blocked':'failed':
          run.state==='passed'?'passed':'unknown';
        entries.push({kind:'ui',key:task.platform,id:b.batch_id,label:b.label||'正式批次',status,bad});
      }
      const blocked=run.state==='blocked'&&run.preflight_count?run.reason:data.precheck?.get(task.platform);
      if(blocked)for(const e of entries)e.status='preflight_blocked';
      const counts=run.counts||{};
      rows.push({kind:'daily',key:'d:'+task.platform+':'+run.date,title:nameOf(task.platform)+' 每日回归',
        subtitle:run.date||'正式调度',entries,overall:blocked?'preflight_blocked':run.state,
        note:blocked||[counts.passed?'通过 '+counts.passed:'',counts.failed?'失败 '+counts.failed:'',run.reason].filter(Boolean).join(' · ')});
    }
    for(const job of asList(canApi&&data.api?.data?.items)) {
      if(job.state==='disabled')continue;
      if(job.execution_id)seenApi.add(job.execution_id);
      const status=job.has_case_failures?'failed':job.state;
      rows.push({kind:'daily',key:'a:'+(job.execution_id||job.job_id),title:job.job_name||'接口定时回归',
        subtitle:dayTime(job.expected_at)||'接口巡检',overall:status,note:job.summary,
        entries:[{kind:'api',key:'api',id:job.execution_id,label:'接口',status,note:job.summary}]});
    }
    for(const run of asList(canApi&&data.executions)) {
      if(!apiId.test(run.id)||seenApi.has(run.id)||run.project_id!==data.project)continue;
      seenApi.add(run.id);
      const results=asList(run.case_results);
      const cases=asList(run.case_statuses).length?run.case_statuses:results.map(c=>c.status);
      const status=cases.some(s=>['FAILED','BROKEN'].includes(s))?'failed':cases.includes('BLOCKED')?'blocked':
        run.state==='DONE'&&cases.length&&cases.every(s=>s==='PASSED')?'passed':
          ({RUNNING:'running',QUEUED:'queued',CANCELLED:'cancelled',DONE:'completed',FAILED:'failed',COMPLETED:'completed'})[run.state]||'unknown';
      const label=({regression:'接口回归',debug:'接口调试',scheduled:'接口定时任务',baseline_regression:'接口基线回归'})[run.execution_type]||'接口执行';
      const note=cases.length?'通过 '+cases.filter(s=>s==='PASSED').length+' / '+cases.length+' 项':'';
      rows.push({kind:'other',key:'a:'+run.id,title:run.task_name||run.application_name||label,
        subtitle:[label,dayTime(run.started_at||run.created_at),run.environment_name].filter(Boolean).join(' · '),
        note:'当前接口项目中的独立执行，没有按名称或日期推断需求归属。',
        entries:[{kind:'api',key:'api',id:run.id,status,label,note,cases:results}]});
    }
    for(const item of asList(data.own?.items)) {
      const id=item.ui_batch_id;
      if(!batchId.test(id)||seen.has(id))continue;
      seen.add(id);
      const devices=asList(item.devices);
      const keys=[...new Set(devices.map(d=>d.platform))];
      const kind=item.is_retest?'定向复验':'真机测试';
      const count=Number.isInteger(item.case_count)?item.case_count+' 条用例':'';
      const title=item.case_count>1?[item.app_name||nameOf(keys[0]),count].join(' · '):item.case_names?.[0]||item.app_name||kind;
      rows.push({kind:'other',key:'u:'+id,title,searchNames:asList(item.case_names),
        subtitle:[kind,time(item.created_ns/1e6),item.case_count>1&&item.case_names?.[0]?item.case_names[0]+' 等':count].filter(Boolean).join(' · '),
        note:'未找到对应的近期需求或正式调度，单独展示。',
        entries:(keys.length?keys:['device']).map(key=>({kind:'ui',key,id,status:item.status,label:kind,
           note:devices.filter(d=>d.platform===key).map(d=>[d.name,d.app_version].filter(Boolean).join(' ')).join('、')}))});
    }
    for(const row of rows) {
      row.problem=problems.has(row.overall)||row.entries.some(e=>problems.has(e.status))||row.item?.status==='blocked'||Boolean(row.assessment?.apiGap);
      row.active=row.entries.some(e=>['queued','running'].includes(e.status));
      row.next=row.problem?'跟进问题':row.active?'查看进度':row.item?row.assessment.next:'查看结果';
    }
    return rows.sort((a,b)=>Number(b.problem)-Number(a.problem)||Number(b.active)-Number(a.active));
  }

  // Derive progress only from explicit acknowledgements. A passing retry cannot close a Feishu ticket.
  function matchedReview(workflow,issue,key) {
    const found=[];
    for(const b of asList(workflow?.builds)) {
      if(b.platform!==key || b.edition==='tablet')continue;
      for(const review of asList(b.defect_retests))if(String(review.issue_id)===String(issue))found.push({review,build:b});
    }
    return found.length===1 ? found[0] : null;
  }
  const batchLink = (id,a) => '?ui_batch='+id+(a?'&ui_attempt='+encodeURIComponent(a):'');
  function apiLink(id) {
    const q=new URLSearchParams(location.search), args=new URLSearchParams({executionId:id});
    if(!location.hash&&route(q)&&apiId.test(id)){
      args.set('from_trace',q.get('trace'));
      args.set('trace_area',q.get('workbench_view'));
      args.set('trace_run',id);
    }
    return '/api-test/#/runs?'+args;
  }
  function drawIssue(parent,issue,key,workflow){
    if(!issueId.test(issue?.issue_id))return;
    const line=text(parent,'div','','trace-ticket');
    const label='飞书缺陷 #'+issue.issue_id;
    if(feishu.test(issue.issue_url)&&issue.issue_url.endsWith('/'+issue.issue_id))link(line,label,issue.issue_url);
    else text(line,'strong',label);
    const match=matchedReview(workflow,issue.issue_id,key);
    if(!match) {
      text(line,'span',issue.retest_status==='build_receipt_pending'?'等候修复包关联':'未取得唯一的修复和关闭回执');
      return;
    }
    const {review,build}=match;
    text(line,'span',[nameOf(key),build.version,build.build&&'Build '+build.build].filter(Boolean).join(' · '));
    tag(line,reviewStates[review.status]||'修复状态待核对',review.status==='defect_closed'?'pass':'hold');
    if(batchId.test(review.batch_id))link(line,'修复包复测报告',batchLink(review.batch_id));
  }
  function checkedSnapshot(report,id,key) {
    const s=report?.snapshot;
    return report?.status==='ready' && s?.ui_batch_id===id && Array.isArray(s.attempts) &&
      s.attempts.every(a=>attemptId.test(a?.attempt_id||'')&&(!key||key===a.platform)) &&
      new Set(s.attempts.map(a=>a.attempt_id)).size===s.attempts.length ? s:null;
  }
  function attemptLabel(a) {
    return a.metadata?.task_name||a.metadata?.name||a.case_name||a.case_id||'未通过的尝试';
  }
  async function loadDailyReason(data,read) {
    data.precheck=new Map();
    for(const task of asList(data.daily?.schedules)){
      const run=task.last_run;
      if(run?.state!=='stopped'||run.batches?.length!==1||!run.failures?.length||run.counts?.passed||
         run.failures.length!==run.counts?.failed)continue;
      const id=run.batches[0].batch_id;
      if(!batchId.test(id)||!run.failures.every(a=>a.batch_id===id))continue;
      const result=await read('/ui-executions/'+id+'/report');
      const snapshot=checkedSnapshot(result?.report,id,task.platform);
      if(!snapshot||snapshot.attempts.length!==run.failures.length)continue;
      const ids=new Set(run.failures.map(a=>a.attempt_id));
      if(!snapshot.attempts.every(a=>ids.delete(a.attempt_id)))continue;
      const why=window.UiBatchReport?.precheckSummary(snapshot);
      if(why)data.precheck.set(task.platform,why.title);
    }
  }

  // Both the original workbench task and the intake record can carry a review.
  // A batch-level list of ticket numbers is never assigned to an individual failure.
  async function readReviews(row,entry,read) {
    const matching=b=>b.platform===entry.key&&b.ui_batch_id===entry.id&&b.defect_review;
    const stage=entry.phase==='smoke'?'smoke':'remaining';
    const job=row.item.commands?.run_tests;
    if(commandId.test(job?.id||'')){
      const result=await read('/platform/requirement-design/command?id='+job.id);
      if(result?.id===job.id&&(!result.requirement_id||String(result.requirement_id)===String(row.item.id))){
        const matches=asList(result[stage]).flatMap(r=>asList(r.batches)).filter(matching);
        if(matches.length===1)return matches[0].defect_review;
      }
    }
    const recent=await read('/platform/requirement-design/intake/recent?limit=20');
    const batches=asList(recent?.items).filter(r=>String(r.requirement_id)===String(row.item.id))
      .flatMap(r=>asList(r.batches)).filter(matching);
    return batches.length===1?batches[0].defect_review:null;
  }

  function ticketFlow(area,ticket,workflow,entry) {
    if(ticket?.status==='submitted' && issueId.test(ticket.issue_id)){
      drawIssue(area,ticket,entry.key,workflow);
      return;
    }
    const step=text(area,'div','','trace-ticket');
    text(step,'strong','缺陷登记');
    text(step,'span',reviews[ticket?.status]||'暂无本次尝试的登记回执');
    if(ticket?.status==='receipt_unknown')text(step,'small','先核对飞书状态，避免重复提交。');
  }

  function describeAttempt(a) {
    if(a.block_code==='fixture_preflight'||a.result?.business_executed===false||
       /^环境预检阻塞：.{1,240}业务冒烟未执行。?$/.test(String(a.result?.stderr||'').trim()))
      return '预检受阻，业务未执行';
    if(['device_busy','device_offline','runner_upgrade_required','runner_unavailable'].includes(a.block_code))return '设备或执行环境受阻';
    return '';
  }
  async function investigate(host,entry,row,report,workflow,read,alive) {
    const expected=row.kind==='other'?null:entry.key;
    let snapshot=checkedSnapshot(report,entry.id,expected);
    if(report?.status==='not_requested'){
      const data=await read('/ui-executions/'+entry.id);
      if(!alive())return;
      const b=data?.ok&&data.batch;
      if(b?.ui_batch_id===entry.id&&Array.isArray(b.case_attempts)){
        const meta=new Map(asList(b.snapshots).map(s=>[s.snapshot_id,s.metadata]));
        const attempts=b.case_attempts.map(a=>({...a,metadata:a.metadata||meta.get(a.snapshot_id)}));
        snapshot=checkedSnapshot({status:'ready',snapshot:{ui_batch_id:b.ui_batch_id,app_id:b.app_id,attempts}},entry.id,expected);
        if(snapshot)text(host,'p','未生成正式报告，以下为原始执行记录。','trace-note');
      }
    }
    if(!snapshot) {
      const unavailable=!report||report.status!=='ready';
      text(host,'p',unavailable?'没有可核对的报告，打开批次查看执行情况。':'报告与本批次或平台不匹配，已停止关联。','trace-note');
      if(unavailable)for(const a of entry.bad||[])link(host,a.name||'查看异常尝试',batchLink(entry.id,a.attempt_id));
      return;
    }
    const failed=snapshot.attempts.filter(a=>(entry.key==='device'||entry.key===a.platform)&&['failed','interrupted','blocked'].includes(a.status));
    if(!failed.length){text(host,'p','报告没有未通过的尝试，保留原执行状态。');return;}
    const pick=text(host,'select');
    pick.setAttribute('aria-label','选择要跟进的尝试');
    const body=text(host,'div','','trace-attempt');
    let index=0;
    for(const a of failed) {
      const opt=text(pick,'option',attemptLabel(a)+' · 第 '+(a.attempt_no||1)+' 次 · '+(describeAttempt(a)||state(a.status)));
      opt.value=a.attempt_id;
    }
    const wanted=new URLSearchParams(location.search).get('trace_try');
    if(failed.some(a=>a.attempt_id===wanted))pick.value=wanted;
    const preflight=report?.status==='ready'&&window.UiBatchReport?.precheckSummary(snapshot);
    const onlyEnv=failed.every(describeAttempt);
    let project, disposeKnowledge;
    async function draw(){
      const a=failed.find(f=>f.attempt_id===pick.value);
      if(!a||!alive())return;
      remember(entry,a.attempt_id);
      const request=++index;
      const current=()=>alive()&&request===index&&body.isConnected;
      disposeKnowledge?.();
      body.replaceChildren();
      const why=describeAttempt(a);
      const failedStep=asList(a.steps).find(s=>s.status==='failed');
      const line=text(body,'div','','trace-attempt-head');
      text(line,'strong',attemptLabel(a));
      tag(line,why||('第 '+(a.attempt_no||1)+' 次 · '+state(a.status)),why?'hold':'fail');
      text(body,'p',preflight?.title||why||(failedStep?'失败步骤 · '+(failedStep.label||failedStep.step_id||'详见执行报告'):'没有定位到失败步骤，请先核对执行证据。'));
      const action=text(body,'div','','trace-links');
      link(action,why?'核对环境和步骤':'查看证据、分析或复验',batchLink(entry.id,a.attempt_id));
      if(why)text(body,'p','先处理设备或环境问题，本次不计为产品缺陷。','trace-note');
      if(!why && typeof snapshot.app_id==='string' && snapshot.app_id && window.UiPracticeKnowledge && hasPermission('ui.view')){
        const title=typeof a.metadata?.task_name==='string'?a.metadata.task_name:'';
        disposeKnowledge=UiPracticeKnowledge.attach(body,()=>current()&&hasPermission('ui.view'),{app:snapshot.app_id,title});
      }
      const events=text(body,'div','','trace-events');
      const analysis=text(events,'div','','trace-event');
      const defect=text(events,'div','','trace-event');
      const retests=text(events,'div','','trace-event');
      text(analysis,'strong','原因分析');
      const progress=text(analysis,'span','正在核对…');
      text(retests,'strong','定向复验');
      const pending=text(retests,'span','正在读取复验记录…');
      const base='/ui-executions/'+entry.id;
      const scope=new URLSearchParams({source:'ui',run_id:entry.id,case_id:a.attempt_id});
      if(!onlyEnv&&!project&&row.item&&hasPermission('ui.execute'))project=readReviews(row,entry,read);
      const [lookup,history,issues]=await Promise.all([
        why?null:read('/failure-analysis/tasks?'+scope),
        /^[a-f0-9]{32}$/.test(a.attempt_id)?read(base+'/attempts/'+a.attempt_id+'/retests'):null,
        project
      ]);
      if(!current())return;
      const task=lookup?.task;
      const exact=task?.source==='ui' && task.run_id===entry.id && task.case_id===a.attempt_id;
      progress.textContent=why?'先核对执行环境':!lookup?'暂时无法读取调查记录':!task?'暂无本次尝试的分析':
        !exact?'记录与尝试不匹配':({completed:'已完成调查',succeeded:'已完成调查',limited:'证据有限',failed:'调查失败',
          cancelled:'已取消',queued:'等待分析',running:'正在分析',interrupted:'调查中断'}[task.status]||'结果待核对');
      if(exact&&task.result?.summary && typeof task.result.summary==='string')
        text(analysis,'p',task.result.summary.slice(0,260));
      const tickets=asList(issues?.attempts).filter(i=>i.attempt_id===a.attempt_id);
      if(why||!row.item)defect.remove();
      else if(tickets.length===1)ticketFlow(defect,tickets[0],workflow,entry);
      else {
        text(defect,'strong','缺陷登记与修复');
        text(defect,'span',tickets.length?'回执不唯一，待核对':issues?.status==='ready'?'等待确认失败证据':
          issues?.status&&reviews[issues.status]|| (entry.batch?.defect_review&&reviews[entry.batch.defect_review]?
            '批次状态 · '+reviews[entry.batch.defect_review]:'没有本次尝试的缺陷登记回执。'));
      }
      const refs=asList(history?.retests).filter(r=>batchId.test(r.ui_batch_id)&&r.ui_batch_id!==entry.id)
        .sort((a,b)=>Number(b.created_ns)-Number(a.created_ns));
      pending.textContent=!history?'复验记录暂不可用':!refs.length?'还没有针对这次失败的复验':'共 '+refs.length+' 次，复验结果不覆盖原失败。';
      for(const r of refs)link(retests,[time(r.created_ns/1e6),'复验'+state(r.status),'查看结果'].filter(Boolean).join(' · '),
        batchLink(r.ui_batch_id)+'&ui_origin=retest');
    }
    pick.onchange=draw;
    await draw();
  }
  function renderStory(host,row,info,back) {
    const {item,v,matched,other}=row;
    const bar=text(host,'div','','trace-links');
    button(bar,'查看需求和下一步',()=>{back();info.openStory({item,version:v});});
    if(feishu.test(item.link))link(bar,'打开飞书需求',item.link);
    const cases=item.agiletc_url||item.commands?.run_tests?.agiletc_url||item.commands?.design_cases?.agiletc_url;
    if(/^http:\/\/qa-agiletc\.gongfudou\.com\/caseManager\/\d+\/\d+\/undefined\/0$/.test(cases))link(bar,'查看关联用例',cases);
    const grid=text(host,'ol','','trace-rail');
    for(const [key,label] of [['design','用例设计'],['review','评审'],['build','构建'],['smoke','冒烟'],['regression','回归'],['report','报告']]){
      const stage=asList(item.steps).find(s=>s.phase===key);
      const evidence=row.assessment.results.flatMap(r=>r.entries.filter(e=>e.phase===key));
      const design=item.commands?.design_cases;
      const receipt=item.commands?.qa_report || (design?.full_lifecycle && design.status==='qa_completed' && design);
      const desc=key==='build'?matched.map(r=>[nameOf(r.platform),r.build&&'Build '+r.build,r.installed?'已安装':'安装待确认'].filter(Boolean).join(' ')).join('、'):
        key==='report'?({qa_completed:'已回写飞书',qa_report_ready:'已生成',qa_report_incomplete:'需补证据'}[receipt?.status]|| (receipt?'核对报告任务':'暂无报告回执')):
        evidence.length?evidence.map(e=>e.platform+' '+e.text).join('、'):
        stage?({done:'节点已完成',todo:'待处理',waiting:'等待开始'}[stage.status]||'待核对'):
        key==='review'?'未见独立节点':'暂无记录';
      const li=text(grid,'li');
      text(li,'strong',label);text(li,'span',desc||'未关联构建');
      // A completed Feishu node is not execution evidence.
      const done=evidence.length ? evidence.every(e=>e.state==='passed') :
        key==='report' ? receipt?.status==='qa_completed' : ['design','review'].includes(key)&&stage?.status==='done';
      li.dataset.tone=evidence.some(e=>problems.has(e.state))?'fail':done?'pass':'neutral';
    }
    if(other)text(host,'p','另有 '+other+' 条其他版本或版本不明的构建，未计入本版。','trace-note');
    const tasks=text(host,'div','','trace-links');
    const designLink=hasPermission('api.view')&&WorkbenchCompanion.apiDesignLink(item,row.assessment);
    for(const [key,label] of [['design_cases','设计与评审任务'],['run_tests','需求执行任务'],['regress_build','指定包任务'],
      ['run_api_tests','接口任务'],['qa_report','需求报告']]){
      const task=item.commands?.[key];
      if(!commandId.test(task?.id||'')||(key==='run_api_tests'&&!hasPermission('api.view')))continue;
      if(key==='design_cases'&&designLink)link(tasks,'核对接口场景和缺口',designLink);
      else link(tasks,label,'?workbench_view=home&requirement_command='+task.id);
    }
    if(!tasks.childElementCount)tasks.remove();
    text(host,'p','下一步 · '+row.assessment.next,'trace-hint');
  }

  function prepareReport(host,row,info,back){
    if(!row.item||info?.partial||!hasPermission('platform.configure')||
      !(currentAccessProfile?.is_superuser||currentAccessProfile?.scope?.ui_apps==='*'))return;
    const actions=text(host,'div','','trace-links');
    const prefill=cmd=>()=>{back();info.onCommand(cmd);};
    if(row.item.command_configured&&feishu.test(row.item.link)&&!row.item.commands?.qa_report)
      button(actions,'准备需求报告',prefill('生成 QA 报告 '+row.item.link));
    if(feishu.test(row.v.link))button(actions,'准备版本报告',prefill('生成版本测试报告：'+row.v.link));
    if(actions.childElementCount)text(actions,'small','仅填写指令，预览后再决定是否提交。');
    else actions.remove();
  }

  function detail(parent,row,info,read,back,live,fromStory) {
    const host=text(parent,'section','','trace-detail');
    const top=text(host,'div','','trace-header');
    button(top,fromStory?'返回原需求':'返回列表',()=>back(true));
    text(top,'span',row.subtitle);
    const title=text(host,'h3',row.title);title.tabIndex=-1;
    if(row.item)renderStory(host,row,info,back);
    if(row.note)text(host,'p',row.note,'trace-note');
    const tabs=text(host,'div','','trace-entries');
    const evidence=text(host,'section','','trace-evidence');
    let serial=0,apiShortcut;
    const load=async e=>{
      remember(e);
      const turn=++serial,alive=()=>live()&&turn===serial&&host.isConnected;
      for(const [i,b] of [...tabs.children].entries())b.setAttribute('aria-pressed',String(row.entries[i]===e));
      evidence.replaceChildren();
      if(apiShortcut)apiShortcut.hidden=e.kind==='api';
      const controls=text(evidence,'div','','trace-header');
      text(controls,'strong',nameOf(e.key)+' · '+e.label+' · '+state(e.status));
      if(e.kind==='api'){
        if(!hasPermission('api.view')){evidence.replaceChildren();return;}
        if(e.command?.joint) {
          window.WorkbenchProject.renderJoint(evidence,e.command);
          const report=evidence.querySelector('[data-joint-api] > a');
          if(report && apiId.test(e.id))report.href=apiLink(e.id);
          return;
        }
        if(apiId.test(e.id||''))link(controls,'打开接口执行报告',apiLink(e.id));
        else text(evidence,'span','没有已关联的接口执行报告。');
        if(e.note)text(evidence,'p',e.note);
        let cases=e.cases||e.command?.api_cases;
        if(problems.has(e.status)&&apiId.test(e.id)&&(!cases?.length||e.command)){
          const result=await read('/api-testing/v1/executions/'+e.id);
          if(!alive()||!hasPermission('api.view'))return;
          const run=result?.data?.execution;
          if(run?.id===e.id&&asList(run.case_results).some(c=>c.status!=='PASSED'))cases=run.case_results;
        }
        for(const c of asList(cases).filter(c=>c.status!=='PASSED')){
          const card=text(evidence,'div','','trace-event');
          text(card,'strong',[c.case_name||c.name||c.title||'接口用例',({FAILED:'失败',BLOCKED:'受阻',BROKEN:'运行异常',SKIPPED:'跳过',CANCELLED:'已取消'})[c.status]||'待核对'].join(' · '));
          const diagnosis=c.failure_analysis?.analysis?.summary;
          if(typeof diagnosis==='string')text(card,'p',diagnosis.slice(0,300));
          if(apiId.test(e.id)&&apiId.test(c.execution_case_id))
            link(card,'查看这条用例的证据',apiLink(e.id)+'&executionCaseId='+encodeURIComponent(c.execution_case_id));
        }
        return;
      }
      if(!canAccessWorkflow('ui_reports'))return;
      link(controls,'打开原批次',batchLink(e.id));
      if(e.note)text(evidence,'small',e.note);
      if(!problems.has(e.status))return;
      const target=text(evidence,'div','正在核对失败尝试…','trace-scope');
      const showBuild=row.item&&canAccessWorkflow('ui_builds')&&(asList(e.batch?.defects).length||['submitted','mixed'].includes(e.batch?.defect_review));
      const [result,builds]=await Promise.all([read('/ui-executions/'+e.id+'/report'),
        showBuild?read('/platform/requirement-design/intake/mobile-builds'):null]);
      if(!alive())return;
      target.replaceChildren();
      const issues=asList(e.batch?.defects).filter(id=>issueId.test(id));
      if(issues.length) {
        text(target,'h4','本批次的缺陷与修复');
        for(const id of issues)drawIssue(target,{issue_id:id},e.key,builds?.workflow);
      }
      await investigate(target,e,row,result?.report,builds?.workflow,read,alive);
    };
    for(const entry of row.entries){
      const btn=button(tabs,'',()=>load(entry));
      text(btn,'strong',nameOf(entry.key)+' · '+entry.label);
      tag(btn,state(entry.status),tone(entry.status));
      if(entry.note)text(btn,'small',entry.note);
    }
    if(row.item) {
      const missing=[];
      for(const {key,entries} of row.assessment.results) {
        const stages=entries.filter(e=>e.state==='missing').map(e=>e.label);
        if(stages.length)missing.push(nameOf(key)+' '+stages.join('、'));
      }
      if(missing.length)text(host,'p','缺少本版关联记录 · '+missing.join(' / ')+'。未据此判定执行失败。','trace-note');
      const api=row.entries.find(e=>e.kind==='api'&&apiId.test(e.id));
      if(api)apiShortcut=link(host,api.command?.joint?'查看关联接口报告':'查看独立接口记录（仅供参考）',apiLink(api.id));
      if(row.assessment.apiMissing)text(host,'p','接口 · 未见本版联测记录。','trace-note');
    }
    const wanted=new URLSearchParams(location.search).get('trace_run');
    const preferred=row.assessment?.issue?.batch?.id;
    const initial=row.entries.find(e=>wanted&&e.id===wanted)||row.entries.find(e=>preferred&&e.id===preferred)||
      row.entries.find(e=>e.phase==='regression'&&problems.has(e.status))||row.entries.find(e=>problems.has(e.status))||row.entries[0];
    if(initial)void load(initial);
    else text(evidence,'p','暂无可打开的执行记录。');
    prepareReport(host,row,info,back);
    return host;
  }

  function attach(page) {
    const owner=currentAccessProfile;
    const ui=()=>hasPermission('ui.view'),api=()=>hasPermission('api.view');
    const current=()=>page.isConnected&&activeWorkflow==='ai_practice'&&currentAccessProfile===owner;
    const area=text(page,'section','','workbench-project trace-desk');
    area.dataset.workbenchAreas='history issues';
    area.setAttribute('aria-label','测试进度与跟进');
    page.querySelector('.ui-simple-heading')?.after(area);
    const top=text(area,'div','','trace-header');
    const heading=text(top,'h2');
    const refresh=button(top,'刷新记录',()=>{if(current()){reload();if(ui())page.dispatchEvent(new Event('workbench:trace-refresh'));}});
    const status=text(area,'div','','trace-note');status.setAttribute('role','status');
    const controls=text(area,'div','','trace-controls');
    const filters=text(controls,'div','','trace-tabs');
    const fields=text(controls,'div','','trace-fields');
    const search=text(fields,'input');search.type='search';search.placeholder='查需求、编号、构建或用例';search.setAttribute('aria-label','搜索执行记录');
    function chooser(label,options) {
      const select=text(fields,'select');select.setAttribute('aria-label',label);
      for(const [key,value] of options)text(select,'option',value).value=key;
      select.onchange=()=>{offset=0;render();};
      return select;
    }
    const version=chooser('按版本筛选',[['','所有版本']]);
    const device=chooser('按平台筛选',[['','所有平台'],['android','Android'],['ios','iOS'],['pad','Pad'],['windows','Windows'],['web','Web'],['api','API']]);
    const filter=chooser('按进度筛选',[['','全部进度'],['issues','需要跟进'],['active','执行中'],['none','缺执行记录']]);
    const list=text(area,'div','','trace-results');
    const footer=text(area,'div','','trace-footer');
    const drawer=text(area,'div','','trace-drawer');
    const readOnly=async(path,guard)=>{
      const c=new AbortController();
      const timeout=setTimeout(()=>c.abort(),10000);
      try{
        const r=await nativeFetch('/api'+path,{method:'GET',headers:authHeaders(),signal:c.signal,cache:'no-store',redirect:'error'});
        if(!guard()||!r.ok)return null;
        const v=await r.json();
        return guard()&&v&&v.ok!==false?v:null;
      }catch{return null;}
      finally{clearTimeout(timeout);}
    };
    let info=null,notice='',data={},rows=[],mode='',source='',offset=0,loading=false,started=false;
    let key=new URLSearchParams(location.search).get('trace')||'',readSerial=0,focusSerial=0,dirty=false;
    let issueMode=false,returnStory;
    const size=8;
    const active=()=>current()&&['issues','history'].includes(page.dataset.workbenchView);
    function setRoute(id) {
      const q=new URLSearchParams(location.search);
      if(location.hash||(!route(q)&&[...q.keys()].some(x=>!['trace','workbench_view'].includes(x))))return;
      if(id&&route(q)&&q.get('trace')===id&&q.get('workbench_view')===mode)return;
      if(id&&isTrace(id))history.replaceState(history.state,'',location.pathname+'?'+new URLSearchParams({workbench_view:mode,trace:id}));
      else if(q.has('trace'))history.replaceState(history.state,'',location.pathname);
    }
    function resetPickers() {
      source='';offset=0;search.value=version.value=device.value=filter.value='';
    }
    function resetDetail(){
      focusSerial++;drawer.replaceChildren();
      controls.hidden=list.hidden=footer.hidden=false;
      drawer.hidden=true;area.classList.remove('trace-open');
    }
    function update() {
      if(!active())return;
      rows=makeRows(ui()?info:null,data,api());
      if(key&&drawer.childElementCount&&!dirty&&rows.some(r=>r.key===key))return;
      dirty=false;
      render();
    }
    function showRow(row,scroll) {
      if(!active()||!rows.includes(row))return;
      key=row.key;
      setRoute(key);
      resetDetail();
      const seq=focusSerial;
      const valid=()=>active()&&seq===focusSerial&&key===row.key;
      const read=p=>readOnly(p,valid);
      controls.hidden=list.hidden=footer.hidden=true;
      drawer.hidden=false;area.classList.add('trace-open');
      status.textContent=info?.partial?'部分版本数据待核对。':'';
      const back=(focus=false)=>{
        if(!valid())return;
        const targetStory=returnStory;
        returnStory=null;
        key='';setRoute('');resetDetail();
        if(targetStory?.key===row.key){
          page.dispatchEvent(new CustomEvent('workbench:section',{detail:'requirements'}));
          if(targetStory.el.isConnected){
            page.scrollTop=targetStory.scroll;
            targetStory.el.focus({preventScroll:true});
          }else if(row.item?.link){
            page.dispatchEvent(new CustomEvent('workbench:find-story',{detail:row.item.link}));
          }
          return;
        }
        render();
        if(focus){
          const target=[...list.children].find(b=>b.dataset.trace===row.key)||search;
          target.focus({preventScroll:true});target.scrollIntoView({block:'nearest'});
        }
      };
      const host=detail(drawer,row,info,read,back,valid,returnStory?.key===row.key);
      if(scroll){host.querySelector('h3')?.focus({preventScroll:true});top.scrollIntoView({block:'start'});}
    }
    function visible(row) {
      if(issueMode&&!row.problem)return false;
      if(version.value&&(!row.v||versionKey(row.v)!==version.value))return false;
      const apiGap=row.assessment?.apiGap&&(!device.value||device.value==='api');
      if(device.value&&!apiGap&&!row.entries.some(e=>e.key===device.value))return false;
      if(filter.value==='active'&&!row.active ||filter.value==='issues'&&!row.problem||
          filter.value==='none'&&row.entries.length&&!apiGap)return false;
      const values=[row.title,row.subtitle,...asList(row.searchNames),row.item?.id,row.item?.link,...row.entries.flatMap(e=>[e.id,e.note,e.label,nameOf(e.key),...asList(e.batch?.defects)])];
      const fields=values.filter(Boolean).join(' ').toLowerCase();
      return search.value.trim().toLowerCase().split(/\s+/).every(w=>fields.includes(w));
    }
    function renderRow(row) {
      const card=button(list,'',()=>showRow(row,true),'trace-row');
      card.dataset.trace=row.key;
      const name=text(card,'span','','trace-title');
      text(name,'strong',row.title);text(name,'small',row.subtitle);
      const results=text(card,'span','','trace-results-bar');
      for(const p of [...new Set(row.entries.map(e=>e.key))]) {
        const es=row.entries.filter(e=>e.key===p);
        const c=text(results,'span');
        text(c,'b',nameOf(p));
        for(const e of es)tag(c,e.label+' '+state(e.status),tone(e.status));
      }
      if(row.assessment?.apiGap&&row.assessment.apiMissing)tag(results,'API 未见本版联测记录','hold');
      else if(row.assessment?.gaps.length)tag(results,'证据待补','hold');
      if(!row.entries.length)tag(results,row.overall?state(row.overall):'待关联执行');
      if(row.kind==='daily'&&row.note)text(results,'small',row.note);
      const end=text(card,'span','','trace-end');
      if(row.item&&row.problem){
        const issues=new Set(row.entries.flatMap(e=>asList(e.batch?.defects)));
        text(end,'small',issues.size?issues.size+' 个关联缺陷':'查看原因和处理进度');
      }
      text(end,'b',row.next+' ›');
    }
    function render(){
      if(!active())return;
      heading.textContent=issueMode?'逐项跟进':'按需求和版本查看';
      const pending=ui()&&!info&&!notice;
      if(key) {
        const found=rows.find(r=>r.key===key);
        if(found){showRow(found,false);return;}
        if(!pending&&!loading){key='';setRoute('');notice='当前范围内没有这条记录，请重新选择。';}
      }
      resetDetail();
      const notes=[pending?'正在核对本人近期需求…':notice,info?.partial?'部分版本尚未读取完整。':'',
        loading?'正在读取执行记录…':'',...asList(data.warnings)];
      if(!notes.filter(Boolean).length)notes.push(issueMode?'保留原异常记录，点开查看是否已复验和关闭。':
        '按本人近期需求、最近正式调度及最近的独立执行汇总。');
      status.textContent=notes.filter(Boolean).join(' ');
      const selection=version.value;
      version.replaceChildren();text(version,'option','所有版本').value='';
      for(const v of asList(info?.versions))text(version,'option',v.title).value=versionKey(v);
      version.value=[...version.options].some(o=>o.value===selection)?selection:'';
      version.hidden=!ui()||source==='daily'||source==='other';
      filter.hidden=issueMode;
      device.querySelector('option[value="api"]').hidden=!api();
      filters.replaceChildren();list.replaceChildren();footer.replaceChildren();
      const matches=rows.filter(visible);
      for(const [id,label] of [['','全部'],...Object.entries(names)]){
        if(!ui()&&id&&id!=='daily')continue;
        const count=(id?matches.filter(r=>r.kind===id):matches).length;
        const tab=button(filters,label+' '+count,()=>{
          if(id!==source){source=id;offset=0;version.value='';render();}
        });
        tab.setAttribute('aria-pressed',String(source===id));
      }
      const filtered=matches.filter(r=>!source||r.kind===source);
      if(offset>=filtered.length)offset=0;
      if(!filtered.length&&!pending&&!loading)text(list,'p',notice||data.warnings?.length?'当前范围没有可核对的匹配项。':'这个筛选范围内没有匹配项。');
      for(const row of filtered.slice(offset,offset+size))renderRow(row);
      if(filtered.length>size){
        const previous=button(footer,'上一页',()=>{offset-=size;render();top.scrollIntoView({block:'start'});});
        previous.disabled=!offset;
        text(footer,'span',(offset+1)+'–'+Math.min(offset+size,filtered.length)+' / '+filtered.length);
        const next=button(footer,'下一页',()=>{offset+=size;render();top.scrollIntoView({block:'start'});});
        next.disabled=offset+size>=filtered.length;
      }
      if(data.own?.next_cursor&&ui()&&(!source||source==='other')){
        const more=button(footer,'读取更早的真机批次',async()=>{
          more.disabled=true;
          const seq=readSerial,last=data.own.next_cursor;
          const guard=()=>active()&&readSerial===seq&&ui();
          const result=await readOnly('/ui-executions?scope=own&limit=20&cursor='+encodeURIComponent(last),guard);
          if(!guard())return;
          if(result&&Array.isArray(result.items)){
            data.own={items:[...data.own.items,...result.items],next_cursor:result.next_cursor};update();
          } else{more.disabled=false;more.textContent='读取失败，重试';}
        });
      }
      if(source||search.value||version.value||device.value||filter.value)
        button(footer,'清除筛选',()=>{resetPickers();render();});
    }
    search.oninput=()=>{offset=0;render();};
    async function reload() {
      started=true;loading=true;refresh.disabled=true;
      const seq=++readSerial,guard=()=>current()&&seq===readSerial;
      const fresh={warnings:[]};
      const read=path=>readOnly(path,guard);
      let inputs=[];
      if(ui()&&canAccessWorkflow('ui_reports'))inputs.push(['own','/ui-executions?scope=own&limit=20','真机批次']);
      if(ui()&&canAccessWorkflow('ui_schedules'))inputs.push(['daily','/ui-schedules','正式调度']);
      if(api())inputs.push(['api','/api-testing/v1/patrol/status','接口巡检']);
      dirty=true;
      const loadApi=async()=>{
        if(!api())return;
        const ctx=await read('/api-testing/v1/workspace');
        if(!guard()||!api())return;
        const project=ctx?.data?.workspace?.project_id;
        if(!ctx)fresh.warnings.push('接口项目暂不可用。');
        if(!apiId.test(project))return;
        const result=await read('/api-testing/v1/executions?project_id='+encodeURIComponent(project)+'&limit=10');
        if(!guard()||!api())return;
        if(!Array.isArray(result?.data?.executions))fresh.warnings.push('接口执行记录暂不可用。');
        else {fresh.project=project;fresh.executions=result.data.executions;}
      };
      await Promise.all([loadApi(),...inputs.map(async ([key,path,label])=>{
        const result=await read(path);
        if(!result)fresh.warnings.push(label+'暂不可用。');
        else fresh[key]=result;
      })]);
      if(!guard())return;
      if(ui()&&canAccessWorkflow('ui_reports'))await loadDailyReason(fresh,read);
      if(!guard())return;
      data=fresh;loading=false;refresh.disabled=false;dirty=true;update();
    }
    pages.set(page,{
      set(next){info=next;notice='';dirty=true;update();},
      clear(message){info=null;notice=message;dirty=true;key='';setRoute('');resetDetail();update();},
      open(id,el){if(!current())return;resetPickers();key=id;
        returnStory=page.dataset.workbenchView==='requirements'?{key:id,el,scroll:page.scrollTop}:null;
        page.dispatchEvent(new CustomEvent('workbench:section',{detail:'history'}));top.scrollIntoView({block:'start'});}
    });
    page.addEventListener('workbench:section-selected',event=>{
      if(!['history','issues'].includes(event.detail)) {
        if(mode){returnStory=null;setRoute('');key='';resetDetail();mode='';}
        return;
      }
      if(mode&&event.detail!==mode){setRoute('');key='';}
      if(mode!==event.detail)resetPickers();
      mode=event.detail;issueMode=mode==='issues';
      if(!started)void reload();
      update();
    });
  }
  return {attach,route,origin,versions:(p,info)=>pages.get(p)?.set(info),clear:(p,message)=>pages.get(p)?.clear(message),
    show:(el,v,item)=>pages.get(el.closest('[data-practice-workbench]'))?.open(storyKey(v,item),el)};
})();
