'use strict';
// Interactive QA profile. Never export browser storage, network headers, raw records or user identifiers.
const fs=require('node:fs'), crypto=require('node:crypto');
const origin='https://qa-3docadmin.wisebeginner3d.com', target=origin+'/#/aiUsageStats';
const api=origin+'/app/print3dOperationCenter/oc/ai-usage/report';
const build='b4f709e4b035d73d1576fabb635b5b822c22675c3925318c08815555577a9f13';
const digest=data=>crypto.createHash('sha256').update(data).digest('hex');
function num(x) {
  const v=String(x??0).replaceAll(',','');
  if(!/^\d{1,15}(?:\.\d{1,12})?$/.test(v)) throw Error('number');
  return v.replace(/(\.\d*?)0+$/,'$1').replace(/\.$/,'');
}
function sum(rows,field){
  const n=rows.reduce((total,row)=>{
    const [i,f='']=num(row[field]).split('.');
    return total+BigInt(i+f.padEnd(12,'0'));
  },0n).toString().padStart(13,'0');
  return num(n.slice(0,-12)+'.'+n.slice(-12));
}
function stats(rows){return ['calls','succeeded','failed','started','officialCost','estimatedCredits','pendingCalls'].map(k=>sum(rows,k))}
const eq=(x,y)=>Number(num(x)===num(y));
const ready=(x)=>{if(!x)throw Error('unstable')};
async function collect(p,log=()=>{}){
  p.setDefaultTimeout(6500);
  ready(p.url()===target);
  // Pin the actual JS response on reload, not a version label typed into the report.
  const load=p.waitForResponse(r=>r.url()===origin+'/static/js/app.js',{timeout:15000}).catch(()=>null);
  const data={version:1,build,at:Date.now(),checks:{}};
  const btn=name=>p.getByRole('button',{name,exact:true});
  const text=name=>p.locator('main').getByText(name,{exact:true}).first().click();
  const tab=name=>p.getByRole('tab',{name,exact:true}).click();
  const radio=name=>p.getByRole('radiogroup').getByText(name,{exact:true}).click();
  const add=(id,a,b)=>{
    const left=a.map(num),right=b.map(num);
    data.checks[id]=[left,right];log(id,JSON.stringify(left)===JSON.stringify(right),left,right);
  };
  async function read(action){
    const [res]=await Promise.all([p.waitForResponse(r=>r.url()===api && r.request().method()==='POST',{timeout:12000}),action()]);
    ready(res.ok() && p.url()===target);
    const j=await res.json(),q=res.request().postDataJSON();
    ready(j.code===0 && j.data?.summary);
    await p.locator('main .el-loading-mask:visible').first().waitFor({state:'hidden'});
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    return [q,j.data];
  }
  async function cards(){
    const raw=await p.locator('main article strong').allTextContents();
    ready(raw.length===4);
    return raw.map(v=>v.trim()==='—'?'0':num(v.trim()));
  }
  const cardStats=s=>[s.identifiedOperations,s.calls,s.officialCost,s.estimatedCredits];
  const reset=()=>read(()=>btn('重置').click());
  const [today,home]=await read(()=>p.reload());
  const bundle=await load;
  ready(bundle?.ok() && digest(await bundle.body())===build && today.startDate===today.endDate);
  add('home',await cards(home),cardStats(home.summary));
  const [week,d]=await read(()=>text('近7天')),s=d.summary;
  ready(!s.missingOperations && s.calls>0 && week.endDate===today.endDate && Date.parse(week.endDate)-Date.parse(week.startDate)===6*86400000);
  data.end=week.endDate;
  add('week',await cards(d),cardStats(s));
  add('balance',[s.calls],[s.succeeded+s.failed+s.started]);
  const smoke=['home','week','balance'].filter(id=>{const [a,b]=data.checks[id];return JSON.stringify(a)===JSON.stringify(b)});
  if(smoke.length<2){data.finished=Date.now();return data;}
  const same=v=>ready(JSON.stringify(stats([v.summary]))===JSON.stringify(stats([s])));
  const rows=()=>p.locator('main tbody tr:visible').evaluateAll(ls=>ls.map(t=>[...t.cells].map(c=>c.innerText.trim())));
  for(const [key,label] of [['BUSINESS','业务功能'],['MODEL','模型'],['CHANNEL','渠道'],['USER','用户'],['STEP','调用步骤']]){
    const [params,part]=key==='BUSINESS'?[week,d]:await read(()=>radio(label));
    same(part);ready(params.groupBy===key);
    const all=[],dom=[];let current=part;
    for(let i=1;i<=Math.ceil(part.groupCount/params.groupPageSize);i++){
      if(i>1){const [q,next]=await read(()=>btn('下一页').click());ready(q.groupPageNum===i);same(next);current=next}
      all.push(...current.groups);dom.push(...await rows());
    }
    const ok=dom.filter((r,i)=>{
      const x=all[i];r[5]=r[5].split('\n')[0];if(!x)return false;
      const rate=x.succeeded+x.failed?Math.round(1000*x.succeeded/(x.succeeded+x.failed))/10+'%':'—';
      return eq(r[2],x.calls)&&eq(r[3],x.failed)&&r[4]===rate&&eq(r[5]==='—'?0:r[5],x.officialCost)&&eq(r[7]==='—'?0:r[7],x.estimatedCredits);
    }).length;
    add(key,[...stats(all),ok,dom.length],[...stats([s]),part.groupCount,part.groupCount]);
  }
  const [,ops]=await read(()=>tab('调用明细'));same(ops);
  const [first,detail]=await read(()=>text('按上游调用'));same(detail);
  const records=[];let valid=0,part=detail;
  const pages=Math.ceil(detail.detailCount/first.pageSize);
  for(let i=1;i<=pages;i++){
    if(i>1){const [q,next]=await read(()=>btn('下一页').click());ready(q.pageNum===i);same(next);part=next}
    await p.waitForFunction(t=>document.querySelector('main tbody tr td')?.innerText.replace(/\s+/g,' ')===t,part.records[0].startedAt.slice(0,19),{timeout:2000}).catch(()=>{});
    const visible=await rows();ready(visible.length===part.records.length);
    for(const [j,x] of part.records.entries()){
      const row=visible[j];
      const money=(v,ok,amount)=>ok?/^[0-9.,]+$/.test(v)&&eq(v,amount):v.includes('待核算');
      if(row[0].replace(/\s+/g,' ')===x.startedAt.slice(0,19)&&money(row[5],x.officialCost!=null,x.officialCost)&&money(row[6],x.estimatedCredits!=null,x.estimatedCredits))valid++;
      records.push(x);
    }
  }
  const unique=key=>new Set(records.map(r=>r[key]).filter(Boolean)).size;
  const count=fn=>records.filter(fn).length;
  add('pages',[records.length,unique('callId'),valid],[s.calls,s.calls,s.calls]);
  add('operations',[unique('operationId'),ops.groupCount],[s.identifiedOperations,s.identifiedOperations]);
  add('tasks',[new Set(records.filter(r=>r.businessTaskId).map(r=>JSON.stringify([r.functionKey,r.businessTaskId]))).size],[s.tasks]);
  add('states',['SUCCEEDED','FAILED','STARTED'].map(k=>count(r=>r.status===k)),[s.succeeded,s.failed,s.started]);
  add('cost',[sum(records.filter(r=>r.officialCost!=null),'officialCost'),count(r=>r.officialCost==null)],[s.officialCost,s.missingOfficialCost]);
  add('credits',[sum(records.filter(r=>r.estimatedCredits!=null),'estimatedCredits'),count(r=>r.estimatedCredits==null)],[s.estimatedCredits,s.missingEstimatedCredits]);
  const unsplit=records.filter(r=>r.inputTokens==null&&r.outputTokens==null&&r.totalTokens!=null);
  add('tokens',[sum(records,'inputTokens'),sum(records,'outputTokens'),sum(unsplit,'totalTokens'),unsplit.length],[s.inputTokens,s.outputTokens,s.unsplitTokens,s.unsplitCalls]);
  add('images',[sum(records,'generatedImages')],[s.generatedImages]);
  const [,trend]=await read(()=>tab('消耗趋势'));same(trend);
  add('daily',stats(trend.daily),stats([s]));
  const days=Array.from({length:7},(_,i)=>new Date(Date.parse(week.startDate)+86400000*i).toISOString().slice(0,10));

  for(const [field,label] of [['calls','上游调用'],['officialCost','第三方成本'],['estimatedCredits','预计智豆'],['rate','成功率']]){
    if(field!=='calls')await radio(label);
    const points=await p.locator('main button[aria-label^="20"]').evaluateAll(ls=>ls.map(e=>e.getAttribute('aria-label')));
    const expected=days.map(day=>{
      const subset=records.filter(x=>x.startedAt.startsWith(day));
      if(field==='calls')return subset.length;
      if(field==='rate'){
        const ended=subset.filter(x=>x.status!=='STARTED');
        return ended.length?Math.round(1000*ended.filter(x=>x.status==='SUCCEEDED').length/ended.length):1001;
      }
      return sum(subset.filter(x=>field==='officialCost'?x.officialCost!=null:x.estimatedCredits!=null),field);
    });
    ready(points.length===7);
    const values=days.map(day=>{
      const v=points.find(x=>x.startsWith(day+' ')).slice(11).replaceAll(',','');
      return field==='rate'?v.includes('—')?1001:Math.round(10*parseFloat(v)):v.match(/^\d+(?:\.\d+)?/)[0];
    });
    add('trend_'+field,values,expected);
  }
  if(s.failed){
    const [f,failed]=await read(()=>p.getByRole('button',{name:/^失败 \d+/}).click());
    ready(f.status==='FAILED');
    let ids=failed.records.map(r=>r.callId);
    while(ids.length<failed.detailCount){
      const [,more]=await read(()=>btn('下一页').click());ready(more.records.length>0);ids.push(...more.records.map(r=>r.callId));
    }
    const expected=new Set(records.filter(x=>x.status==='FAILED').map(x=>x.callId));
    add('failed',[failed.summary.failed,failed.detailCount,new Set(ids.filter(id=>expected.has(id))).size,failed.summary.identifiedOperations],
      [s.failed,s.failed,s.failed,new Set(records.filter(x=>x.status==='FAILED').map(x=>x.operationId)).size]);
  }
  await reset();await read(()=>text('近7天'));
  if(s.missingOfficialCost){
    const [q,r]=await read(()=>p.getByRole('button',{name:/^待核算/}).first().click());ready(q.settlement==='OFFICIAL');
    add('pending',[r.detailCount,r.summary.missingOfficialCost],[s.missingOfficialCost,s.missingOfficialCost]);
  }
  await reset();const sn=p.getByPlaceholder('用户 SN 或匿名用户');
  await sn.fill('匿名用户');const [q,a]=await read(()=>btn('查询').click());ready(q.userSn==='anonymous');
  add('anonymous',await cards(a),cardStats(a.summary));
  await sn.fill('QA_NO_MATCH_7203799106');const [,empty]=await read(()=>btn('查询').click());
  add('empty',[...await cards(empty),empty.groupCount,empty.summary.calls],[0,0,0,0,0,0]);
  const [rest,r]=await reset();
  add('reset',[Number(rest.startDate===today.startDate&&rest.endDate===today.endDate&&!rest.userSn&&rest.groupBy==='BUSINESS'),...await cards(r)],[1,...cardStats(r.summary)]);
  const [,h]=await read(()=>tab('消耗趋势'));
  const hourly=await p.locator('main button[aria-label^="20"]').evaluateAll(ls=>ls.map(e=>e.getAttribute('aria-label')));
  add('hours',[hourly.length,hourly.reduce((total,v)=>total+(v.endsWith('—')?0:parseInt(v.slice(17).replaceAll(',',''))),0)],[24,h.summary.calls]);
  await reset();
  const [month,md]=await read(()=>text('近30天'));
  add('month',[(Date.parse(month.endDate)-Date.parse(month.startDate))/86400000+1,...await cards(md)],[30,...cardStats(md.summary)]);
  add('month_balance',[md.summary.calls],[md.summary.succeeded+md.summary.failed+md.summary.started]);
  if(md.summary.missingOperations){
    const t=await p.locator('main article').first().innerText();
    add('historic',[Number(t.replaceAll(',','').includes(String(md.summary.missingOperations)))],[1]);
  }
  if(md.summary.missingOfficialCost){
    const [,unpriced]=await read(()=>p.getByRole('button',{name:/^待核算/}).first().click());
    add('month_pending',[unpriced.detailCount,unpriced.summary.calls,unpriced.summary.failed+unpriced.summary.succeeded+unpriced.summary.started],Array(3).fill(md.summary.missingOfficialCost));
    if(unpriced.summary.succeeded){
      const [params,success]=await read(()=>p.getByRole('button',{name:/^成功 \d+/}).click());
      ready(params.status==='SUCCEEDED'&&params.settlement==='OFFICIAL');
      add('unpriced_success',[success.detailCount,success.summary.missingOfficialCost,success.summary.succeeded],Array(3).fill(unpriced.summary.succeeded));
    }
  }
  await reset();await read(()=>text('近7天'));
  const multi=records.find(r=>r.operationId&&records.some(b=>b!==r&&b.operationId===r.operationId));
  if(multi){
    if(await btn('更多筛选').isVisible())await text('更多筛选');
    const field=p.getByPlaceholder('操作 ID',{exact:true});
    await field.fill(multi.operationId);
    const [,filtered]=await read(()=>btn('查询').click());
    const subset=records.filter(x=>x.operationId===multi.operationId);
    add('multi',[...cardStats(filtered.summary)],[1,subset.length,sum(subset,'officialCost'),sum(subset,'estimatedCredits')]);
    await field.fill('');
    if(multi.businessTaskId){
      await p.getByPlaceholder('业务任务 ID',{exact:true}).fill(String(multi.businessTaskId));
      const [,task]=await read(()=>btn('查询').click());
      const refs=records.filter(x=>x.businessTaskId===multi.businessTaskId);
      add('taskfilter',cardStats(task.summary),[new Set(refs.map(x=>x.operationId)).size,refs.length,sum(refs,'officialCost'),sum(refs,'estimatedCredits')]);
    }
  }
  await reset();
  const [refresh,refreshed]=await read(()=>btn('刷新').click());
  add('refresh',[Number(refresh.refresh),...await cards()],[1,...cardStats(refreshed.summary)]);
  data.finished=Date.now();
  return data;
}
async function guard(ctx){
  await ctx.routeWebSocket('**/*',ws=>ws.close());
  await ctx.route('**/*',route=>{
    const r=route.request(),u=new URL(r.url());
    const asset=r.method()==='GET' && (u.pathname.startsWith('/static/') ||
            ['/','/logo.png','/manager/auth/user/userinfo','/manager/auth/permission/userMenuTree','/app/print3dOperationCenter/oc/ai-usage/options'].includes(u.pathname));
    return u.origin===origin && (asset || (r.method()==='POST'&&r.url()===api))
            ?route.continue():route.abort();
  });
}
module.exports={collect,num,sum,origin,target,build,guard};

