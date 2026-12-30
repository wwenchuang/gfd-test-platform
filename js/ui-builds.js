// Mobile release acceptance, backed by the workbench's Feishu intake receipts.
window.UiBuilds = (() => {
  const platformNames={android:'Android',ios:'iOS'};
  const clock=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
  function add(parent,tag,text,cls){
    const node=document.createElement(tag);
    if(text!=null)node.textContent=text;
    if(cls)node.className=cls;
    parent.append(node);
    return node;
  }
  function inconsistentVersions(build){
    // Only explicit release labels count. A changelog can mention old versions.
    const version=String(build.version||'').trim().match(/^v?(\d+\.\d+\.\d+)(?:\s*\(\d+\))?$/i)?.[1];
    if(!version)return [];
    const branch=String(build.branch||'').trim().match(/(?:^|\/)v?(\d+\.\d+\.\d+)$/i)?.[1];
    const note=String(build.release_note||'').trim().match(/^v?(\d+\.\d+\.\d+)$/i)?.[1];
    return [branch&&branch!==version?'分支 '+branch:'',note&&note!==version?'更新说明 '+note:''].filter(Boolean);
  }
  function buildCard(parent,b,request,chosen,identity,alive,expanded){
    const e=b.evidence;
    const record=add(parent,'details',null,'build-item build-record');
    record.open=expanded.has(b.message_id);
    record.ontoggle=()=>{
      if(!record.isConnected)return;
      if(record.open)expanded.add(b.message_id);
      else expanded.delete(b.message_id);
    };
    const head=add(record,'summary',null,'build-row');
    const label=add(head,'span',null,'build-record-title');
    add(label,'strong',(b.edition==='tablet'?(b.platform==='ios'?'iPad':'Android HD'):platformNames[b.platform])+' '+b.version+' · Build '+b.build);
    if(b.release_note)add(label,'small','更新说明：'+b.release_note);
    const conflicts=inconsistentVersions(b);
    if(conflicts.length)add(label,'small','版本信息不一致 · '+conflicts.join('、')+'，请核对安装包');
    const card=add(record,'div',null,'build-record-detail');
    if(conflicts.length)add(card,'p','收包记录为 '+b.version+'（Build '+b.build+'）。版本归属以安装后回读和需求绑定为准。');
    const held=b.status==='awaiting_qa_environment';
    const auto=b.acceptance;
    const states={received:'已接收',awaiting_installation:'等待安装',smoke_running:'冒烟执行中',
      smoke_blocked:'冒烟未通过，后续暂停',blocked:'等待执行条件',queued:'已排队',running:'执行中',
      smoke_passed:'冒烟通过，暂无回归记录',interrupted:'已中断',
      passed:'通过',failed:'失败',cancelled:'已取消',partial:'部分已下发'};
    const result=auto?'QA 验收 · '+(states[auto.status]||'等待结果'):e?.smoke==='passed'?'冒烟通过':e?.smoke==='failed'?'冒烟失败':b.can_verify?'可复验':held?'等待 QA 环境核验':'仅收包';
    const prior=chosen?b.environment_batches?.[chosen]:b.verification_batch;
    add(head,'span',clock.format(b.created)+' 收包','build-record-time');
    add(head,'strong',result,'build-status'+((auto?auto.status:e?.smoke)==='passed'?' passed':''));
    add(head,'span',auto||e||prior?'验收详情':'收包详情','build-record-action');
    add(card,'p',['应用版本号 '+b.code,e?.device,e?.trigger==='manual'?'手动验收':null].filter(Boolean).join(' · '));
    if(!auto&&!e&&!held&&!b.can_verify){
      add(card,'p','这条构建还没有关联验收任务，也没有真机安装回执。');
    }
    if(b.branch)add(card,'p','构建分支：'+b.branch);
    if(b.edition==='phone')window.MobileQA?.mount(card,b,request,alive,identity());
    if(auto){
      add(card,'p','关联需求 '+auto.requirement_id+' · '+(auto.remaining_batch?'后续回归':auto.smoke_batch?'冒烟':'等待下发'));
      if(auto.detail)add(card,'p',auto.detail==='device_busy'?'等待 Sonic 确认手机空闲':auto.detail);
      if(auto.association){
        add(card,'p','发布回归范围匹配 · '+auto.association.feature+' · '+auto.association.story_title);
        add(card,'p',auto.installation?'本轮覆盖安装已核验 · '+new Date(auto.installation.finished_at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'等待本轮覆盖安装回执');
      }
      for(const [id,label] of [[auto.smoke_batch,'查看 QA 冒烟'],[auto.remaining_batch,'查看后续回归']]){
        if(id){const a=add(card,'a',label);a.href='?ui_batch='+encodeURIComponent(id);a.target='_blank';a.rel='noopener';}
      }
    }
    if(b.defect_retests?.length){
      const statuses = {
        defect_waiting_for_resolution:'等待飞书进入待测试验证',
        awaiting_fix_installation:'等待 QA 修复包安装核验',
        awaiting_h5_release:'等待 H5 QA 发布凭据',
        defect_retest_running:'复测已下发',
        defect_reproduction_not_verified:'原失败断言未验证通过，原单保留',
        defect_fix_install_unverified:'本轮装包未核验，原单保留',
        defect_retest_evidence_pending:'等待复测报告附件',
        defect_evidence_writeback_pending:'等待飞书证据回执',
        defect_close_mapping_required:'等待飞书状态映射',
        defect_report_link_unconfigured:'等待工作台报告链接配置',
        defect_closed:'已确认关闭'
      };
      for(const item of b.defect_retests){
        const row=add(card,'p','缺陷 #'+item.issue_id+' · '+(statuses[item.status]||'等待状态回读'));
        if(item.batch_id){
          const link=add(row,'a','查看复测报告');
          link.href='?ui_batch='+encodeURIComponent(item.batch_id);
        }
      }
    }
    if(!auto&&(e||held)){
      const stages=add(card,'dl',null,'build-stages');
      function stage(label,value){const entry=add(stages,'div');add(entry,'dt',label);add(entry,'dd',value);}
      stage('覆盖安装',e?.installation==='covered'?'已回读版本':'待执行');
      stage('QA 环境',held?'待真机核验':'本次未核验');
      const seconds=Number.isFinite(e?.duration_ms)?' · '+(e.duration_ms/1000).toFixed(1)+' 秒':'';
      stage('冒烟测试',e?.smoke==='passed'?'通过'+seconds:e?.smoke==='failed'?'失败'+seconds:'待执行');
      stage('后续回归',e?.trigger==='manual'?'本次仅验冒烟':'待冒烟通过');
      if(held)add(card,'p','需要在 App 内切到 QA 并核验当前环境，才能开始 QA 冒烟。');
    }
    if(e && /^\/reports\/[A-Za-z0-9_.-]+\.html$/.test(e.report)){
      const link=add(card,'a',auto?'查看此前的安装与手动冒烟记录':'查看冒烟步骤与截图');link.href=e.report;link.target='_blank';link.rel='noopener';
    }
    function reportLink(id,title='查看平台复验批次'){
      const link=add(card,'a',title);
      link.href='?ui_batch='+encodeURIComponent(id);
    }
    if(!chosen && b.legacy_verification_batch)reportLink(b.legacy_verification_batch,'查看历史复验批次（环境未核验）');
    if(prior)reportLink(prior);
    if(!b.can_verify || (!chosen && prior))return;
    const btn=add(card,'button',chosen?'切换环境并验证':'复验当前安装版','btn-sm');
    btn.type='button';
    const note=add(card,'p',chosen?'保存设置后会关闭并重启 App，回读环境后执行拼图冒烟。':'执行前核对安装版本、测试环境和登录状态，不切换环境。核验通过后验证拼图双入口。');
    note.setAttribute('role','status');
    const storageKey=JSON.stringify(['build-switch-v1',identity(),b.message_id,chosen||'qa-readonly']);
    let op;
    try{op=JSON.parse(sessionStorage.getItem(storageKey));}catch{}
    function remember(){sessionStorage.setItem(storageKey,JSON.stringify(op));}
    function active(){return alive() && card.isConnected;}
    async function poll(){
      if(!active() || !op?.batch)return;
      const id=op.batch;
      try{
        const response=await request('/ui-executions/'+encodeURIComponent(id));
        if(!active() || id!==op.batch)return;
        const batch=response?.batch;
        if(batch?.ui_batch_id!==id)throw Error('批次编号不匹配');
        if(batch.selection?.runtime_environment!==(chosen||'qa') ||
            (!chosen && batch.selection.qa_environment_check_only!==true)){
          note.textContent='批次与目标环境不匹配，请核对原批次，暂不重复下发。';
          return;
        }
        const seconds=Math.max(0,Math.round((Date.now()-op.at)/1000));
        const prefix=clock.format(op.at)+' 发起 · '+seconds+' 秒 · ';
        if(batch.execution_settled){
          const attempt=batch.case_attempts?.[0];
          const passed=batch.case_attempts?.length===1 && attempt?.status==='passed';
          const labels={production:'正式',qa:'测试',h5_pre:'网页预发布'};
          const receipt=chosen?'切换后已关闭并重启 App，回读环境为'+labels[chosen]:'已只读核验 QA 接口、网页环境及登录状态';
          const lines=String(attempt?.result?.stdout||'').split(/\r?\n/);
          const verified=lines.includes(receipt) && (chosen || lines[0]==='只读核对当前安装版的接口、网页环境和登录状态');
          const result=verified
            ? (chosen?'冷启动回读通过':'QA 环境核验通过')+' · '+(passed?'拼图冒烟通过':'拼图冒烟未通过')
            : (chosen?'尚无本次冷启动回读凭据':'缺少本次 QA 环境核验回执')+'，请查看批次详情';
          note.textContent=clock.format(op.at)+' 发起 · '+result;
          btn.disabled=false;op.done=true;remember();return;
        }
        note.textContent=prefix+(seconds>=300?'等待时间较长 · ':'')+(batch.started_ns?'真机执行中，等待核验结果':'等待执行机接单');
      }catch(error){
        if(!active())return;
        note.textContent='暂未取得本次批次结果，将继续查询。'+(error.message||'');
      }
      if(active())setTimeout(poll,Date.now()-op.at<60000?2000:6000);
    }
    if(op?.batch){reportLink(op.batch);btn.disabled=true;poll();}
    btn.onclick=async()=>{
      if(!op || op.done)op={id:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join(''),at:Date.now()};
      remember();btn.disabled=true;note.textContent='正在提交本次验证…';
      try{
        const body={message_id:b.message_id};
        if(chosen)Object.assign(body,{environment:chosen,operation_id:op.id});
        const r=await request('/platform/requirement-design/intake/mobile-builds/verify',{method:'POST',body});
        if(!r?.ok||!r.batch?.ui_batch_id)throw Error('未收到执行批次');
        op.batch=r.batch.ui_batch_id;remember();
        if(active()){reportLink(op.batch);poll();}
      }catch(err){if(active()){note.textContent='提交尚未确认，请重试同一次验证。'+(err?.message||'');btn.disabled=false;}}
    };
  }
  function mount(page,{request,identity}){
    let stopped=false,seq=0;
    const expanded=new Set();
    const user=identity();
    page.classList.add('ui-simple','ui-builds');
    page.innerHTML=`
      <header class="ui-simple-heading">
        <div>
          <p>工作台 / UI 自动化</p>
          <h1>发包验收</h1>
          <p class="build-description">平台每分钟自动同步飞书打包群。这里查看构建验收进度、报告和可用的复验操作。</p>
        </div>
        <button type="button" class="btn-sm" data-build-refresh title="读取后台已同步的记录">刷新显示</button>
      </header>
      <section aria-label="打包群同步" class="build-channels"></section>
      <section class="build-list" data-h5-retests hidden aria-label="H5 缺陷复测"></section>
      <div class="build-list-heading">
        <h2>构建记录</h2>
        <label data-build-retest-controls hidden>复验环境
          <select data-build-environment>
            <option value="">测试环境（默认，仅核验）</option>
            <option value="qa">切换至测试环境</option>
            <option value="h5_pre">预发布环境（H5）</option>
            <option value="production">正式环境</option>
          </select>
        </label>
      </div>
      <p role="status" aria-live="polite"></p>
      <section class="build-list" aria-label="手机和平板构建记录"></section>`;
    const channels=page.querySelector('.build-channels'),list=page.querySelector('[aria-label="手机和平板构建记录"]'),message=page.querySelector('[role=status]');
    const retestControls=page.querySelector('[data-build-retest-controls]');
    const environment=page.querySelector('[data-build-environment]');
    const current=n=>!stopped&&page.isConnected&&identity()===user&&seq===n;
    async function refresh(){
      const n=++seq;message.textContent='正在读取打包记录…';
      try{
        const response=await request('/platform/requirement-design/intake/mobile-builds');
        if(!current(n))return;
        if(!response?.ok||!Array.isArray(response.workflow?.builds))throw new Error('无法读取构建记录');
        const {builds,channels:sources,h5_retests:h5=[]}=response.workflow;
        const h5Panel=page.querySelector('[data-h5-retests]');
        h5Panel.hidden=!h5.length;
        h5Panel.replaceChildren();
        if(h5.length){
          add(h5Panel,'h2','H5 缺陷复测');
          const statusLabels={
            h5_release_and_case_required:'等待 H5 发布记录和原失败用例',
            awaiting_h5_release:'等待 H5 发布记录',
            defect_retest_binding_missing:'等待原失败用例',
            defect_close_mapping_required:'待配置关单流转',
            defect_waiting_for_resolution:'等待飞书进入待测试验证',
            defect_retest_running:'已下发 HD 复测',
            h5_assertion_failed:'原断言未验证通过',
            h5_page_revision_unverified:'页面实际版本未核验',
            defect_retest_evidence_pending:'等待报告附件',
            defect_evidence_writeback_pending:'等待飞书证据回执',
            defect_closed:'已确认关闭'
          };
          for(const item of h5){
            const row=add(h5Panel,'div',null,'build-item');
            add(row,'strong','缺陷 #'+item.issue_id+' · '+(statusLabels[item.status]||'待核对'));
            if(item.revision)add(row,'p','H5 发布版本 '+item.revision);
            if(item.batch_id){
              const link=add(row,'a','查看复测报告');
              link.href='?ui_batch='+encodeURIComponent(item.batch_id);
            }
          }
        }
        retestControls.hidden=!builds.some(build=>build.can_verify);
        if(retestControls.hidden)environment.value='';
        channels.replaceChildren();list.replaceChildren();
        for(const c of sources){
          const s=add(channels,'div');add(s,'strong',platformNames[c.platform]+' 打包群');
          const age=c.synchronized_at?Date.now()/1000-c.synchronized_at:Infinity;
          add(s,'span',c.synchronized_at?(age>300?'同步已延迟 · ':'最近同步 ')+clock.format(c.synchronized_at*1000):'等待首次同步');
        }
        message.textContent=builds.length?'':'还没有收到手机或平板的打包通知。';
        for(const b of builds)buildCard(list,b,request,environment.value,identity,()=>current(n),expanded);
      }catch(err){if(current(n))message.textContent='刷新失败，请重试。'+(err?.message||'');}
    }
    environment.onchange=()=>{list.replaceChildren();refresh();};
    page.querySelector('[data-build-refresh]').addEventListener('click',refresh);
    const panel=document.createElement('details');
    panel.className='build-item build-preflight';
    channels.after(panel);
    const heading=add(panel,'summary');
    add(heading,'strong','真机预检');
    const readiness=add(heading,'span','正在检查','build-preflight-status');
    const check=add(panel,'button','重新预检','btn-sm');
    check.type='button';
    const details=add(panel,'div');
    details.setAttribute('aria-live','polite');
    async function preflight(){
      if(check.disabled)return;
      check.disabled=true;
      readiness.textContent='正在检查';
      details.textContent='正在检查执行器、真机连接和 Sonic 占用…';
      try{
        const r=await request('/platform/requirement-design/intake/mobile-builds/device-preflight');
        if(stopped || !page.isConnected || identity()!==user)return;
        if(!r?.ok || !Array.isArray(r.preflight?.devices))throw Error();
        const {devices}=r.preflight;
        const ready=devices.filter(d=>!d.target_code&&!d.sonic_code).length;
        readiness.textContent=devices.length?ready+' / '+devices.length+' 台就绪':'暂无预检设备';
        details.replaceChildren();
        for(const d of devices){
          const row=add(details,'div');
          add(row,'strong',d.name+' · '+(d.target_code||d.sonic_code?'等待设备就绪':'设备就绪'));
          add(row,'p',d.target_label+' · '+d.sonic_label);
        }
        add(details,'small','最近检查 '+clock.format(r.preflight.checked_at*1000)+'（北京时间）');
      }catch{
        if(!stopped){
          readiness.textContent='暂未取得预检结果';
          details.textContent='无法读取设备预检结果，请重新预检。';
        }
      }finally{check.disabled=false;}
    }
    check.addEventListener('click',preflight);
    preflight();
    const timer=setInterval(()=>{if(!document.hidden&&!list.querySelector('.build-record[open] details[data-mobile-qa][open]'))refresh();},60000);
    refresh();
    return {refresh,dispose(){stopped=true;clearInterval(timer);}};
  }
  return {mount};
})();
