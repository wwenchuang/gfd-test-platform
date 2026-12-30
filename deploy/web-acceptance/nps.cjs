'use strict';
// Local QA run. No storage-state import/export, direct API replay or dashboard edits.
const fs = require('node:fs');
const {collect,overviewStats,receipt} = require('./nps-page.cjs');
const site = 'https://qa-system3d.wisebeginner3d.com';
const home = site + '/#/npsOverview';
const feedback = site + '/#/npsFeedback';
const api = 'https://qa-print.wisebeginner3d.com/app/print3d/manage/v1/nps/';
const methods = Object.freeze({'overview':'POST','feedback/summary':'POST','feedback/page':'POST',
  'rule/list':'GET','feedback/info':'GET'});
const sections = Object.keys(methods);
const inScope = url => [home,feedback].some(base=>url===base || url.startsWith(base+'?'));
function classify(raw,method) {
  let url;
  try {url=new URL(raw)} catch {return null}
  if (url.username || url.password || url.hash || url.href!==raw) return null;
  if (method==='GET' && raw===site+'/favicon_logo.png') return 'asset';
  if (url.origin===site && method==='GET' &&
      /^\/(?:static|assets)\/[\w.\-/]+\.(?:js|css|woff2?|ttf|svg|png|webp|jpe?g|gif|ico)$/i.test(url.pathname)) return 'asset';
  const key=sections.find(name=>url.origin+url.pathname===api+name);
  if (!key) return null;
  return method==='OPTIONS' ? 'preflight' : method===methods[key] ? key : null;
}
const integer = n=>Number.isSafeInteger(n) && n>=0;
const hasCounts = (d,fields)=>fields.every(k=>integer(d[k]));
function valid(key,d) {
  if (!d || typeof d!=='object') return false;
  if (key==='overview') return hasCounts(d,['exposureCount','recommendExposureCount','featureExposureCount',
    'submitCount','validSubmitCount','closeCount','recommendValidCount','featureValidCount']);
  if (key==='feedback/summary') return hasCounts(d,['validCount','positiveCount','neutralCount','negativeCount']);
  if (key==='feedback/page') return hasCounts(d,['total','size','current','pages']) &&
    Array.isArray(d.records) && d.records.every(x=>x?.sn!=null && x.score!=null && integer(+x.score) && +x.score<=10);
  if (key==='feedback/info') return d.sn!=null && d.score!=null && integer(+d.score) && +d.score<=10;
  if (key==='rule/list') return Array.isArray(d) && d.every(r=>r?.sn!=null);
  return false;
}
const {samplesFromFile,reconcile}=require('./nps-evidence.cjs');
function monitor(samples=[]) {
  const expected=new Set(samples.map(r=>r.sample));
  const rows=[];
  const apis=Object.fromEntries(sections.map(k=>[k,{calls:0,success:0}]));
  const records=new Map();
  let summaryErrors=0,pageErrors=0,details=0,rules,overview;
  function record(key,ok,payload) {
    const stat=apis[key];
    stat.calls++;
    if (!ok || payload?.code!==0 || !valid(key,payload.data)) return;
    stat.success++;
    const d=payload.data;
    if (key==='overview') {
      overview=[d.exposureCount,d.submitCount,d.validSubmitCount,d.recommendExposureCount+d.featureExposureCount,
        d.closeCount+d.validSubmitCount,d.recommendValidCount+d.featureValidCount];
    } else if (key==='feedback/summary') {
      if (d.validCount!==d.positiveCount+d.neutralCount+d.negativeCount) summaryErrors++;
    } else if (key==='feedback/page') {
      if (!d.size || !d.current || d.pages!==Math.ceil(d.total/d.size) ||
          d.records.length!==Math.min(d.size,Math.max(0,d.total-(d.current-1)*d.size))) pageErrors++;
      // Keep only record keys and scores until the detail check, never in the receipt.
      for (const item of d.records) {
        records.set(String(item.sn),+item.score);
        if(expected.has(item.content))rows.push(item);
      }
    } else if (key==='feedback/info') {
      if (records.get(String(d.sn))===+d.score) details++;
    } else if (key==='rule/list') rules=[d.length,new Set(d.map(r=>String(r.sn))).size];
  }
  function report(pageResult,denied) {
    const out=receipt();
    for (const [key,stat] of Object.entries(apis)) {
      const id='api_'+key.replace('/','_');
      if (!stat.calls) out.note(id,'blocked','not_observed');
      else out.compare(id,[stat.success],[stat.calls]);
    }
    if (denied) out.note('request_guard','blocked','outside_read_scope');
    if (rules) out.compare('rule_count',rules,[11,11]);
    if (apis['feedback/page'].success) out.compare('page_cardinality_errors',[pageErrors],[0]);
    if (apis['feedback/summary'].success) out.compare('summary_balance_errors',[summaryErrors],[0]);
    if (apis['feedback/info'].success) out.compare('detail_record_score',[details],[apis['feedback/info'].success]);
    if (overview) {
      out.compare('api_overview_balance',overview.slice(0,3),overview.slice(3));
      const cards=pageResult.checks.find(c=>c.key==='overview_totals')?.actual;
      if (cards) out.compare('api_overview_cards',overview.slice(0,3),cards);
    }
    const samplesChecked=reconcile(samples,rows);
    if(samples.length) out.compare('api_sample_matches',[samplesChecked.filter(s=>s.matched).length],[samples.length]);
    const result=out.finish();
    const combined=receipt();
    for (const c of [...pageResult.checks,...result.checks]) {
      if (c.actual) combined.compare(c.key,c.actual,c.expected);
      else combined.note(c.key,c.status,c.reason);
    }
    return {...combined.finish(),apis,denied,samplesChecked};
  }
  return {record,report};
}
function blocked(reason) {
  const out=receipt();
  out.note('pc_run','blocked',reason);
  return out.finish();
}
async function ready(page) {
  if (!inScope(page.url()) || !page.url().startsWith(home)) return false;
  const main=page.locator('main:visible,[role="main"]:visible');
  try {
    if (!await main.getByRole('button',{name:'查看反馈记录',exact:true}).isVisible()) return false;
    const summary=overviewStats(await main.innerText({timeout:2000}));
    return summary.shown>0 && summary.valid>0;
  } catch {return false}
}
// The workbench stores a read-only projection of a validated QA batch. Never
// synthesize authentication events or save these rows as an original receipt.
function checkedSamples(rows,batch) {
  const field = name=>/^[a-z_]{1,32}$/.test(name) && typeof name==='string';
  if (!/^QA-NPS-[a-f0-9]{8}$/.test(batch) || !Array.isArray(rows) || rows.length!==22 ||
      rows.some((s,i)=>!s || Object.keys(s).sort().join(' ')!=='action client feature sample scene score tag version' ||
        s.sample!==batch+'-'+String(i+1).padStart(2,'0') || !['phone','tablet'].includes(s.client) ||
        !field(s.scene) || !field(s.feature) || s.action!=='submit' ||
        !Number.isInteger(s.score) || s.score<1 || s.score>10 ||
        typeof s.version!=='string' || !/^\d{1,8}$/.test(s.version) ||
        typeof s.tag!=='string' || !s.tag.trim() || s.tag.length>40 || /\d{7}|[\r\n@]|https?:|Bearer /i.test(s.tag)) ||
      new Set(rows.map(s=>s.client+'/'+s.scene)).size!==21 || new Set(rows.map(s=>s.feature)).size!==11 ||
      rows.filter(s=>s.client==='phone').length!==8 ||
      rows.filter(s=>s.client==='phone' && s.scene==='stamp_home').length!==2)
    throw Error('invalid_sample_projection');
  return rows;
}
const sockets=new WeakMap();
async function run(page,{keyword='',userId='',sampleReceipt='',samples}={}) {
  const at=Date.now();
  if (samples!==undefined && sampleReceipt) throw Error('ambiguous_receipt');
  const cases=samples===undefined ? samplesFromFile(sampleReceipt) : checkedSamples(samples,keyword);
  if (sampleReceipt && cases.length && !keyword) keyword=cases[0].sample.slice(0,-3);
  if (cases.length && cases[0].sample.slice(0,-3)!==keyword) throw Error('invalid_sample_projection');
  const watch=monitor(cases);
  let denied=0,active=true,routeInstalled=false;
  const pending=new Set();
  let series={};
  const intercept=async route=>{
    const req=route.request();
    const key=classify(req.url(),req.method());
    if (!active || !inScope(page.url()) || !key || req.isNavigationRequest()) {
      denied++;
      return route.abort().catch(()=>{});
    }
    let response, payload, ok=false;
    try {
      // Never let a redirect forward the authenticated request to another endpoint.
      response=await route.fetch({maxRedirects:0,maxRetries:0,timeout:12000});
      if (response.status()>=300 && response.status()<400) {
        denied++;
        return await route.abort();
      }
      if (sections.includes(key)) payload=await response.json();
      if (key==='overview' && response.ok() && payload?.code===0)
        series={features:payload.data?.featureList,days:payload.data?.trendList};
      await route.fulfill({response});
      ok=response.ok();
    } catch {
      await route.abort().catch(()=>{});
    } finally {
      if (sections.includes(key)) watch.record(key,ok,payload);
      await response?.dispose().catch(()=>{});
    }
  };
  const handler=route=>{
    const job=intercept(route);
    pending.add(job);
    return job.finally(()=>pending.delete(job));
  };
  let result=blocked('login_or_data_required');
  if (sockets.get(page)?.active) return blocked('already_running');
  try {
    if (!await ready(page)) return result;
    if (!sockets.has(page)) {
      // Playwright has no individual unrouteWebSocket. Make this matcher inert
      // between runs without clearing the owner's existing route handlers.
      const state={active:false};
      sockets.set(page,state);
      await page.routeWebSocket(()=>state.active,ws=>ws.close());
    }
    sockets.get(page).active=true;
    await page.route('**/*',handler);
    routeInstalled=true;
    // Responses and the loading mask can race a navigation. Drain only this page's
    // guarded requests, then allow the collector to verify the rendered result.
    const settled=async()=>{
      for (let i=0;i<4;i++) {
        await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>r())));
        if (!pending.size) return;
        await Promise.allSettled([...pending]);
      }
      if (pending.size) throw Error('pending');
    };
    result=await collect(page,{keyword,userId,samples:cases,settled,dashboard:()=>series});
    if (!inScope(page.url())) denied++;
    else if (page.url().startsWith(feedback)) {
      // Use SPA routing only. Full reload would need unrelated authentication reads.
      await page.evaluate(()=>{location.hash='/npsOverview'});
      await page.waitForURL(home,{timeout:6500});
      await page.getByRole('button',{name:'查看反馈记录',exact:true}).waitFor({timeout:6500});
      await page.locator('main .el-loading-mask:visible').first().waitFor({state:'hidden',timeout:8000});
    }
  } catch {denied++}
  finally {
    active=false;
    await Promise.allSettled([...pending]);
    if (routeInstalled) await page.unroute('**/*',handler).catch(()=>{denied++});
    if (sockets.has(page)) sockets.get(page).active=false;
  }
  return {version:1,requirement_id:'7227905793',at,finished:Date.now(),...watch.report(result,denied)};
}
module.exports={run,classify,monitor,checkedSamples};