async function main(){
  const {chromium}=require('playwright');
  const browser=await chromium.launch({headless:false,chromiumSandbox:true});
  try{
    const ctx=await browser.newContext({locale:'zh-CN',timezoneId:'Asia/Shanghai',serviceWorkers:'block',acceptDownloads:false});
    const page=await ctx.newPage();
    console.log('请在独立窗口登录 QA，选择「3D运营中心」。无需导出登录信息。');
    await page.goto(target);
    const deadline=Date.now()+600000;
    while(Date.now()<deadline){
      let tab=ctx.pages().find(t=>t.url().startsWith(origin+'/')&&t!==page);
      if(tab || (page.url()===target && await page.getByRole('button',{name:'统计口径'}).isVisible() && await page.locator('main article strong').count()===4)){
        tab ||= page;
        await tab.goto(target);
        await tab.getByRole('button',{name:'统计口径'}).waitFor({timeout:15000});
        await tab.bringToFront();
        // After interactive sign-in only permit QA statistics reads and the dashboard's public assets.
        await guard(ctx);
        const result=await collect(tab,(key,ok)=>console.log(key,ok?'一致':'不一致'));
        const dest='usage-7203799106-'+result.at+'.json';
        fs.writeFileSync(dest,JSON.stringify(result,null,2),{mode:0o600,flag:'wx'});
        console.log('本机回执',dest);
        if(Object.values(result.checks).some(([a,b])=>JSON.stringify(a)!==JSON.stringify(b)))process.exitCode=1;
        return;
      }
      await new Promise(r=>setTimeout(r,500));
    }
    throw Error('login');
  }finally{await browser.close()}
}
if(require.main===module)main().catch(()=>{console.error('执行受阻，请检查 QA 登录、前端版本、数据范围及网络。未完成的测试不能算通过。');process.exitCode=2});
