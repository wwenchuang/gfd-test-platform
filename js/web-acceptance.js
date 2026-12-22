(() => {
  const base='/api/platform/web-acceptance';
  const status={queued:'排队中',running:'执行中',passed:'通过',failed:'失败',blocked:'受阻',not_run:'未执行',interrupted:'中断'};
  const actions={click:'点击',fill:'填写',select:'选择',assert_text:'核对文字',assert_visible:'确认可见',assert_value:'核对值',assert_checked:'核对勾选状态'};
  const phases={smoke:'冒烟',regression:'回归'};
  const live=r=>['running','queued'].includes(r.status);
  const matches=(record,ctx)=>['project','version_id','requirement_id'].every(k=>!ctx[k] || String(record[k])===ctx[k]);
  function uuid() {
    if(crypto.randomUUID) return crypto.randomUUID();
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    bytes[6]=(bytes[6]&15)|64;
    bytes[8]=(bytes[8]&63)|128;
    const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }

  async function render(ui) {
    const {add,button,request,image,panel,when,cleanup,run,reset,context}=ui;
    const scope=new URLSearchParams();
    if(context.requirement_id) {
      for(const key of ['project','requirement_id','version_id']) scope.set(key,context[key]);
    }
    const data=await request(base+(scope.size?'?'+scope:''));
    const sites=data.sites.filter(s=>matches(s,context));
    const runs=data.runs.filter(s=>matches(s,context));
    const allowed=data.can_execute && hasPermission('ui.execute') && data.worker_online;
    function identity(box,r) {
      add(box,'small',[r.app_id,r.project,'需求 '+r.requirement_id,'版本 '+r.version_id,'构建 '+r.build_id].join(' · '));
    }
    function cases(box,items,runId) {
      for(const item of items||[]) {
        const detail=add(box,'details');
        const bad=['failed','blocked'].includes(item.status);
        detail.open=bad || !runId;
        const state=item.status?' · '+(status[item.status]||'待核对'):'';
        add(detail,'summary',phases[item.phase]+' · '+item.title+state,bad?'dl-bad':'');
        if(item.reason) add(detail,'p',(item.failed_step?'第 '+item.failed_step+' 步 · ':'')+item.reason,'dl-warn');
        const steps=add(detail,'ol');
        for(const step of item.steps||[]) {
          add(steps,'li',[actions[step.action]||'操作待核对',step.target,step.value,status[step.status]].filter(v=>v!=null).join(' · '));
        }
        if(item.screenshot && runId) button(detail,'查看失败截图',e=>{
          e.currentTarget.hidden=true;
          void image(detail,base+'/screenshot?'+new URLSearchParams({id:runId,case_id:item.id}),'失败现场');
        });
      }
    }
    function summary(box,r) {
      add(box,'strong',r.title+' · '+(status[r.status]||'待核对'),r.status==='passed'?'dl-good':live(r)?'':'dl-bad');
      identity(box,r);
      add(box,'small',when(r.created_at)+(r.retry_of?' · 重试来源 '+r.retry_of.slice(0,8):''));
      const receipt=add(box,'details');
      add(receipt,'summary','执行编号 '+r.id.slice(0,8));
      add(receipt,'small','本次执行 '+r.id);
      if(r.retry_of) add(receipt,'small','原始执行 '+r.retry_of);
      add(receipt,'small','场景版本 '+r.revision);
      if(r.reason) add(box,'p',r.reason,'dl-warn');
      const grid=add(box,'div',null,'dl-grid');
      for(const [phase,label] of Object.entries(phases)) {
        const c=r.counts?.[phase];
        const row=add(grid,'div');
        if(!c?.total){add(row,'p',label+' · 暂无执行证据');continue;}
        add(row,'p',label+' · 通过 '+(c.passed||0)+' / '+c.total);
        add(row,'small',['failed','blocked','running','not_run'].map(k=>status[k]+' '+(c[k]||0)).join(' · '));
      }
    }
    function submit(box,site,retry) {
      let id;
      const btn=button(box,retry?'按原构建重试':'开始网页测试',()=>{
        if(!confirm('在构建 '+site.build_id+' 上执行「'+site.title+'」？冒烟通过率达到 50% 后继续回归，遇到环境阻塞会停止。')) return;
        void run(async()=>{
          id ||= uuid();
          const body={site_id:site.id,revision:site.revision,request_id:id};
          if(retry) body.retry_of=retry.id;
          const {run:record}=await request(base+'/runs',body);
          if(record?.site_id!==site.id || record.revision!==site.revision || !record.id || !matches(record,site)) {
            throw new Error('任务关联尚未核对，请刷新后查看历史记录。');
          }
          show(record);
        });
      },'dl-primary');
      btn.disabled=!allowed || runs.some(r=>live(r)&&r.site_id===site.id);
    }
    async function read(id) {
      const {run:record}=await request(base+'/runs?'+new URLSearchParams({id}));
      if(record?.id!==id || !matches(record,context)) throw new Error('未找到匹配的网页测试记录。');
      show(record);
    }
    function show(r) {
      reset();
      button(panel,'返回网页测试列表',()=>run(()=>render(ui)));
      const box=add(panel,'article',null,'dl-card');
      summary(box,r);
      if(r.retry_of) button(box,'查看原任务',()=>run(()=>read(r.retry_of)));
      if(['failed','blocked','interrupted'].includes(r.status)) {
        const site=sites.find(s=>s.id===r.site_id && r.revision===s.revision && matches(r,s) && r.build_id===s.build_id);
        if(site && allowed) submit(box,site,r);
        else add(box,'small',!site?'原构建或场景已变更，无法按原条件重试。':!data.worker_online?'浏览器执行服务离线。':'当前账号没有执行权限。');
      }
      if(live(r)) {
        add(box,'small','每 5 秒更新任务结果。关闭页面不影响已提交的任务。');
        button(box,'更新进度',()=>run(()=>read(r.id)));
        const timer=setTimeout(()=>void run(()=>read(r.id)),5000);
        cleanup.add(()=>clearTimeout(timer));
      }
      cases(box,r.cases,r.id);
      box.scrollIntoView({block:'nearest'});
    }
    reset();
    if(context.requirement_id) {
      add(panel,'p',(context.title||'当前需求')+' · 需求 '+context.requirement_id+' · 版本 '+context.version_id);
      button(panel,'查看全部网页测试',()=>WorkbenchDelivery.open('web'));
    }
    if(!data.configured) add(panel,'p','尚未配置网页场景。请管理员登记测试站点、构建号和经审核的操作步骤。','dl-warn');
    else if(!data.worker_online) add(panel,'p','浏览器执行服务离线。请管理员检查服务，历史报告仍可查看。','dl-warn');
    else if(!allowed) add(panel,'p','当前账号可查看场景和历史报告，执行需开通测试权限。','dl-muted');
    if(!sites.length && data.configured) add(panel,'p','暂无匹配的授权场景，请核对应用、项目、需求和版本。','dl-empty');
    for(const site of sites) {
      const box=add(panel,'article',null,'dl-card');
      add(box,'strong',site.title);
      identity(box,site);
      add(box,'p',Object.entries(phases).map(([key,label])=>label+' '+site.cases.filter(c=>c.phase===key).length+' 条').join(' · '));
      const list=add(box,'div');
      button(box,'查看场景',e=>{
        const expanded=!list.childElementCount;
        if(expanded) cases(list,site.cases);
        else list.replaceChildren();
        e.currentTarget.textContent=expanded?'收起场景':'查看场景';
      });
      submit(box,site);
      if(runs.some(r=>live(r)&&r.site_id===site.id)) add(box,'small','已在执行，请查看下方记录。');
    }
    add(panel,'h4',context.requirement_id?'本需求在此版本的最近 30 次执行':'本人最近 30 次执行');
    if(!runs.length) add(panel,'p','暂无匹配的执行记录。','dl-empty');
    for(const r of runs) {
      const box=add(panel,'article',null,'dl-card');
      summary(box,r);
      button(box,'查看详情',()=>run(()=>read(r.id)));
    }
  }
  WorkbenchDelivery.register('web',{label:'PC 网页测试',title:'按构建验收网页',
    hint:'核对需求和构建后再提交。冒烟通过率达到 50% 才运行回归，环境受阻会停止，结果单独记录。此处只验证浏览器中的网页。',render});
})();