async function main() {
  const {chromium}=require('playwright');
  const browser=await chromium.launch({headless:false,chromiumSandbox:true});
  try {
    const context=await browser.newContext({locale:'zh-CN',timezoneId:'Asia/Shanghai',
      acceptDownloads:false,serviceWorkers:'block'});
    const tab=await context.newPage();
    console.log('请在新窗口登录 QA 并打开 NPS 总览。数据加载后会自动检查并关闭临时窗口。');
    await tab.goto(home,{waitUntil:'domcontentloaded'});
    const deadline=Date.now()+1800000;
    while (Date.now()<deadline) {
      for (const page of context.pages()) {
        if (new URL(page.url()).origin===site && !page.url().startsWith(home) &&
            await page.getByRole('button',{name:'退出账号',exact:true}).isVisible()) {
          await page.goto(home,{waitUntil:'domcontentloaded',timeout:12000});
        }
        if (!await ready(page)) continue;
        const result=await run(page,{keyword:process.env.MIDSCENE_NPS_KEYWORD||'',sampleReceipt:process.env.MIDSCENE_NPS_SAMPLES||''});
        const dest='nps-7227905793-'+Date.now()+'.json';
        fs.writeFileSync(dest,JSON.stringify(result,null,2),{flag:'wx',mode:0o600});
        console.log('本机回执',dest,result.status,result.counts);
        if (result.status!=='passed') process.exitCode=result.status==='failed'?1:2;
        return;
      }
      await new Promise(resolve=>setTimeout(resolve,750));
    }
    throw Error('login_timeout');
  } finally {await browser.close()}
}
if (require.main===module) main().catch(()=>{
  console.error('NPS 本机验收未完成，请核对 QA 登录、页面和网络。');
  process.exitCode=2;
});
