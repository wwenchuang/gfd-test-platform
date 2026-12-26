// Simple UI workflow state is scoped to the signed-in identity and mounted page.
(() => {
  const modes={start:'真机测试',library:'UI 用例库',reports:'我的真机报告'};
  const labels={app_not_installed:'此设备未安装所选应用',ready:'连接就绪 · 开始前检查占用',offline:'手机或执行器已离线',upgrade_required:'执行器需要更新，请联系管理员',mapping_missing:'尚未配置 iOS 应用，请联系管理员补充应用配置',not_ready:'未就绪，请检查手机连接与解锁'};
  const e=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const caseIcon='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M7 3h7l4 4v14H7zM14 3v5h4M10 12h5M10 16h5"/></svg>';
  const keyOf=target=>JSON.stringify([target.runner_id,target.device_id,target.platform]);
  function requestId(){
    const random=globalThis.crypto;
    try{
      if(typeof random?.randomUUID==='function')return random.randomUUID();
      // randomUUID requires a secure context; getRandomValues also works on the HTTP deployment.
      if(typeof random?.getRandomValues==='function'){
        const bytes=new Uint8Array(16);random.getRandomValues(bytes);
        bytes[6]=(bytes[6]&0x0f)|0x40;bytes[8]=(bytes[8]&0x3f)|0x80;
        const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
        return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
      }
    }catch(_){/* Never replace unavailable secure randomness with a predictable request key. */}
    throw new Error('当前浏览器无法生成安全的请求标识，请更换浏览器后重试。');
  }
  let state=null,deviceRadioSequence=0;
  function valid(s){return state===s && s.node.isConnected && s.identity===s.options.identity();}
  function store(s,key,value){try{sessionStorage.setItem(`ui-simple:${s.identity}:${key}`,JSON.stringify(value));}catch(_){/* Storage can be disabled; current-page behavior still works. */}}
  function read(s,key){try{return JSON.parse(sessionStorage.getItem(`ui-simple:${s.identity}:${key}`)||'null');}catch(_){return null;}}
  function notice(s,message,error=false){if(!valid(s))return;const n=s.node.querySelector('[data-ui-notice]');n.textContent=message;n.setAttribute('role',error?'alert':'status');n.classList.toggle('ui-simple-error',error);}
  function leave(){window.UiExecutionReplay?.close();if(!state)return;state.snapshotDialog?.close();state.reportView?.dispose();clearInterval(state.timer);clearTimeout(state.searchTimer);clearTimeout(state.pictureTimer);for(const c of state.pending.values())c.abort();state.pending.clear();for(const card of state.deviceNodes.values())releaseDevicePicture(state,card);state=null;}
  function reset(){const node=state?.node;leave();node?.replaceChildren();}
  async function request(s,slot,path,options={}){
    s.pending.get(slot)?.abort();const controller=new AbortController();s.pending.set(slot,controller);
    const feedbackSelector={catalog:'[data-ui-search]',pictures:'[data-ui-pictures-refresh]'}[slot];
    const feedback=feedbackSelector?s.node.querySelector(feedbackSelector):null;
    feedback?.setAttribute('aria-busy','true');
    const regionSelector={catalog:'[data-ui-cases]',devices:'[data-ui-devices]',reports:'[data-ui-reports]'}[slot];
    const region=regionSelector?s.node.querySelector(regionSelector):null;
    if(region&&!region.children.length){region.classList.add('ui-loading-region');region.setAttribute('aria-busy','true');region.setAttribute('data-loading-label',slot==='devices'?'正在查找已连接的手机…':slot==='reports'?'正在读取测试记录…':'正在查找测试基线…');}
    const clearFeedback=()=>{if(s.pending.get(slot)===controller){feedback?.removeAttribute('aria-busy');region?.removeAttribute('aria-busy');}};
    controller.signal.addEventListener('abort',clearFeedback,{once:true});
    const timeout=setTimeout(()=>controller.abort(),30000);
    try{
      const data=await s.options.request(path,{...options,signal:controller.signal});
      if(!valid(s)||s.pending.get(slot)!==controller)return null;
      if(data?.ok!==true)throw Object.assign(new Error(data?.error||'请求未完成，请重试'),{code:data?.code,definitive:typeof data?.code==='string'&&data.code!=='batch_store_unavailable'});
      return data;
    }catch(error){if(!valid(s)||s.pending.get(slot)!==controller)return null;
      const status=Number(error?.status);
      if(status===408)error.definitive=false;
      else if([400,401,403,404,409,413,422,429].includes(status)
        ||(status===200&&typeof error?.code==='string'&&error.code!=='batch_store_unavailable'))error.definitive=true;
      throw error;}
    finally{clearTimeout(timeout);clearFeedback();controller.signal.removeEventListener('abort',clearFeedback);if(s.pending.get(slot)===controller)s.pending.delete(slot);}
  }
  function options(select,values,placeholder){
    const current=select.value;select.replaceChildren(new Option(placeholder,''));
    for(const [value,label] of values)select.add(new Option(label,value));
    select.value=values.some(([value])=>value===current)?current:'';
  }
  function catalogTarget(s){
    if(s.options.mode!=='start'||!s.app||!s.target)return null;
    try{
      const [runner_id,device_id,platform]=JSON.parse(s.target);
      if(runner_id&&device_id&&['android','ios'].includes(platform))return {runner_id,device_id,platform};
    }catch(_){/* Discard obsolete saved target formats. */}
    return null;
  }
  const systemName=platform=>platform==='ios'?'iOS':'Android';
  function changePhone(s,key){
    if(s.busy||s.uncertain||s.target===key)return;
    s.target=key;s.verifiedTarget='';s.cursor='';s.previous=[];
    const host=s.node.querySelector('[data-ui-cases]');
    host.replaceChildren();host.textContent='正在核对这台手机可运行的基线…';
    s.node.querySelector('[data-ui-case-count]').textContent='';
    invalidateStart(s);remember(s);loadCatalog(s);
  }
  function filters(s){return {app_id:s.app,module:s.module,query:s.query,feature:s.feature,selection:'1',scope:s.includeDrafts?'all':'published',...catalogTarget(s)};}
  function buttonState(s){
    if(!valid(s))return;
    pictureButtonState(s);
    releasePurposeState(s);
    s.node.querySelector('[data-ui-form]').disabled=s.busy||s.uncertain;
    const button=s.node.querySelector('[data-ui-start]')||s.node.querySelector('[data-ui-go-start]');if(!button)return;
    const device=s.devices.find(d=>keyOf(d.target)===s.target);
    if(s.options.mode==='library'){
      button.disabled=!s.options.canExecute()||!s.app||!s.selected.size||typeof s.options.openStartTest!=='function';
      s.node.querySelector('[data-ui-selection-count]').textContent=`已选 ${s.selected.size} 条基线`;
    }else{
    button.disabled=s.busy||s.uncertain||!s.options.canAdmit()||!s.options.canExecute()||!s.app||!s.selected.size||!device||s.verifiedTarget!==s.target||device.connection_status!=='ready';
    button.textContent=s.busy?'正在检查并提交…':'开始测试';button.setAttribute('aria-busy',String(s.busy));
    const startHint=s.node.querySelector('[data-ui-start-hint]');
    if(startHint)startHint.textContent=s.busy?'正在核对用例和手机，请稍候。':s.uncertain?'请先核对上次提交结果，避免重复执行。':!s.options.canAdmit()?'测试服务暂不可用，请刷新或联系管理员。':!s.options.canExecute()?'当前账号没有执行权限，请联系管理员。':!s.app?'先选择要测试的应用。':!s.selected.size?'勾选至少一条已发布基线。':!device?'请选择一台连接就绪的手机。':device.connection_status!=='ready'?(labels[device.connection_status]||'手机尚未就绪，请检查连接后刷新。'):'已准备好，点击开始测试。';
    s.node.querySelector('[data-ui-selection-count]').textContent=`已选 ${s.selected.size} 条用例${device?' · '+device.name:''}`;
    }
    updateBulkButton(s);
    const selected=s.node.querySelector('[data-ui-selected]'),signature=JSON.stringify([...s.selected]);
    if(selected.dataset.signature!==signature){
      selected.dataset.signature=signature;selected.replaceChildren();
      for(const[id,item]of s.selected){
        const chip=document.createElement('button');chip.type='button';chip.className='btn-sm';chip.textContent=(item.task_name||id)+' ×';chip.setAttribute('aria-label','取消选择 '+(item.task_name||id));
        chip.onclick=()=>{if(s.busy||s.uncertain)return;s.selected.delete(id);s.node.querySelectorAll('[data-case-id]').forEach(input=>{if(input.dataset.caseId===id)input.checked=false;});invalidateStart(s);};selected.append(chip);
      }
    }
  }
  function remember(s){store(s,'selection',{app:s.app,module:s.module,target:s.target});}
  function invalidateStart(s){if(!s.uncertain)s.startIntent=null;buttonState(s);}
  function clearReport(s,abandonIntent=false){
    const previous={batchId:s.reportId,revision:s.reportRevision};
    if(s.reportAttemptId!==undefined)previous.attemptId=s.reportAttemptId;
    s.reportView?.dispose();s.reportView=null;s.reportId='';s.reportRevision='';s.reportAttemptId=undefined;
    const host=s.node.querySelector('[data-ui-report-preview]');if(host){host.hidden=true;host.replaceChildren();}
    if(abandonIntent&&previous.batchId)s.options.onReportClose?.(previous);
  }
  function markHistorySelection(s){
    for(const [id,button] of s.reportNodes){
      if(id===(s.reportId||s.batchId))button.setAttribute('aria-current','true');
      else button.removeAttribute('aria-current');
    }
  }
  function mountHistoryLayout(s){
    const node=s.node, form=node.querySelector('[data-ui-form]'), batch=node.querySelector('[data-ui-batch]');
    const shell=document.createElement('div');shell.className='ui-history-shell';
    const layout=document.createElement('div');layout.className='ui-history-layout';
    const inspector=document.createElement('section');inspector.className='ui-history-inspector';inspector.setAttribute('aria-label','选中测试的详情');
    inspector.innerHTML='<header class="ui-history-inspector-head"><h2>测试详情</h2><button type="button" class="btn-sm" data-ui-history-back>返回记录</button></header>';
    form.before(shell);shell.append(layout);
    if(s.options.reportIntent?.executionProgress)layout.append(inspector,form);
    else layout.append(form,inspector);
    inspector.append(batch);
    const columns=document.createElement('div');columns.dataset.uiHistoryColumns='';columns.className='ui-history-columns';
    columns.setAttribute('aria-hidden','true');
    for(const title of ['测试记录','运行状态','设备与版本','执行结果','执行时间','']){
      const cell=document.createElement('span');cell.textContent=title;columns.append(cell);
    }
    node.querySelector('[data-ui-reports]').before(columns);
    inspector.querySelector('[data-ui-history-back]').onclick=()=>{
      if(!valid(s))return;
      const id=s.reportId||s.batchId;
      clearReport(s,true);
      selectBatch(s,'');
      s.reportNodes.get(id)?.focus();
    };
  }
  function selectBatch(s,id){
    if(s.batchId!==id)window.UiExecutionReplay?.close();
    if(s.batchId!==id){s.pending.get('batch')?.abort();s.pending.delete('batch');s.node.querySelector('[data-ui-batch]').hidden=true;s.batchSettled=false;}
    if(s.reportId&&s.reportId!==id)clearReport(s,true);
    s.batchId=id;
    if(s.options.mode==='reports')markHistorySelection(s);
  }
  function coreSelectionButton(s,preset){
    const button=document.createElement('button');
    button.type='button';button.className='btn-sm';
    button.textContent=preset.cases.length?`仅选择核心流程（${preset.cases.length} 条）`:preset.total?`核心流程未就绪（共 ${preset.total} 条）`:'核心流程清单暂不可用';
    const platform=catalogTarget(s)?.platform;
    if(!platform&&preset.cases.length)button.textContent+=' · Android';
    button.title=preset.cases.length?'选择'+systemName(platform||'android')+'可运行的核心流程，可手动增减。':'请检查核心清单和用例的发布状态。';
    button.disabled=!preset.cases.length||!s.options.canExecute();
    button.onclick=()=>{
      if(!valid(s)||s.busy||s.uncertain||!s.options.canExecute())return;
      s.selected=new Map(preset.cases.map(({case_id,revision,task_name})=>[case_id,{case_id,revision,task_name}]));
      for(const input of s.node.querySelectorAll('[data-case-id]'))input.checked=s.selected.has(input.dataset.caseId);
      invalidateStart(s);
    };
    return button;
  }
  function updateBulkButton(s){
    const button=s.node.querySelector('[data-ui-bulk]');
    if(!button)return;
    const cases=s.matchingCases||[],count=s.matchingCount||0;
    const full=cases.length>0&&cases.every(item=>s.selected.get(item.case_id)?.revision===item.revision);
    const missing=cases.filter(item=>!s.selected.has(item.case_id)).length;
    const tooMany=count>200||s.selected.size+missing>200;
    const needsPhone=s.options.mode==='start'&&!catalogTarget(s);
    button.textContent=full?`取消全选（${count} 条）`:`全选基线（${count} 条）`;
    button.disabled=s.busy||s.uncertain||!s.options.canExecute()||needsPhone||!cases.length||tooMany;
    button.title=needsPhone?'先选择要运行的手机':tooMany?'单次最多选择 200 条，请缩小范围':'只更改当前筛选结果的勾选，包含所有分页';
  }
  function toggleMatching(s){
    const button=s.node.querySelector('[data-ui-bulk]');
    if(!valid(s)||!button||button.disabled)return;
    const cases=s.matchingCases;
    const remove=cases.every(item=>s.selected.get(item.case_id)?.revision===item.revision);
    for(const item of cases){
      if(remove)s.selected.delete(item.case_id);
      else s.selected.set(item.case_id,item);
    }
    for(const input of s.node.querySelectorAll('[data-case-id]'))input.checked=s.selected.has(input.dataset.caseId);
    invalidateStart(s);
  }
  function renderCases(s,data){
    const host=s.node.querySelector('[data-ui-cases]');host.replaceChildren();
    const groups=s.app?[{name:'',items:data.items||[]}]:data.groups||[];
    for(const group of groups){
      if(!group.items?.length)continue;
      const section=document.createElement('section');section.className='ui-case-group';
      if(group.name){const h=document.createElement('h3');h.textContent=group.name;section.append(h);}
      for(const item of group.items||[]){
        const label=document.createElement('label');label.className='ui-case-row';
        label.innerHTML=`<input type="checkbox" data-case-id="${e(item.case_id)}"><span class="ui-case-icon">${caseIcon}</span><span class="ui-case-copy"><strong>${e(item.task_name||item.case_id)}</strong><small>${e(item.module||'未分组')} · ${item.execution_eligible?(item.platforms?.length?item.platforms.map(systemName).join(' / '):'已发布'):item.block_code==='case_unavailable'?'基线文件暂不可用，请检查用例文件':'尚未发布为可执行基线'}</small></span>`;
        const input=label.querySelector('input');input.disabled=!item.execution_eligible||!s.options.canExecute();input.checked=s.selected.has(item.case_id);
        if(item.release_core){
          const marker=document.createElement('span');marker.textContent='核心流程';
          label.querySelector('small').prepend(marker,' · ');
        }
        input.onchange=()=>{
          if(s.busy||s.uncertain)return;
          if(item.app_id!==s.app)changeApp(s,item.app_id);
          if(input.checked)s.selected.set(item.case_id,{case_id:item.case_id,revision:item.revision,task_name:item.task_name});else s.selected.delete(item.case_id);
          invalidateStart(s);remember(s);
        };
        section.append(label);
      }
      if(group.has_more){const more=document.createElement('button');more.type='button';more.className='btn-sm';more.textContent=`查看全部 ${group.total} 条`;more.onclick=()=>changeApp(s,group.app_id);section.append(more);}
      host.append(section);
    }
    if(!host.childElementCount){
      const empty=document.createElement('p');
      empty.textContent=s.includeDrafts?'没有匹配用例，试试其他应用或关键词。':'没有匹配的已发布基线，试试其他应用或关键词。';
      host.append(empty);
    }
    s.matchingCases=data.matching_cases||[];s.matchingCount=data.selectable_count||0;
    const feature=s.node.querySelector('[name="ui-feature"]');
    feature.parentElement.hidden=!s.app;
    const counts={...(data.features||{})};
    if(s.feature&&!Object.hasOwn(counts,s.feature))counts[s.feature]=0;
    options(feature,Object.entries(counts).sort(([a],[b])=>a.localeCompare(b,'zh-CN'))
      .map(([name,count])=>[name,`${name}（${count}）`]),'全部功能');
    feature.value=s.feature;
    if(s.app){
      const bar=document.createElement('div');bar.className='ui-baseline-actions';
      const bulk=document.createElement('button');bulk.type='button';bulk.className='btn-sm';
      bulk.dataset.uiBulk='';bulk.onclick=()=>toggleMatching(s);bar.append(bulk);
      if(data.release_core&&(!s.feature||data.release_core.total))bar.append(coreSelectionButton(s,data.release_core));
      host.prepend(bar);
    }
    s.node.querySelector('[data-ui-case-count]').textContent=`${catalogTarget(s)?systemName(catalogTarget(s).platform)+' · ':''}${data.total||0} 条${catalogTarget(s)?'可运行':'匹配'}${s.includeDrafts?'用例':'基线'}${s.app?'':' · 每个应用先显示 3 条'}`;
    s.next=data.next_cursor||'';
    s.node.querySelector('[data-ui-prev]').disabled=!s.previous.length;
    s.node.querySelector('[data-ui-next]').disabled=!s.next;
    buttonState(s);
  }
  async function loadCatalog(s){
    if(!valid(s))return;
    clearTimeout(s.searchTimer);
    lockCatalogPages(s);
    const query=new URLSearchParams({...filters(s),limit:'20'});if(s.cursor)query.set('cursor',s.cursor);
    try{
      const data=await request(s,'catalog','/ui-executions/catalog?'+query);if(!data)return;
      if(s.module&&!(data.modules||[]).includes(s.module)){
        s.module='';s.cursor='';s.previous=[];remember(s);return loadCatalog(s);
      }
      const app=s.node.querySelector('[name="ui-app"]'),module=s.node.querySelector('[name="ui-module"]');
      options(app,(data.apps||[]).map(a=>[a.app_id,a.name]),'全部应用');app.value=s.app;
      options(module,(data.modules||[]).map(v=>[v,v]),'全部模块');module.value=s.module;
      const channel=(data.apps||[]).find(a=>a.app_id===s.app)?.notification_channel||null;
      if(s.notificationChannel?.channel_id!==channel?.channel_id)s.notifyEnabled=false;
      s.notificationChannel=channel;
      if(catalogTarget(s)){
        if(!data.compatible_cases)throw new Error('设备兼容清单暂不可用，请刷新重试。');
        let removed=0;
        for(const [id,item] of s.selected){
          if(data.compatible_cases[id]!==item.revision){s.selected.delete(id);removed++;}
        }
        s.verifiedTarget=s.target;
        if(removed)notice(s,'已移除 '+removed+' 条与当前手机或已发布版本不匹配的用例。');
      }
      renderCases(s,data);
      // Mark the query whose response has actually been rendered; callers must
      // not infer completion solely from a count that may be unchanged.
      s.node.querySelector('[data-ui-cases]').dataset.uiCatalogQuery=query.toString();
    }catch(error){
      if(s.app&&['app_forbidden','app_unavailable'].includes(error.code)&&!s.uncertain){changeApp(s,'');notice(s,'之前选择的应用已不可用，请重新选择。',true);}
      else{
        s.verifiedTarget='';buttonState(s);
        const host=s.node.querySelector('[data-ui-cases]');host.replaceChildren();host.textContent='无法加载用例，请点击页面刷新后重试。';
        s.node.querySelector('[data-ui-case-count]').textContent='';notice(s,error.message,true);
      }
    }
  }
  function lockCatalogPages(s){
    s.matchingCases=[];s.matchingCount=0;
    const bar=s.node.querySelector('.ui-baseline-actions');
    if(bar)for(const button of bar.querySelectorAll('button'))button.disabled=true;
    s.next='';
    s.node.querySelector('[data-ui-prev]').disabled=true;
    s.node.querySelector('[data-ui-next]').disabled=true;
  }
  function searchCatalog(s,immediate=false){
    if(!valid(s)||s.busy||s.uncertain)return;
    clearTimeout(s.searchTimer);
    lockCatalogPages(s);
    s.pending.get('catalog')?.abort();s.pending.delete('catalog');
    if(s.composing)return;
    s.query=s.node.querySelector('[name="ui-query"]').value;s.cursor='';s.previous=[];
    if(immediate||!s.query)loadCatalog(s);
    else s.searchTimer=setTimeout(()=>loadCatalog(s),300);
  }
  function changeApp(s,app){
    if(s.busy||s.uncertain)return;
    s.snapshotDialog?.close();
    const hadSelection=s.selected.size>0||!!s.target;
    s.runtimeEnvironment='';s.app=app;s.module='';s.feature='';s.cursor='';s.previous=[];s.selected.clear();s.devices=[];s.target='';s.notifyEnabled=false;s.notificationChannel=null;
    s.node.querySelector('[name="ui-app"]').value=app;
    s.pending.get('devices')?.abort();s.pending.delete('devices');for(const card of s.deviceNodes.values())releaseDevicePicture(s,card);s.deviceNodes.clear();
    const cases=s.node.querySelector('[data-ui-cases]');cases.replaceChildren();cases.textContent='正在加载当前应用的用例…';
    s.node.querySelector('[data-ui-case-count]').textContent='';
    if(hadSelection)notice(s,'已切换应用，之前选择的用例和手机已清除，请重新选择。');
    s.node.querySelector('[data-ui-devices]')?.replaceChildren();invalidateStart(s);remember(s);loadCatalog(s);
    if(s.options.mode==='start'&&!app)renderDevices(s);else loadDevices(s);
  }
  function showDeviceScreenshot(s,card,trigger){
    const thumbnail=card.querySelector('img');
    if(!valid(s)||thumbnail.hidden||!thumbnail.complete||!thumbnail.naturalWidth||s.snapshotDialog)return;
    const dialog=document.createElement('dialog');
    dialog.className='ui-device-snapshot-dialog';
    dialog.setAttribute('aria-label',card._uiDevice.name+'截图');
    dialog.innerHTML='<header><strong></strong><button type="button" class="btn-sm" autofocus>关闭</button></header><img>';
    dialog.querySelector('strong').textContent=card._uiDevice.name;
    const img=dialog.querySelector('img');
    img.alt=thumbnail.alt;img.src=thumbnail.currentSrc||thumbnail.src;
    s.snapshotDialog=dialog;
    dialog.onclose=()=>{
      dialog.remove();
      if(s.snapshotDialog===dialog)s.snapshotDialog=null;
      if(valid(s)&&trigger.isConnected&&!trigger.disabled)trigger.focus({preventScroll:true});
    };
    dialog.querySelector('button').onclick=()=>dialog.close();
    dialog.onclick=event=>{if(event.target===dialog)dialog.close();};
    s.node.append(dialog);dialog.showModal();
  }
  function releaseDevicePicture(s,card){
    card.querySelector('[data-device-zoom]').disabled=true;
    card.classList.remove('ui-device-landscape');
    const img=card.querySelector('img');img.hidden=true;img.removeAttribute('src');delete img.dataset.pictureStamp;
    img.dataset.pictureEpoch=String((Number(img.dataset.pictureEpoch)||0)+1);card.dataset.pictureMustRevalidate='true';
    s.options.releasePicture?.(img);
  }
  function renderCaptured(card,d){
    const img=card.querySelector('img'),hasPicture=!!d.snapshot_url&&!img.hidden&&img.hasAttribute('src')&&img.dataset.pictureStamp===d.snapshot_url+'|'+d.snapshot_captured_at;
    card.querySelector('[data-phone-captured]').textContent=hasPicture?(d.snapshot_captured_at?`${d.connection_status!=='ready'?'历史画面 · ':''}截图：${d.snapshot_captured_at}`:`${d.connection_status!=='ready'?'历史画面 · ':''}截图时间未上报`):d.snapshot_captured_at?`截图不可用 · 上次采集：${d.snapshot_captured_at}`:d.snapshot_url?'截图不可用':'尚未采集截图';
  }
  function renderDevices(s){
    const host=s.node.querySelector('[data-ui-devices]'),keep=new Set(),connections=new Map();
    for(const d of s.devices){if(d.connection_status==='offline')continue;const physical=JSON.stringify([d.target.platform,d.target.device_id]);connections.set(physical,(connections.get(physical)||0)+1);}
    if(s.target&&!s.busy&&!s.uncertain&&!s.devices.some(d=>keyOf(d.target)===s.target)){
      let selected;try{selected=JSON.parse(s.target);}catch(_){/* Old saved selection remains unavailable. */}
      if(Array.isArray(selected)&&selected.length===3&&s.devices.some(d=>d.target.platform===selected[2]&&d.target.device_id===selected[1]&&d.connection_status!=='offline')){
        changePhone(s,'');
        notice(s,'所选手机的连接已变化，请重新选择当前执行机器。',true);
      }
    }
    for(const d of s.devices){
      const key=keyOf(d.target);keep.add(key);let card=s.deviceNodes.get(key);
      if(!card){
        card=document.createElement('div');card.className='ui-simple-device';
        card.dataset.pictureMustRevalidate='true';
        card.innerHTML='<input type="radio" name="ui-device"><label class="ui-device-title" data-phone-name></label><span class="ui-simple-preview"><img hidden><small data-picture-fallback>暂无截图</small><button type="button" data-device-zoom aria-haspopup="dialog" disabled><span aria-hidden="true">⤢</span></button></span><span class="ui-simple-device-info"><span data-phone-system></span><span data-phone-version></span><small data-phone-id></small><small data-phone-state></small><small data-phone-connection></small><small data-phone-captured></small></span>';
        const preview=card.querySelector('.ui-simple-preview img');
        const zoom=card.querySelector('[data-device-zoom]');
        zoom.onclick=()=>showDeviceScreenshot(s,card,zoom);
        preview.addEventListener('load',()=>{
          zoom.disabled=preview.hidden||!preview.naturalWidth;
          card.classList.toggle('ui-device-landscape',!zoom.disabled&&preview.naturalWidth>preview.naturalHeight);
        });
        preview.addEventListener('error',()=>{zoom.disabled=true;});
        const input=card.querySelector('input');input.dataset.deviceKey=key;input.onchange=()=>changePhone(s,key);
        input.id='ui-device-radio-'+(++deviceRadioSequence);
        card.querySelector('[data-phone-name]').htmlFor=input.id;
        s.deviceNodes.set(key,card);host.append(card);
      }
      const input=card.querySelector('input');input.checked=s.target===key;input.disabled=d.connection_status!=='ready';
      card.querySelector('[data-phone-name]').textContent=d.name;
      const zoom=card.querySelector('[data-device-zoom]');
      zoom.title='查看'+d.name+'截图大图';zoom.setAttribute('aria-label',zoom.title);
      card.querySelector('[data-phone-system]').textContent='系统：'+systemName(d.target.platform)+' '+(d.os_version||'版本未上报');
      const appVersion=d.connection_status==='mapping_missing'?'此系统未配置':d.app_version||'版本未上报';
      card.querySelector('[data-phone-version]').textContent='应用：'+(d.app_name||d.app_id)+' · 版本：'+appVersion;
      card.querySelector('[data-phone-id]').textContent=`设备编号：${d.target.device_id||'未上报'}`;
      card.querySelector('[data-phone-state]').textContent=labels[d.connection_status]||'设备状态待确认';
      const connection=card.querySelector('[data-phone-connection]'),multiple=connections.get(JSON.stringify([d.target.platform,d.target.device_id]))>1;
      connection.textContent=`${multiple&&d.connection_status!=='offline'?'多个在线连接 · ':''}执行机器：${d.target.runner_id}`;
      card._uiDevice=d;
      card.classList.toggle('ui-device-unavailable',d.connection_status!=='ready');
      const img=card.querySelector('img');img.alt=`${d.name} 最近一次设备画面`;
      card.querySelector('[data-picture-fallback]').textContent=d.snapshot_hint||'暂无截图';
      if(!d.snapshot_url||img.dataset.pictureStamp!==(d.snapshot_url+'|'+d.snapshot_captured_at)){
        if(img.dataset.pictureStamp||img.hasAttribute('src'))releaseDevicePicture(s,card);
        card.querySelector('[data-picture-fallback]').hidden=false;
      }
      renderCaptured(card,d);
      if(d.snapshot_url&&s.options.loadPicture){
        const stamp=d.snapshot_url+'|'+d.snapshot_captured_at;
        if(img.dataset.pictureStamp!==stamp){
          img.dataset.pictureStamp=stamp;const epoch=img.dataset.pictureEpoch=String((Number(img.dataset.pictureEpoch)||0)+1);
          const current=()=>valid(s)&&img.isConnected&&img.dataset.pictureStamp===stamp&&img.dataset.pictureEpoch===epoch;
          Promise.resolve(s.options.loadPicture(img,d,current,{forceFresh:card.dataset.pictureMustRevalidate==='true'}))
            .then(loaded=>{if(current()){if(loaded)delete card.dataset.pictureMustRevalidate;else delete img.dataset.pictureStamp;renderCaptured(card,card._uiDevice);}})
            .catch(()=>{if(current()){delete img.dataset.pictureStamp;renderCaptured(card,card._uiDevice);}});
        }
      }
    }
    for(const [key,card]of s.deviceNodes){if(!keep.has(key)){
      // Keep an explicit selection visible if the registry no longer contains it.
      if(s.target===key){
        card.querySelector('input').disabled=true;card.classList.add('ui-device-unavailable');
        card.querySelector('[data-phone-state]').textContent='所选手机已断开，请连接后刷新或明确改选';
        releaseDevicePicture(s,card);
        const fallback=card.querySelector('[data-picture-fallback]');fallback.hidden=false;fallback.textContent='截图不可用';
        const captured=card.querySelector('[data-phone-captured]');
        captured.textContent=captured.textContent.replace(/^历史画面 · /,'').replace(/^截图：/,'截图不可用 · 上次采集：').replace(/^截图时间未上报$/,'截图不可用 · 时间未上报').replace(/^尚未采集截图$/,'截图不可用');
      }
      else{releaseDevicePicture(s,card);card.remove();s.deviceNodes.delete(key);}
    }}
    const hint=s.node.querySelector('[data-ui-device-hint]');
    hint.textContent=!s.app?'先选择应用，再选择手机。':s.deviceLoading&&!s.devices.length?'正在查找手机，请稍候。':s.deviceError?'手机状态读取失败，请点击页面刷新重试。':!s.devices.length?'没有发现手机，请检查连接后刷新。':'每 5 秒同步连接状态；执行前核对占用与用例兼容性。';
    buttonState(s);
  }
  async function loadDevices(s){
    if(s.options.mode!=='start'||!s.app||s.pending.has('devices'))return;
    const app=s.app;
    s.deviceLoading=true;s.deviceError=false;renderDevices(s);
    try{const data=await request(s,'devices','/ui-executions/devices?'+new URLSearchParams({app_id:app}));if(!data||s.app!==app)return;s.deviceLoading=false;s.devices=data.devices||[];renderDevices(s);}
    catch(error){s.deviceLoading=false;s.deviceError=true;notice(s,'手机状态刷新失败：'+error.message,true);s.devices=s.devices.map(d=>({...d,connection_status:'unknown',snapshot_url:''}));renderDevices(s);}
  }
  function canRefreshPictures(s){return valid(s)&&s.options.mode==='start'&&s.options.canAdmit()&&s.options.canRefreshPictures()===true;}
  function pictureButtonState(s){
    if(!valid(s))return;const button=s.node.querySelector('[data-ui-pictures-refresh]');if(!button)return;
    const allowed=canRefreshPictures(s),pending=s.pending.has('pictures');button.hidden=!allowed;
    button.disabled=!allowed||!s.app||s.busy||s.uncertain||pending||Date.now()<s.pictureRefreshAfter;
    button.textContent=pending?'正在请求截图…':'刷新手机截图';button.setAttribute('aria-busy',String(pending));
    if(!allowed){const hint=s.node.querySelector('[data-ui-picture-notice]');hint.hidden=true;hint.textContent='';}
  }
  function pictureNotice(s,message,error=false){
    if(!canRefreshPictures(s))return;const hint=s.node.querySelector('[data-ui-picture-notice]');
    hint.hidden=false;hint.textContent=message;hint.setAttribute('role',error?'alert':'status');hint.classList.toggle('ui-simple-error',error);
  }
  async function refreshPictures(s){
    if(!valid(s)||s.options.mode==='reports')return;pictureButtonState(s);
    if(s.node.querySelector('[data-ui-pictures-refresh]').disabled)return;
    s.pictureRefreshAfter=Date.now()+10000;pictureNotice(s,'正在请求在线空闲手机采集截图…');
    try{
      const pending=request(s,'pictures','/runners/refresh',{method:'POST',body:{}});pictureButtonState(s);
      const data=await pending;if(!data||!canRefreshPictures(s))return;
      const count=Number(data.requested);
      pictureNotice(s,count===0?'本次没有截图采集请求排队；请检查手机连接，或等待正在执行的任务结束后重试。':
        `${Number.isInteger(count)&&count>0?count+' 台手机的截图采集已排队':'截图采集请求已受理'}，等待手机回传；忙碌手机会跳过，已有截图仍保留。`);
      await loadDevices(s);
    }catch(error){pictureNotice(s,'截图刷新请求失败：'+error.message+'；请稍后重试。',true);}
    finally{if(valid(s)){pictureButtonState(s);clearTimeout(s.pictureTimer);s.pictureTimer=setTimeout(()=>pictureButtonState(s),Math.max(0,s.pictureRefreshAfter-Date.now()));}}
  }
  function releasePurposeState(s){
    const release=s.node.querySelector('[data-ui-release]');if(!release)return;
    const env=s.node.querySelector('[data-runtime-env]');
    if(env){
      env.parentElement.hidden=s.app!=='com.kfb.model';
      env.disabled=s.busy||s.uncertain;
      env.value=(s.uncertain?s.startIntent?.body?.runtime_environment:s.runtimeEnvironment)||'';
    }
    const frozen=s.uncertain?s.startIntent?.body:null,enabled=frozen?frozen.release_report?.enabled===true:s.releaseEnabled;
    const notify=s.node.querySelector('[data-ui-notify]'),canNotify=s.options.canNotify()===true,channel=s.notificationChannel;
    if(!frozen&&(!enabled||!canNotify||!channel?.ready))s.notifyEnabled=false;
    release.disabled=s.busy||s.uncertain;release.checked=enabled;s.node.querySelector('[data-ui-notify-options]').hidden=!enabled;
    notify.checked=frozen?frozen.notifications?.enabled===true:s.notifyEnabled;
    notify.disabled=s.busy||s.uncertain||!enabled||!canNotify||!channel?.ready;
    s.node.querySelector('[data-ui-notify-target]').textContent=!canNotify?'当前账号没有发送通知权限，仍可生成发版报告。':channel?.ready?'报告生成后发送至：'+(channel.target_label||'应用已配置飞书群'):'当前应用未配置可用飞书群，可正常生成发版报告。';
    s.node.querySelector('[data-ui-release-hint]').textContent=enabled?'本次测试结束后自动生成发版报告，使用本次实际测试版本、执行人和结果。':'普通测试仅保留结果、步骤和截图。';
  }
  function payload(s){return {app_id:s.app,...(s.app==="com.kfb.model"&&s.runtimeEnvironment?{runtime_environment:s.runtimeEnvironment}:{}),cases:[...s.selected.values()].map(({case_id,revision})=>({case_id,revision})),targets:[s.devices.find(d=>keyOf(d.target)===s.target).target],release_report:{enabled:s.releaseEnabled===true},notifications:{enabled:s.releaseEnabled===true&&s.options.canNotify()===true&&s.notificationChannel?.ready===true&&s.notifyEnabled===true}};}
  async function start(s,retry=false){
    if(!valid(s)||s.options.mode==='library'||s.busy||!s.options.canAdmit()||!s.options.canExecute())return;
    if(!retry&&s.node.querySelector('[data-ui-start]').disabled)return;
    if(s.uncertain&&!retry){notice(s,'上次提交结果待确认，请先核对上次提交。',true);return;}
    s.busy=true;buttonState(s);notice(s,retry?'正在核对上次提交…':'正在检查所选用例和手机…');
    let submitted=false,deviceWasBusy=retry&&s.startIntent?.deviceWasBusy===true;
    try{
      const body=retry?s.startIntent?.body:payload(s);if(!body)return;
      if(!s.startIntent||JSON.stringify(s.startIntent.body)!==JSON.stringify(body))s.startIntent={key:requestId(),body};
      if(!retry){const preflight=await request(s,'preflight','/ui-executions/preflight',{method:'POST',body});if(!preflight)return;
        if(!preflight.ready && !(preflight.blockers||[]).length)throw new Error('尚未通过执行检查，请刷新后重试');
        const blocking=(preflight.blockers||[]).filter(b=>b.code!=='device_busy');
        if(blocking.length)throw new Error(blocking.map(b=>b.message||b.code||'执行条件未满足').join('；'));
        deviceWasBusy=(preflight.blockers||[]).some(b=>b.code==='device_busy');
        s.startIntent.deviceWasBusy=deviceWasBusy;
      }
      store(s,'pending',s.startIntent);submitted=true;
      const data=await request(s,'start','/ui-executions',{method:'POST',headers:{'Idempotency-Key':s.startIntent.key},body});if(!data)return;
      s.uncertain=false;store(s,'pending',null);s.startIntent=null;selectBatch(s,data.batch.ui_batch_id);store(s,'lastBatch',s.batchId);
      notice(s,deviceWasBusy?'已创建本次测试；手机占用期间任务会等待空闲，请查看下方实时状态。':'已创建本次测试。');showBatch(s,data.batch);
      const batch=s.node.querySelector('[data-ui-batch]');batch.tabIndex=-1;batch.focus({preventScroll:true});batch.scrollIntoView?.({block:'start',behavior:'smooth'});
    }catch(error){if(valid(s)){s.uncertain=submitted&&!error.definitive;if(!s.uncertain){store(s,'pending',null);s.startIntent=null;}if(s.uncertain)notice(s,'提交结果待确认，可安全重试核对：'+error.message,true);else notice(s,error.message,true);}}
    finally{if(valid(s)){s.busy=false;buttonState(s);s.node.querySelector('[data-ui-recover]').hidden=!s.uncertain;}}
  }
  function showBatch(s,batch){
    const host=s.node.querySelector('[data-ui-batch]');host.hidden=false;
    const actions={isCurrent:()=>valid(s)&&s.options.canExecute(),recover:async(id,body)=>{
      if(!valid(s)||!s.options.canExecute()||s.batchId!==id)return;
      try{const data=await request(s,'action',`/ui-executions/${encodeURIComponent(id)}/confirm-stop`,{method:'POST',body});if(data&&s.batchId===id)showBatch(s,data.batch);}
      catch(error){if(valid(s)&&s.batchId===id){await loadBatch(s);throw error;}}
    },cancel:async id=>{const data=await request(s,'action',`/ui-executions/${encodeURIComponent(id)}/cancel`,{method:'POST',body:{}});if(data)showBatch(s,data.batch);},
      rerun:async id=>{if(!valid(s)||!s.options.canAdmit()||!s.options.canExecute())return;s.rerunKeys[id] ||= requestId();const data=await request(s,'action',`/ui-executions/${encodeURIComponent(id)}/rerun`,{method:'POST',headers:{'Idempotency-Key':s.rerunKeys[id]},body:{scope:'failed'}});if(data){delete s.rerunKeys[id];selectBatch(s,data.batch.ui_batch_id);store(s,'lastBatch',s.batchId);showBatch(s,data.batch);}}};
    if(!s.options.canAdmit())delete actions.rerun;
    if(!s.options.canExecute()){delete actions.cancel;delete actions.rerun;delete actions.recover;}
    if(window.UiExecutionReplay)actions.replay=id=>window.UiExecutionReplay.open({batchId:id,request:s.options.request,isCurrent:()=>valid(s)&&s.batchId===id});
    if(s.options.download&&window.UiBatchReport)actions.report=id=>openReport(s,id);
    if(s.options.copy)actions.copy=async id=>{const data=await request(s,'summary',`/ui-executions/${encodeURIComponent(id)}/summary`);if(data&&data.status==='ready')await s.options.copy(data.summary);else if(data)throw new Error('报告尚未就绪');};
    window.UiBatchView.update(host,batch,actions);
    s.batchSettled=batch.execution_settled===true&&['not_requested','ready','failed','expired'].includes(batch.report_status)&&!['pending','queued','retry_wait','sending'].includes(batch.delivery_status);
    if(s.reportId===batch.ui_batch_id)s.reportView?.refresh(batch.report_status==='pending');
  }
  function openReport(s,id,revision,attemptId){
    if(!valid(s))return;
    // Reopening the same linked test keeps its cited revision; choosing another test abandons that intent.
    if(s.reportId===id&&revision===undefined){revision=s.reportRevision;attemptId=s.reportAttemptId;}
    clearReport(s,s.reportId!==id);s.reportId=id;s.reportRevision=revision||'';s.reportAttemptId=attemptId;
    let host=s.node.querySelector('[data-ui-report-preview]');if(!host){host=document.createElement('section');host.dataset.uiReportPreview='';(s.node.querySelector('.ui-history-inspector')||s.node).append(host);}
    if(s.options.mode==='reports')markHistorySelection(s);
    const fromSchedule=s.options.onReturnToSchedule&&s.options.reportIntent?.batchId===id
      &&s.options.reportIntent.revision===(revision||'')&&s.options.reportIntent.attemptId===attemptId;
    host.hidden=false;s.reportView=window.UiBatchReport.mount(host,{batchId:id,revision,attemptId,
      closeLabel:fromSchedule?'返回定时任务':undefined,identity:s.options.identity,canNotify:s.options.canNotify,request:s.options.request,download:s.options.download,loadEvidenceImage:s.options.loadEvidenceImage,loadEvidenceReport:s.options.loadEvidenceReport,copy:s.options.copy,onClose:()=>{if(!valid(s)||s.reportId!==id)return;clearReport(s,true);
      if(fromSchedule){s.options.onReturnToSchedule();return;}
      selectBatch(s,id);loadBatch(s);}});
    host.scrollIntoView?.({block:'start',behavior:'smooth'});
  }
  async function loadBatch(s){
    if(!s.batchId||s.pending.has('batch'))return;
    const id=s.batchId;try{const data=await request(s,'batch','/ui-executions/'+encodeURIComponent(id));if(data&&id===s.batchId)showBatch(s,data.batch);}
    catch(error){notice(s,'本次执行读取失败：'+error.message,true);}
  }
  function renderHistoryCard(button,b){
    const names=(b.case_names||[]).filter(name=>typeof name==='string'&&name.trim());
    const count=Number(b.case_count)||names.length;
    const title=names.length?names[0]+(count>1?` 等 ${count} 条用例`:''):(count?`${count} 条用例测试`:'测试记录');
    const state=({queued:'排队中',blocked:'等待条件满足',running:'执行中',passed:'通过',failed:'失败',cancelled:'已取消',cancelling:'正在停止',interrupted:'已中断'})[b.status]||'状态待确认';
    button.dataset.status=b.status||'unknown';
    button.querySelector('[data-history-title]').textContent=title;
    button.querySelector('[data-history-title]').title=names.join('、');
    button.querySelector('[data-history-status]').textContent=state;
    const purpose=({expired:'报告已过期',not_requested:'普通测试',pending:'发版 · 报告生成中',generating:'发版 · 报告生成中',ready:'发版 · 报告已就绪',failed:'发版 · 报告生成失败'})[b.report_status]||'报告状态待确认';
    button.querySelector('[data-history-app]').textContent=`${b.app_name||b.app_id||'应用未记录'} · ${purpose}`;
    const devices=(b.devices||[]).map(d=>`${d.name||'设备名称未记录'} · ${({android:'安卓',ios:'iOS'})[d.platform]||'系统未记录'} · ${d.app_version||'版本未记录'}`);
    const deviceText=devices.length?devices.slice(0,2).join('；')+(devices.length>2?` 等 ${devices.length} 台设备`:''):'设备信息未记录';
    button.querySelector('[data-history-device]').textContent=deviceText;
    button.querySelector('[data-history-device]').title=devices.join('；');
    const counts=b.counts,parts=[];
    if(counts&&Object.keys(counts).length){
      const total=Object.values(counts).reduce((sum,n)=>sum+(Number(n)||0),0),passed=Number(counts.passed)||0,failed=(Number(counts.failed)||0)+(Number(counts.timeout)||0);
      parts.push(`${count||'—'} 条用例 · ${total} 次执行`,`通过 ${passed}`,`失败 ${failed}`);
      if(total>passed+failed)parts.push(`其他 ${total-passed-failed}`);
    }else parts.push('执行统计未记录');
    if(b.duration_seconds!=null&&Number.isFinite(Number(b.duration_seconds))){const n=Math.max(0,Math.round(Number(b.duration_seconds)));parts.push(`耗时 ${n>=60?Math.floor(n/60)+'分':''}${n%60}秒`);}
    button.querySelector('[data-history-counts]').textContent=parts.join(' · ');
    const date=new Date(Number(b.created_ns)/1e6), time=button.querySelector('[data-history-time]');
    const hasDate=b.created_ns&&Number.isFinite(date.getTime());
    const dateOptions={timeZone:'Asia/Shanghai',hour12:false};
    time.textContent=hasDate?date.toLocaleString('zh-CN',{...dateOptions,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'时间未记录';
    time.title=hasDate?date.toLocaleString('zh-CN',dateOptions)+'（北京）':'';
    button.querySelector('[data-history-owner]').textContent=b.owner_display_name||'执行人未记录';
  }
  async function loadReports(s){
    if(s.pending.has('reports'))return;
    const query=new URLSearchParams({scope:'own',limit:'20'});if(s.app)query.set('app_id',s.app);if(s.cursor)query.set('cursor',s.cursor);
    try{const data=await request(s,'reports','/ui-executions?'+query);if(!data)return;
      const list=s.node.querySelector('[data-ui-reports]'),keep=new Set(),focused=document.activeElement,scrollTop=list.scrollTop;
      list.querySelector('[data-ui-empty-reports]')?.remove();
      let index=0;
      for(const b of data.items||[]){
        keep.add(b.ui_batch_id);let button=s.reportNodes.get(b.ui_batch_id);
        if(!button){button=document.createElement('button');button.type='button';button.className='ui-simple-report-row';button.innerHTML='<span class="ui-history-head"><strong data-history-title></strong><small data-history-app></small></span><b data-history-status></b><span data-history-device></span><span data-history-counts></span><span class="ui-history-time"><time data-history-time></time><small data-history-owner></small></span><em class="ui-history-view">查看结果 →</em>';s.reportNodes.set(b.ui_batch_id,button);}
        if(list.children[index]!==button)list.insertBefore(button,list.children[index]||null);index++;
        renderHistoryCard(button,b);
        button.onclick=async()=>{selectBatch(s,b.ui_batch_id);s.batchSettled=['ready','failed'].includes(b.report_status);
          if(s.batchSettled&&s.options.download&&window.UiBatchReport){s.node.querySelector('[data-ui-batch]').hidden=true;openReport(s,b.ui_batch_id);}
          else{await loadBatch(s);if(valid(s)&&s.batchId===b.ui_batch_id)s.node.querySelector('.ui-history-inspector')?.scrollIntoView?.({block:'nearest'});}
        };
      }
      for(const[id,button]of s.reportNodes)if(!keep.has(id)){button.remove();s.reportNodes.delete(id);}
      markHistorySelection(s);
      if(focused?.isConnected&&focused.classList?.contains('ui-simple-report-row')&&document.activeElement!==focused)focused.focus({preventScroll:true});
      list.scrollTop=scrollTop;
      if(!list.childElementCount){const empty=document.createElement('p');empty.dataset.uiEmptyReports='';empty.textContent=s.app?'当前应用暂无测试记录，可切换应用或发起一次测试。':'还没有你发起的测试。';list.append(empty);}
      s.next=data.next_cursor||'';s.node.querySelector('[data-ui-prev]').disabled=!s.previous.length;s.node.querySelector('[data-ui-next]').disabled=!s.next;
    }catch(error){notice(s,error.message,true);}
  }
  function changeReportApp(s,app){
    if(!valid(s))return;
    clearReport(s,true);
    // A filter change invalidates both the list and any ordinary-test detail.
    for(const slot of ['reports','batch','summary','action']){s.pending.get(slot)?.abort();s.pending.delete(slot);}
    s.app=app;s.cursor='';s.previous=[];s.next='';s.batchId='';s.batchSettled=false;
    s.reportNodes.clear();s.node.querySelector('[data-ui-reports]').innerHTML='<p data-ui-empty-reports>正在加载当前应用的测试…</p>';
    const batch=s.node.querySelector('[data-ui-batch]'),emptyBatch=batch.cloneNode(false);emptyBatch.hidden=true;batch.replaceWith(emptyBatch);
    s.node.querySelector('[data-ui-prev]').disabled=true;s.node.querySelector('[data-ui-next]').disabled=true;
    notice(s,'');loadReports(s);
  }
  async function refresh(){
    const s=state;if(!s||!valid(s)||document.hidden)return;
    pictureButtonState(s);
    const tasks=[];if(s.options.mode==='start'&&!s.busy)tasks.push(loadDevices(s));
    if(s.batchId&&!s.batchSettled)tasks.push(loadBatch(s));
    if(s.options.mode==='reports'&&!s.cursor)tasks.push(loadReports(s));
    if(s.reportView)tasks.push(s.reportView.refresh());
    await Promise.all(tasks);
  }
  function mount(node,options){
    leave();const mode=modes[options.mode]?options.mode:'start';
    const s={node,options:{canExecute:()=>false,canNotify:()=>false,canRefreshPictures:()=>false,canAdmit:()=>true,...options,mode},identity:options.identity(),pending:new Map(),deviceNodes:new Map(),reportNodes:new Map(),devices:[],deviceLoading:false,deviceError:false,selected:new Map(),app:'',module:'',query:'',includeDrafts:false,feature:'',composing:false,cursor:'',previous:[],next:'',target:'',batchId:'',batchSettled:false,busy:false,startIntent:null,uncertain:false,rerunKeys:{},releaseEnabled:false,notifyEnabled:false,notificationChannel:null,pictureRefreshAfter:0};
    state=s;const saved=read(s,'selection');if(saved&&typeof saved.app==='string'){s.app=saved.app;s.module=typeof saved.module==='string'?saved.module:'';s.target=typeof saved.target==='string'?saved.target:'';}
    s.startIntent=mode==='library'?null:read(s,'pending');s.uncertain=!!s.startIntent;
    const entry=options.entrySelection;
    if(mode==='start'&&!s.uncertain&&entry&&typeof entry.app==='string'&&Array.isArray(entry.cases)){
      s.app=entry.app;s.module='';s.target='';
      for(const item of entry.cases.slice(0,200)){
        if(item&&typeof item.case_id==='string'&&typeof item.revision==='string')s.selected.set(item.case_id,{case_id:item.case_id,revision:item.revision,task_name:item.task_name});
      }
    }
    node.classList.add('ui-simple');node.dataset.uiMode=mode;node.innerHTML=`<header class="ui-simple-heading"><div><p>工作台 <span aria-hidden="true">/</span> UI 自动化</p><h1>${modes[mode]}</h1></div><div class="ui-workbench-mark" aria-hidden="true"><i></i><i></i><span>从容测试<br>安心发布</span></div><button type="button" class="btn-sm" data-ui-refresh>刷新</button></header><p class="ui-simple-intro">${mode==='reports'?'选中一条测试，查看结果、执行步骤和截图。用于发版的测试结束后会生成报告。':mode==='library'?'创建和查找用例，选好基线后到“真机测试”选择手机；未发布用例需先试跑通过。':'选择应用和手机后，勾选这台手机可运行的基线。需要发版报告时，勾选“用于发版”。'}</p>${mode==='start'?'<ol class="ui-workbench-flow" aria-label="测试流程"><li><b>01</b> 选择手机</li><li><b>02</b> 勾选基线</li><li><b>03</b> 查看结果</li></ol>':''}<p data-ui-notice role="status"></p><button type="button" class="btn-sm" data-ui-recover hidden>核对上次提交</button><fieldset data-ui-form><div class="ui-simple-filters"><label>应用<select name="ui-app"><option value="">全部应用</option></select></label>${mode!=='reports'?'<label>模块<select name="ui-module"><option value="">全部模块</option></select></label><div class="ui-simple-search"><label for="ui-catalog-query">搜索基线 / 用例</label><div class="ui-simple-search-input"><input id="ui-catalog-query" type="search" name="ui-query" maxlength="200" placeholder="基线文件名、用例名或步骤关键词" aria-describedby="ui-catalog-search-hint"><button type="button" class="btn-sm" data-ui-search>搜索</button></div><small id="ui-catalog-search-hint">输入后自动筛选，按 Enter 或点搜索立即查找</small></div>':''}</div>${mode==='library'?'<label class="ui-simple-drafts"><input type="checkbox" data-ui-include-drafts> 显示未发布用例</label>':''}<div class="ui-simple-selection" data-ui-selected aria-label="已选择的用例"></div><div class="ui-simple-content"><section class="ui-simple-case-panel" aria-label="用例">${mode!=='reports'?'<div class="ui-workbench-section-head"><h2>测试基线</h2><p data-ui-case-count role="status" aria-live="polite"></p><label class="ui-baseline-feature" hidden>功能<select name="ui-feature"><option value="">全部功能</option></select></label></div><div data-ui-cases></div>':'<div data-ui-reports></div>'}<div class="ui-simple-pages"><button type="button" class="btn-sm" data-ui-prev disabled>上一页</button><button type="button" class="btn-sm" data-ui-next disabled>下一页</button></div></section>${mode==='start'?'<section class="ui-simple-device-panel"><div class="ui-simple-heading"><h2>选择手机</h2><button type="button" class="btn-sm" data-ui-pictures-refresh hidden title="请求在线空闲手机采集截图，忙碌手机会跳过">刷新手机截图</button></div><p data-ui-picture-notice role="status" hidden></p><p data-ui-device-hint></p><div class="ui-simple-devices" data-ui-devices></div></section>':''}</div></fieldset>${mode==='library'?'<div class="ui-simple-submit"><div class="ui-workbench-selection"><small>已选基线</small><span data-ui-selection-count></span></div><button type="button" class="btn-primary" data-ui-go-start disabled>去选手机 →</button></div>':''}${mode==='start'?'<div class="ui-simple-submit"><div class="ui-workbench-selection"><small>本次测试</small><span data-ui-selection-count></span><span id="ui-start-hint" data-ui-start-hint role="status" aria-live="polite"></span></div><div class="ui-simple-submit-actions"><div class="ui-simple-purpose"><label><input type="checkbox" data-ui-release> 用于发版</label><p data-ui-release-hint></p><div data-ui-notify-options hidden><label><input type="checkbox" data-ui-notify> 报告生成后发送飞书通知</label><p data-ui-notify-target></p></div></div><button type="button" class="btn-primary" data-ui-start aria-describedby="ui-start-hint" disabled>开始测试</button></div></div>':''}<section data-ui-batch hidden aria-label="本次测试"></section>`;
    if(mode==='reports')mountHistoryLayout(s);
    s.node.querySelector('[data-ui-recover]').hidden=!s.uncertain;
    s.node.querySelector('[data-ui-recover]').onclick=()=>start(s,true);
    if(s.uncertain)notice(s,'上次提交结果待确认，请先核对，避免重复执行。',true);
    const app=s.node.querySelector('[name="ui-app"]');app.onchange=()=>mode==='reports'?changeReportApp(s,app.value):changeApp(s,app.value);
    const load=()=>mode==='reports'?loadReports(s):loadCatalog(s);
    s.node.querySelector('[data-ui-refresh]').onclick=()=>{load();if(mode!=='reports')loadDevices(s);if(s.batchId&&!s.batchSettled)loadBatch(s);s.reportView?.refresh(true);};
    s.node.querySelector('[data-ui-prev]').onclick=()=>{if(!s.previous.length)return;s.cursor=s.previous.pop();load();};
    s.node.querySelector('[data-ui-next]').onclick=()=>{if(!s.next)return;s.previous.push(s.cursor);s.cursor=s.next;load();};
    if(mode!=='reports'){
      if(mode==='library'){
        s.node.querySelector('[data-ui-go-start]').onclick=()=>{
          if(valid(s)&&s.options.canExecute()&&s.selected.size)s.options.openStartTest?.({app:s.app,cases:[...s.selected.values()].map(item=>({...item}))});
        };
      }else{
      s.node.querySelector('[data-ui-start]').onclick=()=>start(s);
      s.node.querySelector('[data-ui-pictures-refresh]').onclick=()=>refreshPictures(s);
      const envLabel=document.createElement('label');
      envLabel.innerHTML='运行环境 <select data-runtime-env><option value="">沿用当前环境</option><option value="qa">测试环境</option><option value="h5_pre">预发布环境（H5）</option><option value="production">正式环境</option></select>';
      s.node.querySelector('[data-ui-release]').closest('label').before(envLabel);
      envLabel.hidden=s.app!=='com.kfb.model';
      envLabel.querySelector('select').onchange=e=>{s.runtimeEnvironment=e.target.value;invalidateStart(s);};
      s.node.querySelector('[data-ui-release]').onchange=event=>{s.releaseEnabled=event.target.checked;if(!s.releaseEnabled)s.notifyEnabled=false;invalidateStart(s);};
      s.node.querySelector('[data-ui-notify]').onchange=event=>{s.notifyEnabled=event.target.checked;invalidateStart(s);};
      }
      s.node.querySelector('[name="ui-feature"]').onchange=event=>{s.feature=event.target.value;s.cursor='';s.previous=[];loadCatalog(s);};
      s.node.querySelector('[name="ui-module"]').onchange=event=>{s.module=event.target.value;s.feature='';s.cursor='';s.previous=[];remember(s);loadCatalog(s);};
      const queryInput=s.node.querySelector('[name="ui-query"]');
      queryInput.oninput=event=>{if(!event.isComposing)searchCatalog(s);};
      queryInput.addEventListener('compositionstart',()=>{s.composing=true;clearTimeout(s.searchTimer);lockCatalogPages(s);s.pending.get('catalog')?.abort();s.pending.delete('catalog');});
      queryInput.addEventListener('compositionend',()=>{s.composing=false;searchCatalog(s);});
      queryInput.onkeydown=event=>{
        if(event.key!=='Enter'||event.isComposing||s.composing||event.keyCode===229)return;
        event.preventDefault();searchCatalog(s,true);
      };
      s.node.querySelector('[data-ui-search]').onclick=()=>searchCatalog(s,true);
      const drafts=s.node.querySelector('[data-ui-include-drafts]');
      if(drafts)drafts.onchange=()=>{s.includeDrafts=drafts.checked;s.module='';s.cursor='';s.previous=[];remember(s);loadCatalog(s);};
      loadCatalog(s);
      if(mode==='start'){
        if(s.app)loadDevices(s);else renderDevices(s);
        const last=read(s,'lastBatch');if(typeof last==='string'&&/^uib_[a-zA-Z0-9_]+$/.test(last)){selectBatch(s,last);loadBatch(s);}
      }
    }else{
      // The execution catalog is admission-gated; rollback reads all currently scoped reports.
      if(s.options.canAdmit())request(s,'apps','/ui-executions/catalog').then(data=>{if(data){const values=(data.apps||[]).map(a=>[a.app_id,a.name]);app.replaceChildren(new Option('全部应用',''));for(const[v,l]of values)app.add(new Option(l,v));app.value=s.app;}}).catch(error=>notice(s,error.message,true));
      else s.app='';
      loadReports(s);
    }
    if(mode==='reports'&&options.reportIntent)openReport(s,options.reportIntent.batchId,options.reportIntent.revision,options.reportIntent.attemptId);
    s.timer=setInterval(refresh,5000);
    return s;
  }
  window.UiSimpleFlow={mount,leave,reset,refresh};
})();
