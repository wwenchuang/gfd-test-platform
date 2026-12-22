(() => {
  const base='/api/visual-regression';
  const labels={changed:'有变化，需核对',matched:'在允许范围内',incomparable:'无法比较',error:'比对出错'};

  // Sweep the few rectangles instead of allocating an image-sized mask in the UI.
  function unionArea(masks) {
    const edges=[...new Set(masks.flatMap(m=>[m.x,m.x+m.width]))].sort((a,b)=>a-b);
    let total=0;
    for(let i=1;i<edges.length;i++) {
      let end=0;
      const reporting=masks.filter(m=>m.x<edges[i] && m.x+m.width>=edges[i]).sort((a,b)=>a.y-b.y);
      for(const m of reporting) {
        total+=(edges[i]-edges[i-1])*Math.max(0,m.y+m.height-Math.max(end,m.y));
        end=Math.max(end,m.y+m.height);
      }
    }
    return total;
  }

  async function approve(ui,parent,shot,limits,save) {
    const {add,button,image,field}=ui;
    const preview=add(parent,'div',null,'dl-preview');
    const imageNode=await image(preview,shot.preview_url,'原始截图');
    if(!imageNode || !parent.isConnected) return;
    const layer=add(imageNode.parentNode,'span',null,'dl-mask-layer');
    const form=add(parent,'form');
    const line=add(form,'div',null,'dl-controls');
    const name=field(line,'页面名称',String(shot.step||'').slice(0,60));
    name.maxLength=60;name.required=true;
    const threshold=field(line,'允许差异（%）',0.5);
    Object.assign(threshold,{type:'number',required:true,min:0,max:limits.max_threshold_pct,step:'any'});
    add(form,'small','按原图像素标记时间、头像等动态区域，最多 '+limits.max_masks+' 处，合计不超过 '+limits.max_mask_pct+'%。蓝框标记忽略范围。');
    const list=add(form,'div');
    const area=add(form,'p');
    const handles=new Map();
    function redraw() {
      const masks=[...handles.values()].map(fields=>Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.valueAsNumber])));
      layer.replaceChildren();
      for(const mask of masks) {
        const rect=add(layer,'span');
        Object.assign(rect.style,{left:100*mask.x/shot.width+'%',top:100*mask.y/shot.height+'%',
          width:100*mask.width/shot.width+'%',height:100*mask.height/shot.height+'%'});
      }
      const pct=100*unionArea(masks)/(shot.width*shot.height);
      const invalid=masks.some(m=>m.x+m.width>shot.width || m.y+m.height>shot.height);
      area.textContent=invalid?'忽略区域超出原图。':'忽略区域占 '+pct.toFixed(2)+'%';
      if(pct>limits.max_mask_pct) area.textContent+='，超出允许范围。';
      const ok=!invalid && pct<=limits.max_mask_pct;
      area.className=ok?'dl-muted':'dl-warn';
      more.disabled=handles.size>=limits.max_masks;
      return ok?masks:null;
    }
    const more=button(form,'添加忽略区域',()=>{
      const row=add(list,'div',null,'dl-controls');
      const fields={};
      for(const [k,title,max,min] of [['x','左边距',shot.width,0],['y','上边距',shot.height,0],
        ['width','宽度',shot.width,1],['height','高度',shot.height,1]]) {
        fields[k]=field(row,title,min);
        Object.assign(fields[k],{type:'number',min,max,step:1,required:true,oninput:redraw});
      }
      handles.set(row,fields);
      button(row,'移除',()=>{handles.delete(row);row.remove();redraw();});
      redraw();
    });
    button(form,'确认基准',null,'dl-primary').type='submit';
    form.onsubmit=e=>{
      e.preventDefault();
      const masks=redraw();
      if(masks && name.value.trim() && confirm('将这张截图设为「'+name.value.trim()+'」的基准？定时比对将按所选区域与差异比例处理后续截图。')) {
        save({candidate_id:shot.id,name:name.value.trim(),threshold_pct:threshold.valueAsNumber,masks,confirm:true});
      }
    };
  }

  async function render(ui) {
    const {panel,context,request,add,button,field,when,run,reset,image}=ui;
    let filters={platform:context.platform,batch_id:context.batch_id};
    const target=shot=>{
      const platform={ios:'iOS',android:'Android'}[shot.platform] || shot.platform;
      return [platform,shot.case_name,shot.step].filter(Boolean).join(' · ');
    };
    function describe(card,shot) {
      add(card,'small',[shot.app_id,shot.width+' × '+shot.height,shot.attempt_no && '第 '+shot.attempt_no+' 次尝试',
        shot.created_ms && when(shot.created_ms)].filter(Boolean).join(' · '));
      if(/^uib_[a-f0-9]{32}$/.test(shot.batch_id)) {
        const link=add(card,'a','原始批次 · '+shot.batch_id.slice(-8));
        const query=new URLSearchParams({ui_batch:shot.batch_id,ui_origin:'visual'});
        if(/^[A-Za-z0-9_-]{1,128}$/.test(shot.attempt_id||''))query.set('ui_attempt',shot.attempt_id);
        if(/^[a-f0-9]{64}$/.test(shot.report_revision||''))query.set('report_revision',shot.report_revision);
        link.href='?'+query;
        link.title=shot.batch_id+' / '+shot.attempt_id;
      }
    }
    function resultRow(parent,r) {
      const card=add(parent,'article',null,'dl-card');
      add(card,'strong',r.name+' · '+(labels[r.status]||'结果待核对'),r.status==='matched'?'dl-good':'dl-bad');
      add(card,'p',r.message);
      if(Number.isFinite(r.changed_pct)) add(card,'p','差异 '+r.changed_pct+'% · 允许 '+r.threshold_pct+'%');
      add(card,'small',target(r.shot)+' · '+when(r.checked_ms));
      describe(card,r.shot);
      if(r.baseline_url || r.actual_url || r.diff_url) button(card,'查看对比图',e=>{
        e.currentTarget.hidden=true;
        const grid=add(card,'div',null,'dl-grid');
        for(const [url,title] of [[r.baseline_url,'基准'],[r.actual_url,'本次'],[r.diff_url,'差异']]) if(url) void image(grid,url,title);
      });
    }
    async function load(next,notice='') {
      const query=new URLSearchParams(Object.entries(next).filter(([,v])=>v));
      const data=await request(base+(query.size?'?'+query:''));
      const edit=data.can_edit && hasPermission('ui.edit');
      filters=next;
      reset();
      const limits=data.limits||{max_masks:8,max_mask_pct:30,max_threshold_pct:5};
      const form=add(panel,'form',null,'dl-controls');
      const platform=field(form,'设备平台',filters.platform,[['','全部平台'],['ios','iOS'],['android','Android']]);
      const app=field(form,'应用标识',filters.app_id);
      app.placeholder='全部授权应用';
      const batch=field(form,'真机批次',filters.batch_id);
      batch.placeholder='全部批次';
      button(form,'查找截图',null,'dl-primary').type='submit';
      form.onsubmit=e=>{
        e.preventDefault();
        void run(()=>load({app_id:app.value.trim(),platform:platform.value,batch_id:batch.value.trim()}));
      };
      for(const warning of data.warnings||[]) add(panel,'p',warning,'dl-warn');
      const active=data.baselines.filter(b=>!b.revoked_ms);
      const results=data.results.filter(r=>!filters.batch_id || r.shot.batch_id===filters.batch_id);
      const overview=add(panel,'small');
      const heading=add(panel,'h4');
      const history=add(panel,'div');
      let shown=0;
      function moreResults() {
        history.querySelector('[data-load-more]')?.remove();
        for(const result of results.slice(shown,shown+3)) resultRow(history,result);
        shown+=3;
        if(shown<results.length) button(history,'更多结果',moreResults).dataset.loadMore='';
      }
      function refreshResults() {
        const issues=results.filter(r=>r.status!=='matched').length;
        overview.textContent='有效基准 '+active.length+' 条 · 需要核对 '+issues+' 条 · '+(data.last_scan_ms?'最近扫描 '+when(data.last_scan_ms):'暂无定时扫描记录');
        heading.textContent='比对结果 · '+results.length;
        history.replaceChildren();
        if(!results.length) add(history,'p','还没有匹配的比对结果。请先从成功记录中选定基准，再核对另一次执行的截图。','dl-empty');
        shown=0;
        moreResults();
      }
      refreshResults();
      const library=add(panel,'details');
      add(library,'summary','管理基准 · '+data.baselines.length);
      for(const b of data.baselines) {
        const box=add(library,'div',null,'dl-card');
        add(box,'strong',b.name+' · '+(b.revoked_ms?'已撤回':'使用中'));
        add(box,'p',target(b.shot)+' · 允许 '+b.threshold_pct+'% · 忽略 '+b.masks.length+' 处');
        describe(box,b.shot);
        add(box,'small','确认时间 '+when(b.approved_ms)+(b.last_scan_ms?' · 最近扫描 '+when(b.last_scan_ms):''));
        if(b.preview_url) button(box,'查看基准图',e=>{e.currentTarget.disabled=true;void image(box,b.preview_url,'基准截图');});
        if(edit && !b.revoked_ms) button(box,'撤回基准',()=>{
          if(confirm('停止使用「'+b.name+'」进行后续比对？')) void run(async()=>{
            const result=await request(base+'/revoke',{baseline_id:b.id,confirm:true});
            if(!result.baseline?.revoked_ms) throw new Error('撤回待核对，请刷新。');
            return load(filters,'已撤回基准。');
          });
        });
      }
      add(panel,'h4','真机截图 · 本页 '+data.candidates.length+' 张');
      if(!data.candidates.length) add(panel,'p','没有可用的具名截图或步骤截图。请核对原始真机报告。','dl-empty');
      for(const shot of data.candidates) {
        const box=add(panel,'article',null,'dl-card');
        add(box,'strong',target(shot));
        describe(box,shot);
        const detail=add(box,'div');
        button(box,'预览截图',e=>{e.currentTarget.disabled=true;void image(detail,shot.preview_url,'本次截图');});
        const matches=active.filter(b=>shot.match_key && b.shot.match_key===shot.match_key);
        if(edit && shot.can_approve && !matches.some(b=>b.shot.width===shot.width && b.shot.height===shot.height)) {
          button(box,'设为基准',e=>{
            e.currentTarget.disabled=true;
            detail.replaceChildren();
            void approve(ui,detail,shot,limits,body=>run(async()=>{
              const result=await request(base+'/approve',body);
              if(!result.baseline?.id) throw new Error('基准未确认，请刷新。');
              return load(filters,'已设为基准。');
            }));
          });
        } else if(!shot.can_approve) add(box,'small','这一步没有成功的业务记录，仅供核对。');
        for(const b of matches) {
          if(b.shot.attempt_id===shot.attempt_id) {add(box,'small','已作为基准 · '+b.name);continue;}
          if(edit) button(box,'对比 · '+b.name,()=>run(async()=>{
            const answer=await request(base+'/check',{baseline_id:b.id,candidate_id:shot.id});
            if(!answer.result?.id) throw new Error('比对未完成，请刷新。');
            const index=results.findIndex(r=>r.id===answer.result.id);
            if(index>=0) results.splice(index,1);
            results.unshift(answer.result);
            refreshResults();
            heading.scrollIntoView({block:'start'});
          }),'dl-primary');
        }
      }
      if(data.next_cursor) button(panel,'下一页截图',()=>run(()=>load({...filters,cursor:data.next_cursor})));
      if(filters.cursor) button(panel,'返回首屏截图',()=>run(()=>load({...filters,cursor:''})));
      return notice;
    }
    return load(filters);
  }
  WorkbenchDelivery.register('visual',{label:'视觉回归',title:'检查移动端页面变化',
    hint:'只读取已结束的真机执行。按应用、系统、用例版本和步骤配对。画面一致仅说明图片差异在允许范围内。',render});
})();
