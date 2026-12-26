// Workspace navigation only selects an existing view. It never submits a command.
window.WorkflowNavigation = (() => {
  'use strict';
  const views = {
    home:'我的工作台', requirements:'需求与发版', daily:'每日回归', history:'执行记录',
    issues:'失败与缺陷', reports:'测试报告', tools:'更多工具',
  };
  const parents = {
    ui_schedules:'daily', ui_builds:'requirements', ui_reports:'history', agent_history:'history',
    agent_confirm:'issues', failure_analysis:'issues', bug_drafts:'issues', reports:'reports',
    ui_monkey:'tools', mobile_tracking:'tools', generate:'tools', device_recorder:'tools',
    assets:'tools', yaml_edit:'tools', execute:'tools', dashboard:'tools', baseline:'tools', knowledge:'tools',
  };
  const icons = {
    requirements:'M6 8v8m0-8a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5Zm0 13a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5ZM18 8a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5ZM6 15c0-5 12 0 12-7',
    daily:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM3 10h18M7 3v4m10-4v4m-9 8 3 3 5-5',
    history:'M3 12a9 9 0 1 0 2-5.7L3 9m0-5v5h5m4-2v5l3 2',
    issues:'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3ZM12 9v4m0 4v.1',
    reports:'M5 3h10l4 4v14H5ZM9 16v-3m3 3V9m3 7v-5',
    tools:'M15 4a5 5 0 0 0-6 6L3 16a3 3 0 0 0 5 5l6-6a6 6 0 0 0 7-7l-4 4-4-4 4-4Z',
  };
  const nav = document.getElementById('workflow-nav');
  const app = document.getElementById('app');
  const pageNow = () => document.querySelector('[data-practice-workbench]');
  const sidebar = key => nav.querySelector('[data-workflow="'+key+'"]');
  const allowed = view => {
    if (!currentAccessProfile || !canAccessWorkflow('ai_practice')) return false;
    if (view === 'daily') return hasPermission('api.view') || canAccessWorkflow('ui_schedules');
    if (view === 'requirements' || view === 'issues') return hasPermission('ui.view');
    if (view === 'history' || view === 'reports') return hasPermission('ui.view') || hasPermission('api.view');
    return view === 'home' || view === 'tools';
  };
  function element(parent, tag, text, className) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (className) el.className = className;
    if (tag === 'button') el.type = 'button';
    parent?.append(el);
    return el;
  }
  function initialView(){
    const params = new URLSearchParams(location.search);
    const view = params.get('workbench_view');
    if (window.WorkflowTrace?.route(params) && allowed(view) && !location.hash) return view;
    // A batch, report or story URL owns its original route.
    return !location.hash && [...params.keys()].length===1 && Object.hasOwn(views,view) && allowed(view) ? view : '';
  }
  let toggle, backdrop, badge, trail, inertMain, lastArea;
  function closeMenu(focus = false) {
    if (!toggle || !app.classList.contains('desk-open')) return;
    app.classList.remove('desk-open');
    app.querySelector('.header-left').prepend(toggle);
    toggle.textContent='☰';
    if (inertMain) {
      inertMain.inert=false;
      inertMain.removeAttribute('aria-hidden');
      inertMain=null;
    }
    toggle.setAttribute('aria-expanded','false');
    if (focus) toggle.focus();
  }
  async function open(view) {
    if (!allowed(view)) return;
    closeMenu();
    const user = currentAccessProfile;
    if (activeWorkflow !== 'ai_practice' || !pageNow()) await activateWorkflow('ai_practice');
    const page = pageNow();
    if (!page || activeWorkflow !== 'ai_practice' || currentAccessProfile !== user || !allowed(view)) return;
    if (view === 'home') {
      if (page.dataset.reportView === 'open') page.querySelector('.wb-report-toggle')?.click();
      page.dispatchEvent(new Event('workbench:overview'));
    }
    page.dispatchEvent(new CustomEvent('workbench:section',{detail:view}));
    const title = page.querySelector('h1');
    if (title) {title.tabIndex = -1;title.focus({preventScroll:true});}
  }
  function build() {
    nav.classList.add('desk-nav');
    nav.setAttribute('role','navigation');
    nav.setAttribute('aria-label','平台导航');
    const home = sidebar('ai_practice');
    home.querySelector('.workflow-name').textContent = views.home;
    home.onclick = () => open('home');
    home.dataset.deskPage = 'home';
    badge = element(home,'span','','desk-count');
    badge.hidden = true;
    const section = element(null,'div','测试跟进','desk-caption');
    section.dataset.deskGroup = 'work';
    home.after(section);
    const tools = nav.querySelector('.ui-nav-section-label');
    tools.textContent = '测试工具';
    tools.classList.add('desk-caption');
    const api = nav.querySelector('.api-test-link');
    const library = sidebar('ui_library');
    sidebar('ui_start').querySelector('.workflow-name').textContent='真机测试';
    library.querySelector('.workflow-name').textContent='UI 用例库';
    library.after(api);
    for (const key of Object.keys(icons)) {
      const action = element(null,'button','','desk-item');
      action.dataset.deskPage = key;
      const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
      svg.setAttribute('viewBox','0 0 24 24');
      svg.setAttribute('aria-hidden','true');
      const line=document.createElementNS(svg.namespaceURI,'path');
      line.setAttribute('d',icons[key]);
      svg.append(line);action.append(svg);
      element(action,'span',views[key]);
      action.onclick = () => open(key);
      if (key === 'tools') api.after(action);
      else tools.before(action);
    }
    const settings = nav.querySelector('[data-nav-group=settings]');
    settings.querySelector('summary').textContent='平台设置';
    trail = element(null,'nav','','desk-trail');
    trail.setAttribute('aria-label','当前页面路径');
    trail.hidden=true;
    app.querySelector('.main').prepend(trail);
    const header = app.querySelector('.header-left');
    toggle = element(null,'button','☰','desk-toggle');
    toggle.setAttribute('aria-label','全部导航');
    toggle.setAttribute('aria-expanded','false');
    toggle.setAttribute('aria-controls',nav.id);
    header.prepend(toggle);
    backdrop = element(app,'button','','desk-shade');
    backdrop.setAttribute('aria-label','关闭导航');
    backdrop.onclick=()=>closeMenu(true);
    toggle.onclick=()=>{
      if (app.classList.contains('desk-open')) return closeMenu(true);
      app.classList.add('desk-open');
      nav.prepend(toggle);
      toggle.textContent='×  收起导航';
      toggle.setAttribute('aria-expanded','true');
      (nav.querySelector('[aria-current="page"]') || nav.querySelector('button:not([hidden])'))?.focus();
      inertMain=app.querySelector('.layout>.main:not([inert],[aria-hidden])');
      if (inertMain) {
        inertMain.inert=true;
        inertMain.setAttribute('aria-hidden','true');
      }
    };
    document.addEventListener('keydown',event=>{
      if (!app.classList.contains('desk-open')) return;
      if (event.key === 'Escape') {event.preventDefault();closeMenu(true);}
      if (event.key === 'Tab') {
        const controls=[...nav.querySelectorAll('button,a,summary')].filter(n=>n.offsetWidth && !n.disabled);
        if (!controls.length) return;
        const first=controls[0], last=controls[controls.length-1];
        if (document.activeElement === (event.shiftKey?first:last)) {
          event.preventDefault();(event.shiftKey?last:first).focus();
        }
      }
    });
    nav.addEventListener('click',event=>{if (event.target.closest('button,a')) closeMenu();});
    matchMedia('(max-width: 900px)').addEventListener('change',()=>closeMenu());
  }
  function clear() {
    closeMenu();
    lastArea='';
    if (badge) {badge.hidden=true;badge.textContent='';badge.removeAttribute('title');}
  }
  function sync() {
    if (!nav || !app) return;
    if (!toggle) build();
    const page = pageNow();
    const fromTrace=activeWorkflow==='ui_reports'&&window.WorkflowTrace?.origin;
    const fromReports = lastArea === 'reports' && ['ui_reports','agent_history'].includes(activeWorkflow);
    const key = activeWorkflow === 'ai_practice' ? page?.dataset.workbenchView || 'home' :
      fromTrace ? fromTrace.view : fromReports ? 'reports' : parents[activeWorkflow];
    lastArea=key;
    for (const button of nav.querySelectorAll('[data-desk-page]')) {
      button.hidden = !allowed(button.dataset.deskPage);
      button.removeAttribute('aria-current');
    }
    nav.querySelectorAll('[aria-current]').forEach(el=>el.removeAttribute('aria-current'));
    const current = key ? nav.querySelector('[data-desk-page="'+key+'"]') : sidebar(activeWorkflow);
    if (current && !current.hidden) {
      current.setAttribute('aria-current','page');
      const settings=current.closest('[data-nav-group=settings]');
      if (settings) settings.open=true;
    }
    nav.querySelector('[data-desk-group=work]').hidden = ![...nav.querySelectorAll('.desk-item:not([hidden])')].some(el=>el.dataset.deskPage!=='tools');
    nav.querySelector('.ui-nav-section-label').hidden = ![sidebar('ui_start'),sidebar('ui_library'),nav.querySelector('.api-test-link'),nav.querySelector('[data-desk-page=tools]')].some(el=>!el.hidden);
    app.dataset.deskWorkflow=activeWorkflow;
    trail.replaceChildren();
    trail.hidden = !parents[activeWorkflow] || !allowed(key);
    if (!trail.hidden) {
      const parent=element(trail,'button','‹ '+(fromTrace?(key==='issues'?'返回问题跟进':'返回测试全程'):views[key]));
      parent.onclick=()=>fromTrace?location.assign(fromTrace.href):open(key);
      const names={ui_reports:'我的真机报告',agent_history:'自动化运行记录',failure_analysis:'失败原因分析',
        ui_schedules:'UI 定时任务',ui_builds:'发包验收',reports:'历史任务报告',dashboard:'自动化调试'};
      element(trail,'span',names[activeWorkflow] || sidebar(activeWorkflow)?.querySelector('.workflow-name')?.textContent);
    }
    if (current && nav.offsetHeight && (current.offsetTop<nav.scrollTop || current.offsetTop+current.offsetHeight>nav.scrollTop+nav.clientHeight))
      current.scrollIntoView({block:'nearest'});
    if (!hasPermission('ui.view')) clear();
  }
  function action(panel, title, hint, run) {
    const el = element(panel,typeof run==='string'?'a':'button','','desk-action');
    element(el,'strong',title);
    element(el,'small',hint);
    if (typeof run === 'string') el.href=run;
    else el.onclick=run;
    return el;
  }
  function panel(page, area, label, hint) {
    const el=element(page,'section','','workbench-project desk-panel');
    el.dataset.workbenchAreas=area;
    element(el,'h2',label);
    element(el,'p',hint);
    return element(el,'div','','desk-actions');
  }
  function work(page, host, key, title, hint) {
    if(!canAccessWorkflow(key)) return;
    action(host,title,hint,()=>{if(page.isConnected && canAccessWorkflow(key)) activateWorkflow(key);});
  }
  function unavailable(page, message) {
    window.WorkflowTrace?.clear(page,message);
    if (!page.isConnected) return;
    for(const target of page.querySelectorAll('.desk-summary,.desk-problems')) {
      target.replaceChildren();
      element(target,'p',message);
    }
    if (badge) {badge.hidden=true;badge.textContent='';}
  }
  function assignments(page, items, partial, select, versions, chooseVersion) {
    if (!page.isConnected || !page.querySelector('.desk-summary') || !hasPermission('ui.view')) return;
    const summary = page.querySelector('.desk-summary');
    const list = page.querySelector('.desk-problems');
    summary.replaceChildren();
    list?.replaceChildren();
    const todo = items.filter(e=>e.item.status==='todo').length;
    if (badge) {
      badge.hidden = partial || !todo;
      badge.textContent = badge.hidden ? '' : String(todo);
      badge.setAttribute('aria-hidden','true');
      badge.title = '待我处理的需求';
    }
    if (partial || !items.length) {
      element(summary,'p',partial?'需求范围不完整，请先刷新版本。':'暂无可汇总的个人需求。');
      if (list) element(list,'p',partial?'仅有部分数据，请核对版本。':'暂无可核对的需求记录。');
      return;
    }
    const choices = element(null,'div','','desk-versions');
    const picker=element(choices,'select');
    picker.setAttribute('aria-label','选择要查看的版本');
    for (const version of versions) element(picker,'option',version.title).value=version.project+':'+version.id;
    const inspect=element(choices,'button','查看本版需求');
    inspect.onclick=()=>chooseVersion(picker.value);
    const problems = items.filter(e=>e.assessment.issue || e.item.status==='blocked');
    for (const [text, num, filter] of [['我负责的需求（全部版本）',items.length,'all'],['待我处理',todo,'todo'],['需要跟进',items.filter(e=>e.assessment.flag).length,'follow']]) {
      const el=element(summary,'button');
      element(el,'span',text);element(el,'strong',String(num));
      el.setAttribute('aria-label',filter==='follow'?'筛选异常及待确认的材料':'筛选'+text);
      el.disabled=!num;
      el.onclick=()=>{
        const target=page.querySelector('.wb-queue [data-filter="'+filter+'"]');
        if(target){
          const search=page.querySelector('.wb-queue input');
          if(search){search.value='';search.dispatchEvent(new Event('input'));}
          target.click();target.focus();target.scrollIntoView({block:'center'});
        }
      };
    }
    const done=items.filter(e=>e.item.status==='done').length;
    const stopped=items.filter(e=>e.item.status==='blocked').length;
    const strip=element(summary,'div','','wi-distribution');
    const ring=element(strip,'div',String(items.length),'wi-ring');
    ring.setAttribute('aria-hidden','true');
    const part=n=>100*n/items.length+'%';
    ring.style.background='conic-gradient(#138273 '+part(done)+',#d59022 0 '+part(done+todo)+',#c64a51 0 '+part(done+todo+stopped)+',#dfe7ee 0)';
    element(strip,'span','全部版本 · 我的需求','wi-label');
    element(strip,'small','已完成 '+done+'　待处理 '+todo+'　受阻 '+stopped+'　其余 '+(items.length-done-todo-stopped));
    summary.prepend(strip);
    summary.append(choices);
    if (!list || window.WorkflowTrace) return;
    if (!problems.length) element(list,'p','当前个人需求中未发现已关联的失败或受阻记录。');
    for (const entry of problems) {
      const issue = entry.assessment.issue;
      const button=element(list,'button','','desk-problem');
      element(button,'strong',entry.item.title);
      element(button,'span',entry.version.title);
      element(button,'span',issue?issue.platform+' · '+issue.label+' · '+(issue.batch.status==='failed'?'失败':'受阻'):'执行受阻');
      element(button,'span','查看详情 ›');
      button.onclick=()=>{if(page.isConnected && hasPermission('ui.view'))select(entry);};
    }
  }
  const dueFormat=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',
    day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
  function runLinks(row,run,extra) {
    const batches=new Map();
    for (const item of Array.isArray(run.batches)?run.batches:[]) {
      if (/^uib_[a-f0-9]{32}$/.test(item?.batch_id)) batches.set(item.batch_id,item.label);
    }
    const failures=(Array.isArray(run.failures)?run.failures:[]).filter(f=>batches.has(f?.batch_id));
    function link(parent,label,id,attempt='') {
      const query=new URLSearchParams({ui_batch:id,ui_origin:'schedule'});
      if (attempt) query.set('ui_attempt',attempt);
      element(parent,'a',label).href='?'+query;
    }
    const attempt=f=>/^[a-zA-Z0-9_-]{1,128}$/.test(f.attempt_id||'') ? f.attempt_id : '';
    if (failures.length) {
      const first=failures[0];
      link(row,attempt(first)?'查看首个异常尝试':'查看异常批次',first.batch_id,attempt(first));
    }
    for (const [id,label] of batches) {
      if (label) link(extra,label+'报告',id);
    }
    if (failures.length>1 || failures[0]?.name) {
      const details=element(extra,'details');
      element(details,'summary','查看异常用例（'+failures.length+'）');
      failures.forEach(f=>{
        const name=f.name||'未命名用例';
        if (attempt(f)) link(details,name,f.batch_id,attempt(f));
        else element(details,'span',name+' · 暂无可打开的尝试');
      });
    }
  }
  function mobileResults(page, daily) {
    if(!canAccessWorkflow('ui_schedules')) return;
    const profile=currentAccessProfile;
    const area=element(null,'section','','desk-runs');
    daily.querySelector('header').after(area);
    const states={passed:'通过',failed:'有失败',blocked:'执行受阻',error:'调度异常',stopped:'提前结束',running:'执行中'};
    const active=()=>page.isConnected && activeWorkflow==='ai_practice' && profile===currentAccessProfile && canAccessWorkflow('ui_schedules');
    let busy=false, loaded=false;
    const refresh=element(area,'button','刷新真机结果','desk-refresh');
    const list=element(area,'div');
    list.setAttribute('role','status');
    async function explainStop(row,task,status,counts,reason){
      // Only a deliberate visit to the daily page can request an extra report.
      const run=task.last_run;
      if(page.dataset.workbenchView!=='daily'||!canAccessWorkflow('ui_reports')||
          run.state!=='stopped'||run.batches?.length!==1||!Array.isArray(run.failures)||
          !run.failures.length||run.counts?.failed!==run.failures.length||run.counts?.passed>0)return;
      const id=run.batches[0]?.batch_id;
      if(!/^uib_[a-f0-9]{32}$/.test(id)||!run.failures.every(f=>f?.batch_id===id&&
        /^[a-zA-Z0-9_-]{1,128}$/.test(f.attempt_id||'')))return;
      row.setAttribute('aria-busy','true');
      try{
        const data=await apiRequest('/ui-executions/'+id+'/report',{timeoutMs:8000});
        if(!active()||!row.isConnected||!canAccessWorkflow('ui_reports')||
           data?.ok!==true||data.report?.status!=='ready')return;
        const snapshot=data.report.snapshot;
        if(snapshot?.ui_batch_id!==id||!Array.isArray(snapshot.attempts)||
           snapshot.attempts.length!==run.failures.length)return;
        const expected=new Set(run.failures.map(f=>f.attempt_id));
        if(expected.size!==run.failures.length||!snapshot.attempts.every(a=>
            a?.platform===task.platform&&expected.delete(a.attempt_id)))return;
        const check=window.UiBatchReport?.precheckSummary?.(snapshot);
        if(!check)return;
        status.textContent=reason?'提前结束':'预检受阻';
        if(counts)counts.textContent=run.failures.length+' 次尝试';
        if(reason)reason.textContent=check.title;
        status.dataset.outcome='blocked';
      }catch{
        // Keep the scheduler's outcome if the matching report is unavailable.
      }finally{row.setAttribute('aria-busy','false');}
    }
    async function read() {
      if(!active() || busy) return;
      refresh.disabled=busy=true;
      list.textContent='正在读取最近一轮正式调度…';
      try {
        const data=await apiRequest('/ui-schedules',{timeoutMs:8000});
        if (!active()) return;
        if(!Array.isArray(data?.schedules) || data.ok===false) throw new Error();
        list.replaceChildren();
        const names={android:'Android',ios:'iOS'};
        for (const task of data.schedules) {
          if (!Object.hasOwn(names,task?.platform)) continue;
          const row=element(list,'div','','desk-run');
          const run=task.last_run;
          element(row,'strong',names[task.platform]);
          if (run?.state==='restricted') {element(row,'span','无权查看本轮结果');continue;}
          const extra=element(null,'div','','desk-run-more');
          const due=new Date(task.next_run_at||'');
          if (Number.isFinite(due.getTime())) element(extra,'span','下次执行 '+dueFormat.format(due));
          if (!run || !Object.hasOwn(states,run.state)) {
            element(row,'span',run?'结果待核对':'暂无正式调度记录');row.append(extra);continue;
          }
          element(row,'span',run.date||'日期待核对');
          const status=element(row,'b',states[run.state]);
          status.dataset.outcome=run.state;
          const counts = [['passed','通过'],['failed','失败'],['blocked','受阻'],['timeout','超时'],['skipped','跳过'],['pending','未执行'],['cancelled','取消'],['interrupted','中断'],['queued','排队'],['running','执行中'],['cancelling','取消中'],['unknown','待核对']]
            .filter(([key])=>Number.isSafeInteger(run.counts?.[key]) && run.counts[key]>0)
            .map(([key,label])=>label+' '+run.counts[key]);
          // A stopped batch can consist entirely of preflight attempts.
          const bars = [['passed','#138273'],['failed','#bd4351'],['blocked','#cf861e'],['timeout','#cf861e'],
            ...['skipped','pending','cancelled','interrupted','queued','running','cancelling','unknown'].map(k=>[k,'#ccd6e1'])];
          if (['failed','passed'].includes(run.state) && counts.length &&
              Object.keys(run.counts).every(k=>bars.some(([name])=>name===k)||run.counts[k]===0) &&
              bars.every(([k])=>run.counts[k]==null || (Number.isSafeInteger(run.counts[k]) && run.counts[k]>=0))) {
            const track=element(row,'div','','wi-track');
            track.setAttribute('aria-hidden','true');
            for(const [k,color] of bars) if(run.counts[k]>0) {
              const bar=element(track,'i');
              bar.style.flex=String(run.counts[k]);
              bar.style.background=color;
            }
          }
          let countText;
          if(run.state==='passed' && counts.length===1 && run.counts?.passed>0) status.textContent=run.counts.passed+' 条通过';
          else if(counts.length) countText=element(row,'small',counts.join(' · '));
          const reason=run.reason ? element(row,'small',run.reason) : null;
          void explainStop(row,task,status,countText,reason);
          runLinks(row,run,extra);
          if (extra.childElementCount) row.append(extra);
        }
        if(!list.childElementCount)list.textContent='暂无可查看的真机定时任务。';
        loaded=true;
      } catch {
        if(active()) list.textContent='真机结果暂时无法读取，请刷新或打开定时任务。';
      } finally {busy=refresh.disabled=false;}
    }
    refresh.onclick=read;
    page.addEventListener('workbench:section-selected',event=>{
      if(event.detail==='daily'||(event.detail==='home'&&!loaded&&!new URLSearchParams(location.search).has('version_report')))void read();
    });
    page.addEventListener('workbench:overview',()=>{if(!loaded)void read();});
  }
  function designTasks(page, runs) {
    if (!hasPermission('platform.configure') || !hasPermission('ui.view')) return;
    const profile=currentAccessProfile;
    const box=element(runs.parentElement,'section','','wi-tasks');
    box.setAttribute('aria-label','用例任务中心');
    const header=element(box,'header');
    element(header,'h3','用例任务中心');
    const refresh=element(header,'button','刷新进度');
    refresh.type='button';
    const tabs=element(box,'div','','wi-tabs');
    const state=element(box,'p','');
    state.setAttribute('role','status');
    const rows=element(box,'div');
    let selected='全部', data=[], timer, generation=0, refreshed='', stale=false;
    const current=()=>page.isConnected && profile===currentAccessProfile &&
      activeWorkflow==='ai_practice' && hasPermission('platform.configure') && hasPermission('ui.view');
    const running=new Set(['lifecycle_pending','smoke_pending','remaining_pending','joint_api_pending',
      'joint_api_finishing','qa_report_pending','qa_report_publish_pending','qa_report_link_pending','qa_confirmation_pending']);
    const failed=new Set(['design_failed','design_inputs_changed','failed','agiletc_create_failed',
      'joint_api_failed','regression_failed','smoke_blocked','lifecycle_blocked','command_blocked']);
    const group=x=>['completed','qa_completed'].includes(x.status)?'已完成':
      failed.has(x.status)?'异常':(running.has(x.status)||window.WorkbenchCompanion.designPending(x))?'处理中':'待核对';
    const labels={awaiting_materials:'等待需求材料 · 打开查看原因',qa_report_publish_pending:'正在归档 QA 报告',qa_report_link_pending:'报告已提交，等待回读飞书链接',
      qa_confirmation_pending:'等待回读飞书完成时间',qa_report_pending:'执行已结束，正在准备 QA 报告',qa_completed:'QA 验证已回写',
      smoke_pending:'冒烟执行中',remaining_pending:'后续回归执行中',joint_api_pending:'正在等待接口结果',
      joint_api_finishing:'冒烟受阻，正在收集接口结果',joint_api_failed:'接口回归失败',
      joint_api_blocked:'接口回归待核对',regression_failed:'回归失败',smoke_blocked:'冒烟未通过',
      lifecycle_blocked:'自动跟进已暂停',command_blocked:'任务受阻',qa_report_incomplete:'报告仍有待核对项',
      prd_design_coverage_pending:'核对用例覆盖',awaiting_design_confirmation:'选择设计材料',
      prd_only_design_ready:'核对同步范围',design_inputs_changed:'材料已变化',design_failed:'生成受阻',
      design_node_pending:'核对设计节点',agiletc_creation_pending:'核对用例集'};
    function draw() {
      rows.replaceChildren();
      for (const tab of tabs.children) {
        const key=tab.dataset.group;
        tab.setAttribute('aria-pressed',String(key===selected));
        tab.textContent=key+' '+data.filter(x=>key==='全部'||group(x)===key).length;
      }
      for (const x of data) {
        if (selected!=='全部' && group(x)!==selected) continue;
        const link=element(rows,'a');
        if (!stale) link.href='?workbench_view=home&requirement_command='+x.id;
        else link.setAttribute('aria-disabled','true');
        element(link,'strong',x.title||'用例设计 · '+x.id.slice(0,8));
        const when=new Date(x.updated_at*1000);
        element(link,'small',Number.isFinite(+when)?dueFormat.format(when):'更新时间待核');
        const restricted=!hasPermission('api.view') && window.WorkbenchCompanion.apiSpecific(x);
        element(link,'span',restricted?'请打开原任务核对进度':
          window.WorkbenchCompanion.deliveryNotice(x)||window.WorkbenchCompanion.designProgress(x)||labels[x.status]||group(x));
        element(link,'b',stale?'等待刷新':'查看任务 ›');
      }
      if (!refreshed) return;
      const count=selected==='全部'?'个人用例任务 '+data.length+' 条':selected+' '+rows.childElementCount+' 条 · 共 '+data.length+' 条';
      state.textContent=(stale?'连接中断，显示上次记录，正在重试 · ':'')+count+(data.length===20?'（最近 20 条）':'')+' · '+refreshed+' 更新';
      if (!rows.childElementCount) element(rows,'p',data.length?'此分类暂无任务。':'暂无用例设计记录，可在工作台输入飞书需求。');
    }
    for (const key of ['全部','待核对','处理中','异常','已完成']) {
      const tab=element(tabs,'button',key);
      tab.type='button';
      tab.dataset.group=key;
      tab.onclick=()=>{if(current()){selected=key;draw();}};
    }
    async function load() {
      clearTimeout(timer);
      if (!current() || page.dataset.workbenchView!=='history') return;
      const ticket=++generation;
      refresh.disabled=true;
      state.textContent='正在更新任务…';
      try {
        const reply=await apiRequest('/platform/requirement-design/design-tasks',{timeoutMs:8000});
        if (!current() || ticket!==generation) return;
        if (reply.ok===false || !Array.isArray(reply.items)) throw new Error();
        data=reply.items.filter(x=>/^[a-f0-9]{64}$/.test(x?.id||''));
        stale=false;
        refreshed=dueFormat.format(Date.now());
        draw();
        if(data.some(x=>group(x)==='处理中')) timer=setTimeout(load,document.hidden?60000:12000);
      } catch (error) {
        if(ticket!==generation)return;
        if (current() && data.length && !error.status &&
            (error.name==='TypeError' || error.message?.startsWith('请求超时'))) {
          stale=true;
          draw();
          timer=setTimeout(load,document.hidden?60000:12000);
          return;
        }
        stale=false;
        data=[]; refreshed=''; draw();
        state.textContent='未能读取任务，请检查权限或刷新。';
      } finally {if(ticket===generation)refresh.disabled=false;}
    }
    refresh.onclick=load;
    page.addEventListener('workbench:section-selected',e=>{
      if(e.detail==='history') void load();
      else {generation++;clearTimeout(timer);refresh.disabled=false;}
    });
  }
  function attach(page) {
    const extra=[];
    const cards=page.querySelector('.ui-practice-tasks');
    const release=cards.querySelector('[data-entry="release"]');
    const daily=cards.querySelector('[data-entry="regression"]');
    const queue=page.querySelector('.wb-queue');
    if (release && queue) {
      if(badge){badge.hidden=true;badge.textContent='';}
      release.querySelector('h2').textContent='需求与发版';
      const summary=element(release,'div','','desk-summary');
      element(summary,'p','正在读取我的需求…');
      queue.dataset.workbenchAreas='home';
      const title=element(null,'h2','我的需求');
      queue.prepend(title);
      cards.after(queue);
      const recent=page.querySelector('[aria-label="最近真机测试结果"]');
      if (recent) page.addEventListener('workbench:section-selected',event=>{
        if(event.detail==='home') queue.after(recent);
      });
    }
    if (daily) {
      extra.push('daily');
      const container=element(page,'section','','desk-daily');
      container.dataset.workbenchAreas='daily';
      const marker=document.createComment('daily');
      daily.before(marker);
      mobileResults(page,daily);
      page.addEventListener('workbench:section-selected',event=>{
        const heading=daily.querySelector('.wb-section-heading h2');
        if (heading) heading.textContent=event.detail==='daily'?'最近一次正式调度':'每日回归';
        if(event.detail==='daily') container.append(daily);
        else marker.after(daily);
      });
    }
    if (allowed('history')) {
      window.WorkflowTrace?.attach(page);
      extra.push('history');
      const runs=panel(page,'history','查看执行记录','按测试来源查看执行进度、环境和原始结果。');
      work(page,runs,'ui_reports','真机执行记录','查看设备、执行批次与重试结果');
      if (hasPermission('api.view')) action(runs,'API 执行记录','查看请求、耗时和失败断言','/api-test/#/runs');
      work(page,runs,'ui_builds','发包与冒烟进度','按安装包核对自动测试进度');
      designTasks(page,runs);
      work(page,runs,'agent_history','自动化运行记录','查看计划和运行过程');
      if (allowed('daily')) action(runs,'最近一次定时回归','按计划区分正式调度和手动测试',()=>open('daily'));
      const recent=page.querySelector('[aria-label="最近真机测试结果"]');
      if (recent) recent.dataset.workbenchAreas=window.WorkflowTrace?'home reports':'home reports history';
    }
    if (allowed('issues')) {
      extra.push('issues');
      const issues=panel(page,'issues','排查与复测','先看原始记录。设备未就绪时，先核对运行环境。');
      work(page,issues,'failure_analysis','分析失败原因','查看失败任务、定位步骤和判断原因');
      work(page,issues,'bug_drafts','核对缺陷草稿','核对复现信息和飞书提交状态');
      work(page,issues,'agent_confirm','待确认的操作','检查等待人工确认的任务');
      const box=element(page,'section','','workbench-project desk-issues');
      if (window.WorkflowTrace) box.classList.add('trace-replaced');
      box.dataset.workbenchAreas='issues';
      element(box,'h2','我的需求中需要排查的项');
      element(box,'div','正在核对我的需求…','desk-problems');
    }
    if (allowed('reports')) {
      const reports=panel(page,'reports','按范围找报告','需求及版本报告按飞书范围核对。定时回归单独查看。');
      if(release)action(reports,'需求和版本报告','选版本后查看对应需求或准备版本报告',()=>open('requirements'));
      if(daily)action(reports,'定时回归结果','查看最近一轮正式执行与历史结果',()=>open('daily'));
      // Retain the original permission checks, routes and finder targets without two links per report.
      const source=page.querySelector('.workbench-action-panel[data-workbench-areas="reports"]');
      for (const [selector,hint] of [
        ['a[href="/api-test/#/reports"]','按接口项目和执行记录查看结果'],
        ['[data-wb-destination="ui_reports"]','按批次查看真机截图和每次尝试'],
      ]) {
        const control=source?.querySelector(selector);
        if (!control) continue;
        const label=control.textContent;
        control.classList.add('desk-action');
        control.setAttribute('aria-label',label);
        control.replaceChildren();
        element(control,'strong',label);
        element(control,'small',hint);
        reports.append(control);
      }
      page.querySelector('[data-workbench-areas="reports"]')?.before(reports.parentElement);
    }
    page.addEventListener('workbench:section-selected',event=>{
      const label=views[event.detail];
      if(label) page.querySelector('.ui-simple-heading h1').textContent=label;
      if(event.detail==='issues') page.dispatchEvent(new Event('workbench:overview'));
    });
    return extra;
  }
  function mounted(page) {
    sync();
    // A direct return from the API app is consumed once. Refresh should respect subsequent navigation.
    if (initialView()) {
      try {sessionStorage.setItem('midscene_active_workflow','ai_practice');} catch {}
      if (!window.WorkflowTrace?.route(new URLSearchParams(location.search))) history.replaceState(history.state,'',location.pathname);
    }
  }
  return {attach, sync, clear, initialView, assignments, unavailable, mounted};
})();
