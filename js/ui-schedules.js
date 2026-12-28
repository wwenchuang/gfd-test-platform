(() => {
  'use strict';
  const platformName = {android:'Android', ios:'iOS'};
  const deviceKey = t => JSON.stringify([t.platform, t.runner_id, t.device_id]);
  const dueFormat = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false});

  const runStates = {passed:'通过', failed:'存在失败', blocked:'受阻', stopped:'提前结束',
    running:'执行中', error:'调度异常'};
  const outcomes = {passed:'通过', failed:'失败', timeout:'超时', blocked:'受阻', interrupted:'中断',
    cancelled:'取消', skipped:'跳过', pending:'未执行', queued:'排队', running:'执行中', cancelling:'取消中', unknown:'待核对'};

  function appendText(parent, tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  }

  function reportLink(parent, label, batchId, attemptId, historySelection) {
    const query = new URLSearchParams({ui_batch:batchId});
    if (attemptId) query.set('ui_attempt',attemptId);
    query.set('ui_origin','schedule');
    if (historySelection) {
      query.set('ui_schedule_platform',historySelection.platform);
      query.set('ui_schedule_date',historySelection.date);
    }
    const link = appendText(parent,'a',label);
    link.href = '?' + query;
    return link;
  }

  function renderResult(card, run, isLatest = true, historySelection) {
    const section = document.createElement('section');
    section.className = 'schedule-latest';
    card.append(section);
    const heading = document.createElement('header');
    section.append(heading);
    appendText(heading,'h3',isLatest ? '最近一次定时回归' : run.date + ' 定时回归');
    if (!run || !Object.hasOwn(runStates,run.state)) {
      appendText(section,'p',run?.state === 'restricted' ? '当前账号无权查看本轮执行结果。' :
        run ? '调度回执暂时无法读取，请刷新。' : '暂无正式调度记录。');
      return;
    }
    const status=appendText(heading,'span',runStates[run.state]);
    status.className='schedule-pill';
    status.dataset.outcome=run.state;
    const slot = new Date(run.scheduled_at || '');
    const time = Number.isFinite(slot.getTime()) ? dueFormat.format(slot) : isLatest ? run.date : '';
    const meta=[time,run.device_name].filter(Boolean).join(' · ');
    if(meta)appendText(section,'p',meta);
    if (run.reason) appendText(section,'p',run.reason).className='schedule-reason';
    const counts=Object.entries(outcomes).filter(([key])=>run.counts?.[key]>0);
    if(counts.length){
      const stats=document.createElement('div');stats.className='schedule-counts';
      stats.setAttribute('aria-label','用例结果统计');stats.setAttribute('role','group');section.append(stats);
      const distribution = document.createElement('div');
      distribution.className = 'schedule-distribution';
      distribution.setAttribute('aria-hidden', 'true');
      section.append(distribution);
      for(const [key,label] of counts){
        const stat = appendText(stats, 'span', label + ' ');
        stat.className = 'schedule-metric';
        stat.dataset.outcome = key;
        appendText(stat, 'strong', run.counts[key]);
        const segment = appendText(distribution, 'span', '');
        segment.dataset.outcome = key;
        segment.style.flexGrow = run.counts[key];
      }
    }else appendText(section,'p','本轮暂无用例结果。');
    const batches = (run.batches || []).filter(item=>/^uib_[a-f0-9]{32}$/.test(item.batch_id || ''));
    if (batches.length) {
      const links = document.createElement('div');links.className='schedule-report-links';
      links.setAttribute('role','group');links.setAttribute('aria-label','阶段报告');section.append(links);
      for (const item of batches) reportLink(links,'查看'+item.label+'报告',item.batch_id,null,historySelection);
    }
    if (!run.failures?.length) return;
    const details = document.createElement('details');
    details.className='schedule-failures';details.open = true;section.append(details);
    appendText(details,'summary','失败与受阻用例（'+run.failures.length+'）');
    const list = document.createElement('ul');details.append(list);
    for (const item of run.failures) {
      const row = document.createElement('li');list.append(row);
      const linked=batches.some(entry=>entry.batch_id===item.batch_id)&&/^[A-Za-z0-9_-]{1,128}$/.test(item.attempt_id||'');
      const entry=linked?reportLink(row,'',item.batch_id,item.attempt_id,historySelection):appendText(row,'div','');
      entry.className='schedule-failure-row';
      const label=appendText(entry,'span',item.name);
      label.className='schedule-failure-name';
      if (item.reason) appendText(label,'small',item.reason).style.display='block';
      const result=appendText(entry,'span',outcomes[item.status]||'待核对');
      result.className='schedule-pill';result.dataset.outcome=item.status;
      if(linked)appendText(entry,'span','→').setAttribute('aria-hidden','true');
      else appendText(entry,'small','暂无可打开的报告');
    }
  }

  const unconfirmed = new Map();
  function pendingRequest(key, value) {
    if (value !== undefined) {
      if (value) unconfirmed.set(key,value);
      else unconfirmed.delete(key);
      try {
        if (value) sessionStorage.setItem(key,value);
        else sessionStorage.removeItem(key);
      } catch {}
    }
    try { return sessionStorage.getItem(key) || unconfirmed.get(key); }
    catch { return unconfirmed.get(key); }
  }
  function requestId() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes,b => b.toString(16).padStart(2,'0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }
  function mount(page, {request, identity, canEdit, returnSelection}) {
    const user = identity();
    let disposed = false, sequence = 0, schedules = [], devices = [], draft = null;
    const alive = () => !disposed && page.isConnected && user === identity();
    const submitting = new Set(), runMessages = new Map();
    const intentKey = task => 'ui.schedule.run.'+JSON.stringify([user,task.platform,task.version]);
    const phoneName = task => devices.find(d => deviceKey(d.target) === deviceKey(task.target))?.name || task.target.device_id;
    const current = (d, seq) => alive() && draft === d && seq === sequence;
    const q = selector => page.querySelector(selector);
    page.classList.add('ui-simple', 'ui-schedules');
    page.innerHTML = `<header class="ui-simple-heading"><div><p>工作台 <span>/</span> UI 自动化</p><h1>定时任务</h1></div>
      <div class="schedule-page-actions">
        <button type="button" class="btn-sm" data-refresh>刷新</button>
        <button type="button" class="btn-sm" data-schedule-nav aria-controls="workflow-nav" aria-expanded="false">全部导航</button>
      </div></header>
      <p class="ui-simple-intro">智小白 3D 每日 UI 回归 · 北京时间（UTC+8） · 执行时使用已选基线的最新发布版</p>
      <p role="status" aria-live="polite" data-message></p>
      <section class="schedule-cards" aria-label="每日回归任务"></section>
      <section class="schedule-editor" aria-label="定时任务配置" hidden></section>`;
    const host = q('.schedule-editor');
    const navigation = q('[data-schedule-nav]');
    navigation.onclick = () => navigation.setAttribute('aria-expanded', String(navigation.getAttribute('aria-expanded') !== 'true'));
    const message = (text, error = false) => {
      q('[data-message]').textContent = text;
      q('[data-message]').classList.toggle('schedule-error', error);
    };
    function confirmLeave() {
      if (draft?.saving) return false;
      return !draft?.dirty || window.confirm('当前定时任务有未保存的修改，确认放弃修改吗？');
    }
    async function manualRun(task) {
      if (!alive() || !canEdit() || !schedules.includes(task) || submitting.has(task.platform) || draft?.saving) return;
      const key = intentKey(task), pending = pendingRequest(key);
      const platform = platformName[task.platform];
      const active = task.cases.filter(c => !c.deferred);
      const physical = active.some(c => c.filename === '关节龙打印.yaml');
      const prompt = (pending ? '将使用上次请求编号重试。' : '')
        +'按已保存配置在 '+phoneName(task)+' 上执行 '+platform+' 每日回归的 '+active.length+' 条基线？'
        +(physical?' 此次包含关节龙真实打印。':'')+(draft?.dirty?' 当前未保存的修改不会用于本次执行。':'');
      if (!active.length || !window.confirm(prompt)) return;
      const id = pending || requestId();
      submitting.add(task.platform);
      pendingRequest(key,id);
      runMessages.set(task.platform,'正在提交手动执行…');
      updateRun(task);
      try {
        const result = await request('/ui-schedules/'+task.platform+'/run',{
          method:'POST',body:{version:task.version,request_id:id},timeoutMs:30000
        });
        if (!result?.ok || !result.run_id) throw new Error('缺少执行回执');
        pendingRequest(key,null);
        const states = {queued:'已排队',running:'执行中',finished:'已结束',failed:'执行失败'};
        runMessages.set(task.platform,'手动执行'+(states[result.status] || '已提交')+' · '+result.run_id);
      } catch (error) {
        if (error.status >= 400 && error.status < 500 && error.status !== 408) {
          pendingRequest(key,null);
          runMessages.set(task.platform,'手动执行未提交：'+error.message);
        } else {
          runMessages.set(task.platform,'提交结果待核对：'+error.message+'。请点击“核对上次执行”。');
        }
      } finally {
        submitting.delete(task.platform);
        if (alive()) {
          const saved = schedules.find(s => s.platform === task.platform);
          if (saved) updateRun(saved);
        }
      }
    }
    function updateRun(task) {
      const card = q('article[data-platform="'+task.platform+'"]');
      const run = card?.querySelector('[data-run]');
      if (!run) return;
      const pending = pendingRequest(intentKey(task));
      run.textContent = pending ? '核对上次执行' : '手动执行';
      const platform = platformName[task.platform];
      run.setAttribute('aria-label',pending ? '核对上次 '+platform+' 手动执行' : '手动执行 '+platform+' 定时任务');
      run.disabled = !task.cases.some(c => !c.deferred) || submitting.has(task.platform) || !!draft?.saving;
      card.querySelector('[data-manual-status]').textContent = runMessages.get(task.platform) || '';
    }
    function updateSummary(card, task) {
      const active = task.cases.filter(c => !c.deferred).length;
      const deferred = task.cases.length-active;
      card.querySelector('[data-summary]').textContent = phoneName(task)+' · '+active+' 条基线'+(deferred?' · '+deferred+' 条暂缓':'');
    }
    function renderRunHistory(card, task) {
      const returnDate = returnSelection?.platform === task.platform ? returnSelection.date : '';
      if (returnDate) returnSelection = null;
      const result = appendText(card, 'div', '');
      renderResult(result, task.last_run);
      const entries = (task.recent_runs || []).filter(run => /^\d{4}-\d{2}-\d{2}$/.test(run.date) &&
        Object.hasOwn(runStates, run.state));
      if (!entries.length) return;
      const history = appendText(card, 'div', '');
      history.className = 'schedule-history';
      appendText(history, 'h3', '近几轮定时回归');
      const dates = appendText(history, 'div', '');
      dates.className = 'schedule-history-dates';
      dates.setAttribute('role', 'group');
      dates.setAttribute('aria-label', '调度日期');
      const message = appendText(history, 'p', '');
      message.setAttribute('aria-live', 'polite');
      let read = 0;
      for (const entry of entries) {
        const button = appendText(dates, 'button', '');
        button.type = 'button';
        button.dataset.outcome = entry.state;
        button.setAttribute('aria-pressed', String(entry.date === task.last_run?.date));
        appendText(button, 'time', entry.date.slice(5).replace('-', '/')).dateTime = entry.date;
        appendText(button, 'span', runStates[entry.state]);
        button.onclick = async () => {
          if (!alive() || !card.isConnected || button.getAttribute('aria-pressed') === 'true' && !message.textContent) return;
          const sequence = ++read;
          const isLatest = entry.date === task.last_run?.date;
          const current = () => alive() && card.isConnected && sequence === read;
          message.textContent = isLatest ? '' : '正在读取 ' + entry.date + ' 的结果…';
          try {
            const response = isLatest ? {ok:true, run:task.last_run} :
              await request('/ui-schedules/'+task.platform+'/history?'+new URLSearchParams({date:entry.date}));
            if (!current()) return;
            if (!response?.ok || response.run?.date !== entry.date) throw Error('未找到匹配的调度结果。');
            result.replaceChildren();
            renderResult(result, response.run, isLatest, isLatest ? null : {platform:task.platform,date:entry.date});
            if (Object.hasOwn(runStates,response.run.state)) {
              button.dataset.outcome = response.run.state;
              button.querySelector('span').textContent = runStates[response.run.state];
            }
            for (const item of dates.children) item.setAttribute('aria-pressed', String(item === button));
            message.textContent = '';
          } catch (error) {
            if (current()) message.textContent = entry.date + ' 读取失败 · ' + error.message;
          }
        };
        if (entry.date === returnDate) {
          button.focus();
          void button.onclick();
        }
      }
    }
    function renderCards() {
      const cards = q('.schedule-cards');
      cards.replaceChildren();
      for (const task of schedules) {
        const card = document.createElement('article');
        card.dataset.platform = task.platform;
        card.innerHTML = `<header class="schedule-card-head"><h2></h2><strong class="schedule-time"></strong></header>
          <div class="schedule-card-meta"><p data-summary></p><p data-next></p></div>`;
        cards.append(card);
        renderRunHistory(card, task);
        const actions = appendText(card, 'footer', '');
        actions.className = 'schedule-card-actions';
        const action = appendText(actions, 'button', '');
        action.className = 'btn-sm';
        action.type = 'button';
        const title = platformName[task.platform]+' 每日回归';
        card.querySelector('h2').textContent = title;
        card.querySelector('.schedule-time').textContent = task.time;

        updateSummary(card, task);
        const due = new Date(task.next_run_at);
        card.querySelector('[data-next]').textContent = '下次执行 '+(task.next_run_at && Number.isFinite(due.getTime()) ? dueFormat.format(due) : '待确认');
        action.textContent = canEdit() ? '编辑任务' : '查看任务';
        action.setAttribute('aria-label', (canEdit()?'编辑 ':'查看 ')+platformName[task.platform]+' 定时任务');
        action.disabled = draft?.platform === task.platform || !!draft?.saving;
        action.onclick = () => { if (confirmLeave()) open(task); };
        if (canEdit() && hasPermission('ui.execute')) {
          const inspect = appendText(actions, 'button', '检查能否执行');
          inspect.type = 'button';
          inspect.dataset.inspect = '';
          inspect.className = 'btn-sm';
          inspect.title = '只检查已保存的用例和手机，不启动回归';
          const note = appendText(card, 'p', '');
          note.setAttribute('role','status');
          note.className = 'schedule-run-note';
          inspect.onclick = async () => {
            if (!alive() || inspect.disabled || !card.isConnected) return;
            inspect.disabled = true;
            note.dataset.check = 'checking';
            note.textContent = '正在检查已保存的用例、手机连接和占用情况，不会启动回归…';
            try {
              const result = await request('/ui-schedules/'+task.platform+'/readiness?'+new URLSearchParams({version:task.version}));
              if (!alive() || !card.isConnected) return;
              const count = task.cases.filter(c => !c.deferred).length;
              if (result.ready !== true || result.version !== task.version || result.platform !== task.platform ||
                  result.case_count !== count || result.deferred_count !== task.cases.length-count || !count)
                throw new Error('检查结果与当前计划不一致，请刷新后重试。');
              const deferred = result.deferred_count ? '，另有 '+result.deferred_count+' 条暂缓' : '';
              note.dataset.check = 'ready';
              note.textContent = '当前预检通过 · '+count+' 条可执行'+deferred+'。未启动回归，定时执行前会再次检查。';
            } catch (error) {
              note.dataset.check = 'blocked';
              if (alive() && card.isConnected) note.textContent = '预检未通过 · '+(error.message || '请稍后再试。');
            } finally { inspect.disabled = false; }
          };
        }
        if (canEdit()) {
          const run = document.createElement('button'), status = document.createElement('p');
          run.dataset.run = '';
          run.type = 'button';
          run.className = 'btn-sm';
          run.onclick = () => manualRun(task);
          status.dataset.manualStatus = '';status.setAttribute('role','status');status.className='schedule-run-note';
          actions.append(run);
          card.append(status);
        }
        updateRun(task);
      }
    }
    async function refresh() {
      if (!alive() || !confirmLeave()) return;
      const seq = ++sequence;
      if (draft) host.querySelector('fieldset').disabled = true;
      q('[data-refresh]').disabled = true;
      message('正在读取定时任务…');
      try {
        const data = await request('/ui-schedules');
        if (!alive() || sequence !== seq) return;
        schedules = data.schedules;
        draft = null;
        host.replaceChildren();
        host.hidden = true;
        renderCards();
        message(schedules.length ? '' : '暂无可查看的定时任务。');
        if (schedules.length) loadOverviewDevices(seq);
      } catch (error) {
        if (alive() && sequence === seq) {
          message('读取失败：'+error.message, true);
          if (draft && !draft.ready && canEdit()) q('[data-retry]').hidden = false;
        }
      } finally {
        if (alive() && sequence === seq) {
          q('[data-refresh]').disabled = false;
          if (draft) host.querySelector('fieldset').disabled = false;
        }
      }
    }
    async function loadOverviewDevices(seq) {
      try {
        const data = await request('/ui-executions/devices?app_id=com.kfb.model');
        if (!alive() || seq !== sequence || !Array.isArray(data.devices)) return;
        devices = data.devices;
        for (const task of schedules) updateSummary(q('article[data-platform="'+task.platform+'"]'),task);
      } catch { /* A saved device ID remains visible when the catalog is unavailable. */ }
    }
    function updateSave(d) {
      const save = q('[data-save]');
      if (!save) return;
      const incompatible = [...d.selected].some(([id,c]) => d.available.get(id)?.revision !== c.revision);
      save.disabled = !canEdit() || !d.dirty || d.saving || !d.ready || !d.selected.size || incompatible || !q('[name=time]').validity.valid;
      q('[data-count]').textContent = '已选 '+d.selected.size+' 条基线';
    }
    function renderCases(d) {
      const list = q('[data-cases]');
      list.replaceChildren();
      const search = q('[name=filter]').value.trim().toLowerCase();
      const add = (c, incompatible) => {
        const name = c.task_name || c.filename || c.case_id;
        if (!(name+' '+(c.filename||'')+' '+(c.module||'')).toLowerCase().includes(search)) return;
        const label = document.createElement('label');
        const input = document.createElement('input');
        input.type = 'checkbox';
        if (incompatible) label.dataset.incompatible = '';
        input.checked = d.selected.get(c.case_id)?.revision === c.revision;
        input.onchange = () => {
          if (input.checked) d.selected.set(c.case_id,c);
          else d.selected.delete(c.case_id);
          d.dirty = true;
          if (incompatible || list.querySelector('[data-incompatible]')) renderCases(d);
          updateSave(d);
        };
        label.append(input, document.createTextNode(name+(incompatible?'（旧版本或当前设备不可用，请取消勾选）':'')));
        list.append(label);
      };
      for (const [id,c] of d.selected) if (d.available.get(id)?.revision !== c.revision) add(c,true);
      for (const c of d.available.values()) add(c,false);
      if (!list.children.length) list.textContent = search?'没有匹配的基线。':'这台手机暂无可运行的已发布基线。';
      updateSave(d);
    }
    function populateDevices(d) {
      const select = q('[name=device]');
      select.replaceChildren();
      const ready = devices.filter(device => device.target.platform === d.platform && device.connection_status === 'ready');
      for (const phone of ready) {
        select.add(new Option(phone.name+' · '+phone.target.runner_id+' · '+phone.target.device_id, deviceKey(phone.target)));
      }
      const key = deviceKey(d.target);
      if (!ready.some(phone => deviceKey(phone.target) === key)) {
        const unavailable = new Option(d.target.device_id+' · '+d.target.runner_id+'（当前不可用）',key);
        unavailable.disabled = true;
        select.add(unavailable);
      }
      select.value = key;
      return ready.some(phone => deviceKey(phone.target) === key);
    }
    async function loadOptions(d, reloadDevices) {
      const seq = ++sequence;
      d.ready = false;
      q('[data-cases]').textContent = '正在读取可选基线…';
      q('[data-retry]').hidden = true;
      updateSave(d);
      try {
        if (reloadDevices) {
          const data = await request('/ui-executions/devices?app_id=com.kfb.model');
          if (!current(d,seq)) return;
          devices = data.devices;
          renderCards();
        }
        if (!populateDevices(d)) throw new Error('当前配置的手机未就绪。请选择同平台的就绪手机，或恢复连接后重试。');
        const query = new URLSearchParams({runner_id:d.target.runner_id,device_id:d.target.device_id});
        const result = await request('/ui-schedules/'+d.platform+'/options?'+query);
        if (!current(d,seq)) return;
        if (!result.target || deviceKey(result.target) !== deviceKey(d.target)) throw new Error('手机连接已变化，请重新读取。');
        d.available = new Map(result.cases.map(c => [c.case_id,c]));
        // Editing keeps the selected identities when a compatible revision is published.
        for (const id of d.selected.keys()) {
          if (d.available.has(id)) d.selected.set(id,d.available.get(id));
        }
        d.ready = true;
        message('');
        renderCases(d);
      } catch (error) {
        if (!current(d,seq)) return;
        q('[data-cases]').textContent = '待核对当前手机可运行的基线。';
        q('[data-retry]').hidden = false;
        message(error.message,true);
      }
    }
    async function save(d) {
      if (!alive() || draft !== d || !canEdit() || q('[data-save]').disabled) return;
      const payload = {version:d.version,time:q('[name=time]').value,target:d.target,
        cases:[...d.selected.values()].map(({case_id,revision}) => ({case_id,revision}))};
      d.saving = true;
      host.querySelector('fieldset').disabled = true;
      q('[data-refresh]').disabled = true;
      renderCards();
      updateSave(d);
      message('正在保存…');
      try {
        const data = await request('/ui-schedules/'+d.platform, {method:'POST',body:payload});
        if (!alive() || draft !== d) return;
        schedules = schedules.map(s => s.platform === d.platform ? {...data.schedule, last_run:s.last_run, recent_runs:s.recent_runs} : s);
        draft = null;
        host.replaceChildren();
        host.hidden = true;
        message('已保存，下一次定时执行将使用新配置。');
      } catch (error) {
        if (!alive() || draft !== d) return;
        message('保存失败：'+error.message+(error.status === 409?'。请刷新后核对最新配置。':''), true);
      } finally {
        if (alive()) {
          d.saving = false;
          q('[data-refresh]').disabled = false;
          if (draft === d) {
            host.querySelector('fieldset').disabled = false;
            updateSave(d);
          }
          renderCards();
        }
      }
    }
    function caseList(container, cases) {
      const list = document.createElement('ul');
      for (const c of cases) {
        const item = document.createElement('li');
        item.textContent = c.task_name || c.filename || c.case_id;
        list.append(item);
      }
      container.append(list);
    }
    function open(task) {
      ++sequence;
      const active = task.cases.filter(c => !c.deferred);
      const deferred = task.cases.filter(c => c.deferred);
      const d = draft = {platform:task.platform,version:task.version,target:task.target,
        selected:new Map(active.map(c => [c.case_id,c])),available:new Map(),dirty:false,ready:false,saving:false};
      renderCards();
      message('');
      host.hidden = false;
      host.innerHTML = '<h2 tabindex="-1"></h2><fieldset></fieldset><div data-deferred></div>';
      host.querySelector('h2').textContent = platformName[d.platform]+' 定时任务配置';
      host.querySelector('h2').focus({preventScroll:true});
      const form = host.querySelector('fieldset');
      if (deferred.length) {
        const section = q('[data-deferred]');
        const title = document.createElement('h3');
        title.textContent = '暂缓执行（'+deferred.length+' 条）';
        section.append(title);
        caseList(section,deferred);
      }
      if (!canEdit()) {
        const info = document.createElement('p');
        info.textContent = '每天 '+task.time+' · '+task.target.device_id+' · '+task.target.runner_id+' · 当前账号仅可查看';
        form.append(info);
        caseList(form,active);
        return;
      }
      form.innerHTML = `<div class="ui-simple-filters"><label>执行时间（北京时间）<input type="time" name="time" required></label>
        <label>执行手机<select name="device"></select></label></div>
        <div class="schedule-baselines"><h3>执行基线</h3><span data-count></span>
          <label class="schedule-search">搜索基线<input type="search" name="filter" placeholder="用例名、文件名或模块"></label></div>
        <div data-cases class="schedule-cases"></div><button type="button" class="btn-sm" data-retry hidden>重新读取可选项</button>
        <div class="schedule-actions"><button type="button" class="btn-primary" data-save disabled>保存修改</button></div>`;
      q('[name=time]').value = task.time;
      q('[name=time]').oninput = () => { d.dirty = true; updateSave(d); };
      q('[name=device]').onchange = event => {
        const phone = devices.find(p => deviceKey(p.target) === event.target.value);
        if (!phone) return;
        d.target = phone.target;
        d.dirty = true;
        loadOptions(d,false);
      };
      q('[name=filter]').oninput = () => { if (d.ready) renderCases(d); };
      q('[data-save]').onclick = () => save(d);
      q('[data-retry]').onclick = () => loadOptions(d,true);
      loadOptions(d,true);
    }
    q('[data-refresh]').onclick = refresh;
    refresh();
    return {refresh,confirmLeave,dispose(){disposed = true;}};
  }
  window.UiSchedules = {mount};
})();
