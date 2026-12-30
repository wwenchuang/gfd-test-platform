// Start a mapped smoke run from a requirement, or inspect the evidence without starting a run.
window.WorkbenchProject = (() => {
  const intakePath = '/platform/requirement-design/intake';
  const statuses = {awaiting_qa_target:'QA 包已到 · 等待配置该端的 QA 执行设备',no_admitted_scripts:'QA 包已到 · 本端尚无通过校验的需求脚本',build_unavailable:'构建回执待核对 · 暂缓执行',source_unavailable:'暂缓测试，请检查需求文档或设计稿能否打开',smoke_running:'冒烟执行中 · 后续回归等待结果',smoke_blocked:'冒烟未达继续条件 · 后续回归已暂停',design_completed:'已写好用例，执行结果请看回归报告', design_failed:'测试设计生成失败',
    design_running:'正在设计测试用例',design_busy:'测试设计等待模型资源',
    awaiting_design_confirmation:'未找到可用设计稿 · 在测试指令里确认是否按需求文档生成',
    qa_package_scope_required:'已转测 · 等待配置可核实的专用 QA 包', awaiting_qa_build:'已转测 · 等待 QA 构建', design_changed_since_build:'已转测 · 构建对应的设计已变更',
    awaiting_design:'已转测 · 等待当前版本测试设计',awaiting_reviewed_baselines:'已转测 · 待绑定已发布基线',awaiting_mapping:'需求已登记 · 可以从验收条件生成脚本', blocked:'执行受阻', partial:'部分平台已提交', submitted:'已提交回归'};
  function line(parent, text, tag='p') {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  }
  function attachDailyRegression(cards, current) {
    const canViewApi = () => hasPermission('api.view');
    const canViewUi = () => canAccessWorkflow('ui_schedules');
    if (!cards || (!canViewApi() && !canViewUi())) return;
    const card = line(cards, '', 'article');
    card.dataset.entry = 'regression';
    line(card, '每日回归', 'h2');
    line(card, '查看最近一轮的结果，从失败用例打开对应报告。');
    if (canViewApi()) {
      const api = line(card, '查看 API 回归', 'button');
      api.type = 'button';
      api.setAttribute('aria-controls', 'regression-patrol');
      api.onclick = () => {
        if (current() && canViewApi()) window.RegressionPatrol?.open();
      };
    }
    if (canViewUi()) {
      const ui = line(card, '查看 UI 定时回归', 'button');
      ui.type = 'button';
      ui.onclick = () => {
        if (current() && canViewUi()) activateWorkflow('ui_schedules');
      };
    }
    cards.prepend(card);
  }
  function showReceipt(output, receipt, current) {
    output.replaceChildren();
    const batches = receipt.batches || [];
    let summary = window.WorkbenchCompanion?.designFailure?.(receipt) || statuses[receipt.status] || '状态待核对';
    if (receipt.status === 'submitted' && batches.length) {
      if (batches.some(batch => batch.status === 'failed')) summary = '回归出现失败';
      else if (batches.every(batch => batch.status === 'passed')) summary = '本次回归通过';
      else if (batches.some(batch => batch.status === 'running')) summary = '回归执行中';
    }
    line(output, receipt.title || '未命名需求','h3');
    const status = line(output,summary);
    status.className = 'workbench-stage';
    if (batches.some(batch => batch.status === 'failed') || ['source_unavailable','smoke_blocked','design_failed'].includes(receipt.status)) status.classList.add('needs-attention');
    const build=receipt.build_context;
    if(build) line(output,[build.phase==='smoke'?'冒烟':'功能回归','QA',build.platform==='ios'?'iOS':'Android',
      build.version_name+' ('+build.version_code+')','构建 '+build.build_id].join(' · '));
    if(build?.script_origin==='requirement'){
      line(output,'本版需求生成 '+build.generated_count+' 条可执行脚本，另有 '+build.deferred.length+' 条未纳入本端执行。');
      for(const item of build.deferred) line(output,item.title+' · '+item.reason);
    }
    const metadata=line(output,'','details');
    line(metadata,'查看需求编号和记录来源','summary');
    line(metadata,[receipt.origin === 'integration' ? '飞书项目' : '工作台登记','需求编号 '+receipt.requirement_id,
      receipt.revision && !/^[a-f0-9]{64}$/.test(receipt.revision) ? '记录版本 '+receipt.revision : ''].filter(Boolean).join(' · '));
    const designer = () => current() && hasPermission('platform.configure') && hasPermission('ui.view')
      && (currentAccessProfile?.is_superuser === true || currentAccessProfile?.scope?.ui_apps === '*');
    if (receipt.design_cases?.length) {
      const details=line(output,'','details');
      line(details,'查看测试用例（'+receipt.design_cases.length+' 条）','summary');
      for(const c of receipt.design_cases){
        line(details,c.title,'h4');
        line(details,'前置条件　'+c.precondition);
        const steps=line(details,'','ol');
        for(const step of c.steps || []) line(steps,step,'li');
        line(details,'预期结果　'+c.expected);
        for(const [platform,script] of Object.entries(c.scripts || {})){
          line(details,(platform==='ios'?'iOS':'Android')+' · '+(script.ready?'脚本已就绪 · 可执行性 '+script.score+' 分':script.reason));
          if(script.ready) {
            const preview=line(details,'','details');
            line(preview,'查看生成的脚本','summary');
            line(preview,script.yaml_content,'pre');
          }
        }
        if(c.plan?.evidence) line(details,'验收证据　'+c.plan.evidence);
      }
    }
    if (receipt.status === 'design_completed' && designer() && /^[a-f0-9]{64}$/.test(receipt.design_source)) {
      const button = line(output,'打开需求设计详情','button');
      button.type='button';
      button.onclick=() => {
        const panel=output.closest('[data-practice-workbench]')?.querySelector('[data-requirement-design]');
        if (!designer() || !panel) return;
        panel.dispatchEvent(new CustomEvent('use-intake-source',{detail:receipt.design_source}));
        panel.scrollIntoView({block:'start'});
      };
    }
    if (receipt.status === 'awaiting_mapping' && designer()) {
      const uploadLabel=line(output,'需求附图（可选 PNG）','label');
      const image=document.createElement('input');
      image.type='file';image.accept='image/png';
      uploadLabel.appendChild(image);
      const button = line(output,'用验收条件准备测试设计','button');
      button.type = 'button';
      button.onclick = async () => {
        if (!designer() || button.disabled) return;
        button.disabled = true;
        try {
          const {source,event_id,app_id} = receipt;
          const body={source,event_id,app_id};
          if(image.files?.length){
            const file=image.files[0];
            if(file.size>2*1024*1024){line(output,'原型图需要小于等于 2 MB。');return;}
            body.image_base64=await new Promise((resolve,reject)=>{
              const reader=new FileReader();
              reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file);
            });
          }
          const result = await apiRequest(intakePath + '/design-source',{method:'POST',body});
          const panel = output.closest('[data-practice-workbench]')?.querySelector('[data-requirement-design]');
          if (!designer() || !output.isConnected) return;
          if (!panel || !/^[a-f0-9]{64}$/.test(result.source_id)) throw Error();
          panel.dispatchEvent(new CustomEvent('use-intake-source',{detail:result.source_id}));
          panel.scrollIntoView({block:'start'});
        } catch (_) { if (designer()) line(output,'准备材料失败，请重试。'); }
        finally { button.disabled = false; }
      };
    }
    for (const batch of receipt.batches || []) {
      if (!/^uib_[a-f0-9]{32}$/.test(batch.ui_batch_id)) { line(output, batch.platform + ' · 已提交'); continue; }
      const platform = {android:'Android',ios:'iOS'}[batch.platform] || batch.platform;
      const state = {queued:'排队中',running:'执行中',passed:'通过',failed:'失败',cancelled:'已取消',interrupted:'已中断'}[batch.status];
      const link = line(output, [platform,state,'查看回归证据'].filter(Boolean).join(' · '), 'a');
      link.href = '?ui_batch=' + encodeURIComponent(batch.ui_batch_id);
      const review = batch.defect_review;
      if (!review) continue;
      const labels = {no_failed_attempts:'已执行用例无失败',configuration_required:'待配置飞书项目',permission_required:'需缺陷登记权限',owner_unresolved:'需求开发负责人待确认',needs_evidence:'证据不足，继续调查',receipt_unknown:'飞书回执待核对',rejected:'飞书拒绝创建',submitted:'缺陷已登记',mixed:'各失败项处理结果不同'};
      if (review.status !== 'no_failed_attempts' || batch.status !== 'passed') line(output, labels[review.status] || '调查结果待核对');
      for (const item of review.attempts || []) {
        if (item.status === 'submitted' && Number.isSafeInteger(item.issue_id)) line(output, '飞书项目缺陷 #' + item.issue_id);
      }
      if (review.investigation) {
        const investigation = {queued:'排队中',running:'调查中',completed:'调查完成',succeeded:'调查完成',failed:'调查失败',busy:'等待调查资源'};
        line(output, 'Agent · ' + (investigation[review.investigation.status] || '查看报告中的调查进度'));
      }
    }
    for (const blocker of receipt.blockers || []) {
      line(output, blocker.platform + ' · 未启动' + (blocker.code ? '（' + blocker.code + '）' : ''));
    }
  }
  function attachIntake(panel,current,reload) {
    const allowed = () => current() && hasPermission('ui.execute') && hasPermission('ui.view');
    if (!allowed()) return;
    const box = document.createElement('details');
    box.innerHTML = '<summary>接收需求并匹配冒烟用例</summary><form><label>测试应用<select name="app_id" required><option value="">选择应用</option></select></label><label>需求编号<input name="requirement_id" required maxlength="64" pattern="[A-Za-z0-9_.:-]+"></label><label>需求版本<input name="revision" required maxlength="48" pattern="[A-Za-z0-9_.:-]+"></label><label>需求标题<input name="title" required maxlength="160"></label><label class="wide-field">验收条件（每行一条）<textarea name="criteria" rows="3" required></textarea></label><button type="submit">接收并执行已映射用例</button></form><output aria-live="polite"></output>';
    panel.append(box);
    const form = box.querySelector('form'), output = box.querySelector('output');
    const apps = form.elements.namedItem('app_id');
    let loaded = false, pending = false;
    box.addEventListener('toggle', async () => {
      if (!box.open || loaded || !allowed()) return;
      loaded = true;
      try {
        const data = await apiRequest('/ui-executions/catalog');
        if (!allowed()) return;
        for (const app of data.apps || []) apps.add(new Option(app.name, app.app_id));
        if (!apps.options[1]) output.textContent = '当前账号没有可选择的应用。';
      } catch (_) { loaded = false; if (allowed()) output.textContent = '应用列表读取失败，重新展开可重试。'; }
    });
    form.onsubmit = async event => {
      event.preventDefault();
      if (!allowed() || pending || !form.reportValidity()) return;
      const values = new FormData(form);
      const id = values.get('requirement_id').trim(), revision = values.get('revision').trim();
      const app = values.get('app_id');
      const body = {source:'workbench', event_id:'ui.' + crypto.getRandomValues(new Uint32Array(4)).join('.'), app_id:app, requirement_id:id, revision,
        title:values.get('title').trim(), acceptance_criteria:values.get('criteria').split(/\r?\n/).map(s=>s.trim()).filter(Boolean)};
      pending = true;
      form.querySelector('button').disabled = true;
      output.textContent = '正在接收需求并检查映射…';
      try {
        const data = await apiRequest(intakePath, {method:'POST', body:JSON.stringify(body)});
        if (allowed()) { showReceipt(output, data.intake, current); reload?.(); }
      } catch (err) {
        if (allowed()) output.textContent = err.message || '接收失败，可按原需求编号和版本重试。';
      } finally { pending = false; form.querySelector('button').disabled = false; }
    };
  }
  function attachRecent(panel,current) {
    const allowed = () => current() && hasPermission('ui.view');
    if (!allowed()) return;
    const list = document.createElement('div');
    const header=line(panel,'','header');
    const title = line(header, '', 'div');
    line(title, '工作台登记记录', 'h2');
    line(title, '按收到需求的时间查看登记、用例设计和测试结果。').className = 'workbench-version-meta';
    const refresh = line(header, '刷新登记记录', 'button');
    refresh.type = 'button';
    list.setAttribute('aria-live','polite');
    panel.append(list);
    let sequence = 0;
    const load = async () => {
      if (!allowed()) return;
      const request = ++sequence;
      list.textContent = '正在读取最近登记记录…';
      try {
        const data = await apiRequest(intakePath + '/recent?limit=10');
        if (!allowed() || request !== sequence) return;
        list.replaceChildren();
        const groups = new Map();
        for (const receipt of data.items || []) {
          const key = receipt.requirement_id ? JSON.stringify([receipt.app_id,receipt.requirement_id]) : receipt;
          if (!groups.has(key)) groups.set(key,[]);
          groups.get(key).push(receipt);
        }
        for (const [latest,...earlier] of groups.values()) {
          const row = document.createElement('article');
          row.className = 'workbench-receipt';
          list.append(row);
          showReceipt(row,latest,current);
          if (earlier.length) {
            const history=line(row,'','details');
            const failed=earlier.filter(item=>(item.batches || []).some(batch=>batch.status==='failed')).length;
            line(history,'同一需求的其他记录（'+earlier.length+' 条）'+(failed?' · '+failed+' 条有执行失败':''),'summary');
            for (const receipt of earlier) showReceipt(line(history,'','section'),receipt,current);
          }
        }
        if (!list.childElementCount) line(list,'暂无可查看的需求回归记录。接入飞书项目前，也可以在这里登记需求。');
      } catch (_) { if (allowed() && request === sequence) list.textContent = '登记记录暂时无法读取，可点击刷新重试。'; }
    };
    refresh.onclick = load;
    load();
    return load;
  }
  function attachLogs(panel,current) {
    const allowed = () => current() && hasPermission('platform.configure');
    if (!allowed()) return;
    const box = document.createElement('details');
    box.innerHTML = '<summary>服务日志巡检</summary><p>查看测试平台服务最近一次采集。智小白 3D 业务日志等待接入。</p><button type="button">刷新采集状态</button><output aria-live="polite"></output>';
    panel.append(box);
    const output = box.querySelector('output');
    let sequence = 0;
    const refresh = async () => {
      if (!allowed()) return;
      const request = ++sequence;
      output.textContent = '正在读取巡检状态…';
      try {
        const data = await apiRequest('/platform/log-monitor/status');
        if (!allowed() || request !== sequence) return;
        output.replaceChildren();
        const label = {current:'最近有采集',stale:'采集已过期',unavailable:'尚无可用采集'};
        line(output,label[data.status] || '采集状态待核对');
        const stamp = value => value ? new Date(value*1000).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai'}) : '';
        for (const poll of data.requirement_polls || []) {
          const name = poll.scope === 'mobile' ? '手机需求' : '全局加载需求';
          const state = {ok:'轮询正常',partial:'个别需求缺少当前节点，已隔离，下轮重查',failed:'轮询失败，请核对服务日志'}[poll.state];
          line(output, ['飞书 · '+name, poll.stale ? '回执过期，请检查定时服务' : state,
            '已确认流程结束 '+poll.finished+' 条', '重新读取成功 '+poll.recovered+' 条',
            '未解决 '+poll.unresolved+' 条', stamp(poll.at)].join(' · '));
        }
        const names = {'midscene-task.service':'工作台后端','midscene-api-worker.service':'接口任务执行器','midscene-api-thinking-worker.service':'接口 AI 执行器','midscene-api-scheduler.service':'接口定时调度',
          'midscene-mobile-acceptance.service':'需求设计与发包验收','midscene-visual-regression.service':'视觉巡检','midscene-web-acceptance.service':'网页验收'};
        const coverage = {complete:'采集完整',partial:'采集不完整',source_unavailable:'来源不可用',unobserved:'未采集'};
        for (const source of data.sources || []) {
          const errors = Object.entries(source.matches || {}).map(([key,n]) => ({http_5xx:'HTTP 5xx',traceback:'异常堆栈',error:'错误日志'}[key] || key) + ' ' + n + ' 行');
          const worker = source.worker, visual = source.unit === 'midscene-visual-regression.service';
          const info = [names[source.unit] || source.unit,coverage[source.coverage] || '待核对',
            source.fresh === false && source.window_end ? '采集已过期' : '',source.error_active ? '有错误告警' : '',...errors];
          if (worker) {
            const labels = visual
              ? {ok:'收到巡检回执',partial:'部分检查未完成',waiting:'等待首次回执',deferred:'真机测试进行中，巡检延后',missing:'近期无巡检回执'}
              : {ok:'收到心跳',backlog:'存在积压或执行超时',missing:'缺少近期心跳',unknown:'队列情况未知'};
            info.push(labels[worker.status] || '暂无回执');
            const counters = visual ? {scanned:'已查基线',reviewed:'已审截图',errors:'检查异常'} : {queued:'排队',overdue:'其中等待超时',expired:'执行过期'};
            for (const [field,name] of Object.entries(counters)) {
              if (Number.isInteger(worker[field])) info.push(name+' '+worker[field]);
            }
            if (worker.status === 'backlog' && worker.heartbeat_fresh === false) info.push('缺少近期心跳');
            if (source.worker_issue && worker.status !== source.worker_issue) info.push('上次异常待确认恢复');
          }
          line(output,info.filter(Boolean).join(' · '));
          const times = [source.window_end && '采集窗口截至 '+stamp(source.window_end),
            source.last_complete && source.last_complete !== source.window_end && '上次采集完整 '+stamp(source.last_complete),
            source.last_healthy && '上次正常回执 '+stamp(source.last_healthy),
            source.last_recovered && '最近恢复 '+stamp(source.last_recovered)].filter(Boolean);
          if (times.length) line(output,times.join(' · '),'small');
        }
      } catch (_) { if (allowed() && request === sequence) output.textContent = '采集状态暂时无法读取，可点击刷新重试。'; }
    };
    box.addEventListener('toggle',() => {if (box.open) refresh();});
    box.querySelector('button').onclick = refresh;
  }
  function showApiEvidence(parent, source, id) {
    const label='接口请求与响应证据';
    const figure=line(parent,'','figure');
    figure.style.margin='12px 0';
    line(figure,label,'figcaption');
    const thumbnail=document.createElement('img');
    thumbnail.src=source;thumbnail.alt=label;
    thumbnail.style.cssText='display:block;max-width:100%;width:480px;height:auto;margin:8px 0';
    figure.append(thumbnail);
    const zoom=line(figure,'放大证据图','button');
    zoom.type='button';
    zoom.onclick=()=>{
      const dialog=line(figure,'','dialog');
      dialog.className='ui-evidence-dialog';
      dialog.setAttribute('aria-label',label);
      const header=line(dialog,'','header');
      line(header,label,'strong');
      const close=line(header,'关闭预览','button');
      const viewport=line(dialog,'','div');
      viewport.dataset.evidenceViewport='';
      viewport.classList.add('is-zoomed');
      const img=document.createElement('img');img.src=source;img.alt=label;viewport.append(img);
      close.type='button';close.onclick=()=>dialog.close();
      dialog.onclick=event=>{if(event.target===dialog)dialog.close();};
      dialog.onclose=()=>{dialog.remove();zoom.focus();};
      dialog.showModal();
    };
    const download=line(figure,'下载证据 PNG','a');
    download.style.marginInlineStart='12px';download.href=source;download.download='接口核对-'+id+'.png';
  }
  function attachApiInvestigation(parent, report, base, live) {
    if (!report.api_investigation_supported && !report.api_investigation) return;
    line(parent,'接口核对','h4');
    const result=line(parent,'','div');
    const feedback=line(parent,'','p');
    feedback.setAttribute('role','status');
    function render(data) {
      result.replaceChildren();
      line(result,data.status==='confirmed'?'已核实':'待核实','strong');
      if(data.conclusion)line(result,data.conclusion);
      const names=[['设计稿',data.design_name],['真机',data.device_name],['接口',data.api_name]]
        .filter(([,name])=>name).map(([label,name])=>label+'「'+name+'」');
      if(names.length)line(result,names.join(' · '));
      const req=data.request||{};
      if(req.queried_at)line(result,'核对时间　'+req.queried_at);
      if(req.url)line(result,[req.method,req.url].filter(Boolean).join(' '));
      const receipt=[['HTTP',req.http],['业务码',req.business_code],['返回条数',req.count],['请求 ID',req.request_id],['响应请求 ID',req.response_request_id]]
        .filter(([,value])=>value!=null && value!=='').map(([label,value])=>label+' '+value);
      if(receipt.length)line(result,receipt.join(' · '));
      if(data.image_match){
        const labels={matched:'已匹配',no_match:'未匹配',ambiguous:'匹配到多处',invalid_image:'图片不可读',insufficient_detail:'图片细节不足'};
        const parts=[['设计稿',data.image_match.board],['真机',data.image_match.shot]]
          .map(([label,image])=>label+(labels[image?.status]||'待核实'));
        line(result,'接口预设图　'+parts.join(' · '));
      }
      if(typeof data.evidence_image==='string' && data.evidence_image.startsWith('data:image/png;base64,'))
        showApiEvidence(result,data.evidence_image,report.id);
      if(/^https:\/\/project\.feishu\.cn\//i.test(data.issue_url||'')){
        const issue=line(result,'查看已有飞书缺陷','a');
        issue.href=data.issue_url;issue.rel='noopener noreferrer';issue.target='_blank';
      }
    }
    if(report.api_investigation)render(report.api_investigation);
    if(!report.api_investigation_supported)return;
    const button=line(parent,report.api_investigation?'重新核对接口':'一键核对接口','button');
    button.type='button';
    result.before(button);
    button.onclick=async()=>{
      if(!live() || !button.isConnected || button.disabled)return;
      button.disabled=true;feedback.textContent='正在请求接口并核对证据…';
      try{
        const {investigation}=await apiRequest(base+'/investigate',{method:'POST',body:{id:report.id}});
        if(!live() || !button.isConnected)return;
        if(!investigation)throw Error('未收到核对结果，请重试。');
        render(investigation);button.textContent='重新核对接口';feedback.textContent='';
      }catch(error){
        if(live() && button.isConnected)feedback.textContent=error.message||'接口核对失败，请重试。';
      }finally{button.disabled=false;}
    };
  }
  function attachVisual(panel,current) {
    if (!hasPermission('platform.configure') || !hasPermission('ui.view') ||
        !(currentAccessProfile?.is_superuser || currentAccessProfile?.scope?.ui_apps==='*')) return;
    const box=document.createElement('article');
    box.className='workbench-receipt';
    panel.append(box);
    const open=line(box,'设计稿与真机对照','button');
    const body=document.createElement('div');
    body.hidden=true;box.append(body);
    const base='/platform/requirement-design/visual';
    let sourceSequence=0,boardSequence=0,stepSequence=0,viewSequence=0, version='', loaded=false;
    let busy=false;
    const deviceNames=new Map();
    const live=()=>current() && box.isConnected;
    function field(name,tag){
      const label=line(body,name,'label');
      label.style.display='block';
      const input=document.createElement(tag);label.append(input);
      input.style.cssText='display:block;max-width:100%;width:100%;margin:4px 0 12px';
      return input;
    }
    const source=field('需求材料','select'), link=field('飞书需求关联的 Figma 文件或画板','input');
    const materialNote=line(body,'时间为平台保存时间（北京时间），不代表设计稿的修改时间。','p');
    materialNote.dataset.visualMaterial='';
    materialNote.setAttribute('role','status');
    source.parentElement.after(materialNote);
    const initialNote=materialNote.textContent;
    const clock=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',
      day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
    function materialOptions(rows){
      const labels=new Map();
      options(source,'选择需求材料');
      for(const row of rows){
        const date=new Date(row.created*1000);
        const stamp=Number.isFinite(date.getTime()) && row.created>0 ? clock.format(date) : '时间未记录';
        const raw=String(row.version||'').trim();
        const version=raw && raw.length<=24 && !/^[a-f0-9]{16,}$/i.test(raw) ? '版本 '+raw : '版本未标注';
        const key=row.id.length>12 ? row.id.slice(0,8)+'…'+row.id.slice(-4) : row.id;
        const count=(labels.get(key)||0)+1;
        labels.set(key,count);
        const number='材料 '+key+(count>1?' ('+count+')':'');
        const item=new Option([row.title,stamp,version,number].join(' · '),row.id);
        item.dataset.info=[row.requirement_id && '需求 '+row.requirement_id,
          Number.isInteger(row.frame_count) && row.frame_count+' 个画板',number,version,
          stamp==='时间未记录'?stamp:'保存于 '+stamp+'（北京时间）'].filter(Boolean).join(' · ');
        source.add(item);
      }
    }
    link.type='url';link.placeholder='粘贴「查看设计稿」的链接';
    const fetchBoards=line(body,'读取 Figma 画板','button'),board=field('设计画板','select');
    const job=field('我的真机执行记录','select'),step=field('实测截图所在步骤','select');
    const env=field('本次真机的实际环境','select');
    env.add(new Option('请选择环境',''));for(const s of ['测试','正式'])env.add(new Option(s,s));
    const run=line(body,'对照两张图并保存分析','button');
    const status=line(body,'','p');status.setAttribute('role','status');
    const history=document.createElement('div'),result=document.createElement('div');body.append(history,result);
    function options(select,label,entries=[]){
      select.replaceChildren(new Option(label,''));
      for(const [value,name] of entries)select.add(new Option(name,value));
    }
    const editionHint=line(body,'','p');editionHint.setAttribute('role','status');run.before(editionHint);
    const editionOf=value=>value==='手机版'||value==='HD 平板版'?value:'';
    const boardEdition=(item,file)=>editionOf(Object.hasOwn(item,'design_edition')?item.design_edition:file.design_edition);
    const editionLabel=value=>value||'端别待确认';
    function ready(){
      const design=editionOf(board.selectedOptions[0]?.dataset.edition);
      const app=editionOf(step.selectedOptions[0]?.dataset.edition);
      const labels=[board.value && '设计稿：'+editionLabel(design),step.value && '执行应用：'+editionLabel(app)];
      let reason='';
      if((board.value&&!design)||(step.value&&!app))reason='。请改选端别明确的画板和截图，暂不能对照。';
      else if(design && app && design!==app)reason='。请选择同一端的画板和执行记录。';
      editionHint.textContent=labels.filter(Boolean).join(' · ')+reason;
      run.disabled=busy || !design || design!==app || !(source.value && version && board.value && job.value && step.value && env.value);
    }
    function changeSelection(){
      ++viewSequence;result.replaceChildren();status.textContent='';ready();
    }
    function fail(err){if(live())status.textContent=err.message||'读取失败，请重试';}
    async function show(id,seq=++viewSequence){
      result.replaceChildren();status.textContent='';
      const r=await apiRequest(base+'/result?id='+encodeURIComponent(id)).catch(e=>{
        if(seq===viewSequence)fail(e);
      });
      if(!r||!live()||seq!==viewSequence)return false;
      line(result,r.title+' · '+r.environment+'环境','h3');
      const appEdition=editionOf(r.step.app_edition), edition=boardEdition(r.board,r);
      if(!edition || !appEdition){
        line(result,'设计稿：'+editionLabel(edition)+' · 执行应用：'+editionLabel(appEdition)+' · 此报告仅供参考，不计入同端 UI 验收','strong');
      }else if(edition!==appEdition){
        line(result,'跨端历史对照 · '+edition+'设计稿 / '+appEdition+'执行 · 此报告仅供参考，不计入同端 UI 验收','strong');
      }else{
        line(result,'设计稿：'+edition+' · 执行应用：'+appEdition);
      }
      line(result,r.file_name+' / '+r.board.name+' · Figma 版本 '+r.version);
      const href='https://www.figma.com/design/'+encodeURIComponent(r.file)+'/?node-id='+encodeURIComponent(r.board.id.replace(':','-'));
      const designLink=line(result,'打开 Figma 原画板','a');designLink.href=href;designLink.target='_blank';designLink.rel='noopener';
      const pair=document.createElement('div');pair.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:16px';result.append(pair);
      for(const [label,src] of [['Figma 原画板 · '+editionLabel(edition)+' · '+r.board.width+' × '+r.board.height,r.board_image],['真机步骤 · '+editionLabel(appEdition)+' · '+r.size.join(' × '),r.device_image]]){
        const figure=document.createElement('figure');figure.style.margin='8px 0';pair.append(figure);
        line(figure,label,'figcaption');const img=document.createElement('img');img.alt=label;img.src=src;img.style.cssText='width:100%;height:360px;object-fit:contain';figure.append(img);
      }
      line(result,'执行设备 '+(deviceNames.get(r.device)||r.device)+' · '+r.executed+' · '+r.step.label);
      const direct=line(result,'打开本次对照记录','a');direct.href='?visual_compare='+r.id;
      const report=line(result,'查看原始执行报告','a');report.href=r.report;report.target='_blank';report.rel='noopener';
      line(result,'AI 对照意见 · '+r.model,'h4');
      for(const [key,title] of [['matches','两边一致'],['differences','可见差异'],['unverified','待核验']]){
        if(!r.findings[key]?.length)continue;
        line(result,title,'strong');const list=document.createElement('ul');result.append(list);
        for(const item of r.findings[key])line(list,item,'li');
      }
      const sameEdition=edition && edition===appEdition;
      // Older API-only reports expose the server's investigation flag without UI metadata.
      const legacyApi=!Object.hasOwn(r,'design_edition')&&!Object.hasOwn(r.board,'design_edition')&&!Object.hasOwn(r.step,'app_edition');
      attachApiInvestigation(result,(sameEdition||legacyApi)?r:{...r,api_investigation_supported:false},base,live);
      return true;
    }
    function addHistory(id,label){
      const btn=line(history,label,'button');btn.onclick=()=>show(id).catch(fail);
    }
    async function changeSource(){
      const seq=++sourceSequence, initialBoardSequence=++boardSequence;++stepSequence;++viewSequence;
      result.replaceChildren();history.replaceChildren();link.value='';version='';env.value='';
      options(board,'先读取画板');options(job,'选择执行记录');options(step,'选择执行记录后可查看截图');status.textContent='';ready();
      materialNote.textContent=source.selectedOptions[0]?.dataset.info||initialNote;
      if(!source.value)return;
      const r=await apiRequest(base+'/context?source='+encodeURIComponent(source.value)).catch(e=>{
        if(seq===sourceSequence)fail(e);
      });
      if(!r||!live()||seq!==sourceSequence)return;
      const prior=r.history?.[0];
      const ref=r.refs?.[0] || (prior && {file_key:prior.file,node_id:prior.board.id});
      const prefill=ref && initialBoardSequence===boardSequence;
      if(prefill)link.value='https://www.figma.com/design/'+ref.file_key+'/?node-id='+ref.node_id.replace(':','-');
      options(job,'选择执行记录',r.jobs.map(j=>[j.id,[j.name,j.time,deviceNames.get(j.device)||j.device].filter(Boolean).join(' · ')]));
      for(const item of r.history)addHistory(item.id,'查看已存对照 · '+item.board.name+' · '+item.environment+' · '+item.executed);
      if(prefill)await readBoards();
    }
    async function readBoards(){
      const seq=++boardSequence,selected=board.value;version='';options(board,'正在读取…');changeSelection();
      try{
        const r=await apiRequest(base+'/boards',{method:'POST',body:{link:link.value.trim()}});
        if(!live()||seq!==boardSequence)return;
        version=r.version;options(board,'选择画板');
        for(const b of r.boards){
          const edition=boardEdition(b,r);
          const item=new Option(editionLabel(edition)+' · '+b.name+' · '+b.width+' × '+b.height+' · '+b.id,b.id);
          item.dataset.edition=edition;board.add(item);
        }
        if(selected && r.boards.some(b=>b.id===selected))board.value=selected;
        else if(r.boards.length===1)board.selectedIndex=1;
        status.textContent=r.file_name+' · '+r.boards.length+' 个画板';ready();
      }catch(e){if(seq===boardSequence){options(board,'读取失败');fail(e);}}
    }
    source.onchange=()=>changeSource().catch(fail);fetchBoards.onclick=readBoards;
    link.oninput=()=>{++boardSequence;version='';options(board,'重新读取画板');changeSelection();};
    job.onchange=async()=>{
      const seq=++stepSequence;options(step,'选择截图步骤');changeSelection();
      if(!job.value)return;
      try{const r=await apiRequest(base+'/steps?job='+encodeURIComponent(job.value));
        if(live()&&seq===stepSequence){
          r.steps.forEach((s,i)=>{
            const edition=editionOf(s.app_edition);
            const item=new Option((i+1)+'. '+editionLabel(edition)+' · '+s.label,s.id);
            item.dataset.edition=edition;step.add(item);
          });
          ready();
        }
      }catch(e){if(seq===stepSequence)fail(e);}
    };
    board.onchange=step.onchange=env.onchange=changeSelection;
    run.onclick=async()=>{
      ready();
      if(run.disabled)return;
      const seq=sourceSequence,view=++viewSequence;
      const payload={source:source.value,link:link.value.trim(),version,board:board.value,job:job.value,step:step.value,environment:env.value};
      result.replaceChildren();
      busy=true;ready();status.textContent='正在导出指定版本的画板并分析两张图…';
      try{
        const r=await apiRequest(base+'/compare',{method:'POST',body:payload});
        if(!live()||seq!==sourceSequence)return;
        addHistory(r.id,'查看本次已存对照 · '+payload.board+' · '+payload.environment);
        if(view===viewSequence && await show(r.id,view))status.textContent='已保存，可重新打开查看。';
      }catch(e){if(view===viewSequence)fail(e);}finally{busy=false;ready();}
    };
    open.onclick=async()=>{
      body.hidden=!body.hidden;
      if(body.hidden||loaded)return;
      try{const r=await apiRequest('/platform/requirement-design');if(!live())return;
        materialOptions(r.sources);loaded=true;
        const devices=await apiRequest('/ui-executions/devices').catch(()=>({}));
        for(const d of devices.devices||[])if(d.target?.device_id&&d.name)deviceNames.set(d.target.device_id,d.name);
      }catch(e){fail(e);}
    };
    const wanted=new URLSearchParams(location.search).get('visual_compare');
    if(/^[a-f0-9]{64}$/.test(wanted||'')){
      open.click();
      show(wanted).then(shown=>{if(shown&&live())result.scrollIntoView({block:'start'});}).catch(fail);
    }
    ready();
  }
  function renderRequirementProgress(host, progress, onCommand) {
    const area = line(host, '', 'section');
    area.className = 'workbench-qa-report';
    const platformNames = {android: 'Android', ios: 'iOS', pad: 'Pad'};
    const phases = {development: '测试设计与评审', smoke: '冒烟', qa: 'QA 测试环境验证',
      pre_release: '产品发布前体验', production: '生产验收', unknown: '待核对'};
    const nodeStatus = {done: '已完成', active: '进行中', waiting: '待开始'};
    const execution = {passed: '已通过', failed: '失败，待调查', preflight_blocked: '前置阻塞',
      blocked: '阻塞', queued: '排队中', running: '执行中', interrupted: '已中断', cancelled: '已取消'};
    const batchId = /^uib_[a-f0-9]{32}$/;
    const commandId = /^[a-f0-9]{64}$/;
    const storyUrl = /^https:\/\/project\.feishu\.cn\/[A-Za-z0-9_-]+\/story\/detail\/[1-9]\d*$/;
    const agiletcUrl = /^http:\/\/qa-agiletc\.gongfudou\.com\/caseManager\/\d+\/\d+\/undefined\/0$/;
    const openTask = id => '?workbench_view=home&requirement_command=' + id;

    line(area, '需求测试进展', 'h3');
    line(area, [phases[progress.stage], progress.version && '计划版本已核对']
      .filter(Boolean).join(' · '));
    if (storyUrl.test(progress.link || '')) line(area, '查看飞书需求', 'a').href = progress.link;
    if (agiletcUrl.test(progress.case_url || '')) line(area, '查看 AgileTC 用例', 'a').href = progress.case_url;
    if (commandId.test(progress.wait_task || '')) line(area, '查看等待任务', 'a').href = openTask(progress.wait_task);
    if (commandId.test(progress.report?.id || '')) line(area, '查看单需求 QA 报告', 'a').href = openTask(progress.report.id);
    for (const item of progress.materials) {
      line(area, window.WorkbenchVersions?.describeMaterial(item) ||
        (item.status === 'unverified' ? '需求材料暂无法核对' : '需求材料链接已检查'));
    }
    if (progress.milestones.length) {
      const steps = line(area, '', 'ol');
      steps.className = 'workbench-version-steps';
      for (const step of progress.milestones) {
        const row = line(steps, '', 'li');
        row.dataset.state = step.status === 'active' ? 'running' : step.status;
        line(row, step.label, 'strong');
        line(row, nodeStatus[step.status], 'span');
        if (step.status === 'active') {
          const fields = {schedule: '总排期', estimate: '总估分'};
          const missing = (step.missing_fields || []).map(field => fields[field]).filter(Boolean);
          if (missing.length) line(row, '待补 ' + missing.join('、'), 'small');
          if (step.schedule_verified === false) line(row, '排期与估分暂无法核对', 'small');
        }
      }
    }
    const design = progress.design_task;
    if (commandId.test(design?.id || '')) {
      const details = [
        Number.isInteger(design.case_count) && design.case_count > 0 ? design.case_count + ' 条用例' : '',
        design.unresolved_expectations ? design.unresolved_expectations + ' 项预期待评审' : '',
        design.script_cases ? design.script_cases + ' 条用例待补自动化条件' : '',
        design.coverage_gaps ? design.coverage_gaps + ' 项覆盖待补' : '',
        design.version_verified ? '' : '任务版本待核对',
      ].filter(Boolean);
      const label = ['查看用例设计任务', ...details].join(' · ');
      line(area, label, 'a').href = openTask(design.id);
    }
    if (progress.runs.length) {
      if (['pre_release', 'production'].includes(progress.stage)) line(area, '工作台历史 QA 证据', 'h4');
      const list = line(area, '', 'div');
      list.className = 'workbench-qa-platforms';
      for (const run of progress.runs) {
        const row = line(list, '', 'article');
        line(row, [platformNames[run.platform], run.version, run.build && 'Build ' + run.build].filter(Boolean).join(' · '), 'strong');
        if (typeof run.installed === 'boolean') line(row, run.installed ? '已核对安装回执' : '等待核对安装回执');
        for (const [phase, result] of Object.entries(run.batches)) {
          if (!batchId.test(result.id || '')) continue;
          line(row, [phase === 'smoke' ? '冒烟' : '回归', execution[result.status] || '待核对'].join(' · '), 'a').href =
            '?ui_batch=' + result.id;
          if (result.defects?.length) line(row, '已关联飞书缺陷 ' + result.defects.map(id => '#' + id).join('、'));
        }
      }
    }

    if (progress.joint_api && hasPermission('api.view')) renderJoint(area, progress.joint_api);
    if (progress.api_test && hasPermission('api.view')) window.WorkbenchVersions?.renderApiRun(area, progress.api_test);
    line(area, progress.api_test ? '飞书节点与真机测试的下一步' : '下一步', 'h4');
    const actions = {
      verify_joint_api: '查看本次接口回归，核对失败或缺失的断言',
      resolve_version: '核对飞书需求的计划版本',
      execution_running: '已有批次在执行，等待本轮结果',
      inspect_failure: '打开执行证据，核对失败步骤',
      resolve_preflight: '查看前置条件，补齐后再复测',
      check_execution: '查看中断原因及 Runner 状态',
      qa_finished: 'QA 验证节点已完成并回读',
      resolve_materials: '补齐需求材料后继续原任务',
      configure_requirement: '此需求待配置工作台执行范围',
      prepare_design: '从当前需求材料生成用例',
      review_cases: '核对 AgileTC 用例与飞书评审节点',
      resolve_design_review: '打开用例设计任务，核对评审与脚本缺口',
      verify_design_fields: '核对当前飞书节点的排期和估分',
      awaiting_build: '等待本需求关联的 QA 构建',
      verify_build: '核对安装包版本、安装和执行记录',
      verify_coverage: '缺少可核对的执行记录',
      awaiting_report: '核对报告生成与归档进度',
      report_ready: '汇总当前测试证据并出单需求 QA 报告',
      review_smoke: '核对冒烟结果与飞书节点',
      pre_release_experience: '按飞书当前节点核对发布前体验范围',
      production_validation: '按当前飞书节点准备生产验收',
      verify_node: '到飞书核对当前阶段和测试负责人',
    };
    const list = line(area, '', 'ul');
    for (const next of progress.next_steps) {
      const text = [platformNames[next.platform], {smoke:'冒烟',regression:'回归'}[next.phase], actions[next.kind] || '查看任务详情'].filter(Boolean).join(' · ');
      const row = line(list, '', 'li');
      if (batchId.test(next.batch_id || '')) line(row, text, 'a').href = '?ui_batch=' + next.batch_id;
      else row.textContent = text;
    }
    if (progress.configured && storyUrl.test(progress.link || '')) {
      const prepare = progress.next_steps.some(step => step.kind === 'prepare_design');
      const report = ['qa', 'pre_release', 'production'].includes(progress.stage) && progress.runs.some(run => Object.keys(run.batches).length);
      if (prepare || (report && !progress.report)) {
        const button = line(area, prepare ? '使用需求生成用例' : '生成 QA 报告', 'button');
        button.type = 'button';
        button.onclick = () => onCommand(prepare ? '生成测试用例 ' + progress.link : '生成 QA 报告 ' + progress.link);
      }
    }
  }

  const qaTargets = {android: 'Android', ios: 'iOS', pad: 'Pad'};
  const qaGrades = {fatal: '致命', serious: '严重', normal: '一般', minor: '轻微'};
  const qaManual = {passed: '人工验证通过', failed: '人工验证失败', blocked: '人工验证阻塞',
    not_run: '未执行', not_applicable: '不涉及'};

  function qaReportEditor(host, result, save) {
    const source = result.qa_report.details;
    const open = line(host, '补录测试范围与缺陷', 'button');
    open.type = 'button';
    const editor = line(host, '', 'div');
    editor.className = 'workbench-qa-editor';
    editor.hidden = true;
    open.setAttribute('aria-expanded', 'false');
    open.onclick = () => {
      editor.hidden = !editor.hidden;
      open.setAttribute('aria-expanded', String(!editor.hidden));
    };
    const scope = line(editor, '', 'fieldset');
    line(scope, '人工测试结果', 'legend');
    const targets = {};
    for (const [key, name] of Object.entries(qaTargets)) {
      const control = line(line(scope, name, 'label'), '', 'select');
      control.setAttribute('aria-label', name);
      for (const [value, label] of Object.entries({'': '未补录', ...qaManual})) {
        line(control, label, 'option').value = value;
      }
      control.value = source.coverage[key] || '';
      targets[key] = control;
    }
    const note = line(line(editor, '机型、版本或测试说明（选填）', 'label'), '', 'textarea');
    note.maxLength = 500;
    note.rows = 2;
    note.value = source.note;

    const unfiled = line(editor, '', 'fieldset');
    line(unfiled, '未提飞书单的缺陷', 'legend');
    line(unfiled, '包括直接找开发修的问题。空白表示未记录，确认没有时填 0。');
    const grades = {};
    for (const [key, name] of Object.entries(qaGrades)) {
      const row = line(unfiled, '', 'div');
      row.className = 'workbench-qa-count-row';
      const value = source.unfiled[key];
      grades[key] = {};
      for (const [prop, title] of [['count', name + '累计数'], ['verified_fixed', name + '已复测通过数']]) {
        const control = line(line(row, title, 'label'), '', 'input');
        control.type = 'number';
        control.min = '0';
        control.max = '9999';
        control.step = '1';
        control.value = value ? String(value[prop]) : '';
        grades[key][prop] = control;
      }
    }
    const filed = line(line(editor, '已有飞书缺陷（选填）', 'label'), '', 'textarea');
    filed.rows = 2;
    filed.maxLength = 1600;
    filed.placeholder = '每行一个单号及等级，例如 123456 一般';
    filed.value = source.filed.map(issue => issue.id + (qaGrades[issue.grade] ? ' ' + qaGrades[issue.grade] : '')).join('\n');
    const button = line(editor, '保存补录', 'button');
    button.type = 'button';
    const status = line(editor, '');
    status.setAttribute('role', 'status');
    button.onclick = async () => {
      const coverage = {};
      for (const [key, input] of Object.entries(targets)) if (input.value) coverage[key] = input.value;
      const unfiled = {};
      for (const [key, inputs] of Object.entries(grades)) {
        if (!inputs.count.reportValidity() || !inputs.verified_fixed.reportValidity()) return;
        if (inputs.count.value !== '' || inputs.verified_fixed.value !== '') {
          unfiled[key] = {count: Number(inputs.count.value), verified_fixed: Number(inputs.verified_fixed.value)};
        }
      }
      const issues = [];
      for (const row of filed.value.split('\n').map(text => text.trim()).filter(Boolean)) {
        const entry = row.match(/^#?([1-9]\d{0,19})(?:\s+(致命|严重|一般|轻微))?$/);
        if (!entry) {
          status.textContent = '请输入飞书单号，可在单号后加一个空格和等级。';
          return;
        }
        issues.push({id: entry[1], grade: Object.keys(qaGrades).find(key => qaGrades[key] === entry[2]) || 'unknown'});
      }
      button.disabled = true;
      try {
        await save({id: result.id, version: result.qa_report.planning_version_id, revision: result.details_revision,
          details: {coverage, note: note.value, unfiled, filed: issues}});
      } catch (error) {
        status.textContent = error.message || '保存失败，请重试。';
        button.disabled = false;
      }
    };
  }

  // Archived evidence must never fall through to a newer snapshot of the same batch.
  function bindEvidence(link, batch, revision, attempt) {
    const query = new URLSearchParams({ui_batch: batch});
    for (const [field, value, pattern, label] of [
      ['report_revision', revision, /^[a-f0-9]{64}$/, '归档版本'],
      ['ui_attempt', attempt, /^[A-Za-z0-9_-]{1,128}$/, '尝试编号'],
    ]) {
      if (value == null) continue; // Legacy and live batches can have no archive yet.
      if (typeof value !== 'string' || !pattern.test(value)) {
        link.textContent = label + '无效，请核对原记录';
        link.setAttribute('aria-disabled', 'true');
        return;
      }
      query.set(field, value);
    }
    link.href = '?' + query;
  }

  const jointLabels = {api_awaiting_receipt:'待核对',api_scope_unconfigured:'范围待确认', api_coverage_blocked:'待核验',
    api_not_applicable:'不适用', api_executing:'执行中', api_passed:'通过', api_failed:'失败'};
  const apiRunId = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;

  const apiCaseId = /^[a-zA-Z0-9_-]{1,128}$/;
  const apiScenarioKinds = {normal:'正常流程', boundary:'边界条件', negative:'异常情况', permission:'权限',
    state:'状态变化', consistency:'数据一致性', idempotency:'重复操作', recovery:'恢复'};
  const apiScenarioStates = {PASSED:'通过', FAILED:'失败', UNVERIFIED:'待核对', mapped:'已关联', unmapped:'待关联'};

  function renderApiScenarios(host, scenarios) {
    const first = item => ['FAILED','unmapped'].includes(item.status) ? 0 : item.status === 'UNVERIFIED' ? 1 : 2;
    for (const item of [...scenarios].sort((a,b) => first(a)-first(b))) {
      const detail = line(host, '', 'details');
      detail.dataset.apiScenario = item.status;
      detail.open = item.status === 'FAILED';
      const summary = line(detail, '', 'summary');
      line(summary, apiScenarioStates[item.status] || '待核对', 'span');
      summary.append(' ' + [apiScenarioKinds[item.kind], item.title].filter(Boolean).join(' · '));
      if (item.precondition) line(detail, '前提　' + item.precondition);
      if (Array.isArray(item.steps) && item.steps.length) {
        const steps = line(detail, '', 'ol');
        for (const step of item.steps) line(steps, step, 'li');
      }
      if (item.expected) line(detail, '预期　' + item.expected);
      const actual = item.assertion_actual;
      if (item.status === 'FAILED' && (typeof actual === 'boolean' ||
          (Number.isFinite(actual) && Math.abs(actual) < 1e9))) {
        line(detail, '实际　' + actual).className = 'wb-api-gap';
      }
      const refs = [item.source_ref && '材料 ' + item.source_ref, item.assertion_path && '检查字段 ' + item.assertion_path];
      if (refs.some(Boolean)) line(detail, refs.filter(Boolean).join(' · '), 'small');
    }
  }

  function commandJoint(result) {
    const api = result.joint_api || result.lifecycle_execution?.joint_api;
    const helper = window.WorkbenchCompanion;
    if (api?.api_execution_id && api.api_job_id !== result.id) return helper.checkedJoint(null);
    return helper.checkedJoint(api,result);
  }

  function renderApiDesign(parent, design, result) {
    if (!hasPermission('api.view')) return;
    const items = Array.isArray(design.items) ? design.items.filter(Boolean) : [];
    const gaps = Array.isArray(design.gaps) ? design.gaps.filter(Boolean) : [];
    if (!items.length && !gaps.length) return;
    const area = line(parent, '', 'section');
    area.dataset.apiDesign = '';
    const pilot = Object.hasOwn(design,'pilot_only') || gaps.some(g => typeof g === 'string' && g.startsWith('试点仅展示已核对的接口范围'));
    const missing = items.filter(row => row.status !== 'mapped');
    const mapped = items.filter(row => row.status === 'mapped').length;
    line(area, '接口场景设计 · 已关联 ' + mapped + ' · 待关联 ' + (items.length-mapped), 'strong');
    if (pilot) line(area, '只读试点，仅核对场景关联，不能用于签收或提单。', 'p').className = 'wb-api-gap';
    else {
      const joint = commandJoint(result);
      const measured = new Set();
      if (joint.api_job_id === result.id && joint.api_evidence_verified === true) {
        for (const row of joint.api_cases || []) for (const scenario of row.scenarios || [])
          if (['PASSED','FAILED'].includes(scenario.status)) measured.add(scenario.id);
      }
      const count = items.filter(row => row.status === 'mapped' && measured.has(row.id)).length;
      line(area, '关联接口用例不代表已执行。' + (count ? '本次有执行证据 ' + count + ' / ' + items.length + ' 个场景。' :
        joint.status === 'api_executing' ? '本次接口执行中。' : '未见本次正式执行证据，请核对本版联测记录。'));
    }
    if (missing.length) {
      const more = missing.length > 1 ? ' 等 ' + missing.length + ' 项，展开清单可逐项查看。' : '';
      line(area, '待关联 · ' + (missing[0].title || '场景名称待确认') + more, 'p').className = 'wb-api-gap';
    }
    for (const gap of gaps) line(area, '待补充　' + gap, 'p').className = 'wb-api-gap';
    if (items.length) {
      const details = line(area, '', 'details');
      line(details, '查看 ' + items.length + ' 个场景和材料依据', 'summary');
      renderApiScenarios(details, items);
      if (/^[a-f0-9]{64}$/.test(design.source_id)) {
        const scenarios = items.map(({id,title,source_ref,kind,precondition,steps,expected,baseline_id,assertion_path}) =>
          ({id,title,source_ref,kind,precondition,steps,expected,baseline_id:baseline_id||'',assertion_path:assertion_path||''}));
        const plan = {material_source_id:design.source_id, scenarios, ...(pilot ? {pilot_only:true} : {})};
        const download = line(area, '下载接口场景清单', 'a');
        download.href = 'data:application/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(plan, null, 2));
        download.download = '接口场景-' + design.source_id.slice(0,12) + '.json';
        if (mapped !== items.length) line(area, '清单保留材料编号。补齐用例和检查字段后再关联。', 'p');
      }
    }
  }

  function renderApiDefect(host, api, row) {
    const allowed = () => Boolean(currentAccessProfile) && hasPermission('api.view') && hasPermission('platform.notify');
    const failed = row.failed_scenario_ids;
    if (!allowed() || api.status !== 'api_failed' || api.api_evidence_verified !== true ||
        row.status !== 'FAILED' || row.defect_eligible !== true ||
        !Number.isSafeInteger(row.assertions_checked) || row.assertions_checked <= 0 ||
        !apiRunId.test(api.api_execution_id || '') || !/^[a-f0-9]{64}$/.test(api.api_job_id || '') ||
        !apiCaseId.test(row.execution_case_id || '') || (row.failure_category && row.failure_category !== 'product_assertion') ||
        !Array.isArray(failed) || !failed.length || !Array.isArray(row.scenarios) ||
        !failed.every(id => id && row.scenarios.some(s => s?.id === id && s.status === 'FAILED'))) return;
    const target = {id:api.api_job_id, api_execution_id:api.api_execution_id, execution_case_id:row.execution_case_id};
    const panel = line(host, '', 'div');
    panel.className = 'wb-api-defect';
    panel.setAttribute('aria-live', 'polite');
    function action(label, handler) {
      const button = line(panel, label, 'button');
      button.type = 'button';
      button.onclick = () => { if (button.isConnected && !button.disabled) handler(); };
      return button;
    }
    function reset(message) {
      panel.replaceChildren();
      if (message) line(panel, message);
      if (allowed()) action('预览飞书缺陷', () => request());
    }
    function showReceipt(reply) {
      const id = String(reply.issue_id);
      const url = typeof reply.issue_url === 'string' ? reply.issue_url : '';
      const safe = /^https:\/\/project\.feishu\.cn\/[\w-]+\/[\w-]+\/detail\/[1-9]\d*$/.test(url) && url.endsWith('/' + id);
      const issue = line(panel, '已关联飞书缺陷 #' + id, safe ? 'a' : 'strong');
      if (safe) {
        issue.href = url;
        issue.rel = 'noopener noreferrer';
        issue.target = '_blank';
      }
    }
    async function request(fingerprint, queryOnly = false) {
      if (!panel.isConnected || !allowed()) return;
      panel.replaceChildren();
      line(panel, queryOnly ? '正在核对回执…' : fingerprint ? '正在提交飞书缺陷…' : '正在核对失败证据…');
      const url = '/platform/requirement-design/command/api-defect-' + (queryOnly ? 'recheck' : fingerprint ? 'submit' : 'preview');
      try {
        const body = fingerprint ? {...target, fingerprint} : target;
        const reply = await apiRequest(url, {method:'POST', body, timeoutMs:30000});
        if (!panel.isConnected || !allowed()) return;
        panel.replaceChildren();
        if (reply.status === 'submitted' && /^[1-9]\d*$/.test(String(reply.issue_id))) {
          showReceipt(reply);
          return;
        }
        const valid = /^[a-f0-9]{64}$/.test(reply.fingerprint || '');
        if (reply.status === 'receipt_unknown' && valid) {
          line(panel, '提交结果待核对。仅查询原单，不会重复创建。');
          action('核对飞书回执', () => request(reply.fingerprint, true));
          return;
        }
        if (!fingerprint && reply.status === 'ready' && valid && reply.title && reply.description) {
          line(panel, '请核对要提交到飞书项目的缺陷', 'small');
          line(panel, reply.title, 'strong');
          line(panel, reply.description).className = 'wb-api-description';
          action('确认提交飞书缺陷', () => request(reply.fingerprint)).className = 'wb-api-confirm';
          action('取消', () => reset());
          return;
        }
        const messages = {configuration_required:'请先配置飞书缺陷项目和需求关联字段。',
          owner_unresolved:'请先确认本需求的开发负责人。', requirement_unresolved:'请先核对原飞书需求和所属项目。',
          rejected:'飞书未接受这次提单，请核对项目配置和权限。'};
        reset(messages[reply.status] || '暂时无法核对回执，请稍后重新预览。');
      } catch (error) {
        if (!panel.isConnected) return;
        if (error.status === 403) {
          panel.textContent = '当前账号无权提交这条缺陷。';
          return;
        }
        reset(error.status === 400 ? '失败证据或提单内容有变，请重新预览。' :
          '暂时无法确认结果，请稍后重新预览，先核对是否已提交。');
      }
    }
    reset();
  }

  function renderJoint(parent, receipt) {
    const area = line(parent, '', 'section');
    area.dataset.jointApi = '';
    if (!hasPermission('api.view')) {
      line(area, '当前账号可查看的执行信息有限。', 'p');
      return;
    }
    const api = window.WorkbenchCompanion.checkedJoint(receipt);
    const verified = api.api_evidence_verified === true;
    const state = ['api_passed','api_failed'].includes(api.status) && !verified ? 'api_coverage_blocked' : api.status;
    area.dataset.state = state;
    line(area, '接口回归 · ' + (jointLabels[state] || '待核验'), 'strong');
    if(api.same_order_unverified) line(area,'缺少同一账号和订单的执行凭据。保留接口原始结果，暂不能判断同单业务是否通过。','p');
    const help = {
      api_scope_unconfigured:'请为这条需求绑定本版已评审的 QA 接口用例。确实不涉及接口时，请登记原因。配置后原任务会自动复查。',
      api_coverage_blocked:'请核对接口范围、执行权限和本次用例的业务断言。正式回执核对通过后才能签收。',
      api_failed:api.api_cases?.some(row=>row.status==='FAILED' && row.defect_eligible===true && row.assertions_checked>0) ?
        '请查看失败的业务断言和对应请求。真机结果单独保留。' :
        '接口执行未通过，请先核对失败步骤和业务断言。尚不能确认是产品缺陷。',
      api_executing:'后台会继续读取本次执行，无需重复提交。',
      api_not_applicable:api.reason,
    };
    const reasons = {api_receipt_unverified:'本次接口记录与需求、安装包或执行环境尚未核对一致，请打开原任务核实。',
      api_scenarios_required:'请先把需求场景关联到本版接口用例，并补齐要检查的业务结果。',
      api_scenarios_mismatch:'需求材料或接口场景已变化，请核对最新材料和关联用例。',
      api_scope_unverified:'本版接口用例、环境或安装包尚未核实，请核对原任务的执行范围。',
      api_material_changed:'需求材料有更新，请核对最新材料与接口场景。',
      api_permission_denied:'当前账号缺少接口查看或执行权限，请联系管理员核对。',
      api_queue_retry:'本次执行已登记，正在重试投递。', api_read_unavailable:'接口服务暂时无法读取，正在重查本次执行。',
      api_evidence_changed:'已归档的接口证据发生变化，暂停签收。'};
    if (reasons[api.reason] || help[state]) line(area, reasons[api.reason] || help[state], 'p');
    const rows = Array.isArray(api.api_cases) ? api.api_cases.filter(Boolean) : [];
    const coverage = api.api_scenario_coverage;
    if (verified && coverage && ['total','passed','failed','unverified'].every(k =>
          Number.isSafeInteger(coverage[k]) && coverage[k] >= 0) &&
          coverage.total === coverage.passed + coverage.failed + coverage.unverified) {
      line(area, '场景 ' + coverage.total + ' 项 · 通过 ' + coverage.passed + ' · 失败 ' + coverage.failed +
        ' · 待核对 ' + coverage.unverified, 'strong');
    }
    if (rows.length) {
      const total = status => rows.filter(row => row.status === status).length;
      const other = rows.length - total('PASSED') - total('FAILED');
      line(area, '接口用例 ' + rows.length + ' 条 · 通过 ' + total('PASSED') + ' · 失败 ' + total('FAILED') +
        (other ? ' · 其他 ' + other : ''), 'span');
      const details = line(area, '', 'details');
      line(details, '查看接口用例和断言', 'summary');
      details.open = state === 'api_failed';
      const list = line(details, '', 'ul');
      list.className = 'wb-api-cases';
      for (const row of rows.sort((a,b) => Number(b.status === 'FAILED')-Number(a.status === 'FAILED'))) {
        const status = {PASSED:'通过',FAILED:'失败',BLOCKED:'受阻',SKIPPED:'跳过',CANCELLED:'取消',BROKEN:'异常'}[row.status];
        const checks = Number.isInteger(row.assertions_checked) ? ' · 已检查 ' + row.assertions_checked + ' 项断言' : '';
        const item = line(list, (row.name || row.path || '接口用例') + ' · ' + (status || '待核对') + checks, 'li');
        if (verified && Array.isArray(row.scenarios)) renderApiScenarios(item, row.scenarios.filter(Boolean));
        if (verified && row.status === 'FAILED' && apiRunId.test(api.api_execution_id || '') &&
            apiCaseId.test(row.execution_case_id || '')) {
          const link = line(item, '查看这条失败记录', 'a');
          link.href = '/api-test/#/runs?executionId=' + api.api_execution_id + '&executionCaseId=' + row.execution_case_id;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        }
        renderApiDefect(item, api, row);
      }
    }
    if (apiRunId.test(api.api_execution_id || '')) {
      line(area, '查看本次接口报告', 'a').href = '/api-test/#/runs?executionId=' + api.api_execution_id;
    }
  }

  function showScenarioMatrix(parent, report, joint) {
    if (!hasPermission('api.view')) return;
    const pane=line(parent,'','section');
    pane.className='wb-intel-panel wi-matrix';
    pane.setAttribute('aria-label','场景联测');
    line(pane,'场景联测','h4');
    const rows=report.scenario_matrix?.rows;
    if (!Array.isArray(rows) || !rows.length) {
      line(pane,'暂无可按场景核对的记录。请分别查看分端证据，不能仅凭相同标题合并成绩。');
      return;
    }
    const labels={passed:'通过',failed:'失败',blocked:'受阻',not_run:'未执行',not_applicable:'不适用',unverified:'待核对',
      preflight_blocked:'预检受阻',running:'执行中'};
    const table=line(pane,'','div');
    const head=line(table,'','div');
    for (const title of ['业务场景','Android','iOS','API']) line(head,title,'strong');
    for (const r of rows) {
      const row=line(table,'','div');
      line(row,r.title || r.id || '待核对场景','strong');
      for (const key of ['android','ios','api']) {
        const detail=r[key] || {};
        const cell=line(row,'','div');
        line(cell,qaTargets[key]||'API','small');
        const api=key==='api';
        const phase=!api && report.platforms.filter(p=>p.platform===key).flatMap(p=>[p.smoke,p.regression])
          .find(x=>x?.id===detail.batch_id && x?.archived===true && /^[a-f0-9]{64}$/.test(x?.report_revision||''));
        const match=api ? (joint.api_evidence_verified===true && apiRunId.test(detail.execution_id||'') &&
          detail.execution_id===joint.api_execution_id && apiCaseId.test(detail.execution_case_id||'') &&
          joint.api_cases?.some(x=>x.execution_case_id===detail.execution_case_id)) :
          (phase && /^uib_[a-f0-9]{32}$/.test(detail.batch_id||'') && apiCaseId.test(detail.attempt_id||''));
        const status=!match && ['passed','failed'].includes(detail.status)?'unverified':detail.status;
        const node=line(cell,labels[status]||'待核对',match?'a':'span');
        node.dataset.outcome=status;
        if(match && api) node.href='/api-test/#/runs?executionId='+detail.execution_id+'&executionCaseId='+detail.execution_case_id;
        if(match && !api) bindEvidence(node,detail.batch_id,phase.report_revision,detail.attempt_id);
      }
      line(row,'联测'+(labels[r.status]||'待核对')+(r.reason?' · '+r.reason:''),'small');
    }
  }

  function renderQaReport(host, result, save) {
    const report = result.qa_report;
    const area = line(host, '', 'section');
    area.className = 'workbench-qa-report';
    const labels = {passed: '通过', failed: '失败', preflight_blocked: '前置阻塞',
      not_run: '未执行', unverified: '证据待核对', running: '执行中',
      queued: '排队中', blocked: '阻塞', cancelled: '已取消', interrupted: '已中断'};
    const countLabels = {passed: '通过', failed: '失败', blocked: '阻塞', not_run: '未执行', incomplete: '未完成'};
    const formatTime = timestamp => new Date(Number(timestamp)).toLocaleString('zh-CN', {timeZone: 'Asia/Shanghai'});
    line(area, 'QA 验收报告', 'h3');
    if (result.title) line(area, result.title, 'p');
    const phases = report.platforms.flatMap(row => [row.smoke, row.regression]).filter(Boolean);
    const starts = phases.map(phase => phase.started_ms).filter(value => value > 0);
    const period = report.last_execution_at ? (starts.length ? '执行时段 ' + formatTime(Math.min(...starts)) + ' 至 ' :
      '最后执行结束 ') + formatTime(report.last_execution_at) + '（北京时间）' : '执行时段暂无记录';
    line(area, ['飞书计划版本 ' + report.planning_version_id, '目标环境 QA', period].join(' · '), 'p');
    const references = line(area, '', 'div');
    references.className = 'workbench-qa-references';
    if (/^https:\/\/project\.feishu\.cn\/[\w-]+\/story\/detail\/[1-9]\d*$/.test(report.requirement_url || '')) {
      line(references, '飞书需求', 'a').href = report.requirement_url;
    }
    if (/^http:\/\/qa-agiletc\.gongfudou\.com\/caseManager\/\d+\/\d+\/undefined\/0$/.test(report.case_url || '')) {
      line(references, 'AgileTC 用例', 'a').href = report.case_url;
    }
    const verdict = line(area, '', 'section');
    verdict.className = 'workbench-qa-verdict';
    const joint = window.WorkbenchCompanion.checkedJoint(report.joint_api,report);
    const scope = report.scope;
    const apiReady = !joint.same_order_unverified && scope?.status === 'confirmed' && (
      (scope.api === 'not_applicable' && joint.status === 'api_not_applicable') ||
      (scope.api === 'required' && joint.status === 'api_passed'));
    const accepted = report.accepted === true && report.automation_accepted !== false &&
      !report.build_version_conflict && !report.execution_source_conflict && apiReady;
    verdict.dataset.accepted = String(Boolean(accepted));
    line(verdict, '测试结论', 'h4');
    line(verdict, accepted ? '本批 QA 验收通过' : '本批 QA 验收尚未达标', 'strong');
    if (report.defect_statistics && Number.isInteger(report.defect_statistics.filed)) {
      line(verdict,'已登记缺陷 '+report.defect_statistics.filed+' 项 · 未提单 '+
        (report.defect_statistics.unfiled==null?'未统计':report.defect_statistics.unfiled+' 项'),'p');
    }
    if(joint.same_order_unverified) line(verdict,'同一账号和订单的凭据待核对。','p');
    if (report.scenario_matrix || report.joint_api) showScenarioMatrix(verdict,report,joint);
    if (report.joint_api) {
      if (!apiReady && ['api_passed','api_not_applicable'].includes(joint.status)) {
        line(verdict, hasPermission('api.view') ? '接口结果与本版测试范围尚未核对一致，请核对原任务。' : '测试范围待核对。', 'p');
      } else renderJoint(verdict,joint);
    } else if (hasPermission('api.view')) line(verdict,'未见本版接口联测记录或免测依据，暂不能据此签收。','p');
    if (report.scope && report.scope.status !== 'confirmed') line(verdict, report.scope.reason, 'p');
    if (report.execution_source_conflict) line(verdict, '原任务与发包记录不一致，请核对本轮测试包和执行批次。', 'p');
    if (report.build_version_conflict) line(verdict, '各端安装包版本不一致，请核对分端结果后再确认。', 'p');
    const findings = report.platforms.flatMap(row => [['smoke', '冒烟'], ['regression', '回归']].flatMap(([key, title]) => {
      const phase = row[key];
      if (!phase) return [(qaTargets[row.platform] || row.platform) + ' ' + title + ' 缺少执行记录'];
      if (phase.status === 'passed' && phase.archived !== false) return [];
      const outcome = phase.status === 'passed' ? '通过，证据待归档' : labels[phase.status] || '结果待核对';
      return [qaTargets[row.platform] + ' ' + title + ' ' + outcome];
    }));
    if (findings.length) line(verdict, findings.join('；'), 'p');
    line(verdict, result.feishu_finished_at ? '飞书回写已确认 · ' + formatTime(result.feishu_finished_at) :
      result.feishu_report_submitted ? '飞书回写待确认' : '本报告暂无飞书回写回执', 'p');
    const counted = phases.filter(phase => phase.case_counts);
    if (counted.length) {
      line(verdict, '分阶段用例记录', 'h5');
      const metrics = line(verdict, '', 'dl');
      metrics.className = 'workbench-qa-metrics';
      for (const [key, label] of Object.entries(countLabels)) {
        const metric = line(metrics, '', 'div');
        line(metric, label, 'dt');
        line(metric, String(counted.reduce((sum, phase) => sum + (phase.case_counts[key] || 0), 0)), 'dd');
      }
      if (counted.length !== phases.length) line(verdict, '仅汇总已取得用例级证据的阶段。', 'small');
    }

    line(area, '测试范围与分端结果', 'h4');
    const platforms = line(area, '', 'div');
    platforms.className = 'workbench-qa-platforms';
    for (const [key, title] of Object.entries(qaTargets)) {
      const found = report.platforms.find(row => row.platform === key);
      const manual = report.details?.coverage?.[key];
      if (!found && !manual) continue;
      const panel = line(platforms, '', 'article');
      line(panel, [title, found?.version, found?.build ? 'Build ' + found.build : ''].filter(Boolean).join(' · '), 'strong');
      if (manual) line(panel, qaManual[manual]);
      if (found?.source_conflict) line(panel, '本端发包记录待核对', 'small');
      if (found) {
        const devices = [...new Set([...(found.smoke?.devices || []), ...(found.regression?.devices || [])])];
        const context = [found.package, devices.join('、'), found.installed ? '安装已核对' : '安装回执待核对'].filter(Boolean);
        line(panel, context.join(' · '), 'small');
        const list = line(panel, '', 'ul');
        for (const [phase, name] of [['smoke', '冒烟'], ['regression', '回归']]) {
          const item = found[phase] || {status:'not_run'};
          const entry = line(list, [name, labels[item.status] || item.status,
            !item.case_counts && item.total ? '通过 ' + item.passed + '/' + item.total : ''].filter(Boolean).join(' · '), 'li');
          entry.dataset.phaseResult = item.status === 'passed' && item.archived === false ? 'unverified' : item.status;
          if (item.status === 'passed' && item.archived === false) line(entry, '报告待归档', 'small');
          if (item.case_counts) {
            const counts = Object.entries(countLabels).map(([field, label]) => label + ' ' + (item.case_counts[field] || 0));
            line(entry, counts.join(' · '), 'small');
          }
          if (item.executed_titles?.length) {
            const executed = (item.case_counts?.passed || 0) + (item.case_counts?.failed || 0);
            const extra = executed > item.executed_titles.length ? '等 ' + executed + ' 项' : '';
            line(entry, '已执行范围：' + item.executed_titles.join('；') + extra, 'small');
          }
          if (/^uib_[a-f0-9]{32}$/.test(item.id || '')) bindEvidence(line(entry, '查看执行证据', 'a'), item.id, item.report_revision);
        }
      }
    }
    if (!platforms.childElementCount) line(platforms, '暂无可核对的分端结果，请检查测试范围和执行记录。', 'p');
    if (report.details?.note) line(area, '人工补录：' + report.details.note, 'p');

    const concerns = report.platforms.flatMap(row => [['smoke', '冒烟'], ['regression', '回归']].flatMap(([key, name]) => {
      const phase = row[key];
      return (phase?.concerns || []).map(issue => ({...issue, platform: qaTargets[row.platform], name, batch: phase.id, revision: phase.report_revision}));
    }));
    if (concerns.length) {
      line(area, '失败与阻塞明细', 'h4');
      const list = line(area, '', 'ul');
      list.className = 'workbench-qa-concerns';
      for (const item of concerns) {
        const row = line(list, [item.platform, item.name, countLabels[item.status], item.title].filter(Boolean).join(' · '), 'li');
        if (item.reason) line(row, item.reason, 'small');
        if (/^uib_[a-f0-9]{32}$/.test(item.batch || '')) bindEvidence(line(row, '查看原始批次', 'a'), item.batch, item.revision, item.attempt_id);
      }
    }

    if (report.defect_statistics) {
      const stats = report.defect_statistics;
      line(area, '测试环境累计缺陷', 'h4');
      line(area, ['已记录 ' + stats.total + ' 个', '已提单 ' + stats.filed,
        stats.unfiled === null ? '未提单数量待补录' : '未提单 ' + stats.unfiled + '，其中复测通过 ' + stats.verified_fixed].join(' · '));
      const levels = line(area, '', 'dl');
      levels.className = 'workbench-qa-grades';
      for (const [key, title] of Object.entries({...qaGrades, unknown: '等级待确认'})) {
        const cell = line(levels, '', 'div');
        line(cell, title, 'dt');
        line(cell, String(stats[key]), 'dd');
      }
      if (report.recorded_issues?.length) {
        line(area, '飞书缺陷 ' + report.recorded_issues.map(issue => '#' + issue.id).join('、'));
      }
    }
    if (/^[a-f0-9]{64}$/.test(result.id || '')) {
      if(result.evidence_changed)line(area,'原报告已关联。构建、批次或报告内容有变化，当前未确认飞书节点，请重新核对。');
      line(area, '打开本次 QA 报告', 'a').href = '?workbench_view=home&report_focus=1&requirement_command=' + result.id;
    }
    if (result.details_revision && !result.feishu_report_submitted && report.details && [
      'qa_report_ready', 'qa_report_incomplete', 'qa_report_mapping_missing', 'qa_node_unverified',
      'qa_node_owner_unverified', 'qa_report_field_occupied',
    ].includes(result.status)) qaReportEditor(area, result, save);
  }

  function renderVersionExecution(area, execution, requirements) {
    const section = line(area, '', 'section');
    line(section, 'Android 与 iOS 实测结果', 'h4');
    line(section, execution.target
      ? '目标 App ' + execution.target + '。按需求统计同一构建的最近冒烟和回归，历史构建单列。'
      : '目标 App 版本号待核对。');
    const platforms = {android: 'Android', ios: 'iOS'};
    const phases = {smoke: '冒烟', regression: '回归'};
    const labels = {passed: '通过', failed: '失败', blocked: '阻塞', preflight_blocked: '预检阻塞',
      not_run: '未执行', incomplete: '未完成', missing: '缺证据', unverified: '批次待核验',
      not_applicable: '不适用', scope_unknown: '范围待确认', scope_conflict: '范围冲突',
      running: '执行中', queued: '排队中', cancelled: '已取消', interrupted: '已中断'};
    const countText = counts => ['passed', 'failed', 'blocked', 'not_run', 'incomplete']
      .map(key => labels[key] + ' ' + counts[key]).join(' · ');
    const summary = line(section, '', 'div');
    summary.className = 'workbench-qa-platforms workbench-version-execution';
    for (const [platform, label] of Object.entries(platforms)) {
      const card = line(summary, '', 'article');
      line(card, label, 'strong');
      const list = line(card, '', 'ul');
      for (const [key, phase] of Object.entries(phases)) {
        const result = execution.summary[platform][key];
        const row = line(list, phase + ' · ' + (result.verified ? result.verified + ' 项需求有批次'
          : result.unverified ? '批次待核验' : '暂无已核验批次'), 'li');
        if (result.failed_batches) line(row, '终态失败批次 ' + result.failed_batches, 'small').dataset.failedBatches = '';
        if (result.verified && result.case_counts) {
          const outcomes = Object.entries(result.case_counts).filter(([key, value]) => labels[key] && value > 0)
            .map(([key, value]) => labels[key] + ' ' + value);
          line(row, '用例最新尝试 · ' + (outcomes.join(' · ') || '暂无计数'), 'small');
        }
        if (result.missing || result.unverified) {
          const gaps = (result.missing ? '缺证据 ' + result.missing : '') +
            (result.missing && result.unverified ? ' · ' : '') +
            (result.unverified ? '批次待核验 ' + result.unverified : '');
          line(row, gaps, 'small').dataset.executionGap = '';
        }
        for (const state of ['not_applicable','scope_unknown','scope_conflict']) {
          if (result[state]) line(row, labels[state] + ' ' + result[state], 'small');
        }
        if (result.incomplete) line(row, '执行或归档待核对 ' + result.incomplete, 'small').dataset.executionGap = '';
      }
    }

    const apiNames = {accepted:'通过',failed:'失败',missing:'缺证据',unverified:'待核验',
      scope_unknown:'范围待确认',scope_conflict:'范围冲突',not_applicable:'不适用'};
    if (execution.api) {
      const api = line(section, '', 'p');
      api.dataset.jointApi = '';
      line(api, '接口回归 · 必测 ' + execution.api.required + ' 项需求', 'strong');
      line(api, Object.entries(apiNames).filter(([key]) => execution.api[key] || key === 'accepted')
        .map(([key,label]) => label + ' ' + (execution.api[key] || 0)).join(' · '), 'span');
    }
    // Keep release evidence separate from the personal assignments on the home page.
    const matrix = line(section, '', 'table');
    matrix.className = 'wb-coverage';
    matrix.setAttribute('aria-label', '需求分端批次终态');
    const header = line(line(matrix, '', 'thead'), '', 'tr');
    const columns = Object.entries(platforms).flatMap(([platform, label]) =>
      Object.entries(phases).map(([key, phase]) => ({platform, key, name: label + ' ' + phase})));
    for (const text of ['需求', ...columns.map(column => column.name), ...(execution.api ? ['接口回归'] : [])]) line(header, text, 'th').scope = 'col';
    const body = line(matrix, '', 'tbody');
    for (const req of requirements) {
      const row = line(body, '', 'tr');
      line(row, req.title, 'th').scope = 'row';
      for (const {platform, key, name} of columns) {
        const record = execution.coverage[req.id]?.[platform];
        const phase = record?.phases?.[key];
        const cell = line(row, '', 'td');
        line(cell, name, 'small').setAttribute('aria-hidden', 'true');
        const valid = /^uib_[a-f0-9]{32}$/.test(phase?.id || '');
        const text = (valid ? labels[phase.status] || '待结算' :
          phase?.reason === 'joint_api_failed' ? '接口失败，未启动' :
          ['not_applicable','scope_unknown','scope_conflict','missing'].includes(phase?.status) ? labels[phase.status] : '待核验') +
          (valid && (!phase.archived || !phase.settled) ? ' · 待核对' : '');
        const mark = line(cell, text, valid ? 'a' : 'span');
        mark.dataset.state = phase?.status || 'missing';
        if (valid) {
          bindEvidence(mark, phase.id, phase.report_revision);
          mark.setAttribute('aria-label', [req.title, name, '批次' + text, record.build && 'Build ' + record.build].filter(Boolean).join(' · '));
        }
      }
      if (execution.api) {
        const result = execution.coverage[req.id]?.api || {};
        const cell = line(row, '', 'td');
        line(cell, '接口回归', 'small').setAttribute('aria-hidden', 'true');
        const valid = hasPermission('api.view') && apiRunId.test(result.api_execution_id || '');
        const text = apiNames[result.status] || '待核验';
        const mark = line(cell, text, valid ? 'a' : 'span');
        mark.dataset.state = result.status === 'accepted' ? 'passed' : result.status;
        if (valid) {
          mark.href = '/api-test/#/runs?executionId=' + result.api_execution_id;
          mark.setAttribute('aria-label', req.title + ' · 接口回归 · ' + text);
        }
      }
    }
    const details = line(section, '', 'details');
    line(details, '按需求查看证据与缺口', 'summary');
    const evidenceList = line(details, '', 'ul');
    evidenceList.className = 'workbench-version-report-requirements';
    const showPhases = (host, records) => {
      const list = line(host, '', 'ul');
      for (const [key, result] of Object.entries(records)) {
        const status = result.reason === 'joint_api_failed' ? '接口失败，未启动' :
          (result.id ? '批次' : '') + (labels[result.status] || '待结算');
        const row = line(list, phases[key] + ' · ' + status, 'li');
        if (result.status === 'missing' || result.status === 'unverified') row.dataset.executionGap = '';
        if (/^uib_[a-f0-9]{32}$/.test(result.id || '')) {
          bindEvidence(line(row, '原始批次', 'a'), result.id, result.report_revision);
          if (result.case_counts) line(row, '用例最新尝试 · ' + countText(result.case_counts), 'small');
          if (!result.settled || !result.archived) line(row, '执行或归档待核对', 'small');
        }
      }
    };
    for (const req of requirements) {
      const row = line(evidenceList, '', 'li');
      line(row, req.title, 'strong');
      if (req.scope?.reason) line(row, req.scope.reason, 'small');
      if (execution.api) line(row, '接口回归 · ' + (apiNames[execution.coverage[req.id]?.api?.status] || '待核验'), 'small');
      const grid = line(row, '', 'div');
      grid.className = 'workbench-qa-platforms workbench-version-execution';
      for (const [platform, label] of Object.entries(platforms)) {
        const result = execution.coverage[req.id][platform];
        const card = line(grid, '', 'article');
        line(card, [label, result.version, result.build && 'Build ' + result.build].filter(Boolean).join(' · '), 'strong');
        showPhases(card, result.phases);
        for (const reference of result.references) {
          line(card, '历史参考 · ' + reference.version + (reference.build ? ' · Build ' + reference.build : ''), 'small');
          showPhases(card, reference.phases);
        }
      }
    }
  }

  function renderVersionReport(parent, report, preview, reportDocument) {
    const area = line(parent, '', 'section');
    area.className = 'workbench-qa-report';
    area.dataset.workbenchVersionReport = '';
    line(area, report.title + ' 版本测试报告', 'h3');
    if (Number.isFinite(report.checked_at)) {
      line(area, '统计日期 ' + new Date(report.checked_at).toLocaleDateString('zh-CN', {timeZone:'Asia/Shanghai'}));
    }
    const conclusion = report.conclusion;
    const verdict = line(area, '', 'section');
    verdict.dataset.versionReportConclusion = '';
    line(verdict, '测试结论', 'h4');
    const verdictLabel = line(verdict, conclusion.verdict, 'strong');
    verdictLabel.dataset.verdict = conclusion.verdict;
    line(verdict, '飞书进度 · ' + conclusion.title);
    line(verdict, conclusion.note);
    if (conclusion.progress) line(verdict, conclusion.progress + '。');

    const totals = line(verdict, '', 'dl');
    totals.className = 'workbench-version-report-totals';
    for (const [label, value] of [
      ['纳入需求', report.requirements.length],
      ['归档用例', report.case_count],
      ['跟版缺陷', report.defects.status === 'ready' ? report.defects.count : '待核对'],
    ]) {
      const metric = line(totals, '', 'div');
      line(metric, label, 'dt');
      line(metric, String(value), 'dd');
    }


    if (conclusion.pending.length) {
      const pending = line(area, '', 'section');
      pending.dataset.versionReportPending = '';
      line(pending, '待确认事项', 'h4');
      const list = line(pending, '', 'ul');
      for (const note of conclusion.pending) line(list, note, 'li');
    }

    if (report.execution) renderVersionExecution(area, report.execution, report.requirements);
    const scope = line(area, '', 'section');
    line(scope, '测试范围', 'h4');
    const requirementList = line(scope, '', 'ul');
    requirementList.className = 'workbench-version-report-requirements';
    for (const req of report.requirements) {
      const row = line(requirementList, '', 'li');
      const header = line(row, '', 'div');
      line(header, req.title, 'strong');
      const count = req.cases.count ? req.cases.count + ' 条归档用例'
        : (req.cases.status === 'missing' ? '用例待归档' : '用例数待核对');
      line(header, req.acceptance.stage + ' · ' + count, 'small');
      line(row, req.summary || '测试重点待补充。', 'p');
    }
    if (report.excluded_requirements?.length) {
      const note = line(scope, '', 'div');
      note.className = 'workbench-version-report-excluded';
      line(note, '不纳入本轮测试', 'strong');
      line(note, report.excluded_requirements.map(row => row.title).join('、'));
    }

    const defects = line(area, '', 'section');
    line(defects, '缺陷汇总', 'h4');
    if (report.defects.status === 'ready') {
      const states = Object.entries(report.defects.states || {}).map(([state, count]) => state + ' ' + count + ' 条');
      line(defects, ['飞书跟版缺陷共 ' + report.defects.count + ' 条', ...states].join('，') + '。');
      if (report.defects.items?.length) {
        const tableWrap = line(defects, '', 'div');
        tableWrap.className = 'workbench-version-report-defects';
        const table = line(tableWrap, '', 'table');
        table.className = 'workbench-version-report-table';
        const header = line(line(table, '', 'thead'), '', 'tr');
        for (const title of ['编号', '缺陷', '严重程度', '优先级', '状态']) line(header, title, 'th').scope = 'col';
        const body = line(table, '', 'tbody');
        for (const bug of report.defects.items) {
          const row = line(body, '', 'tr');
          for (const value of [bug.id, bug.title, bug.severity, bug.priority, bug.state]) line(row, value || '—', 'td');
          if (bug.state !== '已关闭') row.dataset.unclosed = '';
        }
      }
    } else {
      line(defects, '飞书缺陷统计待核对。');
    }

    if (!preview && reportDocument) {
      const download = line(area, '下载 Word 报告', 'button');
      download.className = 'wb-download';
      download.type = 'button';
      download.onclick = () => {
        const bytes = Uint8Array.from(atob(reportDocument.base64), code => code.charCodeAt(0));
        const mime = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
        const url = URL.createObjectURL(new Blob([bytes], {type:mime}));
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = reportDocument.filename;
        document.body.append(anchor);
        anchor.click();
        anchor.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
      };
    }
  }

  // Only mounted delivery panels need a one-off refresh on return. A global
  // handler that closes over a task would retain old forms after navigation.
  function refreshDeliveries() {
    if (document.hidden) return;
    for (const node of document.querySelectorAll('.workbench-command-links .wi-delivery')) {
      node.dispatchEvent(new Event('workbench:read-delivery'));
    }
  }
  for (const event of ['focus','online','pageshow']) window.addEventListener?.(event,refreshDeliveries);

  function attachCommand(panel, current, openTodos, workbench) {
    if (!hasPermission('platform.configure') || !hasPermission('ui.view') ||
        !(currentAccessProfile?.is_superuser || currentAccessProfile?.scope?.ui_apps === '*')) return;
    const form = line(panel, '', 'form');
    form.className = 'workbench-command-form';
    const heading = line(form, '', 'header');
    heading.className = 'workbench-command-heading';
    line(heading, '测试指令', 'h2');
    if (hasPermission('ui.view') && window.WorkbenchVersions) {
      const todo = line(heading, '看我的待办', 'button');
      todo.type = 'button';
      todo.onclick = openTodos;
    }
    const label = line(form, '', 'label');
    const input = line(label, '', 'input');
    input.maxLength = 1000;
    input.setAttribute('aria-label', '输入需求测试指令');
    input.required = true;
    input.placeholder = '输入需求名称、编号或飞书链接，先查找再选择';
    const examples = line(form, '', 'div');
    examples.className = 'workbench-command-examples';
    for (const [labelText, example] of [
      ['执行需求测试', '帮我测一下'],
      ['执行接口测试', '在 QA 只测接口，按 PRD 生成用例并执行：'],
      ['生成测试用例', '帮我生成这条需求的测试用例：'],
      ['查需求进展', '帮我查一下测试进度：'],
      ['生成 QA 报告', '请给以下需求生成 QA 报告：'],
      ['生成版本测试报告', '生成版本测试报告 '],
      ['指定包回归', '用 Android Build <构建号> 回归需求 '],
    ]) {
      const option = line(examples, labelText, 'button');
      option.type = 'button';
      option.onclick = () => {
        input.value = example;
        input.dispatchEvent(new Event('input'));
        input.placeholder = labelText === '生成版本测试报告'
          ? '例如：家用智小白3D 2.0.6，可加「，剔除 需求名称」' : '例如：帮我测一下多色线盒';
        input.focus();
      };
    }
    const actions = line(form, '', 'div');
    actions.className = 'workbench-command-actions';
    const find = line(actions, '查找需求并生成用例', 'button');
    find.type = 'button';
    const preview = line(actions, '预览计划', 'button');
    preview.type = 'button';
    const button = line(actions, '提交指令', 'button');
    button.type = 'submit';
    const output = line(form, '', 'p');
    output.setAttribute('role', 'status');
    output.className = 'workbench-command-status';
    form.append(examples);
    const noteToggle = line(examples, '＋ 测试说明', 'button');
    noteToggle.type = 'button';
    noteToggle.title = '需求默认在测试环境执行。如需线上，请在本次说明中明确指定。';
    noteToggle.setAttribute('aria-expanded','false');
    const brief = line(form,'','section');
    brief.hidden = true;
    brief.style.cssText = 'grid-column:1/-1;background:#f6fafb;border:1px solid #cfdfdf;border-radius:12px;padding:14px;min-width:0';
    const briefHead = line(brief, '', 'div');
    briefHead.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:8px';
    line(briefHead, '本次测试说明', 'strong');
    const clearNote = line(briefHead, '清空', 'button');
    clearNote.type = 'button';
    const envHelp = line(brief, '需求默认在测试环境执行。执行前会核对实际环境。如需线上，请在本次说明中单独写一行「使用线上环境测试」。', 'small');
    envHelp.style.cssText = 'display:block;margin-top:6px;color:#405b72;font-size:13px;line-height:1.6';
    line(envHelp, '线上测试仍需相应权限和执行条件。仅支持 QA 的飞书需求会暂停，不会改用 QA 代跑。', 'span').style.display = 'block';
    const note = line(brief, '', 'textarea');
    note.setAttribute('aria-label','本次测试说明');
    note.rows = 3;
    note.maxLength = 600;
    note.autocomplete = 'off';
    note.placeholder = '可填写测试账号、临时规则和希望核对的结果。例如「本次取消次数限制，每次打开首页都应显示弹窗」。';
    note.style.cssText = 'display:block;box-sizing:border-box;width:100%;margin:10px 0 6px;padding:10px 12px;line-height:1.6;border:1px solid #c2d5df;background:white;color:#18304d;border-radius:8px;font:inherit;resize:vertical';
    const counter = line(brief, '', 'small');
    counter.style.cssText = 'color:#526980;font-size:13px';
    function noteLabel() {
      const count = note.value.trim().length;
      noteToggle.textContent = brief.hidden ? (count ? '测试说明 · 已填写' : '＋ 测试说明') : '收起说明';
      noteToggle.setAttribute('aria-expanded',String(!brief.hidden));
      counter.textContent = 'AI 将说明整理到当前需求的测试计划。手机号会脱敏，请勿填写密码或验证码。 ' + count + ' / 600';
    }
    noteToggle.onclick = () => {
      brief.hidden = !brief.hidden;
      noteLabel();
      if (!brief.hidden) note.focus();
    };
    let noteCommand = '';
    function clearBrief() {
      noteCommand = '';
      note.value = '';
      brief.hidden = true;
      noteLabel();
    }
    function privateNote(value) {
      return /密码|口令|密钥|秘钥|令牌|验证码\s*[:=]?\s*\d|password|passcode|cookie|bearer\s|token\s*[:=]/i.test(value.normalize('NFKC'));
    }
    function maskedNote(value) {
      return value.normalize('NFKC').replace(/(^|[^\d])(?:\+?86[ -]?)?(1[3-9]\d)[ -]?\d{4}[ -]?(\d{4})(?!\d)/g,'$1$2****$3');
    }
    const environmentErrors = new Map([
      ['test_environment_unconfirmed','无法确认目标环境。请检查本次测试说明，只指定一个环境。'],
      ['test_environment_mismatch','执行条件与目标环境不匹配，已暂停。平台不会改用其他环境执行。'],
    ]);
    const environmentBlock = result => [result.status, result.lifecycle_status, result.reason]
      .map(key => environmentErrors.get(key)).find(Boolean);
    const noteErrors = new Map([
      ...environmentErrors,
      ['test_note_invalid','测试说明最多 600 字，请调整后再试。'],
      ['test_note_scope','说明适用于需求测试、接口测试、用例设计或指定包回归。'],
      ['test_note_private','请保留一个测试账号，并移除密码、验证码、链接和其他敏感信息。'],
      ['test_note_unverified','AI 未能核实测试说明，任务尚未下发。请分行填写前提和预期后再试。'],
      ['test_note_conflict','原任务已有其他条件，已保留原计划，未重复下发。'],
    ]);
    note.addEventListener('input', () => {
      noteCommand = note.value.trim() ? input.value.trim() : '';
      noteLabel();
      if (links.childElementCount || button.disabled || selectedDesign) {
        changeTask();
        output.textContent = '说明已变化，请重新预览或提交当前指令。';
      }
    });
    clearNote.onclick = () => { note.value = ''; note.dispatchEvent(new Event('input')); note.focus(); };
    noteLabel();
    const queueButton = line(examples, '等待和暂停任务', 'button');
    queueButton.type = 'button';
    queueButton.setAttribute('aria-expanded', 'false');
    const waiting = line(form, '', 'section');
    waiting.style.gridColumn = '1/-1';
    waiting.setAttribute('aria-label', '等待和暂停任务');
    waiting.hidden = true;
    queueButton.onclick = async () => {
      waiting.hidden = !waiting.hidden;
      queueButton.setAttribute('aria-expanded', String(!waiting.hidden));
      if (waiting.hidden) return;
      queueButton.disabled = true;
      waiting.textContent = '正在查看我的排队和等待任务…';
      try {
        const data = await apiRequest('/platform/requirement-design/command/waiting', {cache:'no-store',timeoutMs:12000});
        if (!current()) return;
        if (!Array.isArray(data.tasks)) throw new Error();
        waiting.replaceChildren();
        line(waiting, data.tasks.length ? '打开原任务可暂停或继续。真机已经接单时，请进入对应批次取消本次测试。' :
          '暂无可暂停或继续的任务。', 'p');
        for (const task of data.tasks) {
          if (!/^[a-f0-9]{64}$/.test(task.id)) continue;
          const row = line(waiting, '', 'div');
          row.className = 'workbench-version-links';
          const label = task.intent === 'run_tests' ? '冒烟' : '用例设计';
          line(row, label + ' · ' + task.title + ' #' + task.story, 'a').href =
            '?workbench_view=home&requirement_command=' + task.id;
          line(row, messages[task.status] || '等待处理', 'span');
        }
      } catch {
        waiting.textContent = '暂时无法读取队列，请重新打开。';
      } finally {
        queueButton.disabled = false;
      }
    };
    const messages = {
      not_handed_off: '开发未转测',
      prepare_and_run: '已到冒烟阶段',
      joint_api_finishing: '真机冒烟受阻，正在收集本次接口结果',
      joint_api_pending: '真机冒烟通过，正在等待接口回归',
      joint_api_blocked: '接口回归待核对，已暂停推进飞书节点',
      joint_api_failed: '接口回归失败，已暂停后续回归和签收',
      prepare_cases: '当前阶段可以设计及评审用例',
      prepare_api_tests: '已识别接口测试指令',
      api_generating: '千问正在按接口生成和校验用例',
      api_executing: '正在 QA 执行接口用例',
      api_passed: '接口用例全部通过',
      api_failed: '接口测试已完成，存在未通过用例',
      api_generation_failed: '接口用例生成未完成',
      api_coverage_blocked: '接口用例校验或需求覆盖未通过',
      api_material_changed: '需求材料或版本已变化，请重新提交',
      api_scope_unconfigured: '这条需求尚未配置可验证的 QA 接口范围',
      prepare_qa_report: '已识别 QA 报告指令',
      version_report_ready: '已汇总版本数据',
      version_report_not_found: '未找到可读的飞书版本，请核对名称、业务线或版本号',
      version_report_ambiguous: '匹配到多个版本，请选择本次测试的版本',
      version_report_scope_empty: '该版本尚未读到规划需求',
      version_report_exclusion_unresolved: '排除的需求未找到或有重名，请填写完整需求名称或编号',
      version_report_all_excluded: '本次指令排除了所有需求，请保留需要测试的需求',
      requirement_progress: '已读取需求测试进展',
      qa_report_ready: 'QA 报告已生成',
      qa_report_incomplete: 'QA 报告已生成，仍有未通过或未验证的项目',
      qa_report_mapping_missing: 'QA 报告已生成，等待配置飞书 QA 节点和报告字段',
      qa_version_unverified: '无法唯一确认需求的飞书计划版本',
      qa_platform_scope_missing: '未配置该需求的验收平台',
      qa_node_unverified: '无法确认对应 QA 节点的当前状态',
      qa_node_owner_unverified: '当前飞书身份不是 QA 节点负责人',
      qa_report_field_occupied: '飞书报告字段已有其他链接，请核对后再同步',
      qa_report_publish_pending: '正在归档 QA 报告',
      qa_report_link_pending: '报告已提交，等待回读飞书链接',
      qa_confirmation_pending: '等待回读飞书完成时间',
      qa_completed: 'QA 验证节点已完成，报告链接和完成时间均已回读',
      prepare_specified_build: '已识别指定构建，提交后核对转测包',
      specified_build_missing: '暂未查到这条需求当前材料的指定 QA 构建',
      specified_build_ambiguous: '构建号匹配多个平台，请在指令中写明 Android 或 iOS',
      specified_build_download_unverified: '无法核对指定包的蒲公英通知与下载回执',
      command_paused: '已暂停 · 保留原任务和进度',
      auto_smoke_preview: '已自动匹配冒烟范围 · 仅预览',
      test_account_unverified:'当前执行路径无法核验指定账号，已保留计划，未启动测试',
      confirm_smoke_replay: '飞书冒烟已完成 · 未查到对应的平台冒烟批次',
      auto_smoke_blocked: '冒烟预检受阻 · 未下发真机',
      auto_smoke_unverified: '未能核实冒烟记录或执行条件，请稍后重新查询',
      auto_smoke_exists: '已找到平台冒烟批次，本次未重复下发',
      auto_smoke_submitted: '已提交冒烟，请打开批次查看实际结果',
      specified_build_scope_changed: '该构建已有不同的材料或设备绑定，执行已暂停',
      specified_build_inbox_required: '该需求尚未接入 QA 构建回执',
      case_review_blocked: '用例已同步，评审条件待核对',
      case_review_node_unverified: '没有找到唯一的测试用例评审节点',
      case_review_owner_unverified: '等待评审节点负责人确认',
      case_review_waiting: '用例设计已完成，等待评审节点开启',
      defect_retest_binding_missing: '缺少原缺陷与失败用例的可核对绑定',
      defect_reproduction_not_verified: '本轮尚未验证原失败断言通过',
      defect_retest_evidence_pending: '等待原断言的复测报告和证据归档',
      defect_scope_unverified: '缺陷未通过需求、空间或 QA 环境核对',
      defect_close_mapping_required: '复测证据已归档，缺少飞书关单流转配置',
      defect_waiting_for_resolution: '复测证据已归档，等待缺陷进入可关闭状态',
      defect_evidence_writeback_pending: '等待原缺陷的复测证据回写回执',
      defect_close_unverified: '等待回读原缺陷的关闭状态',
      defect_closed: '原缺陷已关闭，已核对飞书状态',

      stage_unverified: '未能确认飞书流程阶段',
      stage_ineligible: '当前阶段不支持该指令',
      project_not_configured: '当前账号尚未配置飞书需求连接',
      ambiguous_requirement: '匹配到多个需求，请输入更完整的需求名',
      requirement_not_found: '未在已配置的飞书需求范围内找到匹配项',
      queued: '任务已提交',
      smoke_already_completed: '飞书冒烟节点已结束，平台执行情况待核对',
      design_running: '正在生成用例',
      design_busy: '等待生成资源',
      draft_writeback_pending: 'PRD 初稿已同步，等待回写核对',
      draft_writeback_unverified: '等待核对飞书用例链接',
      draft_restore_unverified: '等待核对飞书链接恢复',
      draft_writeback_conflict: '用例同步暂停，等待核对',
      awaiting_figma: 'PRD 初稿已保留，等待正式 Figma 画板',
      awaiting_design_confirmation: '需求文档已读，待确认是否先按文档生成',
      design_confirmation_required: '请先在该需求的用例设计任务中确认材料范围，再执行测试。',
      prd_only_design_synced: '已按需求文档生成并同步用例，视觉验证待补',
      prd_writeback_pending: '已同步按需求文档生成的用例，正在核对飞书链接',
      prd_design_coverage_pending: '用例有覆盖缺口，等待复核',
      prd_design_rechecking: '已保存复核，正在重新核对用例覆盖',
      design_inputs_changed: '需求文档、设计稿或飞书节点已变更，正在重新核对',
      figma_design_synced: '已用正式 Figma 更新用例集',
      agiletc_design_persist_pending: '用例已生成，正在等待 AgileTC 保存确认',
      design_node_pending: '用例已同步，正在核对飞书测试用例设计节点',
      description_changed: '飞书需求描述已变化，请重新核对生成依据',
      design_case_link_changed: '飞书用例链接已变更，请核对同步记录',
      figma_writeback_pending: '正式用例已同步，等待核对飞书链接',
      awaiting_qa_build: '用例已同步，等待匹配的 QA 包',
      smoke_pending: '冒烟执行中',
      smoke_preflight_blocked: '冒烟执行前置条件未满足',
      smoke_blocked: '冒烟未通过，查看报告和缺陷调查',
      remaining_pending: '冒烟通过，回归执行中',
      regression_unverified: '缺少独立的回归证据，请核对执行批次',
      regression_failed: '回归出现失败，查看报告和缺陷调查',
      completed: '任务已完成',
      command_workflow_unconfigured: '工作台尚未配置飞书回写和 AgileTC 同步',
      command_story_policy_unconfigured: '此需求尚未配置回写和同步范围',
      command_title_outside_execution_scope: '已找到需求，但标题未匹配自动执行规则。请核对项目执行范围，未启动测试。',
      feishu_command_mapping_unconfigured: '此需求尚未配置飞书节点与字段',
      command_blocked: '任务暂时受阻',
      case_sync_target_missing: '尚未匹配到唯一的用例目录，请核对飞书应用和规划版本',
      prd_only_design_ready: '用例草稿已就绪，待确认同步',
      prd_only_sync_queued: '已确认无设计稿，等待同步',
      prd_sync_waiting_node: '已确认无设计稿，飞书设计节点开始后继续',
      agiletc_creation_pending: '等待确认 AgileTC 用例集的创建结果',
      agiletc_binding_ambiguous: '找到多个 AgileTC 用例集，请核对需求关联',
      agiletc_scope_mismatch: 'AgileTC 用例集与当前需求或目录不匹配',
      schedule_unverified: '飞书排期已提交，正在核对回读',
      design_waiting_node: '用例已生成，等待飞书设计节点开始',
      awaiting_materials: '等待材料，补齐后自动继续',
      feishu_unavailable: '飞书需求服务暂不可用',
      stage_changed: '飞书阶段已变化，请重新核对需求',
      design_changed_since_build: '需求材料已更新，等待对应构建',
      qa_build_scope_mismatch: '转测包与当前材料或执行平台不匹配',
    };
    const query = new URLSearchParams(location.search);
    const linkedStory = location.hash.startsWith('#qa-story=');
    const versionReport = !linkedStory && query.get('version_report');
    let focusSharedReport = query.get('report_focus') === '1' || Boolean(versionReport);
    let generation = 0;
    const links = line(form, '', 'div');
    links.className = 'workbench-command-links';
    const reportToggle = line(heading, '查看当前报告', 'button');
    reportToggle.type = 'button';
    reportToggle.hidden = true;
    reportToggle.className = 'wb-report-toggle';
    function setReading(open) {
      const page = panel.closest('.ui-practice-page');
      if (!page) return;
      page.dataset.reportView = open ? 'open' : 'closed';
      reportToggle.setAttribute('aria-expanded', String(open));
      reportToggle.textContent = open ? '返回概览' : '查看当前报告';
    }
    function resetReading() {
      reportToggle.hidden = true;
      const page = panel.closest('.ui-practice-page');
      if (page) delete page.dataset.reportView;
    }
    reportToggle.onclick = () => {
      const page = panel.closest('.ui-practice-page');
      if (!page) return;
      const open = page.dataset.reportView !== 'open';
      setReading(open);
      page.scrollTop = 0;
      if (!open) page.dispatchEvent(new Event('workbench:overview'));
    };
    const smokeLabels = {queued:'排队中',running:'执行中',blocked:'等待执行条件',preflight_blocked:'预检受阻 · 业务未执行',settling:'正在核对执行结果',
      cancelling:'正在停止',passed:'通过',failed:'未通过',cancelled:'已取消',interrupted:'已中断',
      timeout:'超时',skipped:'未执行',unknown:'结果暂时无法核对'};
    const coverageKey = result => {
      if (result.status === 'prd_design_coverage_pending') return JSON.stringify([result.id,
        result.pause_control?.action, result.design?.design_id, result.design_experience, result.design_gap_revision, result.can_check_saved_gaps, result.coverage_review_findings, result.review_gaps, result.coverage_review, result.design_sync_coverage]);
      // A worker heartbeat must not discard unsaved notes or frame selections.
      if (result.status === 'awaiting_materials' || result.status === 'awaiting_design_confirmation' || window.WorkbenchCompanion.designFailure(result)) {
        const {updated_at, design_events, design_progress, pause_control, ...snapshot} = result;
        return JSON.stringify([snapshot,pause_control?.action]);
      }
    };
    let coverageRenderKey, focusApiDesign = location.hash === '#api-design';
    function timeline(result, saved) {
      const previous = links.querySelector('[data-timeline]');
      if (!Array.isArray(result.design_events) || !result.design_events.length) {
        previous?.remove();
        return;
      }
      const pane = previous || line(links,'','section');
      let list = pane.querySelector('.wi-events');
      if (!list) {
        pane.dataset.timeline = result.id;
        pane.className = 'wb-intel-panel';
        pane.setAttribute('aria-label','任务进度');
        const head = line(pane,'','div');
        head.className = 'wi-head';
        line(head,'任务进度','h3');
        const latest = line(head,'查看最新进度','button');
        latest.type = 'button';
        list = line(pane,'','ol');
        list.className = 'wi-events';
        list.tabIndex = 0;
        latest.onclick = () => { list.scrollTop = list.scrollHeight; };
      }
      pane.dataset.stage = result.design_events.at(-1).stage;
      const top = saved ?? (previous ? list.scrollTop : null);
      const rows = new Map(Array.from(list.children, el => [el.dataset.seq,el]));
      for (const [index,event] of result.design_events.entries()) {
          const key = String(event.seq ?? index);
          const step = rows.get(key) || line(list,'','li');
          rows.delete(key);
          step.dataset.seq = key;
          const stamp=new Date(event.updated*1000);
          const label=window.WorkbenchCompanion.deliveryNotice({status:event.stage,reason:event.reason}) || window.WorkbenchCompanion.designStages[event.stage]?.replace(/^正在/,'')||
            ({queued:'已进入队列',completed:'处理完成',design_failed:'生成受阻',prd_design_coverage_pending:'等待核对用例',
              awaiting_design_confirmation:'等待核对材料',qa_completed:'QA 已完成'})[event.stage]||messages[event.stage]||'任务处理';
          const name = step.querySelector('strong') || line(step,'','strong');
          if (name.textContent !== label) name.textContent = label;
          const date=Number.isFinite(+stamp)?stamp.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'';
          const text = [date,event.attempt>0 && '第 '+event.attempt+' 轮',Number.isInteger(event.completed) && event.total>0 && '关联 '+event.completed+' / '+event.total,event.calls>0 && '本轮请求 '+event.calls+' 次'].filter(Boolean).join(' · ');
          const info = step.querySelector('small') || line(step,'','small');
          if (info.textContent !== text) info.textContent = text;
      }
      rows.forEach(el => el.remove());
      if (top === null) list.scrollTop = list.scrollHeight;
      else if (list.scrollTop !== top) list.scrollTop = top;
    }
    function auditIndex(result) {
      const run=result.design.design_id;
      const ctl=line(links,'查看逐条审核依据','button');
      ctl.type='button';
      const card=line(links,'','section');
      card.hidden=true;
      ctl.onclick=async()=>{
        if (ctl.disabled || !current()) return;
        if (card.childElementCount) {card.hidden=!card.hidden;return;}
        const active=generation;
        ctl.disabled=true;
        try {
          const data=await apiRequest('/platform/requirement-design/audit-index?id='+result.id+'&run='+run);
          if (!current() || active!==generation || !ctl.isConnected) return;
          if (data.id!==result.id || data.run!==run || !Array.isArray(data.items)) throw new Error();
          card.className='wb-intel-panel';card.hidden=false;card.replaceChildren();
          line(card,'规则与关联用例 · '+data.items.length+' 项','h3');
          if (!data.items.length) {line(card,'此稿没有逐条审核索引，请查看原稿。');return;}
          const names={incomplete:'复核未完成',boundary:'边界待补',api:'接口依据待补',disputed:'仍有异议',uncovered:'未关联'};
          const filter=line(card,'只看有待核对项','button');
          filter.type='button';
          let gaps=false;
          const rows=line(card,'','div');
          rows.className='wi-evidence';
          function show(){
            rows.replaceChildren();
            for(const r of data.items) {
              if(gaps&&!r.objections.length)continue;
              const note=r.objections.map(x=>names[x]||'需复核').join('、')||'已关联';
              line(rows,[r.rule,r.locations.join('、')||r.source,r.cases.join('、')||'无可核用例',note].join(' · '),'div')
                .className='wi-note '+(r.objections.length?'wi-amber':'wi-blue');
            }
            if(!rows.childElementCount)line(rows,'此索引中没有待核对项，请以完整审核结论为准。');
          }
          filter.onclick=()=>{gaps=!gaps;filter.textContent=gaps?'显示全部':'只看有待核对项';show();};
          show();
        } catch (_) {card.replaceChildren();card.hidden=false;card.textContent='审核依据读取失败，请刷新原任务后重试。';}
        finally {ctl.disabled=false;}
      };
    }
    function showExperience({confirmed, suggestions, conflicts} = {}) {
      const rows = values => Array.isArray(values) ? values.filter(x=>x && typeof x === 'object') : [];
      const accepted = rows(confirmed), advice = rows(suggestions), different = rows(conflicts);
      if (!accepted.length && !advice.length && !different.length) return;
      const pane = line(links,'','section');
      pane.className = 'wb-intel-panel';
      pane.setAttribute('aria-label','测试经验');
      line(pane,'测试经验','h3');
      for (const x of accepted) {
        line(pane,'本版已确认 · ' + x.source + '\n' + x.text,'div').className='wi-note wi-blue';
      }
      for (const x of different) {
        line(pane,'历史与本版有差异，请以本版为准\n本版 · ' + x.source + '　' + x.text +
          '\n历史 · ' + x.historical_source + '　' + x.historical_text,'div').className='wi-note wi-amber';
      }
      if (!advice.length) return;
      const group = line(pane,'','details');
      line(group,'历史建议 · ' + advice.length + ' 条，仅提醒补测，不计入覆盖','summary');
      for (const x of advice) {
        const entry = line(group,'','article');
        line(entry,x.title || '历史记录','strong');
        line(entry,[x.story_id && '需求 #' + x.story_id, x.version_id && '版本 #' + x.version_id, x.applicability].filter(Boolean).join(' · '),'small');
        line(entry,x.summary || '请查看原记录');
        const report = /^\/task-manager\.html\?ui_batch=uib_[a-f0-9]{32}&ui_attempt=[a-zA-Z0-9_-]{1,128}&report_revision=[a-f0-9]{64}$/.test(x.source_url);
        if (report || window.WorkbenchCompanion.validCaseUrl(x.source_url)) {
          const link = line(entry,report?'查看原复测报告':'查看历史用例集','a');
          link.href = x.source_url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        }
      }
    }
    function renderRuleComparison(parent, rows) {
      const pane = line(parent, '', 'section');
      pane.className = 'wb-intel-panel';
      pane.setAttribute('aria-label','用例核对');
      line(pane, '用例核对 · ' + rows.length + ' 项需要处理', 'h3');
      for (const item of rows) {
        const group = line(pane, '', 'article');
        const match = /^(cases|manual_cases)\[(\d+)\]$/.exec(item.location || '');
        const where = match ? (match[1] === 'cases' ? '用例 ' : '人工用例 ') + (Number(match[2]) + 1) : '';
        const conflict = item.verdict === 'conflict';
        line(group, [where, conflict ? '与已确认规则冲突' : item.verdict === 'insufficient' ? '依据不足' : '需要确认'].filter(Boolean).join(' · '), 'strong');
        const box = (tone, title, text) => {
          if (!text) return;
          const box = line(group, '', 'div');
          box.className = 'wi-note wi-' + tone;
          line(box, title, 'strong');
          line(box, text, 'p');
        };
        box('blue','已确认的业务规则',item.subject);
        box(conflict ? 'red':'amber','原草稿',item.sentence);
        box(conflict ? 'red':'amber','核对结果',item.reason);
        box('green','建议核对',item.suggestion || (conflict ?
          '按已确认的规则修订相关用例，再核对操作和预期结果。' : '检查是否遗漏了条件或预期。不能凭这条记录确认覆盖。'));
      }
    }
    function addReviewGaps(parent, gaps) {
      if (!Array.isArray(gaps) || !gaps.length) return;
      const confirmed = gaps.filter(gap=>gap?.code === 'confirmed_rule_conflict');
      if (confirmed.length) {
        renderRuleComparison(parent, confirmed);
        gaps = gaps.filter(gap=>gap?.code !== 'confirmed_rule_conflict');
        if (!gaps.length) return;
      }
      const labels = {scope_uncovered:'场景未覆盖', source_unused:'材料未引用', point_uncovered:'测试点未关联用例',
        expectations_unresolved:'预期待确认', case_not_automated:'缺少可执行方案', script_not_ready:'脚本尚未通过校验',
        platform_not_ready:'该端没有可执行脚本', design_incomplete:'当前设计资料不足'};
      const list = line(parent, '', 'ul');
      for (const gap of gaps) {
        const label = Object.hasOwn(labels, gap?.code) ? labels[gap.code] : '待复核';
        line(list, [label, gap?.source, gap?.subject, gap?.point, gap?.case, gap?.platform]
          .filter(Boolean).join(' · '), 'li');
      }
    }
    function showDesignCoverage(result) {
      const coverage = result.design_sync_coverage;
      if (!coverage) return;
      const origins = {
        platform: '平台自动生成用例并校验',
        revision: '提交修订稿后由平台校验',
        documented: '外部逐项复核后由平台校验证据',
      };
      const {covered, total, threshold, met, eligible, origin, missing} = coverage;
      if (!Number.isSafeInteger(total) || total <= 0 || !Number.isSafeInteger(covered) || covered < 0 ||
          covered > total || threshold !== 95 || met !== (covered * 100 >= total * threshold) ||
          typeof eligible !== 'boolean' || (eligible && !met) || typeof origin !== 'string' || !Object.hasOwn(origins, origin) ||
          !Array.isArray(missing) || missing.length !== total - covered || new Set(missing).size !== missing.length ||
          missing.some(id => typeof id !== 'string' || !id.trim())) return;
      const percent = covered * 100 / total;
      const rounded = Number(percent.toFixed(2));
      // Do not round a shortfall up to the sync threshold or to full coverage.
      const display = (!met && rounded >= threshold) || (covered < total && rounded === 100) ? percent : rounded;
      const box = line(links, '', 'section');
      box.dataset.designSyncCoverage = '';
      line(box, '用例规则覆盖率 ' + display + '%（' + covered + '/' + total + '）', 'strong');
      line(box, '校验来源 · ' + origins[origin]);
      let status = (met ? '已达到 ' : '未达到 ') + threshold + '% 覆盖要求';
      if (['prd_design_coverage_pending', 'prd_only_design_ready'].includes(result.status)) {
        if (result.review_gaps?.some(g => g?.code === 'confirmed_rule_conflict')) status += '，请先处理业务规则问题';else if (result.design_gap_revision) status += '，你可以核对并接受剩余缺口，仅同步设计';
        else if (eligible) status += '，具备同步资格';
        else if (!met) status += '，还需覆盖 ' + (Math.ceil(total * threshold / 100) - covered) + ' 条规则';
        else if (result.status === 'prd_design_coverage_pending') status += '，其他同步条件待核对';
      }
      line(box, status + '。');
      if (!missing.length) return;
      const label = '待补规则 ' + missing.length + ' 条';
      if (missing.length <= 8) {
        line(box, label + ' · ' + missing.join('、'));
      } else {
        const list = line(box, '', 'details');
        line(list, label, 'summary');
        line(list, missing.join('、'));
      }
    }
    function refreshReason(reason, scopeReason) {
      if (reason === 'version_design_scope_changed') return window.WorkbenchCompanion.scopeReason(scopeReason);
      if (reason === 'command_project_scope_unconfigured') return window.WorkbenchCompanion.scopeReason('design_scope_unverified');
      if (reason === 'invalid_item' || reason === 'design_failed') return '用例内容未能通过检查，请核对生成结果';
      if (typeof reason === 'string' && /^(figma_|prd_document_|acceptance_|requirement_description_)/.test(reason)) {
        const source = reason.startsWith('figma_') ? 'figma' : 'prd';
        return window.WorkbenchVersions?.describeMaterial({source, status:'blocked', reason}) || '材料读取受阻';
      }
      return '请核对材料和读取权限，稍后再试';
    }
    function designQueued(reply, id) {
      return reply?.id === id && reply.status === 'queued' && reply.design_only_recovery === true &&
        !reply.full_lifecycle && !reply.review_requested && !reply.joint_required;
    }
    function offerDesignRecovery(area, control, info, request, checkedAt) {
      const box = line(area, '', 'div');
      box.className = 'wb-design-recovery';
      const eligible = () => current() && checkedAt === generation && box.isConnected && !control.disabled;
      const action = label => {
        const btn = line(box, label, 'button');
        btn.type = 'button';
        return btn;
      };
      const choose = () => {
        box.replaceChildren();
        const resume = action('只继续用例设计');
        resume.onclick = () => {
          if (!eligible() || !resume.isConnected) return;
          box.replaceChildren();
          const story = /^[1-9][0-9]{0,19}$/.test(info.story || '') ? '需求 ' + info.story + ' · ' : '';
          line(box, story + '本次版本 ' + request.version + ' · 只续办原任务的测试用例设计', 'strong');
          if (info.recovery.prior_full_lifecycle) {
            line(box, '确认后将取消原任务的自动评审和测试安排，保留历史记录。').className = 'wb-design-blocked';
          }
          line(box, '用例核对通过后，平台将同步用例并完成飞书设计节点。本次不推进评审，不启动测试。');
          if (request.versions.length > 1) line(box, '不修改其他版本的任务记录。飞书设计节点由这条需求的各版本共用。');
          let notes, warning;
          if (request.prd_revision) {
            const label = line(box, '补充验收口径（可选）', 'label');
            label.className = 'wb-design-notes';
            notes = line(label, '', 'textarea');
            notes.rows = 4;
            notes.value = request.confirmed_notes.join('\n');
            notes.placeholder = '只填已经确认的规则，每行一条';
            line(box, '每条最多 880 字，原文和补充口径合计最多 100 段。只用于本次用例设计，不修改飞书需求原文。');
            warning = line(box, '');
            warning.setAttribute('role','alert');
            notes.oninput = () => { warning.textContent = ''; };
          }
          const cancel = action('取消');
          cancel.onclick = () => { if (eligible()) choose().focus(); };
          const approve = action('确认只继续用例设计');
          approve.className = 'wb-confirm-recovery';
          approve.onclick = async () => {
            if (!eligible() || !approve.isConnected || approve.disabled) return;
            let body = request;
            if (notes) {
              const parsed = window.WorkbenchCompanion.designNotes(notes.value,info.recovery.prd_clause_count);
              if (parsed.error || (!parsed.notes.length && request.confirmed_notes.length)) {
                warning.textContent = parsed.error || '已有确认的验收口径，请核对或更新内容，不能全部清空。';
                notes.focus();
                return;
              }
              body = {...request,confirmed_notes:parsed.notes};
              notes.disabled = true;
            }
            const active = ++generation;
            control.disabled = cancel.disabled = approve.disabled = true;
            approve.textContent = '正在核对并提交…';
            try {
              const reply = await apiRequest('/platform/requirement-design/command/resume-design-only', {
                method:'POST', body, timeoutMs:28000,
              });
              if (!current() || generation !== active || !box.isConnected) return;
              if (!designQueued(reply,request.id)) throw new Error();
              render(reply);
              window.setTimeout(() => poll(request.id, active), 1200);
            } catch (_) {
              if (!current() || generation !== active || !box.isConnected) return;
              control.disabled = false;
              area.textContent = '未能确认提交结果，请重新核对飞书状态和原任务进度。';
            }
          };
          cancel.focus();
        };
        return resume;
      };
      choose();
    }
    function offerReportCorrection(area, control, receipt, active) {
      const {id} = receipt;
      const box = line(area, '', 'div');
      const live = () => current() && active === generation && box.isConnected;
      const submit = (action, body) => apiRequest('/platform/requirement-design/command/report-correction-' + action,
        {method:'POST', body, timeoutMs:60000});
      const preview = line(box, '核对已归档的替换报告', 'button');
      preview.type = 'button';
      const fail = data => {
        const messages = {
          report_not_found:'该需求还没有可替换的报告。',
          qa_report_field_missing:'未找到对应的报告字段。',
          qa_report_field_ambiguous:'存在多个报告字段，需要确认正确位置。',
          qa_report_link_missing:'报告字段为空，未替换。',
          qa_node_owner_unverified:'未核实当前账号是 QA 负责人。',
          qa_report_case_link_conflict:'当前内容是用例链接，请先核对字段。',
        };
        box.textContent = messages[data?.reason] || '未能核实报告链接，请重新核对原任务和飞书状态。';
        if (data?.reason) line(box, '核对结果 · ' + data.reason);
        for (const item of data?.available_fields || []) line(box, item.name + ' · ' + item.type);
      };
      preview.onclick = async () => {
        if (!live() || control.disabled || preview.disabled || !hasPermission('ui.execute')) return;
        control.disabled = preview.disabled = true;
        try {
          const plan = await submit('preview',{id});
          if (!live()) return;
          if (plan.id !== id || plan.status !== 'ready' || !/^[a-f0-9]{64}$/.test(plan.confirmation || '') ||
              !/^https:\/\/qa-workbench\.gongfudou\.com\/task-manager\.html\?workbench_view=home&qa_evidence_report=[a-f0-9]{64}$/.test(plan.report_url || '')) return fail(plan);
          box.replaceChildren();
          line(box, plan.title + ' · ' + plan.field_name + ' · 已有链接 ' + plan.old_origin);
          const link = line(box, '打开替换报告，核对实测范围与缺口', 'a');
          link.href = plan.report_url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          const apply = line(box,'仅替换报告链接，保留节点状态','button');
          apply.type = 'button';
          apply.onclick = async () => {
            if (!live() || apply.disabled || control.disabled || !hasPermission('ui.execute')) return;
            apply.disabled = control.disabled = true;
            try {
              const reply = await submit('apply',{id,confirmation:plan.confirmation});
              if (!live()) return;
              if (reply.id !== id || reply.status !== 'corrected' || reply.report_url !== plan.report_url) return fail(reply);
              box.replaceChildren();
              line(box, '飞书报告链接已回读确认，节点状态未变。');
              line(box, '查看报告','a').href = reply.report_url;
            } catch (_) { if (live()) fail(); }
            finally { if (live()) control.disabled = false; }
          };
        } catch (_) { if (live()) fail(); }
        finally { if (live()) control.disabled = false; }
      };
    }
    function offerCompletedDesign(area, control, receipt, checkedAt) {
      const {id} = receipt;
      const box = line(area, '', 'div');
      box.className = 'wb-design-recovery';
      const visible = () => current() && checkedAt === generation && box.isConnected;
      const request = (action, body) => apiRequest('/platform/requirement-design/command/completed-design-' + action,
        {method:'POST',body,timeoutMs:60000});
      const blocked = result => {
        const reasons = {
          design_inputs_changed:'需求材料或飞书节点已变更，请重新核对后生成用例。',
          design_scope_unverified:'请重新核对需求、规划版本和设计负责人。',
          design_not_ready:'暂无可交付的用例，请先生成草稿并核对覆盖情况。',
          design_busy:'用例仍在处理中，请稍后重新核对。',
          prd_design_coverage_pending:'仍有测试场景待复核，请先检查覆盖情况。',
          agiletc_binding_ambiguous:'找到多个 AgileTC 用例集，请先核对需求关联。',
          agiletc_content_conflict:'AgileTC 已有不同的用例，平台不会覆盖，请核对原内容。',
          design_case_link_changed:'用例链接已变更，请重新核对。',
          draft_writeback_conflict:'用例同步暂停，请核对原内容和当前链接。',
          design_candidate_changed:'待交付的用例已变更，请重新核对。',
          delivery_unverified:'暂时无法核实更新结果，请先核对飞书和 AgileTC 中的实际内容。',
        };
        const reason = result?.reason;
        box.replaceChildren();
        line(box, typeof reason === 'string' && Object.hasOwn(reasons,reason) ? reasons[reason] :
          '暂时无法核实用例交付情况，请重新核对飞书状态和用例内容。').setAttribute('role','alert');
        addReviewGaps(box, result?.review_gaps);
      };
      const validLink = window.WorkbenchCompanion.validCaseUrl;
      const preview = line(box, '核对并更正用例链接', 'button');
      preview.type = 'button';
      line(box, '先预览当前链接和用例，确认前不会修改飞书或 AgileTC。');
      preview.onclick = async () => {
        if (!visible() || !preview.isConnected || control.disabled || preview.disabled || !hasPermission('ui.execute')) return;
        control.disabled = preview.disabled = true;
        preview.textContent = '正在核对用例和当前链接…';
        try {
          const plan = await request('preview',{id});
          if (!visible()) return;
          if (plan?.status !== 'ready' || (plan.id !== undefined && plan.id !== id) ||
              typeof plan.confirmation !== 'string' || !/^[a-f0-9]{64}$/.test(plan.confirmation) ||
              !Number.isSafeInteger(plan.case_count) || plan.case_count < 1 ||
              !Number.isSafeInteger(plan.field_count) || plan.field_count < 1 ||
              !Array.isArray(plan.existing_links) || !plan.existing_links.every(validLink) ||
              plan.existing_links.length > plan.field_count ||
              (plan.hidden_count != null && (!Number.isSafeInteger(plan.hidden_count) || plan.hidden_count < 0 ||
                plan.hidden_count + plan.existing_links.length > plan.field_count))) return blocked(plan);
          box.replaceChildren();
          line(box, '待交付 ' + plan.case_count + ' 条用例 · 将更新飞书的 ' + plan.field_count + ' 个用例链接字段', 'strong');
          if (/^[a-f0-9]{64}$/.test(plan.source_id || '')) {
            line(box, '查看待交付用例和材料', 'a').href = '?design_source=' + plan.source_id;
          }
          for (const url of plan.existing_links) {
            line(box, '当前 AgileTC 用例集 #' + url.split('/')[5], 'a').href = url;
          }
          if (plan.hidden_count > 0) line(box, '另有 ' + plan.hidden_count + ' 个字段已有其他内容，请先在飞书核实。');
          line(box, '确认后平台会同步用例到 AgileTC，并更新飞书用例链接。保留设计和评审节点状态，不启动测试。');
          const confirm = line(box, '仅更新用例链接，保留节点状态', 'button');
          confirm.type = 'button';
          confirm.className = 'wb-confirm-recovery';
          confirm.onclick = async () => {
            if (!visible() || !confirm.isConnected || control.disabled || confirm.disabled || !hasPermission('ui.execute')) return;
            control.disabled = confirm.disabled = true;
            confirm.textContent = '正在同步并核实用例链接…';
            try {
              const reply = await request('deliver',{id,confirmation:plan.confirmation});
              if (!visible()) return;
              if (reply?.status !== 'delivered' || (reply.id !== undefined && reply.id !== id) ||
                  reply.case_count !== plan.case_count || !validLink(reply.agiletc_url)) return blocked(reply);
              render({...receipt,status:'completed',design_node:'completed',delivery_unverified:false,
                completed_design_delivery:true,agiletc_url:reply.agiletc_url,case_count:reply.case_count,
                design:{status:'design_completed',design_id:plan.design_id,source_id:plan.source_id},reason:undefined});
            } catch (_) {
              if (visible()) blocked({reason:'delivery_unverified'});
            } finally {
              if (visible()) control.disabled = false;
            }
          };
        } catch (_) {
          if (visible()) blocked();
        } finally {
          if (visible()) control.disabled = false;
        }
      };
    }
    const stamp = (value, day=false) => {
      if (!value) return '';
      const date = new Date(typeof value === 'number' && value < 1e11 ? value * 1000 : value);
      if (!Number.isFinite(+date)) return '';
      return date.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',dateStyle:'medium',...(!day && {timeStyle:'medium',hour12:false})});
    };
    function syncSummary(receipt) {
      const box = line(links,'','section');
      box.className = 'wi-receipt';
      box.setAttribute('aria-label','用例同步回执');
      const title = line(box,'同步回执 · 需求 #' + receipt.design_story_id,'h3');
      const version = receipt.selection?.planning_version_id;
      if (version) line(title,'版本 #' + version,'small');
      const accepted = stamp(receipt.design_gap_approval?.confirmed_at ||
        (receipt.prd_sync_approved_revision && receipt.prd_sync_confirmed_at));
      const job = receipt.design_events?.find(e=>e.stage==='queued');
      const url = receipt.agiletc_url;
      const saved = !receipt.delivery_unverified && window.WorkbenchCompanion.validCaseUrl(url);
      const pending = receipt.delivery_checkpoint?.case_id;
      const waiting = receipt.status === 'awaiting_materials' && !pending && !saved;
      line(box,accepted ? '已收到人工同步确认 · ' + accepted :
        '已收到设计任务' + (job ? ' · ' + stamp(job.updated) : ''));
      if (saved) {
        const a = line(box,'AgileTC 用例集 #' + url.split('/')[5] +
          (Number.isInteger(receipt.case_count) ? ' · ' + receipt.case_count + ' 条' : ''),'a');
        a.href=url;
        a.target='_blank';
        a.rel='noopener noreferrer';
      } else line(box,pending ? 'AgileTC #' + pending + ' · 等待核实原件' :
        receipt.delivery_unverified ? 'AgileTC 回执待核实' : '暂无 AgileTC 同步回执');
      line(box,receipt.design_node === 'completed' && saved ? '飞书设计节点 · 已记录完成' :
        waiting ? '等待材料 · 尚未同步' : window.WorkbenchCompanion.titleChoice(receipt) ?
          '标题已读取 · 尚未同步' : '飞书设计节点 · 完成情况待核对');
      if (waiting) {
        const missing = receipt.materials?.some(x => x.reason === 'prd_document_required');
        line(box,missing ? '请在飞书补充需求文档或需求描述。平台会继续检查原任务，无需重复提交。' :
          '请查看下方材料提示，补齐后在本任务查看进度。').className='wi-warning';
      }
      return box;
    }
    function liveReceipt(area,live) {
      const labels = {match:'与本任务 AgileTC 链接一致',different:'与本任务不一致，请核对，勿重复提交',
        partial:'仅部分字段已填写',inconsistent:'需求和节点记录不一致',empty:'尚未填写',
        present:'已有链接，缺少本任务可比对的回执'};
      line(area,'全量用例 · ' + (Object.hasOwn(labels,live.link) ? labels[live.link] : '暂时无法核实'));
      const range=[live.estimate_start_date, live.estimate_end_date].map(t=>stamp(t,true));
      line(area,'设计排期 · ' + (range.every(Boolean) ? [...new Set(range)].join(' 至 ') : '待核实') +
        ' · ' + (live.points ? live.points + ' 人天' : '估分待核实'));
      if (live.finished) line(area,'设计完成 · ' + stamp(live.finished));
      line(area,'当前进行中 · ' + (Array.isArray(live.active) ? live.active.join('、') || '暂无进行中节点' : '待核实'));
      const changed=stamp(live.state_updated);
      line(area,'需求总状态 · ' + (live.state || (changed ? '名称见飞书' : '待核实')) + (changed ? ' · 最后变更 ' + changed : ''));
      const millis = value => typeof value === 'number' && value < 1e11 ? value * 1000 : new Date(value).getTime();
      if (live.finished && changed && millis(live.finished) > millis(live.state_updated) && live.active?.length)
        line(area,'设计完成后需求总状态未变化，请按当前进行中的节点跟进，无需重复同步。').className='wi-warning';
      if (live.checked_at) line(area,'核对时间 · ' + stamp(live.checked_at));
    }
    function addFeishuCheck(receipt) {
      const summary = receipt.design_story_id && syncSummary(receipt);
      const id = receipt.id;
      const control = line(links, '重新核对飞书状态', 'button');
      control.type = 'button';
      control.className = 'wb-feishu-check';
      const area = line(links, '', 'div');
      area.className = 'wb-feishu-snapshot';
      if (summary) links.prepend(summary,control,area);
      area.setAttribute('role', 'status');
      const visible = () => current() && area.isConnected;
      control.onclick = async () => {
        if (control.disabled || !visible()) return;
        const active = generation;
        const delivery = links.querySelector('.wi-delivery');
        if (delivery) output.textContent = [receipt.title, '上次同步暂停 · ' + window.WorkbenchCompanion.deliveryNotice(receipt)].filter(Boolean).join(' · ');
        control.disabled = true;
        const renew = links.querySelector('[data-renew-completed-design]');
        if (renew) renew.hidden = true;
        area.textContent = '正在读取飞书当前状态，不会提交任务或修改节点…';
        try {
          const info = await apiRequest('/platform/requirement-design/command/feishu-status?id=' + id,
            {cache:'no-store', timeoutMs:28000});
          if (!visible() || generation !== active) return;
          if (info.id !== id || (info.status === 'checked' && receipt.design_story_id && info.story !== receipt.design_story_id) ||
              !['checked','unverified'].includes(info.status)) throw new Error();
          const describe = window.WorkbenchCompanion.scopeReason;
          if (info.status === 'unverified') {
            area.textContent = describe(info.reason);
            return;
          }
          const version = value => /^[1-9][0-9]{0,19}$/.test(value || '') ? value : '未核实';
          const planned = version(info.expected_version);
          const live = version(info.current_version);
          const matches = planned !== '未核实' && planned === live && info.version_issue === null;
          area.replaceChildren();
          line(area, '飞书当前状态 · 只读核对，未修改原任务或节点', 'strong');
          if (matches && info.sync_receipt && info.design?.owner === 'assigned') liveReceipt(area,info.sync_receipt);
          const request = window.WorkbenchCompanion.designRecovery(info, receipt);
          if (request) {
            line(area, '本次版本 · ' + request.version + '（原任务）');
            const others = request.versions.filter(v => v !== request.version);
            line(area, others.length ? '其他关联版本 · ' + others.join('、') : '当前规划版本与原任务一致');
          } else {
            const versions = Array.isArray(info.current_versions) ? info.current_versions.map(version).join('、') : '';
            line(area, '规划版本编号 · 原任务 ' + planned + ' · 飞书 ' + (versions || live));
            line(area, matches ? '当前规划版本与原任务一致' :
              describe(info.version_issue || 'planning_version_unverified'));
          }
          const states = {active:'进行中', completed:'已完成', waiting:'尚未开始'};
          const owners = {assigned:'同步账号是负责人', other:'同步账号不在负责人中'};
          for (const [name, node] of [['测试设计',info.design],['测试评审',info.review]]) {
            if (name === '测试评审' && node?.status === 'not_configured') {
              line(area, '飞书流程无独立测试用例评审节点');
            } else if (!node || !Object.hasOwn(states, node.status)) {
              line(area, name + ' · 无法确认唯一节点，请核对飞书流程');
            } else {
              line(area, name + ' · ' + states[node.status] + ' · ' +
                (Object.hasOwn(owners, node.owner) ? owners[node.owner] : '负责人待核实'));
            }
          }
          if (info.link_state) {
            const text = info.link_state === 'empty' ? '链接栏为空，续办时会先核对 AgileTC 原件' :
              info.link_state === 'populated' ? '已有内容，续办时只核对原链接并补空栏' : '无法确认链接栏，请核对设计节点和读取权限';
            if (delivery && info.link_state === 'empty' && matches && info.design?.status === 'active' &&
                info.design.owner === 'assigned' && receipt.reason !== 'case_link_agiletc_mismatch') {
              output.textContent = [receipt.title, '飞书设计链接待补充，可核对原用例后回填'].filter(Boolean).join(' · ');
            }
            line(area, '设计链接 · ' + text);
          }
          for (const [name, node] of [['测试冒烟',info.smoke],['QA 验证',info.qa]]) {
            if (!node) continue;
            line(area, name + ' · ' + (node.status === 'not_configured' ? '无独立节点' :
              Object.hasOwn(states,node.status) ? states[node.status] : '待核实'));
          }
          if (matches && planned === receipt.selection?.planning_version_id &&
              info.design?.owner === 'assigned' && typeof info.story_link === 'string') {
            const target = window.WorkbenchCompanion.storyLink({id:info.story,link:info.story_link},{id:planned});
            if (target) {
              line(area, '打开飞书需求', 'a').href = info.story_link;
              const log = new URL(info.story_link);
              log.search = '?tabKey=log';
              log.hash = 'log';
              const jump = line(area,'查看飞书操作记录','a');
              jump.href = log.href;
              jump.target = '_blank';
              jump.rel = 'noopener noreferrer';
              if (info.design.status === 'completed') {
                const next = [['评审',info.review],['冒烟',info.smoke],['QA 验证',info.qa]]
                  .find(([,node]) => node?.status === 'active' && node.owner === 'assigned');
                const label = next ? '查看本版' + next[0] + '待办' : '查看本版需求与测试记录';
                line(area, label, 'a').href = '?workbench_view=home' + new URL(target).hash;
              }
            }
          }
          if (request) offerDesignRecovery(area, control, info, request, active);
          const sameVersion = planned !== '未核实' && receipt.selection?.planning_version_id === planned &&
            (matches || (info.version_issue === 'planning_version_ambiguous' &&
              Array.isArray(info.current_versions) && info.current_versions.includes(planned)));
          if (sameVersion && info.design?.status === 'completed' && info.design.owner === 'assigned' &&
              receipt.selection?.version_case_design === true && hasPermission('ui.execute')) {
            const pin = receipt.design_pin;
            if (renew && pin?.[0] === info.story && pin[1] === planned &&
                Array.isArray(pin[3]) && Array.isArray(info.current_versions) &&
                JSON.stringify(pin[3]) === JSON.stringify(info.current_versions)) renew.hidden = false;
            offerReportCorrection(area, control, receipt, active);
          }
          if (receipt.selection?.version_case_design === true && !receipt.completed_design_delivery &&
              sameVersion && info.design?.status === 'completed' && info.design.owner === 'assigned' &&
              hasPermission('ui.execute')) offerCompletedDesign(area, control, receipt, active);
        } catch (_) {
          if (visible()) area.textContent = '本次未能核对飞书状态，请确认原任务和访问权限后重试。';
        } finally {
          if (visible()) {
            if (generation !== active) area.replaceChildren();
            control.disabled = false;
          }
        }
      };
    }
    function offerMaterialChoice(result, sections) {
      const box = line(links, '', 'div');
      box.className = 'wb-design-choice';
      const choices = [];
      let select, selected;
      if (sections.length) {
        line(box, '从共享画布选择本需求的画板', 'strong');
        line(box, '可勾选同一分区的多张画板。切换分区会清除原选择。确认后结合需求文档生成用例，只继续设计，不推进评审或测试。');
        for (const section of sections) {
          const group = line(box, '', 'fieldset');
          line(group, [section.heading, section.canvas, section.release].filter(Boolean).join(' · '), 'legend');
          for (const frame of section.frames) {
            const label = line(group, '', 'label');
            const check = line(label, '', 'input');
            check.type = 'checkbox';
            line(label, frame.name + ' · ' + frame.id, 'span');
            choices.push({section,frame,check});
            check.onchange = () => {
              selected = section;
              for (const item of choices) if (item.section !== selected) item.check.checked = false;
              const count = choices.filter(item => item.check.checked).length;
              select.disabled = count === 0;
              feedback.textContent = count ? '已选 ' + section.heading + ' 分区的 ' + count + ' 张画板' : '';
            };
          }
        }
        const feedback = line(box,'');
        feedback.setAttribute('role','status');
        select = line(box, '确认所选画板并继续用例设计', 'button');
        select.type = 'button';
        select.disabled = true;
        select.onclick = () => {
          const frames = choices.filter(item => item.section === selected && item.check.checked).map(item => item.frame.id);
          if (frames.length) void submit(select, {section_revision:selected.revision,frames});
        };
      }
      const titleChoice = window.WorkbenchCompanion.titleChoice(result);
      if (titleChoice) {
        line(box, '一句话需求 · ' + result.title, 'strong');
        line(box, '飞书未填写文档和描述。按标题拆分场景，未说明的规则列为待确认。生成会使用模型，核对草稿后再由你决定是否同步。');
      }
      const prd = line(box, titleChoice || '先按需求文档生成', 'button');
      prd.type = 'button';
      prd.onclick = () => submit(prd);
      const shownAt = generation;
      async function submit(button, selection) {
        if (!current() || !box.isConnected || shownAt !== generation || button.disabled) return;
        const active = ++generation;
        for (const control of box.querySelectorAll('input,button')) control.disabled = true;
        const route = selection ? 'confirm-figma-section' : 'confirm-prd-only';
        try {
          const reply = await apiRequest('/platform/requirement-design/command/' + route, {
            method:'POST', body:{id:result.id,revision:result.confirmation_revision,...selection},
          });
          if (!current() || active !== generation || !box.isConnected) return;
          if (reply?.id !== result.id || (selection && !designQueued(reply,result.id))) throw new Error();
          render(reply);
        } catch (_) {
          if (current() && active === generation && box.isConnected) {
            coverageRenderKey = undefined;
            output.textContent = '确认结果待核对，正在重新读取原任务。';
          }
        } finally {
          if (current() && active === generation) window.setTimeout(() => poll(result.id, active), 1200);
        }
      }
    }
    function updateHeadline(result) {
      const lifecycleLabels = {
        qa_report_pending: '执行已结束，正在准备 QA 报告',
        awaiting_smoke_node: '设计和评审已完成，等待测试冒烟节点',
        feishu_command_mapping_unconfigured: '等待配置该需求的自动执行范围',
        command_project_scope_unconfigured: '等待配置项目的构建执行范围',
        lifecycle_blocked: '自动跟进已暂停，请查看原因', lifecycle_pending: '平台正在自动跟进',
      };
      const notice = window.WorkbenchCompanion.scopeNotice(result);
      const designError = window.WorkbenchCompanion?.designFailure?.(result);
      const sections = window.WorkbenchCompanion.designSections(result);
      const materialChoice = window.WorkbenchCompanion.titleChoice(result) ||
        (result.status === 'awaiting_design_confirmation' && result.confirmation_revision &&
        result.prd_only_revision === result.confirmation_revision ? '等待按已确认的需求文档生成用例'
        : sections.length ? '需求文档已读，请核对对应的共享画布分区' : '');
      const canApi = hasPermission('api.view');
      const restricted = !canApi && window.WorkbenchCompanion.apiSpecific(result);
      const independent = canApi && result.status === 'api_passed' && !result.joint_api;
      const correction = !result.preview && result.design_only_recovery === true && !result.agiletc_url &&
        !result.completed_design_delivery && result.selection?.version_case_design === true &&
        Array.isArray(result.design_pin) && result.design_pin.length === 4 &&
        ['design_inputs_changed', 'design_failed', 'completed'].includes(result.status);
      const draftState = correction && result.material_refresh?.repair_draft ? {
        queued:'正在重读材料并生成新草稿', blocked:'新草稿生成受阻，请查看下方原因',
        draft_ready:'新草稿已生成，请核对覆盖后再更新链接',
      }[result.material_refresh.status] : '';
      const progress = !restricted && !notice && !draftState && !result.preview &&
        window.WorkbenchCompanion.designProgress(result);
      const confirmed = !restricted && !notice && !result.preview && result.status === 'awaiting_design_confirmation' &&
        result.confirmation_revision && result.confirmation_revision === result.prd_only_revision;
      const state = result.design_progress;
      const readbackPending = result.status === 'command_blocked' && result.reason === 'agiletc_persisted_readback_mismatch';
      const environmentIssue = environmentBlock(result);
      const headline = [
        result.preview ? '预览' : '', result.title, ...(result.nodes || []),
        restricted ? '请核对原任务进度' : environmentIssue ? environmentIssue : independent ? '独立接口执行，仅供参考，不计入需求联测。' :
          (result.status === 'command_paused' ? messages.command_paused : '') ||
          (result.status === 'confirm_smoke_replay' && result.replay_after ? '上轮冒烟已结束 · 可确认补跑' : '') ||
          draftState || notice || window.WorkbenchCompanion.designProgress(result) ||
          (window.WorkbenchCompanion.deliveryNotice(result) ? '上次同步暂停 · ' + window.WorkbenchCompanion.deliveryNotice(result) : '') ||
          (readbackPending ? 'AgileTC 导出内容与提交版本不一致，飞书回填待核对' : '') ||
          (result.status === 'prd_only_sync_queued' && result.design_gap_approval ? '已确认缺口，等待同步用例设计' : '') ||
          (result.manual_audit && result.design_gap_revision ? '草稿可手动同步，仍有内容待核对' : '') || designError || materialChoice ||
          (result.intent === 'run_tests' && result.status === 'command_story_policy_unconfigured' ?
            '需求 #' + result.requirement_id + ' 未能匹配自动执行范围。请核对需求名称、冒烟节点和规划版本，未启动测试。' : '') ||
          lifecycleLabels[result.lifecycle_status] || messages[result.lifecycle_status] ||
          lifecycleLabels[result.status] || messages[result.status] || result.status,
        environmentIssue || draftState || notice || restricted || designError || readbackPending || window.WorkbenchCompanion.deliveryNotice(result) || window.WorkbenchCompanion.designReason(result.reason)
          ? '' : result.status === 'design_node_pending' ? messages[result.reason] || result.reason : result.reason,
      ].filter(Boolean).join(' · ');
      const blocked = !restricted && !notice && !result.preview && !draftState &&
        result.status === 'design_failed' && !progress && result.design_events?.length && designError;
      const busy = !restricted && !notice && !result.preview && !draftState && result.status === 'design_busy';
      if (!environmentIssue && (progress || confirmed || blocked || busy)) {
        const queued = !progress || state.stage === 'queued';
        const parts = (progress || blocked || (busy ? messages.design_busy : materialChoice)).split(' · ');
        const previous = output.querySelector('.wi-live');
        if (!previous || output.dataset.headline !== headline) {
          output.replaceChildren();
          output.dataset.headline = headline;
          const box = line(output,'','span');
          box.className = 'wi-live';
          box.dataset.tone = blocked ? 'blocked' : queued ? 'waiting' : state.idle >= 180 ? 'slow' : 'active';
          line(box,blocked ? '需核对' : queued ? '已排队' : state.idle >= 180 ? '等待响应' : '处理中','span').className = 'wi-tag';
          line(box,result.title || '用例设计','strong');
          line(box,parts.shift(),'span').className = 'wi-phase';
          if (busy && !progress) parts.push('平台会自动重查，请勿重复提交');
          if (blocked && result.reason === 'prd_audit_incomplete') {
            parts.push('原文审核未完成。尚未核实可手动同步的草稿，请等待平台核对结果。');
            if (/^[a-f0-9]{64}$/.test(result.id||'') && /^[a-f0-9]{32,64}$/.test(result.design?.design_id||'')) {
              parts.push('请查看下方逐条审核依据');
            }
          }
          if (parts.length) line(box,parts.join(' · '),'span').className = 'wi-timing';
        }
      } else if (output.textContent !== headline || output.querySelector('.wi-live')) output.textContent = headline;
      return {notice, restricted, designError, sections, canApi, correction};
    }
    function render(result) {
      const last = links.querySelector('[data-timeline]');
      const scroll = last && last.dataset.timeline === result.id ? last.querySelector('.wi-events').scrollTop : null;
      coverageRenderKey = coverageKey(result);
      const {notice, restricted, designError, sections, canApi, correction} = updateHeadline(result);
      links.replaceChildren();
      if (!restricted && ['qa','production'].includes(result.test_environment)) {
        const online = result.test_environment === 'production';
        const target = line(links, '', 'div');
        target.style.cssText = 'display:flex;align-items:baseline;gap:4px 14px;flex-wrap:wrap;flex-basis:100%;font-size:13px;color:#405b72';
        line(target, '目标环境 · ' + (online ? '线上环境' : '测试环境（QA）'), 'strong').style.color = online ? '#984807' : '#116960';
        line(target, online && result.status === 'test_environment_mismatch'
          ? '当前需求测试仅支持 QA，未改用 QA 代跑。'
          : '执行前核对实际环境，无法确认或不匹配时暂停。', 'span');
      }
      if (!restricted && result.test_plan?.items?.length) {
        const scope = result.test_plan;
        const card = line(links, '', 'section');
        card.style.cssText = 'grid-column:1/-1;display:grid;min-width:0;gap:8px;padding:16px;border:1px solid #cfdfdf;border-radius:12px;background:#f7fbfa;overflow-wrap:anywhere';
        line(card, '本次测试计划 · 需求 #' + scope.story, 'strong');
        const raw = line(card, scope.text);
        raw.style.cssText = 'white-space:pre-wrap;color:#3e5570;font-size:13px';
        for (const step of scope.items) {
          const row = line(card, '', 'div');
          row.style.cssText = 'display:grid;grid-template-columns:5em minmax(0,1fr);gap:10px;align-items:baseline';
          const tag = line(row, step.kind, 'strong');
          tag.style.cssText = 'font-size:13px;color:' + (step.kind === '待确认' ? '#915202' : '#116960');
          const check = line(row, '', 'div');
          line(check, step.check, 'span');
          if (step.quote && step.quote !== step.check) {
            const quote = line(check, step.quote, 'small');
            quote.style.cssText = 'display:block;color:#526980;margin-top:2px;white-space:pre-wrap';
          }
        }
        if (scope.account_mask) line(card,'指定账号 ' + scope.account_mask + ' · 仅核对可见号码，不自动登录或切换账号。','small');
        line(card,'本次说明仅用于当前任务。已执行范围及结果以批次记录为准。','small');
      }
      if (!restricted && !notice && !result.preview && result.id && result.pause_control) {
        const pause = result.pause_control.action === 'pause';
        const action = line(links, pause ? '暂停任务' : '继续任务', 'button');
        action.type = 'button';
        action.dataset.pauseRevision = result.pause_control.revision;
        const ticket = generation;
        action.onclick = async () => {
          if (!current() || ticket !== generation || !action.isConnected || action.disabled) return;
          action.disabled = true;
          waiting.hidden = true;
          queueButton.setAttribute('aria-expanded','false');
          const active = ++generation;
          try {
            const reply = await apiRequest('/platform/requirement-design/command/pause', {
              method:'POST', timeoutMs:15000, body:{id:result.id, pause, revision:action.dataset.pauseRevision}
            });
            if (reply.id !== result.id || !reply.status) throw new Error();
            await poll(result.id, active, reply);
          } catch {
            if (!current() || active !== generation) return;
            await poll(result.id, active);
            if (current() && active === generation) line(links, '操作未确认，请以重新读取的任务状态为准。');
          }
        };
      }
      if (result.status === 'command_paused' || environmentBlock(result)) return;
      if (!restricted && canApi && !result.preview && result.nps_flow) {
        const ticket = generation;
        window.NpsFlow?.attach(links, result, {
          smokeLabels, request:apiRequest, current:() => current() && generation === ticket,
          refresh:flow => {
            // Invalidate an older GET still in flight when a local queue action returns.
            coverageRenderKey = undefined;
            return poll(result.id, ++generation, flow && {...result, nps_flow:flow});
          },
        });
      }
      if (!restricted && !notice && (result.auto_targets || result.smoke_history)) {
        const box = line(links, '', 'section');
        box.style.cssText = 'grid-column:1/-1;display:grid;gap:10px;padding:16px;background:#f6fafa;border:1px solid #d5e4e3;border-radius:12px;overflow-wrap:anywhere';
        const cases = result.auto_cases;
        if (result.auto_version) line(box, '测试环境 · V' + result.auto_version, 'strong');
        if (cases && /^http:\/\/qa-agiletc\.gongfudou\.com\/caseManager\/\d+\/\d+\/undefined\/0$/.test(cases.url)) {
          const a = line(box, 'AgileTC ' + cases.id + (cases.total ? ' · ' + cases.total + ' 条用例，' + cases.smoke.length + ' 条标记冒烟' : ' · 已核对需求归属'), 'a');
          a.href = cases.url;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
        }
        if (Number.isInteger(result.ready_targets)) {
          line(box, '可下发 ' + result.ready_targets + ' / ' + result.auto_targets.length + ' 端 · 只读检查不提交数据。已装版本的结果不代表指定发包通过。');
        }
        let replayAction;
        const versionFields = [];
        const history = new Set(result.smoke_history || []);
        for (const row of result.auto_targets || []) {
          const item = line(box, '', 'div');
          item.style.cssText = 'display:flex;align-items:baseline;gap:6px 16px;flex-wrap:wrap;border-top:1px solid #dde9e8;padding-top:8px';
          line(item, row.label, 'strong');
          line(item, [row.model,row.build].filter(Boolean).join(' · '), 'span');
          if (!row.batches?.length) line(item, row.state, 'span');
          if (row.match) line(item, row.match, 'span');
          if (row.scripts?.length) {
            const detail = line(item, '', 'details');
            detail.style.cssText = 'flex-basis:100%;font-size:13px;line-height:1.7';
            const ready = row.scripts.filter(s=>s.ready).length;
            line(detail, '可执行 ' + ready + ' / ' + row.scripts.length + ' 条 · 查看检查条件和未执行原因', 'summary');
            for (const s of row.scripts) line(detail, s.id + (s.ready ? ' · 只读 · ' : ' · 暂缓 · ') + s.reason);
          }
          if (!row.batches?.length && row.choices?.length && ['confirm_smoke_replay','auto_smoke_preview','auto_smoke_blocked','auto_smoke_submitted'].includes(result.status)) {
            const wrap = line(item, '', 'div');
            wrap.style.cssText = 'display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex-basis:100%;font-size:13px';
            const select = line(wrap, '', 'select');
            select.style.cssText = 'max-width:100%;padding:6px;border-radius:6px;border:1px solid #b2cccb;background:white';
            select.setAttribute('aria-label', row.label + '选择安装版本');
            line(select, '选择安装版本', 'option').value = '';
            for (const o of row.choices) {
              const clock = new Date(o.created).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'});
              const caption = 'V'+o.version+' ('+o.code+') · Build '+o.number+' · '+clock;
              line(select, caption, 'option').value = o.mid;
            }
            const page = line(wrap, '打开所选安装页', 'a');
            page.target = '_blank';
            page.rel = 'noopener noreferrer';
            page.hidden = true;
            const install = row.can_install && !result.preview && result.status === 'confirm_smoke_replay' ? line(wrap, '确认安装并只读冒烟', 'button') : null;
            const note = line(wrap, '', 'span');
            const original = input.value, generationId = generation;
            if (install) {
              install.type = 'button';
              install.disabled = true;
              install.onclick = () => {
                if (!current() || generationId !== generation || input.value !== original || install.disabled || !select.value) return;
                install.disabled = select.disabled = true;
                void send(false, result.smoke_confirmation, select.value);
              };
            }
            versionFields.push(select);
            select.onchange = () => {
              for (const field of versionFields) field.disabled = field !== select && !!select.value;
              if (replayAction) replayAction.disabled = !!select.value;
              const choice = row.choices.find(o=>o.mid === select.value);
              const valid = choice && /^https:\/\/(?:www\.)?pgyer\.com\/(?:app\/build\/)?[A-Za-z0-9_-]+$/.test(choice.url);
              page.hidden = !valid;
              if (valid) page.href = choice.url;
              else page.removeAttribute('href');
              if (install) install.disabled = !valid;
              note.textContent = !valid ? '' : install
                ? '仅覆盖安装到 '+row.model+'，核实版本和 QA 后运行首条。不会自动降回旧版。'
                : '请在对应设备上核对 Build '+choice.number+' 并安装，完成后重新预览，平台会复查设备上的版本。';
            };
          }
          for (const id of row.batches || []) {
            if (!/^uib_[a-f0-9]{32}$/.test(id)) continue;
            history.delete(id);
            const status = result.smoke_results?.[id];
            line(item, smokeLabels[status] || '已下发，等待结果', 'strong');
            if (result.smoke_notes?.[id]) line(item, result.smoke_notes[id], 'span');
            line(item, '查看本次冒烟批次 ' + id.slice(-8), 'a').href = '?ui_batch=' + id;
          }
        }
        const older = history.size && result.replay_after ? line(box, '', 'details') : box;
        if (older !== box) line(older, '历史冒烟批次（' + history.size + '）', 'summary');
        for (const id of history) {
          if (/^uib_[a-f0-9]{32}$/.test(id)) line(older, '查看冒烟批次 ' + id.slice(-8), 'a').href = '?ui_batch=' + id;
        }
        if (!result.preview && result.ready_targets !== 0 && result.status === 'confirm_smoke_replay' && (!history.size || result.replay_after) && result.smoke_confirmation) {
          if (history.size) line(box, '新批次将作为本次结果，原报告保留在历史记录中。');
          line(box, '只补跑当前需求的测试环境冒烟。执行前重新核对设备、构建与脚本，不重复完成飞书节点。');
          if (versionFields.length) line(box, '直接补跑使用已装包。需要安装时先选择一端和发包，清空选择可恢复直接补跑。');
          const action = line(box, '确认补跑冒烟', 'button');
          replayAction = action;
          action.type = 'button';
          action.style.justifySelf = 'start';
          const original = input.value;
          const ticket = generation;
          action.onclick = () => {
            if (!current() || ticket !== generation || action.disabled || input.value !== original) return;
            action.disabled = true;
            void send(false, result.smoke_confirmation);
          };
        }
      }
      if (!restricted && !notice && !result.preview) {
        const ticket = generation;
        window.WorkbenchCompanion.gapAction(links, result, apiRequest, reply => {
          if (!current() || ticket !== generation) return;
          const active = ++generation;
          deliveryInProgress = result.id;
          render(reply);
          window.setTimeout(() => poll(result.id,active), 900);
        });
        if (result.status === 'draft_writeback_conflict' && result.design_gap_approval &&
            /^[a-f0-9]{64}$/.test(result.resume_design_delivery || '') && !result.agiletc_url) {
          const resume = line(links, '', 'section');
          resume.className = 'wb-intel-panel wi-delivery';
          resume.setAttribute('aria-label','同步进度');
          const caseId = result.delivery_checkpoint?.case_id;
          line(resume, Number.isSafeInteger(caseId) && caseId > 0 ?
            'AgileTC 用例集 ' + caseId + ' · 飞书待回填' : '已保留原稿 · 飞书待回填', 'strong');
          const retry = line(resume, '核对原用例并继续回填飞书', 'button');
          retry.type = 'button';
          const note = line(resume, '原稿一致时只补空栏，核实后完成设计。不重复建库，不评审或启动测试。', 'p');
          const initial = note.textContent;
          const live = () => current() && ticket === generation && resume.isConnected;
          let checking = false, uncertain = false;
          const again = line(resume,'重新读取原任务','button');
          again.type = 'button';
          again.hidden = true;
          again.className = 'wi-read-only';
          note.setAttribute('role','status');
          function inaccessible() {
            ++generation;
            resetReading();
            links.replaceChildren();
            output.textContent = '原任务已不可访问，请检查账号和权限。';
          }
          async function readDelivery(explicit = false) {
            if (!live() || checking) return;
            checking = retry.disabled = again.disabled = true;
            try {
              const latest = await apiRequest('/platform/requirement-design/command?id=' + result.id,
                {cache:'no-store', timeoutMs:15000});
              if (!live()) return;
              if (latest.id !== result.id || !latest.status) throw new Error();
              if (latest.status === result.status && latest.resume_design_delivery === result.resume_design_delivery &&
                  latest.reason === result.reason) {
                // Preserve the Feishu snapshot and timeline scroll on an unchanged job.
                if (uncertain && !explicit) {
                  note.textContent = '尚未查到新的回执。请先重新读取原任务，再决定是否续办。';
                  again.hidden = false;
                  return;
                }
                uncertain = false;
                note.textContent = initial;
                retry.disabled = false;
                again.hidden = true;
                return;
              }
              deliveryInProgress = result.id;
              await poll(result.id, ++generation, latest);
            } catch (error) {
              if (!live()) return;
              if ([401,403,404].includes(error.status)) return inaccessible();
              note.textContent = '暂时无法核对原任务，已暂停回填。连接恢复后将重新读取。';
              again.hidden = false;
            } finally {
              checking = again.disabled = false;
            }
          }
          again.onclick = () => readDelivery(true);
          resume.addEventListener('workbench:read-delivery', () => readDelivery());
          retry.onclick = async () => {
            if (retry.disabled || checking || !live()) return;
            checking = retry.disabled = true;
            note.textContent = '正在提交续办申请，请勿重复点击。';
            try {
              const reply = await apiRequest('/platform/requirement-design/command/confirm-design-gaps',
                {method:'POST', timeoutMs:28000, body:{id:result.id, revision:result.resume_design_delivery, accept_uncovered:true}});
              if (!current() || ticket !== generation) return;
              if (reply.id !== result.id || reply.status !== 'prd_only_sync_queued') throw new Error();
              const active = ++generation;
              deliveryInProgress = result.id;
              render(reply);
              window.setTimeout(() => poll(result.id,active),900);
            } catch (error) {
              if (!live()) return;
              if ([401,403,404].includes(error.status)) return inaccessible();
              checking = false;
              uncertain = true;
              note.textContent = '未收到续办回执，正在查询原任务，不会重复提交。';
              await readDelivery();
            }
          };
        }
        if (result.can_check_saved_gaps && result.design?.design_id) {
          const check = line(links, '核对原草稿能否同步（不重新生成）', 'button');
          check.type = 'button';
          check.onclick = async () => {
            check.disabled = true;
            try {
              const reply = await apiRequest('/platform/requirement-design/command/check-design-gaps',
                {method:'POST',body:{id:result.id,run:result.design.design_id}});
              if (ticket !== generation || !current()) return;
              const active = ++generation;
              render(reply);
              window.setTimeout(() => poll(result.id,active),900);
            } catch (error) {
              if (ticket === generation) output.textContent = error.message || '核对失败，请刷新任务。';
              check.disabled = false;
            }
          };
        }
        if (result.design_gap_approval) line(links,result.design_gap_approval.manual_audit && !result.design_sync_coverage ?
          '已人工接受未核实项，仅同步设计。原文复核仍未完成。' : '已确认保留未覆盖项，仅同步设计。覆盖率按原始结果显示。');
        if (window.WorkbenchCompanion.designPending(result) && /^[a-f0-9]{64}$/.test(result.id || '')) {
          line(links,'重新打开此任务查看进度','a').href = '?workbench_view=home&requirement_command=' + result.id;
        }
      }
      if (result.version_report) renderVersionReport(links, result.version_report, result.preview, result.report_document);
      if (result.version_candidates?.length) {
        const choices = line(links, '', 'ul');
        for (const candidate of result.version_candidates) {
          const duplicate = result.version_candidates.filter(row => row.title === candidate.title).length > 1;
          const choice = line(line(choices, '', 'li'), duplicate ? candidate.title + '（' + candidate.id + '）' : candidate.title, 'button');
          choice.type = 'button';
          choice.onclick = () => {
            if (!current() || button.disabled) return;
            clearBrief();
            input.value = candidate.command;
            void send(true);
          };
        }
      }
      if (result.materials?.length) {
        const review = line(links, '', 'ul');
        review.className = 'wi-materials';
        for (const material of result.materials) {
          const item = line(review, window.WorkbenchVersions?.describeMaterial(material) ||
            (material.source === 'prd' ? '需求文档待核对' : 'Figma 待核对'), 'li');
          item.dataset.ready = String(material.status === 'verified');
        }
        if (result.preview && result.materials.some(material => material.status === 'blocked')) {
          line(links, '可以保存为等待任务，配置更新后自动继续。');
        }
      }
      if (!notice && !result.preview && result.status === 'awaiting_design_confirmation' && /^[a-f0-9]{64}$/.test(result.id || '') &&
          /^[a-f0-9]{64}$/.test(result.confirmation_revision || '')) {
        if (result.prd_only_revision === result.confirmation_revision) {
          const scope = line(links, '', 'p');
          scope.className = 'wi-scope';
          scope.textContent = window.WorkbenchCompanion.titleChoice(result) || '已确认按需求文档生成，视觉效果待核对。';
        } else {
          offerMaterialChoice(result, sections);
        }
      }
      if (!notice && !restricted && !result.preview) showDesignCoverage(result);
      if (!notice && !restricted && result.status === 'prd_only_design_ready' && /^[a-f0-9]{64}$/.test(result.id || '') &&
          /^[a-f0-9]{64}$/.test(result.prd_sync_confirmation_revision || '')) {
        const choice = window.WorkbenchCompanion.syncChoice(result);
        if (choice.note) line(links, choice.note);
        if (choice.label) line(links, '确认后，平台会在飞书设计节点开始时同步用例并完成该节点。');
        const syncControls = [];
        const ticket = generation;
        const addSyncAction = (label, finishReview) => {
          const approve = line(links, label, 'button');
          approve.type = 'button';
          syncControls.push(approve);
          approve.onclick = async () => {
            if (approve.disabled || !current() || ticket !== generation) return;
            const active = ++generation;
            syncControls.forEach(control => { control.disabled = true; });
            try {
              const reply = await apiRequest('/platform/requirement-design/command/confirm-prd-sync', {
                method: 'POST', body: {
                  id: result.id, revision: result.prd_sync_confirmation_revision,
                  ...(finishReview ? {finish_review: true} : {}),
                },
              });
              if (current() && active === generation) render(reply);
            } catch (error) {
              if (current() && active === generation) output.textContent = error.message || '确认未保存，请刷新后重试。';
            } finally {
              if (current() && active === generation) window.setTimeout(() => poll(result.id, active), 1200);
            }
          };
        };
        if (choice.label) addSyncAction(choice.label, false);
        if (choice.review) addSyncAction('同步并核对飞书用例评审', true);
      }
      if (result.selection && !result.selection.version_case_design && !('finish_qa' in result.selection)) {
        const target = {android:'Android', ios:'iOS'}[result.selection.platform];
        const build = result.selection.sequence ? 'Build ' + result.selection.sequence : result.selection.id;
        line(links, [target, build, result.selection.issue ? '复测后关闭缺陷 #' + result.selection.issue : ''].filter(Boolean).join(' · '));
      }
      if (result.preview && result.status === 'prepare_qa_report') {
        line(links, result.selection?.finish_qa ?
          '汇总对应版本的实测结果。验收通过后同步飞书报告，并回读 QA 节点完成时间。' :
          '汇总对应版本的实测结果并生成报告。');
      }
      if (result.progress) renderRequirementProgress(links, result.progress, command => {
        clearBrief();
        input.value = command;
        input.focus();
      });
      if (result.qa_report) renderQaReport(links, result, async details => {
        const active = generation;
        const saved = await apiRequest('/platform/requirement-design/command/qa-report-details', {
          method: 'POST', body: details,
        });
        if (!current() || active !== generation) return;
        render(saved);
        output.textContent += ' · 补录已保存';
      });
      if (result.design_material_source === 'feishu_title' && result.status !== 'awaiting_design_confirmation')
        line(links, '文字依据为飞书需求标题，未明确的验收条件请单独核对。');
      if (result.design_material_source === 'feishu_description') line(links, '用例依据为飞书需求描述');
      if (result.design_only_recovery === true && result.status === 'queued') {
        line(links, '用例设计已按原任务排队，尚未完成飞书节点。本次不推进评审，不启动测试。');
      }
      if (result.design_node === 'completed') line(links, '飞书测试用例设计已完成');
      if (result.completed_design_delivery === true && !designError && result.status === 'completed') {
        line(links, '用例链接已更新 · ' + result.case_count + ' 条用例 · 设计和评审节点状态保持不变');
      }
      if (result.review_node === 'completed') line(links, '飞书测试用例评审已完成');
      if (Number.isInteger(result.figma_frame_count) && result.figma_frame_count > 0) {
        line(links, '已读取 Figma 画板 ' + result.figma_frame_count + ' 张');
      }
      if (Number.isInteger(result.prd_image_count) && result.prd_image_count > 0) {
        line(links, '已读取 PRD 内嵌图片 ' + result.prd_image_count + ' 张');
      }
      if (!notice && !restricted && !result.preview) {
        timeline(result,scroll);
        if (/^[a-f0-9]{64}$/.test(result.id||'') && /^[a-f0-9]{32,64}$/.test(result.design?.design_id||'') &&
            result.status!=='design_inputs_changed') auditIndex(result);
      }
      if (!notice && !restricted && !result.preview && result.design_experience) showExperience(result.design_experience);
      if (!notice && !restricted && !result.preview && Array.isArray(result.design_repairs) && result.design_repairs.length) {
        const panel=line(links,'','section');
        panel.className='wb-intel-panel';
        panel.setAttribute('aria-label','补漏记录');
        line(panel,'自动补漏 · 独立复核','h3');
        for (const [i,r] of result.design_repairs.entries()) {
          const detail=r?.completed ? [Number.isInteger(r.resolved) && '解决 '+r.resolved+' 项',
            Number.isInteger(r.introduced) && '新增 '+r.introduced+' 项'].filter(Boolean).join('，') : '审核未完成';
          const accepted=r?.completed && r.accepted;
          line(panel,'第 '+(i+1)+' 次 · '+(accepted?'已采纳':'保留原稿')+'　'+detail,'div').className='wi-note '+(accepted?'wi-green':'wi-amber');
        }
      }
      addReviewGaps(links, result.review_gaps);
      if (/^[a-f0-9]{64}$/.test(result.design?.source_id || '')) {
        line(links, '查看用例设计与材料依据', 'a').href = '?design_source=' + result.design.source_id;
      }
      const uncertain=['design_node_pending','agiletc_creation_pending','schedule_unverified'].includes(result.status);
      if (!restricted && !result.preview && /^[a-f0-9]{64}$/.test(result.id || '') &&
          (uncertain || notice || designError || result.selection?.version_case_design || result.design_node === 'completed')) {
        if(uncertain) line(links,result.status==='agiletc_creation_pending' ?
          '用例集创建结果待回读。请保留原任务，避免重复建库。' :
          '先核对飞书回执。只读查询不消耗模型额度，也不会再次提交。','p');
        if (result.status === 'completed' && result.design_node === 'completed' && !designError &&
            result.manual_design_delivery && result.manual_design_delivery === result.design_gap_approval?.revision &&
            window.WorkbenchCompanion.validCaseUrl(result.agiletc_url)) {
          line(links,'已按人工确认同步设计。审核缺口仍保留，未自动评审或启动测试。可核对飞书查看下一步。','p');
        }
        addFeishuCheck(result);
      }
      if (/^[a-f0-9]{64}$/.test(result.id || '') && (correction ||
          (result.status === 'completed' && result.design_node === 'completed' && result.design?.source_id))) {
        const refresh = result.material_refresh;
        const refreshBox = line(links, '', 'div');
        refreshBox.className = 'wb-design-refresh';
        const stateLabels = {queued: '正在重新读取 PRD 和 Figma', blocked: '上次重读材料或生成草稿时受阻',
          draft_ready: '新版材料已读，草稿已生成'};
        if (refresh) {
          const count = Number.isInteger(refresh.case_count) ? refresh.case_count + ' 条用例' : '';
          const figures = Number.isInteger(refresh.figma_frame_count) ? 'Figma ' + refresh.figma_frame_count + ' 张' : '';
          const photos = Number.isInteger(refresh.prd_image_count) ? 'PRD 图片 ' + refresh.prd_image_count + ' 张' : '';
          const reason = refresh.status === 'blocked' && refresh.reason === 'design_failed' && refresh.design
            ? window.WorkbenchCompanion?.designFailure?.(refresh.design)
            : refresh.reason ? refreshReason(refresh.reason, refresh.scope_reason) : '';
          const note = line(refreshBox, [stateLabels[refresh.status], count, figures, photos, reason].filter(Boolean).join(' · '));
          if (refresh.status === 'blocked') note.className = 'wb-design-blocked';
          if (refresh.review_node === 'not_configured') line(refreshBox, '飞书流程无独立测试用例评审节点');
          if (refresh.review_node === 'unverified') line(refreshBox, '未能确认测试评审节点，请重新核对飞书状态');
          if (refresh.figma_unavailable?.length) line(refreshBox, '部分 Figma 引用未能读取 · ' +
            [...new Set(refresh.figma_unavailable.map(item => refreshReason(item?.reason)))].join('、'));
          if (refresh.review_gaps?.length) {
            line(refreshBox, '本轮草稿待复核');
            addReviewGaps(refreshBox, refresh.review_gaps);
          }
          if (/^[a-f0-9]{64}$/.test(refresh.design?.source_id || '')) {
            line(refreshBox, '查看本轮草稿和材料', 'a').href = '?design_source=' + refresh.design.source_id;
          }
        }
        const controls = correction ? line(refreshBox, '', 'div') : refreshBox;
        if (correction) {
          controls.dataset.renewCompletedDesign = '';
          controls.hidden = true;
          if (refresh?.status !== 'queued') {
            line(refreshBox, '重新核对飞书状态后，可用最新材料生成草稿。保留原稿和已确认口径，不会自动更新链接或推进节点。');
          }
        }
        let focus;
        if (refresh?.status !== 'queued') {
          const focusLabel = line(controls, '本轮关注点（可选）', 'label');
          focus = line(focusLabel, '', 'textarea');
          focus.maxLength = 500;
          focus.value = refresh?.focus || '';
        }
        const reload = line(controls, '重新读取 PRD/Figma 并生成草稿', 'button');
        reload.type = 'button';
        reload.disabled = refresh?.status === 'queued';
        reload.onclick = async () => {
          const active = ++generation;
          reload.disabled = true;
          try {
            const receipt = await apiRequest('/platform/requirement-design/command/refresh-materials', {
              method: 'POST', body: {id: result.id, ...(focus?.value.trim() ? {focus: focus.value.trim()} : {})},
            });
            if (!current() || active !== generation) return;
            render(receipt);
            window.setTimeout(() => poll(result.id, active), 1200);
          } catch (error) {
            if (!current() || active !== generation) return;
            line(refreshBox, error.message || '材料复读未提交，请刷新后重试。');
            reload.disabled = false;
          }
        };
      }
      if (result.material_references?.length) {
        const references = line(links, '', 'details');
        line(references, '查看示意材料', 'summary');
        for (const item of result.material_references) line(references, item.source + ' · ' + item.text);
      }
      const designRun = result.design?.design_id;
      const coverageReview = result.coverage_review;
      const reviewedFindings = coverageReview?.run && coverageReview.run === designRun ? coverageReview.findings || {} : {};
      if (Object.keys(reviewedFindings).length) {
        const trace = line(links, '', 'details');
        line(trace, '查看已保存的审计复核', 'summary');
        for (const item of Object.values(reviewedFindings)) {
          line(trace, item.clause + ' · ' + item.excerpt + ' · ' + item.note);
        }
      }
      if (result.status === 'prd_design_coverage_pending' && designRun && result.id) {
        for (const finding of result.coverage_review_findings || []) {
          const sources = (finding.sources || []).filter(ref => /^P[1-9][0-9]*$/.test(ref));
          if (!sources.length || reviewedFindings[finding.id]) continue;
          const details = line(links, '', 'details');
          line(details, '复核审计判定 · ' + finding.title, 'summary');
          line(details, finding.reason);
          const sourceLabel = line(details, '原文材料 ', 'label');
          const source = line(sourceLabel, '', 'select');
          for (const ref of sources) {
            line(source, ref, 'option').value = ref;
          }
          const quoteLabel = line(details, '支持当前断言的原文 ', 'label');
          const quote = line(quoteLabel, '', 'textarea');
          quote.maxLength = 1000;
          const noteLabel = line(details, '复核说明 ', 'label');
          const note = line(noteLabel, '', 'textarea');
          note.maxLength = 500;
          const feedback = line(details, '');
          feedback.setAttribute('role', 'status');
          const save = line(details, '保存复核并重新核对', 'button');
          save.type = 'button';
          save.onclick = async () => {
            if (!quote.value.trim() || !note.value.trim()) {
              feedback.textContent = '请填写原文和复核说明。';
              return;
            }
            const active = ++generation;
            save.disabled = true;
            try {
              const reply = await apiRequest('/platform/requirement-design/command/coverage-review', {
                method: 'POST', body: {id: result.id, run: designRun, finding: finding.id,
                  clause: source.value, quote: quote.value.trim(), note: note.value.trim()},
              });
              if (!current() || active !== generation) return;
              render(reply);
              output.textContent += ' · 复核已保存，平台正在重新核对';
              window.setTimeout(() => poll(result.id, active), 1200);
            } catch (error) {
              if (!current() || active !== generation) return;
              feedback.textContent = error.message || '复核未保存，请刷新后重试。';
              save.disabled = false;
            }
          };
        }
      }
      if (/^uib_[a-f0-9]{32}$/.test(result.retest_batch || '')) {
        bindEvidence(line(links, '查看原断言复测证据', 'a'), result.retest_batch, result.report_revision, result.verified_retest_attempt);
      }
      if (canApi && result.api_design) renderApiDesign(links, result.api_design, result);
      const joint = result.joint_api || result.lifecycle_execution?.joint_api;
      if (canApi && joint && !result.qa_report?.joint_api) {
        renderJoint(links,commandJoint(result));
      }
      if (focusApiDesign && canApi && result.id === query.get('requirement_command')) {
        focusApiDesign = false;
        const target = links.querySelector('[data-api-design]') ||
          line(links, '原任务暂无可核对的接口场景，请先核对需求材料和用例设计进度。', 'p');
        target.tabIndex = -1;
        requestAnimationFrame(() => {
          if (current() && target.isConnected) {
            target.style.scrollMarginTop = '7rem';
            target.focus({preventScroll:true});
            target.scrollIntoView({block:'start'});
          }
        });
      }
      if (result.preview && ['prepare_and_run','prepare_specified_build'].includes(result.status)) {
        const platformNames = {android: 'Android', ios: 'iOS'};
        const platforms = (result.platforms || []).map(key => platformNames[key]).filter(Boolean);
        if (platforms.length) line(links, '计划平台：' + platforms.join('、'));
        line(links, '提交后核对 QA 构建和设备，再执行冒烟。');
        if (canApi) line(links, result.api_scope === 'not_applicable' ? '本版已登记接口不适用。' :
          result.api_scope === 'required' ? '同步执行本版已确认的 QA 接口用例。' :
          '本版接口范围待确认。真机冒烟结束后，平台会等待接口配置再推进。');
      }
      if (canApi && result.preview && result.status === 'prepare_api_tests') {
        line(links, '提交后读取 PRD，生成并执行 QA 接口用例。');
      }
      if (canApi && /^[a-f0-9-]{36}$/.test(result.api_execution_id || '')) {
        line(links, '查看接口执行报告', 'a').href = '/api-test/#/runs?executionId=' + result.api_execution_id;
      }
      if (canApi && result.api_cases?.length) {
        const list = line(links, '', 'ul');
        for (const item of result.api_cases) {
          line(list, item.name + ' · ' + ({PASSED:'通过', FAILED:'失败', BLOCKED:'阻塞'}[item.status] || item.status), 'li');
        }
      }
      if (result.preview && result.status === 'prepare_cases') {
        line(links, '提交后读取需求文档并查找设计稿。未找到可用设计稿时，任务会等待你确认。');
      }
      if (window.WorkbenchCompanion.validCaseUrl(result.agiletc_url)) {
        line(links, '查看 AgileTC 用例', 'a').href = result.agiletc_url;
      }
      for (const entry of [...(result.smoke || []), ...(result.remaining || [])]) {
        for (const batch of entry.batches || []) {
          if (!/^uib_[a-f0-9]{32}$/.test(batch.ui_batch_id)) continue;
          line(links, [batch.platform, batch.status, '查看执行报告'].filter(Boolean).join(' · '), 'a').href =
            '?ui_batch=' + batch.ui_batch_id;
        }
      }
      const hasReport = Boolean(result.qa_report || result.version_report);
      reportToggle.hidden = !hasReport;
      if (hasReport && panel.closest('.ui-practice-page')?.dataset.reportView !== 'closed') setReading(true);
      if (!hasReport) resetReading();
      if (focusSharedReport && !result.preview && hasReport) {
        const report = links.querySelector('.workbench-qa-report');
        if (report) {
          focusSharedReport = false;
          requestAnimationFrame(() => {
            if (current() && report.isConnected) report.scrollIntoView({block:'start'});
          });
        }
      }
    }
    let deliveryInProgress, selectedDesign;
    function changeTask(id) {
      ++generation;
      deliveryInProgress = coverageRenderKey = selectedDesign = null;
      resetReading();
      links.replaceChildren();
      output.textContent = '';
      const url = new URL(location.href);
      if (id) {
        url.searchParams.set('requirement_command',id);
        url.searchParams.set('workbench_view','home');
      } else url.searchParams.delete('requirement_command');
      url.searchParams.delete('report_focus');
      if (url.hash.startsWith('#qa-story=') || url.hash === '#api-design') url.hash='';
      if (url.href !== location.href) history.replaceState(history.state,'',url.href);
    }
    workbench.addEventListener('workbench:select-story', event => {
      if (!current()) return;
      clearBrief();
      const selection = event.detail;
      if (!selection) {
        changeTask();
        input.value = '';
        return;
      }
      const id = /^[a-f0-9]{64}$/.test(selection.id || '') ? selection.id : '';
      changeTask(id);
      input.value = '';
      selectedDesign = selection;
      const ticket = generation;
      selection.stillSelected = () => current() && ticket === generation;
      output.textContent = selection.title + ' · #' + selection.story +
        (id ? ' · 正在读取用例任务…' : ' · 已选择需求，暂无可展示的用例任务');
      // The version card already polls while visible. Defer the full task until the user returns.
      if (id && workbench.dataset.workbenchView === 'home') void poll(id,generation);
      else if (id) selection.pendingRead = true;
    });
    workbench.addEventListener('workbench:section-selected', event => {
      if (event.detail !== 'home' || !selectedDesign?.pendingRead || !selectedDesign.stillSelected()) return;
      selectedDesign.pendingRead = false;
      void poll(selectedDesign.id,generation);
    });
    async function poll(id, active, received) {
      if (!current() || !form.isConnected || active !== generation) return;
      let pending = true, fast = false;
      try {
        const result = received || await apiRequest('/platform/requirement-design/command?id=' + id,
          {cache:'no-store', timeoutMs:20000});
        fast = window.WorkbenchCompanion.designPending(result);
        if (!current() || active !== generation) return;
        if (result.id !== id) throw new Error();
        if (selectedDesign && (!received || result.design_story_id) && (selectedDesign.story !== result.design_story_id ||
            selectedDesign.version !== result.selection?.planning_version_id)) {
          changeTask();
          output.textContent = '任务与所选需求或版本不一致，已停止展示。请刷新需求列表。';
          return;
        }
        if (result.design_gap_approval && fast) deliveryInProgress = id;
        if (deliveryInProgress === id && result.status === 'completed' && result.design_node === 'completed'
            && !result.delivery_unverified && window.WorkbenchCompanion.validCaseUrl(result.agiletc_url)) {
          deliveryInProgress = null;
          panel.closest('.ui-practice-page')?.dispatchEvent(new Event('workbench:design-delivered'));
        }
        const key = coverageKey(result);
        if (!key || key !== coverageRenderKey) render(result);
        else {
          const control = links.querySelector('[data-pause-revision]');
          if (control && result.pause_control) control.dataset.pauseRevision = result.pause_control.revision;
          const {notice,restricted} = updateHeadline(result);
          if (!notice && !restricted && !result.preview) timeline(result);
        }
        if (result.material_refresh?.repair_draft) {
          if (result.material_refresh.status !== 'queued') return;
        } else if (window.WorkbenchCompanion.scopeNotice(result)) return;
        if (result.status === 'command_blocked' && result.reason === 'agiletc_persisted_readback_mismatch' &&
            result.delivery_checkpoint?.phase === 'submitted' && result.design_gap_approval) {
          window.setTimeout(() => poll(id, active), document.hidden ? 45000 : 12000);
          return;
        }
        if (result.design_gap_revision || (result.saved_gaps_checked && result.status === 'prd_design_coverage_pending') || (result.design_gap_approval &&
            ['design_inputs_changed','command_blocked','prd_design_coverage_pending'].includes(result.status))) return;
        if (result.status === 'draft_writeback_conflict' && result.material_refresh?.status !== 'queued') return;
        if (result.status === 'auto_smoke_submitted') {
          if (Object.values(result.smoke_results || {}).some(state =>
              ['queued','running','blocked','settling','cancelling'].includes(state))) {
            window.setTimeout(() => poll(id, active), document.hidden ? 45000 : 12000);
          }
          return;
        }
        if (result.status === 'command_paused' || /^auto_smoke_/.test(result.status) || environmentBlock(result)) return;
        pending = result.material_refresh?.status === 'queued' ||
          (result.full_lifecycle && !['qa_completed', 'lifecycle_blocked'].includes(result.status)) ||
          !['completed', 'joint_api_failed', 'defect_closed', 'smoke_blocked', 'regression_failed', 'regression_unverified', 'stage_changed', 'lifecycle_blocked',
          'qa_report_ready', 'qa_report_incomplete', 'qa_report_mapping_missing', 'qa_version_unverified',
          'qa_node_unverified', 'qa_node_owner_unverified', 'qa_report_field_occupied',
          'qa_completed', 'figma_design_synced', 'draft_writeback_conflict', 'description_changed', 'design_case_link_changed',
          'api_passed', 'api_failed', 'api_generation_failed', 'api_coverage_blocked', 'api_material_changed', 'api_scope_unconfigured',
          'case_sync_target_missing', 'design_waiting_node', 'prd_only_design_ready', 'prd_sync_waiting_node'].includes(result.status);
      } catch (error) {
        if (active !== generation || !current()) return;
        if ([401,403,404].includes(error.status)) {
          ++generation;
          resetReading();
          links.replaceChildren();
          output.textContent = '原任务已不可访问，请检查账号和权限。';
          return;
        }
        output.textContent = '任务状态查询失败，正在重试。';
      }
      if (pending) window.setTimeout(() => poll(id, active), document.hidden ? 45000 : fast ? 4000 : 12000);
    }
    async function findDesign() {
      if (!current() || button.disabled) return;
      const memo = note.value.trim();
      if (privateNote(memo)) {
        output.textContent = '请从测试说明移除密码、验证码或其他凭据。';
        return;
      }
      const query = window.WorkbenchCompanion.designQuery(input.value);
      if (!query) {
        output.textContent = '请输入飞书需求名称、编号或详情链接。';
        input.focus();
        return;
      }
      const active = ++generation;
      const original = input.value;
      const fresh = () => current() && active === generation && input.value === original && note.value.trim() === memo;
      resetReading();
      links.replaceChildren();
      output.textContent = '正在查找可读需求，包含历史版本，不会生成用例…';
      find.disabled = true;
      try {
        const reply = await apiRequest('/platform/requirement-design/command', {method:'POST',timeoutMs:60000,body:{command:query,lookup_design:true}});
        if (!fresh()) return;
        if (!reply.matches?.length) {
          output.textContent = reply.reason ? window.WorkbenchCompanion.scopeReason(reply.reason) :
            ({feishu_unavailable:'飞书暂时无法读取，请稍后再查。',project_not_configured:'请先配置飞书项目和账号。'}[reply.status] ||
             '已接入的飞书项目里没有匹配的可读需求。请核对关键词，或粘贴需求详情链接。');
          return;
        }
        output.textContent = (reply.partial ? '部分需求未能读取，可用详情链接直接查找。' : '找到 ' + reply.matches.length + ' 个匹配项。') +
          '已包含历史需求。请选择需求和规划版本，确认前不会生成。';
        const choices = line(links,'','div');
        choices.dataset.designChoices = '';
        choices.style.cssText = 'display:grid;gap:10px;grid-column:1/-1;overflow-wrap:anywhere;max-height:55vh;overflow-y:auto;overscroll-behavior:contain';
        const labels = [];
        for (const candidate of reply.matches) {
          const parsed = window.WorkbenchCompanion.parse(candidate.link);
          if (!parsed || parsed.story !== candidate.story) continue;
          const row = line(choices,'','article');
          row.className = 'workbench-version-links';
          row.style.cssText = 'padding:8px 12px;border:1px solid #dbe4f1;border-radius:8px;align-items:center;flex-wrap:wrap';
          const title = line(row, candidate.title + ' · #' + candidate.story, 'a');
          title.style.flex = '1 1 310px';
          title.href = candidate.link;
          title.target = '_blank';
          title.rel = 'noopener noreferrer';
          let label = candidate.version ? [candidate.version_label, '版本 #' + candidate.version].filter(Boolean).join(' · ') : '请先在飞书补充规划版本';
          const subtitle = line(row, label, 'span');
          if (candidate.version) labels.push(versions => {
            const matches = window.WorkbenchCompanion.resolve(versions, {...parsed,version:candidate.version});
            if (matches.length !== 1) return;
            const {version,item} = matches[0];
            if (version.title) {
              label = version.title + ' · #' + candidate.version;
              subtitle.textContent = label;
            }
            const previous = item.commands?.design_cases;
            if (previous?.selection?.planning_version_id === candidate.version && /^[a-f0-9]{64}$/.test(previous.id)) {
              line(row,'查看原任务','a').href = '?workbench_view=home&requirement_command=' + previous.id;
            }
          });
          if (candidate.read_only_reason) {
            line(row, '仅查看 · ' + window.WorkbenchCompanion.scopeReason(candidate.read_only_reason), 'strong');
            continue;
          }
          if (candidate.completed || !candidate.version) {
            if (candidate.completed) line(row,'设计已完成，不重复提交','strong');
            continue;
          }
          const select = line(row, '选择此需求', 'button');
          select.type = 'button';
          select.onclick = () => {
            if (!fresh()) return;
            const modal = line(row,'','dialog');
            modal.className = 'wb-submit-plan';
            modal.setAttribute('aria-label','确认生成用例');
            modal.onclose = () => modal.remove();
            line(modal, candidate.title, 'h3');
            line(modal, '#' + candidate.story + ' · ' + label);
            if (memo) line(modal, '仅加入这条需求的测试计划 · ' + maskedNote(memo));
            line(modal,'读取需求文档及设计稿。没有文档时使用飞书描述。只有标题时，可确认按标题生成草稿，再单独确认同步。');
            line(modal,'按飞书业务线和规划版本匹配用例目录。首次匹配会等你确认再同步，已有任务可查看进度。不发起测试。');
            if (!candidate.active) line(modal,'设计节点暂未开启，生成后会等待节点开启。');
            const controls = line(modal,'','div');
            controls.className = 'workbench-version-links';
            const back = line(controls,'返回选择','button');
            back.type = 'button';
            back.onclick = () => modal.close();
            const confirm = line(controls,'生成并同步用例','button');
            confirm.type = 'button';
            confirm.onclick = async () => {
              if (!fresh() || confirm.disabled) return;
              confirm.disabled = true;
              modal.close();
              button.disabled = preview.disabled = find.disabled = true;
              choices.inert = true;
              output.textContent = '正在核对所选需求和原有任务…';
              try {
                const response = await apiRequest('/platform/requirement-design/command', {method:'POST', timeoutMs:memo ? 90000 : 60000, body:{
                  command:candidate.link, version_case_design:candidate.version,
                  ...(memo ? {test_note:maskedNote(memo)} : {}),
                  ...(candidate.version_choices ? {version_choices:candidate.version_choices} : {})
                }});
                if (!fresh()) return;
                if (/^[a-f0-9]{64}$/.test(response.id || '')) {
                  changeTask(response.id);
                  selectedDesign = {story:candidate.story,version:candidate.version};
                  output.textContent = candidate.title + ' · 正在核对原任务…';
                  void poll(response.id,generation);
                  return;
                }
                render(response);
              } catch (error) {
                if (fresh()) output.textContent = noteErrors.get(error.message) || error.message || '暂时无法确认是否提交，请在需求页核对原任务。';
              } finally {
                choices.inert = false;
                button.disabled = preview.disabled = find.disabled = false;
              }
            };
            modal.showModal();
          };
        }
        if (labels.length) form.closest('.ui-practice-page')?.dispatchEvent(
          new CustomEvent('workbench:design-labels', {detail:versions => {
            if (fresh() && choices.isConnected) labels.forEach(update => update(versions));
          }}));
      } catch (error) {
        if (fresh()) output.textContent = error.message || '飞书查询暂未成功，请重试。';
      } finally {
        find.disabled = false;
      }
    }
    find.onclick = findDesign;
    workbench.addEventListener('workbench:lookup-design', event => {
      clearBrief();
      changeTask();
      input.value = event.detail;
      void findDesign();
      form.scrollIntoView?.({block:'nearest'});
    });
    async function send(previewOnly, smokeTicket, installNotice) {
      if (!current() || button.disabled || !form.reportValidity()) return;
      const command = input.value.trim();
      const memo = note.value.trim();
      if (memo) noteCommand = command;
      if (privateNote(memo)) {
        output.textContent = '请从测试说明移除密码、验证码或其他凭据。';
        return;
      }
      if (!previewOnly && !memo && command && !/^(?:https?:|#qa-story=)/i.test(command) &&
          !/(?:生成|执行|检查|查询|帮我|测试一下|跑一下|重跑|预览|提测|用例|进度|进展|报告|提单|复测|回归|冒烟|测试需求|请|查一下|测到|哪了|下一步|怎么|什么|[？?]|Build |^测|^跑|^查|^看)/i.test(command)) return findDesign();
      if (!previewOnly && /(?:生成|编写|设计)(?:这条需求的)?(?:测试)?用例/.test(command) &&
          !/(?:接口|冒烟|回归|执行|报告|评审|同时|全流程)/.test(command)) return findDesign();
      if (/^(?:https?:|#qa-story=)/i.test(input.value.trim())) {
        const page = form.closest('.ui-practice-page');
        if (!window.WorkbenchCompanion?.parse(input.value) || !page?.querySelector('.wb-queue')) {
          output.textContent = '请粘贴飞书项目中的需求链接。生成版本报告请先选下方的“生成版本测试报告”。';
          return;
        }
        changeTask();
        output.textContent = '只查看需求进度，没有提交测试。';
        page.dispatchEvent(new CustomEvent('workbench:find-story', {detail:input.value.trim()}));
        return;
      }
      const active = ++generation;
      button.disabled = preview.disabled = true;
      resetReading();
      output.textContent = '正在查找需求和飞书进度…';
      links.replaceChildren();
      try {
        const result = await apiRequest('/platform/requirement-design/command', {
          method: 'POST', timeoutMs: memo ? 90000 : 60000, body: {command: input.value, ...(previewOnly ? {preview: true} : {}),
            ...(memo ? {test_note:maskedNote(memo)} : {}),
            ...(smokeTicket ? {confirm_smoke: smokeTicket} : {}),
            ...(installNotice ? {install_notice: installNotice} : {})},
        });
        if (!current()) return;
        if (active !== generation || input.value.trim() !== command) return;
        if (['requirement_not_found','ambiguous_requirement'].includes(result.status)) {
          if (!previewOnly && result.intent === 'design_cases') {
            button.disabled = false;
            return findDesign();
          }
          if (result.intent === 'run_tests') {
            output.textContent = (result.status === 'ambiguous_requirement' ? '匹配到多个需求' : '未找到可执行的需求') +
              '。请在「我的需求」核对完整标题和测试冒烟节点，未启动测试。';
            return;
          }
        }
        render(result);
        if (!previewOnly && !window.WorkbenchCompanion.scopeNotice(result) && /^[a-f0-9]{64}$/.test(result.id || '')) {
          window.setTimeout(() => poll(result.id, active), result.status === 'queued' ? 900 : 12000);
        }
      } catch (error) {
        if (!current() || active !== generation) return;
        const detail = new Map([
          ...noteErrors,
          ['model_timeout', '指令解析超时，未创建任务。请稍后再试。'],
          ['unclear_requirement', '未能识别需求，请保留完整的飞书需求标题。'],
          ['unclear_intent', '未能识别操作，请先选择指令框下方的动作。'],
          ['specified_build_required', '请使用「指定包回归」并填写明确的构建编号。'],
          ['飞书需求列表暂不可用', '飞书需求列表暂不可用，未创建任务。'],
          ['飞书节点暂不可用', '无法读取飞书节点，未创建任务。'],
        ]).get(error.message);
        output.textContent = detail || (error.status === 403 ? '当前账号无权执行此操作，请核对项目权限。'
          : /^(model_http_\d+|model_request_failed|missing_key|invalid_(model|model_response|command_result))$/.test(error.message)
          ? '指令解析服务暂不可用，未创建任务。请检查模型配置或稍后再试。'
          : previewOnly ? '计划预览失败，未提交任务。' : '未能确认指令提交结果，请先查看任务记录，避免重复提交。');
      } finally {
        button.disabled = preview.disabled = false;
      }
    }
    input.addEventListener('input', () => {
      if (note.value && ((noteCommand && noteCommand !== input.value.trim()) ||
          links.childElementCount || find.disabled || button.disabled || selectedDesign || input.value === '')) clearBrief();
      if (selectedDesign || links.childElementCount || find.disabled || button.disabled ||
          new URLSearchParams(location.search).has('requirement_command')) {
        changeTask();
        output.textContent = '输入已变更，请重新查找需求。';
      }
      preview.textContent = /^生成版本测试报告[：:]\s*https:\/\/project\.feishu\.cn\//.test(input.value.trim())
        ? '预览版本报告' : '预览计划';
      button.textContent = window.WorkbenchCompanion?.parse(input.value) ? '查看进度' : '提交指令';
    });
    preview.onclick = () => send(true);
    form.onsubmit = event => { event.preventDefault(); void send(false); };
    const currentJob = !linkedStory && query.get('requirement_command');
    const evidenceKey = query.get('qa_evidence_report');
    if (!linkedStory && !currentJob && /^[0-9a-f]{64}$/.test(evidenceKey || '')) {
      const active = ++generation;
      output.textContent = '正在读取归档报告…';
      queueMicrotask(async () => {
        try {
          const data = await apiRequest('/platform/requirement-design/evidence-report?digest=' + evidenceKey,
            {cache:'no-store'});
          if (!current() || active !== generation) return;
          if (data.digest !== evidenceKey || typeof data.html !== 'string' || !data.html) throw new Error();
          const frame = line(links, '', 'iframe');
          frame.title = '需求测试报告';
          frame.setAttribute('sandbox','allow-popups allow-popups-to-escape-sandbox');
          frame.style.cssText = 'width:100%;height:calc(100dvh - 150px);min-height:360px;border:0;display:block;grid-column:1/-1';
          frame.srcdoc = data.html;
          reportToggle.hidden = false;
          output.textContent = '归档报告 · 以报告标注的统计时间为准';
          setReading(true);
        } catch (_) {
          if (current() && active === generation) output.textContent = '无法读取这份归档报告，请核对链接和应用查看权限。';
        }
      });
    }
    if (/^[a-f0-9]{64}$/.test(currentJob || '')) {
      output.textContent = '正在读取原测试任务…';
      const active = ++generation;
      queueMicrotask(() => void poll(currentJob, active));
    } else if (/^https:\/\/project\.feishu\.cn\/[\w-]+\/[\w-]+\/detail\/[1-9][0-9]{0,19}$/.test(versionReport || '')) {
      input.value = '生成版本测试报告：' + versionReport;
      queueMicrotask(() => void send(false));
    }
    return command => {
      if (!current() || button.disabled) return;
      if (!reportToggle.hidden) setReading(false);
      input.value = command;
      input.dispatchEvent(new Event('input'));
      input.focus();
    };
  }
  function attachLatest(section,allowed) {
    const limit = 5;
    const heading = section.querySelector('h2');
    const header = line(section,'','header');
    header.className = 'workbench-recent-header';
    header.append(heading);
    if (canAccessWorkflow('ui_reports')) {
      const all = line(header,'我的真机报告','button');
      all.className = 'workbench-recent-all';
      all.type = 'button';
      all.onclick = () => {
        if (allowed() && section.isConnected && canAccessWorkflow('ui_reports')) activateWorkflow('ui_reports');
      };
    }
    const failedOnly = line(header, '仅看失败', 'button');
    failedOnly.type = 'button';
    failedOnly.hidden = true;
    failedOnly.setAttribute('aria-pressed', 'false');
    failedOnly.onclick = () => {
      if (!allowed() || !section.isConnected) return;
      const filter = failedOnly.getAttribute('aria-pressed') !== 'true';
      failedOnly.setAttribute('aria-pressed', String(filter));
      for (const row of list.children) row.hidden = filter && row.dataset.state !== 'failed';
    };
    line(section, '我发起的最近 ' + limit + ' 次已结束真机测试').className = 'workbench-version-meta';
    const list = document.createElement('div');
    list.className = 'workbench-recent-runs';
    section.append(list);
    const load = async () => {
      if (!allowed()) return;
      list.textContent = '正在读取我的真机测试结果…';
      try {
        const data = await apiRequest('/ui-executions?scope=own&limit=20');
        if (!allowed() || !section.isConnected) return;
        list.replaceChildren();
        const terminal = (data.items || []).filter(row=>row.execution_settled && /^uib_[a-f0-9]{32}$/.test(row.ui_batch_id));
        const recent = terminal.slice(0, limit);
        failedOnly.hidden = !recent.some(row => row.status === 'failed');
        for (const row of recent) {
          const state = {passed:'通过',failed:'失败',cancelled:'已取消',interrupted:'已中断'}[row.status] || '已结束';
          const names = (row.case_names || []).slice(0,1).join('') || row.app_name || 'UI 回归';
          const device = (row.devices || []).map(d=>d.name).filter(Boolean).join('、');
          const when = new Date(row.created_ns/1000000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',timeZone:'Asia/Shanghai'});
          const link = line(list,'','a');
          link.dataset.state = row.status;
          const badge=line(link,state,'strong');
          badge.className='workbench-result-state';
          badge.dataset.state=row.status;
          const description=line(link,'','span');
          line(description,names,'strong');
          const cases = Number.isInteger(row.case_count) && row.case_count > 0 ? row.case_count + ' 条用例' : '';
          line(description,[row.app_name, device, when+'（北京）', cases].filter(Boolean).join(' · '),'small');
          line(link,'查看报告 ›','span').className = 'workbench-recent-action';
          link.href = '?ui_batch=' + row.ui_batch_id;
        }
        if (!terminal.length) line(list,'最近 20 次真机执行中暂无已结束的记录。');
      } catch (_) {
        if (!allowed() || !section.isConnected) return;
        list.textContent = '真机测试结果暂时无法读取。';
        line(list,'重试','button').onclick = load;
      }
    };
    load();
  }
  return {attachLatest,renderJoint,bindEvidence,attach(page,current) {
    const brief = document.createElement('section');
    brief.className = 'workbench-project workbench-command';
    brief.dataset.workbenchAreas = 'home';
    const setCommand = attachCommand(brief, current, () => openTodos?.(), page);
    const openTodos = window.WorkbenchVersions?.attach(page, current, command => {
      if (!setCommand || !current()) return;
      page.dispatchEvent(new CustomEvent('workbench:section', {detail: 'home'}));
      setCommand(command);
    });
    if (!setCommand && openTodos) {
      const heading = line(brief, '', 'header');
      heading.className = 'workbench-command-heading';
      line(heading, '我的需求', 'h2');
      const todo = line(heading, '看我的待办', 'button');
      todo.type = 'button';
      todo.onclick = openTodos;
    }
    const cards = page.querySelector('.ui-practice-tasks');
    if (brief.hasChildNodes()) cards?.after(brief);

    const panel = document.createElement('section');
    panel.className = 'workbench-project';
    panel.dataset.workbenchAreas = 'requirements tools';
    panel.id = 'workbench-req-progress';
    page.append(panel);
    const refresh = attachRecent(panel,current);
    attachIntake(panel,current,refresh);
    if (!panel.hasChildNodes()) panel.remove();

    attachDailyRegression(cards, current);
    if (cards && hasPermission('ui.view')) {
      const versionPanel = page.querySelector('.workbench-versions');
      if (versionPanel) versionPanel.id = 'workbench-version-progress';
      const card = line(cards,'','article');
      card.dataset.entry = 'release';
      line(card,'需求 / 发版','h2');
      line(card,'查看需求进度、验收提测包，并按飞书版本准备测试报告。');
      const navigate = (label, destination) => {
        const action = line(card,label,'button');
        action.type = 'button';
        action.setAttribute('aria-controls',destination.id);
        action.onclick = () => {
          if (!current() || !hasPermission('ui.view') || !destination.isConnected) return;
          page.dispatchEvent(new CustomEvent('workbench:section',{detail:'requirements'}));
          if (destination === versionPanel) page.dispatchEvent(new CustomEvent('workbench:locate-version'));
          const heading = destination.querySelector('h2');
          if (heading) {
            heading.tabIndex = -1;
            heading.focus({preventScroll:true});
            heading.scrollIntoView({block:'start'});
          }
        };
      };
      if (panel.isConnected) navigate('查看需求进度',panel);
      if (versionPanel) navigate('查看版本进度',versionPanel);
      if (canAccessWorkflow('ui_builds')) {
        const builds = line(card, '发包验收', 'button');
        builds.type = 'button';
        builds.onclick = () => { if (current() && canAccessWorkflow('ui_builds')) activateWorkflow('ui_builds'); };
      }
      cards.prepend(card);
    }

    const tools = document.createElement('section');
    tools.className = 'workbench-project';
    tools.dataset.workbenchAreas = 'tools';
    page.append(tools);
    attachVisual(tools,current);
    attachLogs(tools,current);
    if (!tools.hasChildNodes()) tools.remove();
  }};
})();
