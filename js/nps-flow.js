// The command owns mobile evidence. Local QA receipts never change the smoke verdict.
window.NpsFlow = (() => {
  const apiStages = {not_started:'未预约', queued:'待本机执行', running:'执行中', attention:'需核对', recorded:'已记录'};
  const pcStages = {pending:'待核对', login_required:'待登录', queued:'已预约', running:'核对中',
    deferred:'已暂缓', passed:'核对通过', failed:'未通过', blocked:'受阻'};
  const row = 'display:flex;align-items:center;flex-wrap:wrap;gap:8px';
  const spread = row + ';justify-content:space-between';
  const count = n => Number.isSafeInteger(n) && n >= 0 ? n : '—';
  const pending = new Set();

  function add(parent, tag, text, css) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (css) node.style.cssText = css;
    parent.append(node);
    return node;
  }

  function stage(grid, title, state, label) {
    const cell = add(grid,'div','','min-width:0;padding:12px;border:1px solid #dce7eb;border-radius:10px;background:white');
    const head = add(cell,'div','',spread+';margin-bottom:6px');
    add(head,'strong',title,'color:#203856;font-size:14px');
    if (label) {
      const palette = ['passed','recorded'].includes(state) ? '#e0f5ef;color:#036450'
        : ['login_required','blocked','attention','failed'].includes(state) ? '#fff2dc;color:#874700'
        : '#edf3fd;color:#365582';
      add(head,'span',label,'font-weight:600;border-radius:5px;font-size:12px;padding:2px 7px;background:'+palette);
    }
    return cell;
  }

  function mobile(grid, result, labels) {
    const cell = stage(grid,'移动端冒烟');
    for (const group of [['iPhone','Android 手机'],['iPad','Android 平板']]) {
      const devices = (result.auto_targets || []).filter(item => group.includes(item.label));
      if (!devices.length) add(cell,'div',group[0] === 'iPhone' ? '手机 · 暂无本次记录' : '平板 · 暂无本次记录');
      for (const item of devices) {
        const states = (item.batches || []).map(id=>labels[result.smoke_results?.[id]] || '等待结果');
        add(cell,'div',item.label+' · '+(states.join(' / ') || '未下发'));
      }
    }
  }

  // Keep the scene names aligned with the QA collector in deploy/web-acceptance/nps-evidence.cjs.
  const scenes = {
    stamp_home:'印章主页', home:'首页（打印机空闲）', ai_model_home:'AI 建模主页',
    cloisonne_home:'掐丝珐琅主页', puzzle_home:'拼图主页', graffiti_home:'涂鸦主页',
    graffiti_edit:'涂鸦编辑页', cad_work_home:'积木主页', cad_work_edit:'积木编辑页',
    pixel_model_edit:'叠叠乐编辑页', sculptgl_home:'捏捏乐主页', sculptgl_edit:'捏捏乐编辑页',
    sign_edit:'标牌编辑页', import_closed:'模型导入弹窗关闭',
  };
  const groupStyle = 'display:grid;gap:6px;margin-top:8px;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr))';
  function disclosure(card, title) {
    const detail = add(card,'details','','padding:9px 12px;border:1px solid #dce7eb;border-radius:9px;background:white');
    add(detail,'summary',title,'cursor:pointer;color:#155955;font-weight:600');
    return detail;
  }

  function evidence(card, {history, samples, pc_detail:detailNow}) {
    if (Array.isArray(detailNow?.checks)) {
      const issues=detailNow.checks.filter(c=>c.status!=='passed');
      const detail=disclosure(card,'本次后台核对 · '+detailNow.checks.length+' 项 · '+issues.length+' 项需关注');
      const names={api_sample_matches:'接口样本与后台明细',keyword_matches:'页面反馈与提交样本',
        overview_totals:'总览曝光、提交和正常评价',overview_feedback_totals:'总览与反馈列表',
        keyword_total:'按批次查询总数',api_overview_cards:'总览卡片与接口',feedback_row_count:'分页记录总量',
        api_overview_balance:'总览分项合计',rule_count:'问卷规则数量',request_guard:'只读访问范围',
        feedback_navigation:'反馈列表入口',pc_run:'后台登录及数据',date_included:'日期边界'};
      for (const sample of detailNow.mismatches || []) {
        add(detail,'div',sample.sample+' · '+sample.mismatches.join('、'),'color:#953b16');
      }
      const grid=add(detail,'div','',groupStyle+';max-height:330px;overflow:auto;overscroll-behavior:contain');
      grid.tabIndex=0;
      for (const c of [...issues,...detailNow.checks.filter(c=>c.status==='passed')]) {
        const status={passed:'通过',failed:'失败',blocked:'受阻',skipped:'未核'}[c.status];
        const cell=add(grid,'div','','padding:6px;background:#f5f8fb;border-radius:6px');
        add(cell,'strong',(names[c.key]||c.key)+' · '+status,c.status==='passed'?'color:#155955':'color:#953b16');
        if (c.actual) add(cell,'div','实得 '+c.actual.join(' / ')+'　预期 '+c.expected.join(' / '));
      }
    }
    if (Array.isArray(history?.mobile) && history.mobile.length) {
      const submitted = history.mobile.filter(x=>x.action === 'submit').length;
      const closed = history.mobile.filter(x=>x.action === 'close').length;
      const change = history.refresh;
      const stale = change && change.before !== change.after;
      const detail = disclosure(card,'历史协助核验 · '+history.at+' · '+submitted+' 次提交 · '+closed+' 次关闭'+(stale ? ' · 总览刷新待核对' : ''));
      add(detail,'div','以下历史记录含人工操作，单独留档，不计入自动化通过率。','margin-top:8px');
      const grid = add(detail,'div','',groupStyle);
      for (const item of history.mobile) {
        const action = item.action === 'submit' ? '提交 · '+count(item.score)+' 分' : item.action === 'close' ? '关闭' : '待核对';
        const cell = add(grid,'div','','background:#f5f8fb;padding:6px 10px;border-radius:6px');
        add(cell,'strong',item.edition+' · '+item.device+' · '+action);
        add(cell,'div',item.at);
      }
      add(detail,'div','后台核验 '+count(history.pc_runs)+' 次 · 通过 '+count(history.pc_passed)+' 项','margin-top:8px');
      add(detail,'div','导出匹配 '+count(history.export_matched)+' 笔 · 下钻 '+count(history.drilldowns)+' 项');
      if (stale) {
        add(detail,'div','查询明细后总览仍显示 '+count(change.before)+'，手动刷新页面后变为 '+count(change.after)+'。自动刷新仍待核对。',
          'border-radius:6px;background:#fff4df;color:#824403;padding:7px 10px;margin-top:6px');
      }
      for (const [i, run] of (history.checks || []).entries()) {
        const at = new Date(run.finished).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
        const details = disclosure(detail,'第 '+(i+1)+' 次后台核验 · '+at+' · '+count(run.result.passed)+' 项通过');
        const list = add(details,'div','','overflow:auto;max-height:320px;overscroll-behavior:contain');
        list.tabIndex = 0;
        for (const check of run.details) {
          const cell = add(list,'div','','padding:5px 0;border-bottom:1px solid #dce7eb');
          add(cell,'strong',check.key);
          add(cell,'div',(check.status==='passed' ? '通过' : '待核对')+' · 实际 '+check.actual.join('，')+' · 预期 '+check.expected.join('，'));
        }
      }
    }
    if (Array.isArray(samples) && samples.length) {
      const detail = disclosure(card,'问卷接口明细 · '+samples.length+' 笔');
      const grid = add(detail,'div','',groupStyle+';max-height:340px;overflow:auto;overscroll-behavior:contain');
      grid.tabIndex = 0;
      for (const entry of samples) {
        const cell = add(grid,'div','','border-bottom:1px solid #dce7eb;padding:6px');
        const client = entry.client === 'tablet' ? '平板' : entry.client === 'phone' ? '手机' : '终端待核';
        const scene = Object.hasOwn(scenes,entry.scene) ? scenes[entry.scene] : entry.scene;
        add(cell,'strong',client+' · '+scene+' · '+count(entry.score)+' 分');
        add(cell,'div',[entry.sample,entry.feature,entry.version,entry.tag].filter(Boolean).join(' · '));
      }
    }
  }

  function attach(parent, result, {smokeLabels, request, current, refresh}) {
    const {id, nps_flow:initial} = result;
    if (!/^[a-f0-9]{64}$/.test(id || '') || !valid(initial)) return;
    const card = add(parent,'section','','flex:1 1 100%;min-width:0;box-sizing:border-box;display:grid;grid-template-columns:minmax(0,1fr);gap:12px;padding:14px;border:1px solid #c7dcde;border-radius:12px;background:#f4fafa;color:#435c72;font-size:13px;line-height:1.6;overflow-wrap:anywhere');
    card.setAttribute('aria-label','NPS 联测');
    const live = () => current() && card.isConnected;
    function valid(flow) {
      return Number.isSafeInteger(flow?.revision) && flow.revision >= 0 &&
        Object.hasOwn(apiStages, flow.api) && Object.hasOwn(pcStages, flow.pc);
    }
    function button(parent, name, action, primary = false) {
      const b = add(parent,'button',name,primary ? 'background:#096c63;color:white;border-color:#096c63' : '');
      b.type = 'button';
      b.onclick = () => { if (live() && b.isConnected && !b.disabled) action(b); };
    }
    function draw(flow) {
      const {api, pc, revision, api_result:records, pc_result:report} = flow;
      card.replaceChildren();
      const head = add(card,'div','',spread);
      add(head,'strong','NPS 联测 · QA','font-size:16px;color:#183651');
      button(head,'刷新联测',b=>{b.disabled = true; void refresh();});
      const grid = add(card,'div','','display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(min(250px,100%),1fr))');
      mobile(grid,result,smokeLabels);
      const apiCell = stage(grid,'问卷接口',api, apiStages[api]);
      if (records) {
        add(apiCell,'div',count(records.questions)+' 份问卷 · '+count(records.count)+' 笔记录');
        add(apiCell,'div','手机 '+count(records.phone)+' · 平板 '+count(records.tablet));
        if (records.batch) add(apiCell,'small','批次 '+records.batch);
      } else if (api === 'attention') {
        add(apiCell,'div','接口执行中断。可在原电脑恢复已有完整回执，不会再次提交问卷。');
      } else if (flow.can_import) {
        add(apiCell,'div','旧任务只支持导入已有回执。');
      } else {
        add(apiCell,'div','新写 22 笔 QA 记录需本人在本机终端授权，并使用白名单账号。');
      }
      const pcCell = stage(grid,'后台对账',pc,pcStages[pc]);
      if (flow.nps_browser) {
        const ready=flow.nps_browser.online;
        const ok=ready && flow.nps_browser.status==='reachable';
        const status=ok?'QA 网页入口可访问':ready?'网页入口受阻':'独立服务离线';
        add(pcCell,'div',status,ok?'color:#036450':'color:#874700');
      }
      if (report) {
        add(pcCell,'div',(pc === report.status ? '' : '上次 · ')+'匹配 '+count(report.matched)+' 笔');
        if (Number.isInteger(flow.pc_detail?.rendered)) {
          add(pcCell,'div','列表逐笔一致 '+count(flow.pc_detail.rendered)+' / '+count(records?.count));
        }
        add(pcCell,'div','通过 '+count(report.passed)+' · 失败 '+count(report.failed)+' · 受阻 '+count(report.blocked));
      }
      if (pc==='blocked' && flow.pc_detail?.checks?.some(c=>
          c.key==='keyword_matches' && c.status==='blocked' && c.expected?.[0]<records?.count)) {
        add(pcCell,'div','旧客户端仅检查了部分列表，请用新版仅补测后台。接口样本已保留。');
      }
      if (pc === 'login_required') {
        add(pcCell,'div',flow.can_edit ? '选择「仅补测后台」，运行本机命令后在新窗口登录 QA 后台。' : '后台待登录，不影响其他测试。');
      } else if (pc === 'deferred') {
        add(pcCell,'div','稍后可单独补测，保留接口记录。');
      } else if (!report) add(pcCell,'div',records ? '使用原接口记录核对，无需重复提交问卷。' : '取得接口记录后核对后台数据。');
      add(card,'div','服务器检查 QA 网页入口。本机执行器通过临时登录提交接口样本并逐笔对账。后台可稍后补测，结果不改变原冒烟结论。');

      evidence(card,flow);
      if (flow.can_edit !== true) {
        add(card,'div','仅供查看。新预约需在任务说明中指定 QA 白名单账号，并具备移动端和接口执行权限。');
        return;
      }
      const bar = add(card,'div','',row);
      if (api === 'not_started' && !flow.can_import) button(bar,'预约接口与后台',()=>submit('queue'),true);
      if (api !== 'not_started' && !['running','deferred','passed'].includes(pc)) button(bar,'暂缓后台核对',()=>submit('defer'));
      if (records && !['running','queued'].includes(pc)) button(bar,'仅补测后台',()=>submit('resume'),true);
      const importing = flow.can_import === true && !records;
      const pcOnly = records && pc === 'queued';
      const notice = add(card,'div','','color:#864b08');
      notice.setAttribute('role','status');
      notice.hidden = true;
      function notify(message) {
        notice.hidden = false;
        notice.textContent = message;
      }
      if (importing || pcOnly || api === 'queued' || api === 'attention') {
        const command = 'node deploy/web-acceptance/nps-workbench.cjs '+id+
          (importing ? " --import '请替换为回执路径'" : pcOnly ? ' --pc-only' : api==='queued' ? ' --listen' : '');
        const detail = add(card,'details','');
        add(detail,'summary',importing ? '导入前将引号内文字替换为已有回执路径' : '请在本机项目目录运行命令，再刷新联测。展开查看命令');
        add(detail,'code',command,'display:block;padding:8px;white-space:pre-wrap;user-select:all;overflow-wrap:anywhere');
        button(bar,'复制本机命令',async b=>{
          try {
            await navigator.clipboard.writeText(command);
            if (live() && b.isConnected) notify('已复制，请在本机项目目录执行后刷新联测。');
          } catch {
            if (!live() || !b.isConnected) return;
            detail.open = true;
            notify('浏览器未允许复制，请手动复制下方命令。');
          }
        });
      }
      if (!bar.childElementCount) bar.remove();

      async function submit(action) {
        if (pending.has(id)) return notify('正在保存，请稍候。');
        pending.add(id);
        for (const b of card.querySelectorAll('button')) b.disabled = true;
        notify('正在保存…');
        try {
          const reply = await request('/platform/requirement-design/command/nps-flow',
            {method:'POST', body:{id, revision, action},timeoutMs:15000});
          if (!current()) return;
          if (!live()) return void refresh();
          if (!reply?.ok || !valid(reply.nps_flow) || reply.nps_flow.revision <= revision) throw new Error();
          void refresh(reply.nps_flow);
        } catch {
          if (!current()) return;
          if (!live()) return void refresh();
          notify('操作未确认，请先刷新联测核对状态。');
          head.querySelector('button').disabled = false;
        } finally {
          pending.delete(id);
        }
      }
    }
    draw(initial);
  }

  return {attach};
})();
