// The server owns the run and each phase transition. Polling only reads receipts.
window.MobileQA = (() => {
  const endpoint='/platform/requirement-design/intake/mobile-builds/special';
  const pending=new Set(['queued','running','restoring']);
  const states={queued:'排队中',running:'执行中',restoring:'恢复原环境中',passed:'通过',
    blocked:'条件不足，已暂停',failed:'未通过',restore_failed:'恢复原环境失败',
    cancelled:'已取消',interrupted:'已中断',pending:'等待执行',partial:'部分完成'};
  const status=value=>Object.hasOwn(states,value)?states[value]:'待核对';
  function add(parent,tag,text,cls){
    const el=document.createElement(tag);
    if(text!=null)el.textContent=text;
    if(cls)el.className=cls;
    parent.append(el);
    return el;
  }
  function field(parent,title,name){
    const label=add(parent,'label',title);
    label.style.minWidth='0';
    const select=add(label,'select');
    select.name=name;
    select.style.cssText='display:block;width:100%;min-height:36px;margin-top:4px;padding:4px 8px';
    return select;
  }
  function options(select,hint,rows){
    const chosen=select.value;
    select.replaceChildren(new Option(hint,''));
    for(const [value,title,disabled] of rows){
      const item=new Option(title,value);
      item.disabled=!!disabled;
      select.add(item);
      if(!disabled && value===chosen)select.value=value;
    }
  }
  function mount(card,build,request,alive,identity){
    if(build.edition==='tablet'||!build.message_id)return;
    const parent=card.closest('details');
    const panel=add(card,'details',null,'build-item build-preflight');
    panel.dataset.mobileQa='';
    const summary=add(panel,'summary');
    add(summary,'strong','指定需求专项');
    const badge=add(summary,'span','在 QA 环境验证','build-preflight-status');
    const refresh=add(panel,'button','刷新设备和进度','btn-sm');
    refresh.type='button';
    refresh.dataset.mobileQaRefresh='';
    const note=add(panel,'p');
    note.setAttribute('role','status');
    const form=add(panel,'div');
    form.hidden=true;
    add(form,'p','除预设专项外，只显示已关联本条构建、通过设计评审且有可执行只读步骤的需求。');
    const fields=add(form,'div');
    fields.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:12px';
    const story=field(fields,'需求','story_id');
    const model=field(fields,'当前打印机型号','model');
    const device=field(fields,'测试手机','device_id');
    const mode=field(fields,'安装方式','mode');
    options(mode,'请选择安装方式',[['installed','使用当前安装版'],['overlay','覆盖安装本条构建']]);
    const facts=add(form,'div');
    const info=add(form,'p');
    add(form,'p','仅在 QA 环境执行。首条通过后自动继续，结束后尝试恢复原环境。不打印、不外发、不授予照片权限。');
    const start=add(form,'button','开始专项验证','btn-sm');
    start.type='button';
    start.dataset.mobileQaStart='';
    const history=add(panel,'div');
    let data, busy=false, fresh=false, timer;
    const memory=new Map();
    const valid=()=>panel.isConnected && alive();
    const visible=()=>valid() && panel.open && (!parent || parent.open);
    const selected=()=>data?.stories.find(s=>s.story_id===story.value);
    const phone=()=>data?.devices.find(d=>d.device_id===device.value);
    const running=()=>data?.runs.some(r=>pending.has(r.status));
    const choice=()=>({message_id:build.message_id,story_id:story.value,model:model.value,
                        device_id:device.value,mode:mode.value,
                        ...(selected()?.review_revision?{review_revision:selected().review_revision}:{})});

    // The same unresolved operation survives a lost response and a card refresh.
    // Per-account, per-build and per-selection. Never store account credentials.
    function operationKey(){
      return JSON.stringify(['mobile-qa-v1',identity,choice()]);
    }
    function operation(key){
      if(memory.has(key))return memory.get(key);
      try{
        const saved=identity && sessionStorage.getItem(key);
        if(/^[a-f0-9]{32}$/.test(saved))return saved;
      }catch{}
      return '';
    }
    function remember(key,value){
      if(value)memory.set(key,value);else memory.delete(key);
      if(!identity)return;
      try{if(value)sessionStorage.setItem(key,value);else sessionStorage.removeItem(key);}catch{}
    }
    function permitted(){
      const item=selected(), d=phone();
      return fresh && !busy && item && d?.ready===true &&
        (item.models.length ? item.models.includes(model.value) : !model.value) &&
        (mode.value==='overlay' || (mode.value==='installed' && d.supports_installed!==false)) &&
        !data.runs.some(r=>pending.has(r.status) && (r.device_id?r.device_id===d.device_id:r.device_name===d.name));
    }
    function update(){
      refresh.disabled=busy;
      const item=selected(), showModel=!!item?.models.length;
      model.parentElement.hidden=!showModel;
      story.disabled=device.disabled=mode.disabled=busy;
      model.disabled=busy || !showModel;
      start.disabled=!permitted();
      start.textContent=operation(operationKey())?'重试同一次提交':'开始专项验证';
      facts.replaceChildren();
      if(item?.summary)add(facts,'p',item.summary);
      if(item?.review_revision){
        const preview=add(facts,'details');
        preview.open=true;
        add(preview,'summary','本次执行 '+item.case_titles.length+' 条 · 首条用于冒烟');
        const list=add(preview,'ol');
        for(const title of item.case_titles)add(list,'li',title);
        if(item.deferred_count)add(facts,'p',item.deferred_count+' 条其他用例不在本次手机专项范围内。');
      }
      for(const text of item?.prerequisites||[])add(facts,'p',text);
      if(item?.differences?.length){
        const diff=add(facts,'details');
        add(diff,'summary','实际页面和原设计有哪些差异');
        for(const text of item.differences)add(diff,'p',text);
      }
      for(const d of data?.devices||[]){
        if(!d.ready || d===phone())add(facts,'p',d.name+' · '+(d.detail||(d.ready?'已就绪':'暂不可用')));
      }
      info.textContent=mode.value==='overlay'
        ?'将覆盖安装 Build '+build.build+'，只有本轮安装核验通过后才算精确包验证。恢复环境不会降回旧版本。'
        :'当前安装版只核对版本信息，不能证明是本条构建。需要精确包证据请选择覆盖安装。';
    }
    function render(snapshot){
      const previous=selected()?.review_revision;
      data=snapshot;
      if(previous!==selected()?.review_revision)story.value='';
      fresh=true;
      form.hidden=false;
      options(story,'请选择需求',data.stories.map(s=>[s.story_id,s.review_revision?s.title+' · 已评审 '+s.story_id:s.title]));
      options(model,'请选择当前型号',(selected()?.models||[]).map(m=>[m,m]));
      options(device,'请选择手机',data.devices.map(d=>[d.device_id,d.name+(d.ready?'':' · 不可用'),d.ready!==true]));
      badge.textContent=running()?'专项进行中':data.runs.length?'最近一次 · '+status(data.runs[0].status):'在 QA 环境验证';
      history.replaceChildren();
      if(data.runs.length)add(history,'h4','本条构建的专项记录');
      for(const run of data.runs){
        const item=data.stories.find(s=>s.story_id===run.story_id);
        const row=add(history,'div');
        const title=[run.title||item?.title||run.story_id,run.model,run.device_name,status(run.status)].filter(Boolean);
        add(row,'strong',title.join(' · '));
        if(run.detail)add(row,'p',run.detail);
        if(run.deferred_count)add(row,'p','本次专项未包含 '+run.deferred_count+' 条其他用例。');
        for(const batch of run.batches||[]){
          if(!batch.id)continue;
          const link=add(row,'a',batch.label+' · '+status(batch.status));
          link.href='?ui_batch='+encodeURIComponent(batch.id);
          link.target='_self';
          link.style.cssText='display:inline-block;margin:6px 16px 0 0';
        }
      }
    }
    function schedule(){
      clearTimeout(timer);
      if(visible() && running())timer=setTimeout(()=>{if(document.hidden)schedule();else load();},10000);
    }
    async function load(submit=false){
      if(!visible() || busy || (submit && !permitted()))return;
      clearTimeout(timer);
      const key=operationKey();
      busy=true;
      update();
      note.textContent=submit?'正在提交专项验证…':'正在读取设备和进度…';
      try{
        let response;
        if(submit){
          const id=operation(key)||Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
          remember(key,id);
          response=await request(endpoint,{method:'POST',body:{...choice(),operation_id:id}});
        }else{
          response=await request(endpoint+'?message_id='+encodeURIComponent(build.message_id));
        }
        if(!valid())return;
        const next=response?.special;
        if(response?.ok!==true || ![next?.stories,next?.devices,next?.runs].every(Array.isArray)){
          throw Error(response?.error||'未取得完整的专项记录');
        }
        render(next);
        if(submit)remember(key,'');
        note.textContent=submit?'已提交。离开页面后，平台仍会继续执行。':
          running()?'平台正在执行，可在下方查看进度。':
          !data.stories.length?'暂无可执行的需求专项。':
          !data.devices.some(d=>d.ready===true)?'暂无空闲手机，请查看设备状态。':'';
      }catch(error){
        if(!valid())return;
        if(!submit)fresh=false;
        note.textContent=(submit?'提交结果未确认，请先核对记录或重试同一次提交。':'刷新失败，请重新读取。')+(error?.message||'');
      }finally{
        busy=false;
        if(valid()){update();schedule();}
      }
    }
    story.onchange=()=>{
      model.value='';
      options(model,'请选择当前型号',(selected()?.models||[]).map(m=>[m,m]));
      update();
    };
    model.onchange=device.onchange=mode.onchange=update;
    refresh.onclick=()=>load();
    start.onclick=()=>load(true);
    function toggle(){if(visible())load();else clearTimeout(timer);}
    panel.addEventListener('toggle',toggle);
    parent?.addEventListener('toggle',toggle);
  }
  return {mount};
})();
