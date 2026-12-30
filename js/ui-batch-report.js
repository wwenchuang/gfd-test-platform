// Report actions never create execution jobs. A report revision pins every export.
(() => {
  const make=(tag,text)=>{const node=document.createElement(tag);if(text!==undefined)node.textContent=String(text);return node;};
  // Presentation only. Keep archived snapshots and exported report revisions immutable.
  const mobileEditions=new Map([['com.kfb.model','手机版'],['com.kfb.3d','手机版'],
    ['com.kfb.model.hd','HD 平板版'],['com.kfb.3dhd','HD 平板版']]);
  function attemptEdition(snapshot,attempt){
    if(!attempt)return '';
    const device=attempt.device_snapshot||{};
    const packages=[attempt.metadata?.app_package,...(device.app_versions||[]).map(v=>v?.package)];
    const editions=new Set(packages.map(p=>mobileEditions.get(p)).filter(Boolean));
    if(!editions.size)return '';
    if(mobileEditions.has(snapshot.app_id))editions.add(mobileEditions.get(snapshot.app_id));
    if(/^iPhone/i.test(device.model))editions.add('手机版');
    if(/^(?:iPad|(?:HONOR|荣耀)?\s*MagicPad)/i.test(device.model))editions.add('HD 平板版');
    return editions.size===1?[...editions][0]:'端别待核';
  }
  // A Runner attempt can stop at the environment guard before a business step starts.
  // Only show reasons already present in the report. Never print raw diagnostics.
  function precheckOnly(attempt) {
    if(!['failed','blocked'].includes(attempt?.status)||attempt.result?.business_executed===true)return false;
    if(attempt.steps!=null&&(!Array.isArray(attempt.steps)||attempt.steps.some(step=>step?.status!=='pending')))return false;
    return [attempt.result?.stderr,attempt.block_message].some(value=>typeof value==='string'&&
      /^环境预检阻塞：.{1,240}业务冒烟未执行。?$/.test(value.trim()));
  }
  // Interpret each retry independently. A raw failed status can precede all business steps.
  function unexecutedReason(attempt){
    if(!['failed','blocked'].includes(attempt?.status)||attempt.result?.business_executed===true)return '';
    if(attempt.steps!=null&&(!Array.isArray(attempt.steps)||attempt.steps.some(step=>step?.status!=='pending')))return '';
    if(attempt.block_code==='fixture_preflight'||precheckOnly(attempt))return '预检受阻，业务未执行';
    return attempt.result?.business_executed===false?'业务未执行':'';
  }
  function precheckSummary(snapshot){
    const view=snapshot.presentation, attempts=snapshot.attempts;
    if(!view||view.conclusion_status==='passed'||view.passed_count!==0||!Array.isArray(attempts)||
      !attempts.length||view.attempt_count!==attempts.length||!attempts.every(precheckOnly))return null;
    const reasons=new Set();
    for(const note of Array.isArray(view.concerns)?view.concerns:[]){
      const match=typeof note==='string'&&note.match(/。环境预检阻塞：([^。\r\n]{1,120})。业务冒烟未执行。?$/);
      if(match) reasons.add(match[1]);
    }
    const detail=reasons.size===1 ? ' · '+[...reasons][0] : '';
    return {title:'环境预检受阻'+detail+'。业务冒烟未执行。',
      counts:'本批 '+view.case_count+' 条用例，记录了 '+attempts.length+' 次尝试，均未进入业务步骤。请先核对设备和目标应用，再安排复测。'};
  }
  function exploration(parent,request,valid,run='sample',revision=''){
    const sample=run==='sample';
    const card=make('section');
    card.className='wb-intel-panel wi-explore';
    card.setAttribute('aria-label','安全探索');
    const read=make('button',sample?'回放离线示例':'查找未覆盖路径');
    read.type='button';read.className='btn-sm';
    const result=make('div');
    result.setAttribute('aria-live','polite');
    card.append(make('h3','安全探索 · '+(sample?'EPONE 绑定示例':'本批次归档')),
      make('p','只读回放，不操作手机。候选场景需要审核，不计入测试成绩。'),read,result);
    parent.append(card);
    read.onclick=async()=>{
      if (read.disabled||!valid()) return;
      read.disabled=true;result.textContent='读取路径中…';
      const current=()=>card.isConnected&&valid();
      try{
        const reply=await request('/failure-analysis/exploration?'+new URLSearchParams({run_id:run,revision}),{method:'GET'});
        if(!current())return;
        const data=reply?.task;
        if(!reply.ok || data?.run_id!==run || data.sample!==sample || (!sample && data.revision!==revision) ||
           data.read_only!==true || !Array.isArray(data.paths))throw Error();
        const n=data.counts;
        result.replaceChildren(make('strong','脚本 '+n.scripts+' · 已走过 '+n.visited+' · 待核对场景 '+n.candidates+' · 已拦截 '+n.blocked));
        for(const p of data.paths){
          const child=make('article');
          const [label,cls]=({visited:['已走过','wi-green'],candidate:['待核对场景','wi-blue'],blocked:['停止','wi-amber']})[p.status]||['未识别','wi-amber'];
          child.className='wi-note '+cls;
          child.append(make('strong',label+' · '+p.start),make('span',p.path.join(' → ')));
          if(p.reason||p.expected) child.append(make('span',p.reason||p.expected));
          if(!sample && /^[a-zA-Z0-9_-]{1,128}$/.test(p.attempt_id)){
            const link=make('a',p.screenshot?'查看原尝试和截图':'查看原尝试');
            link.href='?'+new URLSearchParams({ui_batch:run,report_revision:revision,ui_attempt:p.attempt_id});
            child.append(link);
          }
          result.append(child);
        }
        if(data.stop_reason)result.append(make('p',data.stop_reason));
        const candidates=data.paths.filter(p=>p.status==='candidate');
        if(!candidates.length)return;
        const download=make('button','导出候选场景');
        download.type='button';download.className='btn-sm';
        download.onclick=()=>{
          if(!current())return;
          const file=new Blob([JSON.stringify({sample,run,revision,review_required:true,candidates},null,2)],{type:'application/json'});
          const save=make('a');
          save.download=(sample?'离线示例':run)+'-候选场景.json';
          save.href=URL.createObjectURL(file);save.click();setTimeout(()=>URL.revokeObjectURL(save.href),1000);
        };
        result.append(download);
      }catch(_){if(current()) result.textContent='路径暂不可用，请核对报告版本和权限。';}
      finally{if(current()) read.disabled=false;}
    };
  }
  function mount(node,options){
    const identity=options.identity(),base='/ui-executions/'+encodeURIComponent(options.batchId);
    let active=true,busy=false,revealed=false,status='',revision='',snapshot=null,controller=null,nextRefreshAt=0,evidenceOpen=false,evidenceFocus=null,reportFocus=null,deliverySignature='',refreshError='',preview=null,evidenceLoaded=false,evidenceSignature='';
    const valid=()=>active&&node.isConnected&&options.identity()===identity;
    node.classList.add('ui-batch-report');
    node.innerHTML='<header><div><p>本人本次执行</p><h2 data-report-title>本次报告</h2></div><button type="button" class="btn-sm" data-report-close>收起</button></header><p data-report-owner></p><p data-report-state role="status">正在读取报告…</p><div class="ui-report-actions"><button type="button" class="btn-sm" data-report-replay>查看执行回放</button><button type="button" class="btn-sm" data-report-evidence-refresh hidden>刷新执行证据</button><button type="button" class="btn-sm" data-report-retry hidden>重新生成报告</button><button type="button" class="btn-sm" data-report-download="docx" hidden>下载 Word</button><button type="button" class="btn-sm" data-report-download="html" hidden>下载 HTML</button><button type="button" class="btn-sm" data-report-download="md" hidden>下载 Markdown</button><button type="button" class="btn-sm" data-report-copy hidden>复制测试摘要</button></div><div data-report-notifications role="status"></div><pre data-report-summary></pre><div data-report-attempts></div><div data-report-evidence></div><p data-report-message role="status"></p>';
    const pathsHost=make('div');
    node.querySelector('[data-report-attempts]').before(pathsHost);
    const analysisHost=make('div');analysisHost.dataset.reportFailureAnalysis='';node.querySelector('[data-report-attempts]').before(analysisHost);
    if(options.closeLabel)node.querySelector('[data-report-close]').textContent=options.closeLabel;
    // A linked attempt must never fall back to another attempt in the same batch.
    const linked=options.attemptId!==undefined;
    let linkedArtifacts=[],linkedFailure=null;
    const notice=make('p'),context=make('section');
    notice.dataset.reportAttemptNotice='';notice.setAttribute('role','status');notice.hidden=true;
    context.dataset.reportFailureContext='';context.hidden=true;
    if(linked){
      node.querySelector('[data-report-summary]').before(notice,context);
      node.querySelector('[data-report-replay]').hidden=true;
    }
    function renderAttempt(ready){
      if(!linked)return;
      linkedFailure=null;linkedArtifacts=[];context.hidden=true;context.replaceChildren();
      defectHost.hidden=true;defectHost.replaceChildren();defectSignature='';
      const replay=node.querySelector('[data-report-replay]');replay.hidden=true;
      const attempts=ready&&Array.isArray(snapshot.attempts)?snapshot.attempts:[];
      const matches=attempts.filter(item=>item?.attempt_id===options.attemptId);
      notice.hidden=false;
      if(!options.attemptId){notice.textContent='链接中的尝试编号无效，请重新打开原始记录。';return;}
      if(!ready){notice.textContent='当前没有可读取的报告快照，暂时无法定位这次尝试。';return;}
      if(matches.length!==1){notice.textContent='本报告中未找到唯一匹配的尝试，请核对原始记录。';return;}
      const [attempt]=matches;
      notice.hidden=true;context.hidden=false;
      const blocked=attempt.status==='blocked'||attempt.block_code==='fixture_preflight'||
        attempt.result?.business_executed===false||precheckOnly(attempt);
      const failed=!blocked&&['failed','interrupted','timeout'].includes(attempt.status);
      if(failed&&attempt.status==='failed'&&!attempt.block_code&&['android','ios'].includes(attempt.platform))linkedFailure=attempt;
      const heading=failed?'本次失败证据':'本次执行证据';
      context.setAttribute('aria-label',heading);
      const platform=[({ios:'iOS',android:'Android'})[attempt.platform]||'移动端',
        attemptEdition(snapshot,attempt)].filter(Boolean).join(' · ');
      const reason=unexecutedReason(attempt);
      const outcome=reason||({blocked:'前置阻塞',failed:'失败',passed:'通过',interrupted:'中断',timeout:'超时'})[attempt.status]||'待核对';
      const label=make('label','已定位的尝试 '),select=make('select');
      select.dataset.reportAnalysisAttempt='';select.disabled=true;
      select.add(new Option([attempt.metadata?.task_name||attempt.case_id||'测试用例',platform,
        '第 '+(attempt.attempt_no||1)+' 次',outcome].join(' · '),attempt.attempt_id));
      label.append(select);context.append(make('h3',heading),label);
      if(reason)context.append(make('p',reason+'。'));
      if(failed){
        const steps=Array.isArray(attempt.steps)&&attempt.step_progress_known!==false?attempt.steps:[];
        const index=steps.findIndex(s=>s?.status==='failed'&&typeof s.label==='string'&&s.label.trim());
        context.append(make('p',index<0?'本次未记录可定位的失败步骤。':
          '首个已记录的失败步骤 · 第 '+(index+1)+' 步 · '+steps[index].label));
      }
      linkedArtifacts=(Array.isArray(snapshot.artifacts)?snapshot.artifacts:[])
        .filter(a=>a?.attempt_id===attempt.attempt_id&&/^[0-9a-f]{64}$/.test(a.artifact_id));
      replay.hidden=!linkedArtifacts.some(a=>a.kind==='html');
      if(!linkedArtifacts.length)context.append(make('p','本次尝试没有可查看的截图或回放。'));
    }
    function failureLocation(row) {
      if (status!=='ready' || snapshot?.ui_batch_id!==options.batchId ||
          !Array.isArray(snapshot.attempts) || !/^[a-f0-9]{64}$/.test(revision)) return null;
      const matches=snapshot.attempts.filter(a=>a?.attempt_id===row.case_id);
      if (matches.length!==1 || matches[0].status!==row.status || matches[0].step_progress_known!==true) return null;
      const steps=matches[0].steps;
      if (!Array.isArray(steps) || steps.filter(s=>s?.status==='failed').length!==row.failed_steps) return null;
      const index=steps.findIndex(s=>s?.status==='failed' && typeof s.label==='string' && s.label.trim());
      return index<0?null:{number:index+1,revision};
    }
    const analysisView=linked?null:window.FailureAnalysis?.mount(analysisHost,{source:'ui',failureLocation,runId:options.batchId,request:options.request,identity:options.identity});
    const defectHost=make('section');
    defectHost.setAttribute('aria-label','飞书项目缺陷');defectHost.className='ui-project-defects';defectHost.hidden=true;
    analysisHost.after(defectHost);
    let defectSignature='';
    const defectMessages={
      needs_evidence:'本次没有可登记的业务断言证据，请查看失败调查。',
      configuration_required:'当前应用的飞书项目目标、需求关联或负责人配置待核对。',
      report_link_unconfigured:'工作台报告访问地址待配置。',
      owner_unresolved:'未读到唯一开发负责人，请核对飞书需求上的角色。',
      requirement_unresolved:'飞书需求关联待核对。',
      receipt_unknown:'飞书建单结果待确认，平台正在查找原单。',
      rejected:'飞书拒绝建单，请核对必填字段和权限。',
      draft:'确认已保存，等待建单回执。',
      defect_report_changed:'报告有更新，请刷新后重新核对。',
      defect_evidence_required:'当前报告的失败断言或同次执行证据已变化。',
      defect_actual_invalid:'请填写可共享的实际现象，避免输入凭据或整段日志。',
    };
    const text=(selector,value)=>{node.querySelector(selector).textContent=value;};
    async function action(button,callback,feedback=node.querySelector('[data-report-message]')){
      if(!valid()||button.disabled)return;button.disabled=true;button.setAttribute('aria-busy','true');refreshError='';feedback.textContent='';
      try{const message=await callback();if(valid()&&feedback.isConnected&&message)feedback.textContent=message;}
      catch(error){if(valid()&&feedback.isConnected)feedback.textContent=error.message||'操作失败，请重试。';}
      finally{if(valid()){button.disabled=false;button.removeAttribute('aria-busy');}}
    }
    const artifactPath=item=>base+'/artifacts/'+item.artifact_id;
    async function downloadEvidence(item){
      const filename=await options.download(artifactPath(item),item.display_name);
      return `已发起下载：${filename}。请在浏览器下载记录中确认。`;
    }
    async function loadEvidence(force=false){
      if(evidenceLoaded&&!force)return;
      const data=await options.request(base+'/evidence',{signal:controller?.signal});if(!valid())return;
      if(!data?.ok||!Array.isArray(data.artifacts))throw new Error(data?.error||'执行证据读取失败，请刷新重试。');
      evidenceLoaded=true;renderEvidence(data.artifacts,data.can_rename);
    }
    function closePreview(){
      const previous=preview;if(!previous)return;preview=null;
      previous.controller.abort();if(previous.url)URL.revokeObjectURL(previous.url);
      previous.dialog.close();previous.dialog.remove();
    }
    async function previewReport(item,label){
      if(!valid())return;
      closePreview();
      const dialog=make('dialog'),header=make('header'),close=make('button','关闭预览'),message=make('p','正在读取原始报告…');
      dialog.className='ui-evidence-dialog';dialog.setAttribute('aria-label',label);
      close.type='button';close.className='btn-sm';header.append(make('strong',label),close);
      message.setAttribute('role','status');dialog.append(header,message);node.append(dialog);
      const current={dialog,controller:new AbortController(),url:''};preview=current;
      const live=()=>valid()&&preview===current&&!current.controller.signal.aborted;
      close.onclick=closePreview;dialog.oncancel=event=>{event.preventDefault();closePreview();};
      dialog.onclose=()=>{if(preview===current)closePreview();};dialog.showModal();
      try{
        const blob=await options.loadEvidenceReport(artifactPath(item),{signal:current.controller.signal});
        if(!live())return;
        if(blob.type.split(';')[0]!=='text/html')throw Error('报告格式异常，请重试');
        const frame=make('iframe');frame.title=label;
        frame.setAttribute('sandbox','');frame.referrerPolicy='no-referrer';
        frame.style.cssText='display:block;width:100%;height:70vh;border:0;background:white';
        current.url=URL.createObjectURL(blob);frame.src=current.url;dialog.append(frame);message.remove();
      }catch(error){if(live())message.textContent=error.message||'原始报告暂时无法读取，请重试。';}
    }
    async function previewImage(item,label){
      if(!valid())return;closePreview();
      const dialog=make('dialog'),header=make('header'),close=make('button','关闭预览'),message=make('p','正在加载原图…'),viewport=make('div'),img=make('img'),actions=make('div'),download=make('button','下载图片'),zoom=make('button','放大查看'),retry=make('button','重新加载'),feedback=make('p');
      dialog.className='ui-evidence-dialog';dialog.setAttribute('aria-label',label+'预览');
      header.append(make('strong',label),close);message.setAttribute('role','status');
      close.dataset.evidenceClose='';viewport.dataset.evidenceViewport='';zoom.dataset.evidenceZoom='';retry.dataset.evidenceRetry='';
      for(const button of [close,download,zoom,retry]){button.type='button';button.className='btn-sm';}
      feedback.dataset.evidenceMessage='';feedback.setAttribute('role','status');
      img.alt=label;img.hidden=true;zoom.hidden=true;retry.hidden=true;viewport.append(img);actions.className='ui-report-actions';actions.append(zoom,download,retry);dialog.append(header,message,viewport,actions,feedback);node.append(dialog);
      const current={dialog,controller:new AbortController(),url:''};preview=current;
      const stillCurrent=()=>valid()&&preview===current&&!current.controller.signal.aborted;
      close.onclick=closePreview;dialog.onclose=()=>{if(preview===current)closePreview();};
      dialog.oncancel=event=>{event.preventDefault();closePreview();};dialog.onclick=event=>{if(event.target===dialog)closePreview();};
      download.onclick=()=>action(download,()=>downloadEvidence(item),feedback);retry.onclick=()=>previewImage(item,label);
      zoom.onclick=()=>{const enlarged=viewport.classList.toggle('is-zoomed');zoom.textContent=enlarged?'适应窗口':'放大查看';zoom.setAttribute('aria-pressed',String(enlarged));};
      const fail=error=>{if(!stillCurrent())return;if(current.url){URL.revokeObjectURL(current.url);current.url='';}img.removeAttribute('src');img.hidden=true;zoom.hidden=true;message.textContent=error;retry.hidden=false;};
      img.onload=()=>{if(!stillCurrent())return;img.hidden=false;zoom.hidden=false;message.textContent=`原图 · ${img.naturalWidth} × ${img.naturalHeight}`;};
      img.onerror=()=>fail('图片无法解码，请重新加载或联系管理员检查原始截图。');
      dialog.showModal();
      try{
        const blob=await options.loadEvidenceImage(artifactPath(item),item.kind,{signal:current.controller.signal});
        if(!stillCurrent())return;current.url=URL.createObjectURL(blob);img.src=current.url;
      }catch(error){fail(error.message||'图片暂时无法读取，请重试。');}
    }
    function editName(button,row,item,items){
      if(row.querySelector('form'))return;
      const form=make('form'),field=make('input'),save=make('button','保存名称'),cancel=make('button','取消'),reset=make('button','恢复自动名称'),message=make('small');
      field.type='text';field.maxLength=100;field.required=true;field.value=(item.custom_name||item.display_name||'').slice(0,100);
      field.setAttribute('aria-label','截图名称');form.className='ui-report-actions';
      save.type='submit';reset.type=cancel.type='button';reset.dataset.nameReset='';
      for(const control of [save,cancel,reset])control.className='btn-sm';
      message.setAttribute('role','status');button.hidden=true;
      const close=()=>{form.remove();button.hidden=false;button.focus();};
      async function persist(name){
        if(form.getAttribute('aria-busy')==='true')return;
        form.setAttribute('aria-busy','true');save.disabled=cancel.disabled=reset.disabled=true;
        try{
          const response=await options.request(base+'/evidence/name',{method:'POST',body:{attempt_id:item.attempt_id,artifact_id:item.artifact_id,previous_name:item.custom_name||'',name}});
          if(!valid()||!form.isConnected)return;
          if(!response?.ok)throw new Error(response?.error||response?.code||'名称保存失败，请重试');
          const updated={...item,custom_name:response.custom_name,display_name:response.custom_name||item.auto_name};
          renderEvidence(items.map(entry=>entry===item?updated:entry),true);
          const focus=Array.from(node.querySelectorAll('[data-evidence-rename]')).find(el=>el.dataset.evidenceRename===item.artifact_id&&el.dataset.attempt===item.attempt_id);
          focus?.focus();text('[data-report-message]',name?'截图名称已保存。':'已恢复自动名称。');
        }catch(error){if(valid())message.textContent=error.message||'保存失败，请重试';}
        finally{form.removeAttribute('aria-busy');save.disabled=cancel.disabled=reset.disabled=false;}
      }
      cancel.onclick=close;reset.onclick=()=>persist('');
      form.onsubmit=event=>{event.preventDefault();const name=field.value.trim();if(name)persist(name);else message.textContent='请输入截图名称';};
      field.onkeydown=event=>{if(event.key==='Escape'&&!cancel.disabled){event.preventDefault();close();}};
      form.append(field,save,cancel);if(item.custom_name)form.append(reset);form.append(message);row.append(form);field.focus();field.select();
    }
    function renderEvidence(items,editable=false){
      if(linked){
        const ids=new Set(linkedArtifacts.map(item=>item.artifact_id));
        items=(items||[]).filter(item=>item?.attempt_id===options.attemptId&&ids.has(item.artifact_id));
      }
      const editions=new Map((snapshot?.attempts||[]).filter(a=>a?.attempt_id)
        .map(a=>[a.attempt_id,attemptEdition(snapshot,a)]));
      const signature=JSON.stringify([items||[],editable,[...editions]]);if(signature===evidenceSignature)return;evidenceSignature=signature;
      const host=node.querySelector('[data-report-evidence]');evidenceOpen=host.querySelector('details')?.open??evidenceOpen;host.replaceChildren();
      const artifacts=(items||[]).filter(item=>/^[a-f0-9]{64}$/.test(item.artifact_id)&&['html','jpg','png'].includes(item.kind));
      const count=artifacts.length;
      if(count){
        const evidence=make('details');evidence.open=evidenceOpen;evidence.append(make('summary',`执行证据（${count} 份）`));
        for(const [heading,group]of [['执行截图',artifacts.filter(item=>item.kind!=='html')],['报告附件',artifacts.filter(item=>item.kind==='html')]]){
          if(!group.length)continue;evidence.append(make('h4',heading));
          const list=make('div');list.className='ui-evidence-list';
          for(const [index,item]of group.entries()){
            const isImage=item.kind!=='html',name=isImage?(item.display_name||`执行现场 · 图片 ${index+1}`):`原始报告 ${index+1}`;
            const label=[editions.get(item.attempt_id),name].filter(Boolean).join(' · ');
            const row=make('div'),info=make('div'),buttons=make('div'),button=make('button',isImage?'下载图片':'下载网页文件');
            row.className='ui-evidence-item';info.append(make('strong',label),make('small',isImage?[item.capture_context,item.kind.toUpperCase()].filter(Boolean).join(' · '):'HTML 网页文件 · 不是图片'));
            button.type='button';button.className='btn-sm';button.dataset.artifactId=item.artifact_id;
            button.onclick=()=>action(button,()=>downloadEvidence(item));buttons.append(button);
            if(isImage){const open=make('button','预览原图');open.type='button';open.className='btn-sm';open.dataset.evidencePreview=item.artifact_id;open.setAttribute('aria-label','预览：'+label);open.onclick=()=>previewImage(item,label);buttons.append(open);}
            if(!isImage&&options.loadEvidenceReport){
              const open=make('button','查看原始报告');open.type='button';open.className='btn-sm';
              open.onclick=()=>previewReport(item,label);buttons.prepend(open);
            }
            if(isImage&&editable){
              const rename=make('button','改名');rename.type='button';rename.className='btn-sm';
              rename.dataset.evidenceRename=item.artifact_id;rename.dataset.attempt=item.attempt_id;
              rename.setAttribute('aria-label','修改截图名称：'+label);rename.onclick=()=>editName(rename,row,item,artifacts);buttons.append(rename);
            }
            row.append(info,buttons);list.append(row);
          }evidence.append(list);
        }host.append(evidence);
      }
      if(!count)host.append(make('p','本次暂无可查看的执行截图或附件。'));
      restoreFocus();
    }
    function restoreFocus(){
      if(document.activeElement===document.body){
        const focusTarget=reportFocus?.isConnected?reportFocus:evidenceFocus==='summary'?node.querySelector('details summary'):evidenceFocus?.startsWith('preview:')?node.querySelector(`[data-evidence-preview="${evidenceFocus.slice(8)}"]`):evidenceFocus?node.querySelector(`[data-artifact-id="${evidenceFocus}"]`):null;
        focusTarget?.focus({preventScroll:true});
      }
    }
    function render(report){
      if(status==='ready'&&report.status==='ready'&&revision&&revision===String(report.report_revision||'')){if(report.named_evidence)renderEvidence(report.named_evidence,report.can_rename);return;}
      const focused=document.activeElement,previousEvidence=node.querySelector('details');
      if(node.contains(focused)){reportFocus=focused;evidenceFocus=focused===previousEvidence?.querySelector('summary')?'summary':focused.dataset.evidencePreview?'preview:'+focused.dataset.evidencePreview:focused.dataset.artifactId||null;}
      else if(focused!==document.body){reportFocus=null;evidenceFocus=null;}
      if(previousEvidence)evidenceOpen=previousEvidence.open;
      closePreview();
      status=report.status;revision=String(report.report_revision||'');snapshot=report.snapshot;
      const ready=status==='ready'&&!!snapshot;
      node.querySelector('[data-report-replay]').hidden=status==='unavailable'||status==='expired';
      pathsHost.replaceChildren();
      if (ready && !linked && /^uib_[0-9a-f]{32}$/.test(options.batchId) && /^[0-9a-f]{64}$/.test(revision)) {
        exploration(pathsHost,options.request,valid,options.batchId,revision);
      }
      renderAttempt(ready);
      text('[data-report-state]',ready?'报告已就绪':status==='expired'?'报告已过期，截图和回放已清理。执行结果仍可在历史记录中查看。':status==='not_requested'?'本次为普通测试，未申请发版报告。执行结果与截图已保留。':status==='failed'?'报告生成失败，可以单独重试。':status==='unavailable'?'当前无法访问这份报告。':'报告正在生成，完成后可下载。');
      node.querySelector('[data-report-evidence-refresh]').hidden=status!=='not_requested';
      node.querySelector('[data-report-retry]').hidden=status!=='failed'||!!options.revision;
      node.querySelectorAll('[data-report-download],[data-report-copy]').forEach(button=>{button.hidden=!ready;});
      if(!ready){text('[data-report-title]',status==='not_requested'?'本次执行证据':'本次报告');text('[data-report-summary]','');delete node.querySelector('[data-report-summary]').dataset.outcome;text('[data-report-owner]','');node.querySelector('[data-report-attempts]').replaceChildren();if(status==='unavailable'||status==='expired'){analysisView?.dispose();analysisHost.hidden=true;window.UiExecutionReplay?.close();node.querySelector('[data-report-evidence]').replaceChildren();evidenceSignature='';evidenceLoaded=false;node.querySelector('[data-report-notifications]').replaceChildren();deliverySignature='';reportFocus=null;evidenceFocus=null;evidenceOpen=false;}return;}
      const view=snapshot.presentation;
      text('[data-report-title]',view?.title||'发布测试报告');
      const editions=new Set((snapshot.attempts||[]).map(a=>attemptEdition(snapshot,a)));
      const legacy=editions.size===1 && !view?.coverage?.some(row=>row.ui_edition) ? [...editions][0] : '';
      text('[data-report-owner]','测试版本：'+(view?.test_versions?.join('；')||'未获取')+(legacy?' · '+legacy:'')+'\n执行人：'+(view?.owner||snapshot.owner_display_name||'未记录')+(view?.time_range?'\n测试时间：'+view.time_range:''));
      const precheck=precheckSummary(snapshot);
      if(precheck && ![...(report.named_evidence||[]),...(snapshot.artifacts||[])].some(item=>item?.kind==='html')){
        node.querySelector('[data-report-replay]').hidden=true;
      }
      text('[data-report-summary]',precheck?precheck.title:view?(view.conclusion_icon||'')+' '+view.conclusion:snapshot.summary||'');
      const host=node.querySelector('[data-report-attempts]');host.replaceChildren();
      if(view){
        node.querySelector('[data-report-summary]').dataset.outcome=precheck?'blocked':view.conclusion_status;
        host.append(make('p',precheck?.counts || `本次共 ${view.case_count} 条用例，已执行 ${view.executed_cases} 条；通过 ${view.passed_count} 项，未通过 ${view.failed_count} 项，未完成 ${view.incomplete_count} 项。`));
        for(const environment of view.environments||[])host.append(make('p','测试环境：'+environment));
        const container=make('div'),table=make('table'),head=make('thead'),row=make('tr'),body=make('tbody');container.className='ui-report-coverage';
        for(const label of ['测试用例','覆盖场景与预期','结果'])row.append(make('th',label));head.append(row);table.append(head,body);
        for(const item of view.coverage||[]){const tr=make('tr');
          const target=[item.target_label||({ios:'苹果系统',android:'安卓系统'})[item.platform]||'系统未记录',legacy].filter(Boolean).join(' · ');
          tr.append(make('td',item.case_name+`（${target}）`+(item.attempt_no>1?`（第 ${item.attempt_no} 次）`:'')),make('td',item.scenario+'；预期：'+item.expected),make('td',precheck?'预检受阻，业务未执行':item.result));body.append(tr);
        }
        host.append(make('h3','🎯 覆盖场景及结果'));container.append(table);host.append(container);
        if(view.concerns?.length){host.append(make('h3','⚠️ 需关注事项'));const list=make('ul');for(const item of view.concerns)list.append(make('li',item));host.append(list);}
      }
      renderEvidence(report.named_evidence||snapshot.artifacts||[],report.can_rename);
      restoreFocus();
      if(!revealed){revealed=true;node.scrollIntoView?.({block:'start',behavior:'smooth'});}
    }
    async function refreshDeliveries(){
      const result=await options.request(base+'/deliveries'+(revision?'?'+new URLSearchParams({revision}):''),{signal:controller?.signal});if(!valid())return;
      if(!result?.ok||!Array.isArray(result.items))return;
      const signature=JSON.stringify([result,options.canNotify?.()===true]);if(signature===deliverySignature)return;deliverySignature=signature;
      const host=node.querySelector('[data-report-notifications]');host.replaceChildren();
      if(!result.policy?.enabled){host.append(make('p','本次未开启飞书通知。'));return;}
      host.append(make('p','飞书通知目标：'+(result.policy.target_label||'未配置')));
      if(!result.items.length)host.append(make('p','报告就绪后自动发送。'));
      for(const item of result.items.filter(item=>!revision||item.report_revision===revision)){
        host.append(make('p',item.message||'通知状态待确认'));
        if(options.canNotify?.()&&['failed','unknown'].includes(item.status)){
          const button=make('button',item.status==='unknown'?'核对后补发':'补发本次报告');button.type='button';button.className='btn-sm';button.dataset.deliveryRetry=item.delivery_key;
          button.onclick=()=>action(button,async()=>{
            if(!options.canNotify?.())throw new Error('当前账号没有补发权限');
            const uncertain=item.status==='unknown';
            if(uncertain&&!window.confirm('请先核对飞书群内消息。确认确实未收到后才能补发；补发仍可能产生重复消息。已核对未收到，继续补发？'))return;
            const response=await options.request(base+'/deliveries/'+encodeURIComponent(item.delivery_key)+'/retry',{method:'POST',body:{confirmed_not_received:uncertain}});
            if(!response?.ok)throw new Error('补发未完成，请核对权限与渠道配置');
            if(valid())await refreshDeliveries();return '已请求补发本次报告。';
          });host.append(button);
        }
      }
    }
    function defectReceipt(item){
      const line=make('p');line.setAttribute('role','status');
      if(item.status==='submitted'&&Number.isSafeInteger(item.issue_id)){
        line.append('飞书缺陷 #'+item.issue_id+' 已登记');
        if(/^https:\/\/project\.feishu\.cn\/[\w-]+\/[\w-]+\/detail\/[1-9]\d*$/.test(item.issue_url||'')){
          const link=make('a','打开飞书缺陷');link.href=item.issue_url;line.append(' · ',link);
        }
        if(item.retest_status==='bound')line.append(' · 已关联原失败断言');
        if(item.retest_status==='build_receipt_pending')line.append(' · 复测构建回执待核对');
      }else line.textContent=defectMessages[item.status]||'缺陷状态待核对。';
      return line;
    }
    function defectNotice(message){
      defectSignature='';defectHost.hidden=false;
      defectHost.replaceChildren(make('h3','飞书项目缺陷'),make('p',message));
    }
    function sameReceipt(item,candidate,reportRevision){
      return item?.attempt_id===candidate.attempt_id&&
        (item.platform===undefined||item.platform===candidate.platform)&&
        (item.report_revision===undefined||item.report_revision===reportRevision)&&
        (item.step_id===undefined||item.step_id===candidate.step_id);
    }
    function openDefectForm(parent,candidate,reportRevision,button){
      const form=make('form'),actual=make('textarea'),label=make('label','实际现象'),confirm=make('input'),
        reviewLabel=make('label'),submit=make('button','确认登记到飞书项目'),cancel=make('button','取消'),feedback=make('p');
      confirm.type='checkbox';confirm.required=true;reviewLabel.append(confirm,' 已核对原报告，这是产品行为与预期不一致');
      actual.required=true;actual.minLength=2;actual.maxLength=500;actual.rows=3;
      actual.setAttribute('aria-label','实际现象');label.append(actual);
      submit.type='submit';cancel.type='button';submit.className=cancel.className='btn-sm';
      feedback.setAttribute('role','status');
      const actions=make('div');actions.className='ui-report-actions';actions.append(submit,cancel);
      form.append(make('p','预期：'+candidate.expected),label,reviewLabel,actions,feedback);
      parent.append(form);button.hidden=true;actual.focus();
      cancel.onclick=()=>{form.remove();button.hidden=false;button.focus();};
      form.onsubmit=async event=>{
        event.preventDefault();
        await action(submit,async()=>{
          try{
            if(linked&&(!form.isConnected||revision!==reportRevision||linkedFailure?.attempt_id!==candidate.attempt_id||
                linkedFailure.platform!==candidate.platform))return;
            const data=await options.request(base+'/project-defects',{method:'POST',body:{attempt_id:candidate.attempt_id,
              report_revision:reportRevision,actual:actual.value.trim(),confirmed:confirm.checked}});
            if(!valid()||!form.isConnected)return;
            if(!data?.ok||!data.receipt)throw new Error(defectMessages[data?.code]||'飞书登记未确认，请刷新查看回执。');
            if(linked&&!sameReceipt(data.receipt,candidate,reportRevision)){
              defectNotice('提交回执与本次尝试不一致，请刷新核对原单。');return;
            }
            defectSignature='';form.replaceWith(defectReceipt(data.receipt));
            await refreshProjectDefects();
          }catch(error){
            if(valid()&&form.isConnected)feedback.textContent=defectMessages[error.code||error.message]||error.message||'登记未完成';
          }
        },feedback);
      };
    }
    async function refreshProjectDefects(current=snapshot){
      const selected=item=>item?.attempt_id===options.attemptId;
      if(linked&&status==='ready'){
        const matches=Array.isArray(current?.attempts)?current.attempts.filter(selected):[];
        if(!linkedFailure||matches.length!==1||matches[0].platform!==linkedFailure.platform||
            matches[0].status!=='failed'||matches[0].block_code||matches[0].result?.business_executed===false||precheckOnly(matches[0]))
          return defectNotice('未找到可登记的本次业务失败，请核对原始尝试。');
      }
      if(status!=='ready'||!snapshot?.attempts?.some(item=>item?.status==='failed')){
        defectHost.hidden=true;defectHost.replaceChildren();defectSignature='';return;
      }
      if(!linked&&defectHost.querySelector('form'))return;
      let data;
      try{data=await options.request(base+'/project-defects',{signal:controller?.signal});}
      catch(error){
        if(linked&&valid())return defectNotice('无法读取本次缺陷，请核对访问权限或刷新重试。');
        if([401,403,404].includes(error.status)){defectHost.hidden=true;defectHost.replaceChildren();defectSignature='';return;}
        throw error;
      }
      if(!valid())return;
      if(linked){
        // Scope before building a map. Duplicate IDs must never silently select the last receipt.
        if(!data?.ok||data.status!=='ready'||!Array.isArray(data.candidates)||!Array.isArray(data.attempts))
          return defectNotice(defectMessages[data?.status]||'无法核对本次失败的提单证据。');
        if(!/^[a-f0-9]{64}$/.test(revision)||data.report_revision!==revision)
          return defectNotice(defectMessages.defect_report_changed);
        const candidates=data.candidates.filter(selected),receipts=data.attempts.filter(selected);
        const candidate=candidates[0];
        const steps=linkedFailure?.steps;
        const failures=Array.isArray(steps)?steps.filter(step=>step?.status==='failed'):[];
        if(candidates.length!==1||candidate.platform!==linkedFailure?.platform||
            typeof candidate.expected!=='string'||!candidate.expected.trim()||
            (steps!=null&&(failures.length!==1||!candidate.step_id||candidate.step_id!==failures[0]?.step_id))||
            (candidate.report_revision!==undefined&&candidate.report_revision!==revision))
          return defectNotice('未找到唯一匹配本次尝试和平台的失败断言，请核对原报告。');
        if(receipts.length>1||(receipts.length&&!sameReceipt(receipts[0],candidate,revision)))
          return defectNotice('本次缺陷回执不一致，请核对原单。');
        data={...data,candidates,attempts:receipts,can_submit:data.can_submit===true};
      }
      if(!data?.ok)return;
      const attempts=new Map((data.attempts||[]).map(item=>[item.attempt_id,item]));
      const candidates=data.report_revision===revision?data.candidates||[]:[];
      if(['ineligible','no_failed_attempts'].includes(data.status)&&!attempts.size){defectHost.hidden=true;return;}
      const signature=JSON.stringify([data,revision]);if(signature===defectSignature)return;
      defectSignature=signature;defectHost.hidden=false;defectHost.replaceChildren(make('h3','飞书项目缺陷'));
      if(!candidates.length&&!attempts.size)defectHost.append(make('p',defectMessages[data.status]||'查看最新报告后可核对本次缺陷。'));
      for(const candidate of candidates){
        const row=make('div'),receipt=attempts.get(candidate.attempt_id);
        row.append(make('strong',candidate.case_name+' · '+({android:'Android',ios:'iOS'}[candidate.platform]||candidate.platform)));
        if(receipt){row.append(defectReceipt(receipt));attempts.delete(candidate.attempt_id);}
        if(linked&&!data.can_submit&&!receipt)row.append(make('p','当前账号无权提交飞书缺陷。'));
        if(data.can_submit&&(!receipt||receipt.status==='needs_evidence')){
          const start=make('button','核对并登记缺陷');
          start.type='button';start.className='btn-sm';start.onclick=()=>openDefectForm(row,candidate,data.report_revision,start);row.append(start);
        }
        defectHost.append(row);
      }
      for(const item of attempts.values())defectHost.append(defectReceipt(item));
    }
    function showRefreshError(message){refreshError=message;text('[data-report-message]',message);}
    async function refresh(force=false,method='GET'){
      // The parent supplies the visible-page timer; settled reports still check for delayed evidence.
      if(!valid()||document.hidden||node.hidden||busy||status==='expired'||(status==='not_requested'&&!force)||(!force&&Date.now()<nextRefreshAt))return;
      busy=true;controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),30000);
      try{
        let data;
        try{data=await options.request(base+'/report'+(options.revision&&method==='GET'?'?'+new URLSearchParams({revision:options.revision}):''),{method,...(method==='POST'?{body:{}}:{}),signal:controller.signal});}
        catch(error){
          if(!valid()||error.status!==404||!options.revision||method!=='GET')throw error;
          // An expired revision has no snapshot. Never display another revision instead.
          const current=await options.request(base+'/report',{method:'GET',signal:controller.signal});
          if(!valid())return;
          if(current?.ok&&current.report?.ui_batch_id===options.batchId&&current.report.status==='expired'){
            render({status:'expired',snapshot:null});return;
          }
          throw error;
        }
        if(!valid())return;
        if(!data?.ok||!data.report)throw new Error(data?.error||'报告暂时不可用');
        if((linked&&data.report.ui_batch_id!==options.batchId)||
            (data.report.snapshot?.ui_batch_id&&data.report.snapshot.ui_batch_id!==options.batchId)||
            (options.revision&&data.report.report_revision!==options.revision)){
          render({status:'unavailable',snapshot:null});
          throw new Error('报告批次或版本不一致，请重新打开原始链接。');
        }
        if(refreshError&&node.querySelector('[data-report-message]').textContent===refreshError)text('[data-report-message]','');
        refreshError='';
        render(data.report);
        if(status==='expired')return;
        try{await refreshProjectDefects(data.report.snapshot);}catch(error){if(valid())showRefreshError(error.message||'飞书缺陷状态暂不可用');}
        if(status==='not_requested'){await loadEvidence(force);}
        else try{await refreshDeliveries();}catch(error){if(valid())showRefreshError(error.message||'通知状态暂时不可用');}
      }catch(error){if(valid()){if(linked||[401,403,404].includes(error.status))render({status:'unavailable',snapshot:null});showRefreshError(error.message||'报告读取失败，请重试');}}
      finally{clearTimeout(timeout);busy=false;nextRefreshAt=Date.now()+(status==='ready'||status==='unavailable'?15000:5000);}
    }
    function dispose(){if(!active)return;analysisView?.dispose();window.UiExecutionReplay?.close();active=false;controller?.abort();closePreview();node.replaceChildren();}
    node.querySelector('[data-report-replay]').onclick=()=>{
      if(!valid()||status==='unavailable'||status==='expired')return;
      const artifacts=linkedArtifacts;
      const request=(path,init)=>linked&&path===base+'/evidence'?
        Promise.resolve({ok:true,artifacts}):options.request(path,init);
      window.UiExecutionReplay?.open({batchId:options.batchId,request,
        isCurrent:()=>valid()&&status!=='unavailable'&&artifacts===linkedArtifacts});
    };
    node.querySelector('[data-report-close]').onclick=()=>{if(!valid())return;options.onClose?.();dispose();node.hidden=true;};
    node.querySelector('[data-report-evidence-refresh]').onclick=event=>action(event.currentTarget,()=>refresh(true));
    node.querySelector('[data-report-retry]').onclick=event=>action(event.currentTarget,()=>refresh(true,'POST'));
    node.querySelectorAll('[data-report-download]').forEach(button=>{button.onclick=()=>action(button,async()=>{
      const filename=await options.download(base+'/report/download?'+new URLSearchParams({format:button.dataset.reportDownload,revision}));
      return `已发起下载：${filename}。请在浏览器下载记录中确认。`;
    });});
    node.querySelector('[data-report-copy]').onclick=event=>action(event.currentTarget,async()=>{
      const check=precheckSummary(snapshot);
      const view=snapshot.presentation;
      const summary=check?[view.title,view.time_range,check.title,check.counts].filter(Boolean).join('\n'):snapshot.summary;
      await options.copy(summary||'');
      return '测试摘要已复制。';
    });
    refresh();return {refresh,dispose};
  }
  window.UiBatchReport={mount,precheckSummary,exploration};
})();
