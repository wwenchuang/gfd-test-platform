window.DeliveryKnowledge = (() => {
  const {add,when,management}=window.WorkbenchDelivery;
  const base='/api/platform/requirement-design/knowledge/deliveries';
  const kinds={design:'用例设计',qa:'测试报告',retest:'缺陷复测'};
  const states={active:'可引用',withdrawn:'已撤回',expired:'已过期'};
  function card(parent,item) {
    const box=add(parent,'article',null,'dl-card');
    add(box,'strong',item.title || '未命名记录');
    add(box,'small',[kinds[item.kind],item.app_id,item.story_id && '需求 '+item.story_id,item.version_id && '版本 '+item.version_id,
      states[item.status],item.created_at && when(item.created_at*1000),item.expires_at && '有效至 '+when(item.expires_at*1000)].filter(Boolean).join(' · '));
    add(box,'p',item.summary);
    const agile=/^https?:\/\/qa-agiletc\.gongfudou\.com\/caseManager\/\d+\/\d+\/undefined\/0$/.test(item.source_url||'');
    const local=/^\/task-manager\.html\?(?:workbench_view=home&requirement_command=[a-f0-9]{64}|ui_batch=uib_[a-f0-9]{32}(?:&ui_attempt=[A-Za-z0-9_-]{1,128}&report_revision=[a-f0-9]{64})?)$/.test(item.source_url||'');
    if(agile || local) {
      const link=add(box,'a',agile?'查看 AgileTC 用例':'查看原始记录');
      link.href=item.source_url;
      link.rel='noopener noreferrer'; link.target='_blank';
    } else if(item.source_id) add(box,'small','来源编号 '+item.source_id);
    return box;
  }
  function citations(parent,items) {
    if(!items?.length || !management()) return;
    const group=add(parent,'details');
    group.dataset.deliveryReferences='';
    add(group,'summary','相关历史经验 · '+items.length+' 条');
    add(group,'p','仅供设计参考，按当前需求核对后再采用。');
    items.forEach(item=>card(group,item));
  }
  async function render({request,panel,run,button,field,reset,context}) {
    let query={page:1,status:'active',q:context.q||'',app_id:context.app_id||''};
    async function load(options,receipt='') {
      const params=new URLSearchParams(Object.entries(options).filter(([,v])=>v));
      const data=await request(base+'?'+params);
      query=options;
      reset();
      const form=add(panel,'form',null,'dl-controls');
      const app=field(form,'应用',query.app_id,[['','全部应用'],...(data.apps||[]).map(a=>[a.id,a.name])]);
      const status=field(form,'引用状态',query.status,[...Object.entries(states),['all','全部状态']]);
      const term=field(form,'查找经验',query.q);
      term.type='search';term.placeholder='请输入关键词';term.maxLength=100;
      button(form,'查询',null,'dl-primary').type='submit';
      form.onsubmit=e=>{
        e.preventDefault();
        void run(()=>load({app_id:app.value,status:status.value,q:term.value.trim(),page:1}));
      };
      button(form,'补录已确认记录',()=>run(async()=>{
        const result=await request(base+'/retry',app.value?{app_id:app.value}:{});
        const text='核对 '+result.scanned+' 条，新增 '+result.added+'，跳过 '+result.skipped+'，失败 '+result.failed+
          (result.has_more?'。还有记录待核对，可继续补录。':'。');
        return load({...query,page:1,app_id:app.value},text);
      }));
      if(data.unavailable_count) add(panel,'p',data.unavailable_count+' 条来源无法复核，已排除。','dl-warn');
      if(!data.items.length) add(panel,'p','没有符合条件的经验。可调整筛选，或从已确认的回执补录。','dl-empty');
      for(const item of data.items) {
        const box=card(panel,item);
        if(item.status==='active') button(box,'撤回',()=>{
          if(!confirm('撤回「'+item.title+'」后，后续设计将停止引用。原始报告和已生成的用例会保留。')) return;
          void run(async()=>{
            const result=await request(base+'/withdraw',{id:item.id});
            if(result.status!=='withdrawn') throw new Error('撤回未确认，请刷新核对。');
            document.querySelectorAll('[data-delivery-references]').forEach(node=>node.remove());
            return load({...query,page:1},'已撤回。');
          });
        });
      }
      const nav=add(panel,'div',null,'dl-controls');
      add(nav,'small','共 '+(data.total||0)+' 条 · 第 '+query.page+' 页');
      for(const delta of [-1,1]) {
        if(delta<0 ? query.page>1 : query.page*data.page_size<data.total) {
          button(nav,delta<0?'上一页':'下一页',()=>run(()=>load({...query,page:query.page+delta})));
        }
      }
      return receipt;
    }
    return load(query);
  }
  WorkbenchDelivery.register('knowledge',{manager:true,label:'业务经验库',title:'已验证的业务经验',
    hint:'从已确认的设计、测试报告和缺陷复测中提取。历史结论供新需求参考，现行规则以最新需求为准。',render});
  return {citations};
})();
