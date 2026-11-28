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
  function buildCard(parent,b,request,chosen){
    const e=b.evidence;
    const card=add(parent,'article',null,'build-item');
    const head=add(card,'div',null,'build-row');
    add(head,'h3',platformNames[b.platform]+' '+b.version+' · Build '+b.build);
    const held=b.status==='awaiting_qa_environment';
    const result=e?.smoke==='passed'?'冒烟通过':e?.smoke==='failed'?'冒烟失败':held?'等待 QA 环境核验':'已收包';
    add(head,'strong',result,'build-status'+(e?.smoke==='passed'?' passed':''));
    add(card,'p',[clock.format(b.created)+' 收包','应用版本号 '+b.code,e?.device,e?.trigger==='manual'?'手动验收':null].filter(Boolean).join(' · '));
    if(e||held){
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
      const link=add(card,'a','查看冒烟步骤与截图');link.href=e.report;link.target='_blank';link.rel='noopener';
    }
    function reportLink(id){
      const link=add(card,'a','查看平台复验批次');
      link.href='?ui_batch='+encodeURIComponent(id);
    }
    const prior=chosen?b.environment_batches?.[chosen]:b.verification_batch;
    if(prior)reportLink(prior);
    else if(b.can_verify){
      const btn=add(card,'button','复验当前安装版','btn-sm');
      btn.type='button';
      const note=add(card,'p','将在原设备核对应用版本，并验证拼图专区双入口。');
      btn.onclick=async()=>{
        btn.disabled=true;
        note.textContent='正在提交到工作台…';
        try{
          const r=await request('/platform/requirement-design/intake/mobile-builds/verify',{method:'POST',body:{message_id:b.message_id,...(chosen?{environment:chosen}:{})}});
          if(!r?.ok||!r.batch?.ui_batch_id)throw Error('未收到执行批次');
          btn.remove();note.textContent='已提交，可查看实时进度和报告。';reportLink(r.batch.ui_batch_id);
        }catch(err){note.textContent='提交失败。'+(err?.message||'请刷新后重试');btn.disabled=false;}
      };
    }
  }
  function mount(page,{request,identity}){
    let stopped=false,seq=0;
    const user=identity();
    page.classList.add('ui-simple','ui-builds');
    page.innerHTML='<header class="ui-simple-heading"><div><p>工作台 / UI 自动化</p><h1>发包验收</h1></div><button type="button" class="btn-sm">刷新记录</button></header><label>复验环境 <select data-build-environment><option value="">沿用当前环境</option><option value="qa">测试环境</option><option value="h5_pre">预发布环境（H5）</option><option value="production">正式环境</option></select></label><section aria-label="打包群同步" class="build-channels"></section><p role="status" aria-live="polite"></p><section class="build-list" aria-label="手机版构建记录"></section>';
    const channels=page.querySelector('.build-channels'),list=page.querySelector('.build-list'),message=page.querySelector('[role=status]');
    const current=n=>!stopped&&page.isConnected&&identity()===user&&seq===n;
    async function refresh(){
      const n=++seq;message.textContent='正在读取打包记录…';
      try{
        const response=await request('/platform/requirement-design/intake/mobile-builds');
        if(!current(n))return;
        if(!response?.ok||!Array.isArray(response.workflow?.builds))throw new Error('无法读取构建记录');
        const {builds,channels:sources}=response.workflow;
        channels.replaceChildren();list.replaceChildren();
        for(const c of sources){
          const s=add(channels,'div');add(s,'strong',platformNames[c.platform]+' 打包群');
          const age=c.synchronized_at?Date.now()/1000-c.synchronized_at:Infinity;
          add(s,'span',c.synchronized_at?(age>300?'同步已延迟 · ':'最近同步 ')+clock.format(c.synchronized_at*1000):'等待首次同步');
        }
        message.textContent=builds.length?'':'还没有收到手机版打包通知。';
        for(const b of builds)buildCard(list,b,request,page.querySelector('[data-build-environment]').value);
      }catch(err){if(current(n))message.textContent='刷新失败，请重试。'+(err?.message||'');}
    }
    page.querySelector('[data-build-environment]').onchange=()=>{list.replaceChildren();refresh();};
    page.querySelector('button').addEventListener('click',refresh);
    const timer=setInterval(()=>{if(!document.hidden)refresh();},60000);
    refresh();
    return {refresh,dispose(){stopped=true;clearInterval(timer);}};
  }
  return {mount};
})();
