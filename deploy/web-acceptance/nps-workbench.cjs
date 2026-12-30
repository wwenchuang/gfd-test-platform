'use strict';
// Local NPS operator. Workbench, QA application login, and dashboard never share credentials.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {randomBytes} = require('node:crypto');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {samplesFromFile} = require('./nps-evidence.cjs');
const {overviewStats} = require('./nps-page.cjs');
const dashboard = require('./nps.cjs');

const origin = 'https://qa-workbench.gongfudou.com';
const overview = 'https://qa-system3d.wisebeginner3d.com/#/npsOverview';
const contextOptions = {locale:'zh-CN',timezoneId:'Asia/Shanghai',acceptDownloads:false,serviceWorkers:'block'};
const token = () => randomBytes(16).toString('hex');
const guard = (ok,reason) => { if (!ok) throw Error(reason); };
function parse(args) {
  const [id,mode,source] = args;
  guard(/^[a-f0-9]{64}$/.test(id) && (args.length===1 ||
    (args.length===2 && ['--pc-only','--listen'].includes(mode)) ||
    (args.length===3 && mode==='--import' && source && !source.startsWith('--'))), 'usage');
  return {id,pcOnly:mode==='--pc-only',listen:mode==='--listen',source};
}

async function connect(browser,id) {
  const context = await browser.newContext(contextOptions);
  await context.route('**/*',route=>new URL(route.request().url()).origin===origin ?
    route.continue() : route.abort());
  const page = await context.newPage();
  console.log('请在临时窗口登录 QA 测试工作台。');
  await page.goto(origin+'/task-manager.html',{waitUntil:'domcontentloaded'});
  try {
    await page.waitForFunction(site=>location.origin===site &&
      typeof authHeaders==='function' && authHeaders().has('Authorization'),origin,{timeout:1800000});
  } catch { throw Error('login_timeout'); }
  return async body=>{
    guard(new URL(page.url()).origin===origin,'workbench');
    const flow = await page.evaluate(async ({site,id,body})=>{
      if (location.origin!==site) return;
      const endpoint = '/api/platform/requirement-design/command/nps-flow';
      const headers = authHeaders({'Content-Type':'application/json'});
      if (!headers.has('Authorization')) return;
      const res = await fetch(endpoint+(body ? '' : '?id='+id),{
        method:body ? 'POST' : 'GET',headers,redirect:'error',credentials:'same-origin',
        mode:'same-origin',cache:'no-store',signal:AbortSignal.timeout(20000),
        body:body ? JSON.stringify({...body,id}) : undefined
      });
      if (!res.ok) return;
      const data = await res.json();
      return data?.ok===true ? data.nps_flow : undefined;
    },{site:origin,id,body});
    guard(flow && Number.isSafeInteger(flow.revision) && flow.can_edit===true,'workbench');
    return flow;
  };
}

async function runAPI(file,mask,label,preflight=false) {
  const root = path.resolve(__dirname,'../..');
  const python = path.join(root,'.venv','bin','python');
  const child = spawn(fs.existsSync(python) ? python : 'python3',
    [path.join(__dirname,'nps-qa.py'),...(preflight ? ['--check-network'] : ['--qa-samples','--receipt',file])],
    {cwd:root,stdio:'inherit',env:{...process.env,PYTHONPATH:root,MIDSCENE_NPS_RUN_LABEL:label,
      MIDSCENE_NPS_EXPECTED_MASK:mask||''}});
  const [status] = await once(child,'close');
  guard(status===0,preflight?'network':'api');
}

async function runPC(browser,file,batch,interactive,samples) {
  const context = await browser.newContext(contextOptions);
  try {
    const tab = await context.newPage();
    console.log('请在独立窗口登录 QA 运营后台并进入 NPS 总览。未登录可稍后单独复查。');
    await tab.goto(overview,{waitUntil:'domcontentloaded',timeout:12000});
    const deadline = Date.now()+(interactive ? 600000 : 12000);
    let atOverview = false;
    while (Date.now()<deadline && context.pages().length) {
      atOverview = false;
      for (const page of context.pages()) {
        if (new URL(page.url()).origin===new URL(overview).origin && !page.url().startsWith(overview) &&
            await page.getByText('退出账号',{exact:true}).first().isVisible()) {
          await page.goto(overview,{waitUntil:'domcontentloaded',timeout:12000});
        }
        if (page.url()!==overview && !page.url().startsWith(overview+'?')) continue;
        const main = page.locator('main:visible,[role="main"]:visible');
        if (!await main.getByRole('button',{name:'查看反馈记录',exact:true}).isVisible()) continue;
        atOverview = true;
        // The action may be visible before its statistics have loaded.
        let stats;
        try { stats = overviewStats(await main.innerText({timeout:2000})); }
        catch { continue; }
        if (stats.shown>0 && stats.valid>0)
          return await dashboard.run(page,{keyword:batch,sampleReceipt:file,samples});
      }
      await new Promise(resolve=>setTimeout(resolve,500));
    }
    guard(!atOverview,'pc_data');
    return null;
  } finally { await context.close(); }
}

function read(file) {
  const stat = fs.lstatSync(file);
  guard(stat.isFile() && stat.size<=256*1024,'receipt');
  return fs.readFileSync(file,'utf8');
}
function save(file,text) {
  const temp = file+'.'+token();
  fs.writeFileSync(temp,text,{flag:'wx',mode:0o600});
  try { fs.linkSync(temp,file); } finally { fs.unlinkSync(temp); }
}
// Only API event metadata and questionnaire labels may leave this machine.
function evidence(file) {
  const rows = read(file).trim().split('\n').map(line=>JSON.parse(line));
  const exact = (obj,keys) => Object.keys(obj).sort().join(' ')===keys &&
    Object.values(obj).every(x=>/^(string|boolean|number)$/.test(typeof x) || x===obj.events);
  guard(rows.every((r,i)=>exact(r,i ?
    'action client events exposed feature sample scene score shown status submitted tag version' :
    'events status') && r.events.every(e=>exact(e,'at client code http path'))),'receipt');
  guard(rows[0]?.status==='identity_matched' && rows[0].events.every(e=>e.client==='phone' &&
    e.code==='0' && e.http===200) && rows[0].events.map(e=>e.path).join(',')==='auth/phoneLogin,users/info','receipt');
  const samples = samplesFromFile(file);
  dashboard.checkedSamples(samples.map(({sample,client,scene,feature,score,tag,version,action})=>
    ({sample,client,scene,feature,score,tag,version,action})),batchOf(rows));
  guard(JSON.stringify(samples)===JSON.stringify(rows.slice(1)) &&
    rows.every(r=>r.events.every(e=>['phone','tablet'].includes(e.client) &&
      /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+08:00$/.test(e.at))),'receipt');
  return rows;
}
const batchOf = rows=>rows[1].sample.slice(0,-3);
function verifyBatch(rows,flow) {
  const batch = flow.api_result?.batch;
  guard(flow.api==='recorded' && batchOf(rows)===batch,'batch');
  if (flow.samples) guard(dashboard.checkedSamples(flow.samples,batch).every((s,i)=>
    Object.entries(s).every(([key,value])=>rows[i+1][key]===value)),'batch');
}

async function run(opts,{request,api,pc,base}) {
  guard(/^[a-f0-9]{64}$/.test(opts.id) && !(opts.pcOnly && opts.source),'usage');
  const dir = path.join(base,opts.id);
  fs.mkdirSync(dir,{recursive:true,mode:0o700});
  const stat = fs.lstatSync(dir);
  guard(stat.isDirectory() && !(stat.mode & 0o077) && stat.uid===process.getuid(),'private_dir');
  const file = path.join(dir,'samples.jsonl');
  const apiClaim = path.join(dir,'api.claim');
  let flow = await request();
  // Only observe the explicitly chosen command. Never queue a write on the user's behalf.
  if (opts.listen && flow.api==='not_started' && flow.can_edit && !flow.can_import) {
    console.log('等待当前任务在工作台预约联测，最长 10 分钟。');
    const deadline=Date.now()+600000;
    while (flow.api==='not_started' && Date.now()<deadline) {
      await new Promise(resolve=>setTimeout(resolve,3000));
      flow=await request();
      guard(flow.can_edit && !flow.can_import,'workbench');
    }
  }
  guard(flow.can_edit===true,'workbench');
  async function post(action,claim,evidence) {
    flow = await request({action,revision:flow.revision,...(claim && {claim}),...(evidence && {evidence})});
  }

  if (opts.source) {
    guard(flow.can_import===true || flow.api==='recorded','import');
    const rows = evidence(opts.source);
    if (fs.existsSync(file)) guard(JSON.stringify(evidence(file))===JSON.stringify(rows),'batch');
    if (flow.api!=='recorded') await post('api_import',null,rows);
    // A rejected historical file must not occupy the command's checkpoint.
    verifyBatch(rows,flow);
    if (!fs.existsSync(file)) save(file,rows.map(row=>JSON.stringify(row)).join('\n')+'\n');
  } else if (!opts.pcOnly && flow.api==='queued') {
    guard(!flow.can_import && !fs.existsSync(file) && !fs.existsSync(apiClaim),'checkpoint');
    guard(api!==runAPI || process.stdin.isTTY,'tty');
    const mask = flow.account_mask;
    guard(/^1[3-9]\d\*{4}\d{4}$/.test(mask),'account');
    if (api===runAPI) await runAPI(file,mask,'',true);
    const claim = token();
    save(apiClaim,claim);
    await post('api_start',claim);
    guard(flow.api==='running' && (flow.account_mask||'')===(mask||''),'workbench');
    let rows;
    try {
      const label = 'QA-NPS-'+claim.slice(0,8);
      await api(file,mask,label);
      rows = evidence(file);
      guard(batchOf(rows)===label,'batch');
    } catch {
      await post('api_stop',claim);
      throw Error('api');
    }
    await post('api_finish',claim,rows);
  } else if (!opts.pcOnly && ['running','attention'].includes(flow.api)) {
    // Handle a lost reply without issuing another exposure or submission.
    guard(fs.existsSync(file) && fs.existsSync(apiClaim),'checkpoint');
    const claim = read(apiClaim);
    const rows = evidence(file);
    guard(/^[a-f0-9]{32}$/.test(claim) && batchOf(rows)==='QA-NPS-'+claim.slice(0,8),'batch');
    await post('api_finish',claim,rows);
  }
  guard(flow.api==='recorded','no_samples');
  if (flow.pc==='deferred' || flow.pc==='passed') return flow;
  if (!opts.pcOnly && !['pending','queued','running'].includes(flow.pc)) return flow;
  const batch = flow.api_result?.batch;
  let samples;
  if (fs.existsSync(file)) verifyBatch(evidence(file),flow);
  else {
    guard(opts.pcOnly && flow.samples,'checkpoint');
    samples = dashboard.checkedSamples(flow.samples,batch);
  }
  if (flow.pc==='running') {
    const saved = path.join(dir,'pc-'+flow.revision+'.json');
    guard(fs.existsSync(saved),'checkpoint');
    const {claim,result} = JSON.parse(read(saved));
    guard(/^[a-f0-9]{32}$/.test(claim) && fs.existsSync(path.join(dir,'pc-'+claim+'.claim')),'checkpoint');
    await post('pc_finish',claim,result);
    return flow;
  }
  guard(['pending','queued','login_required','failed','blocked'].includes(flow.pc),'pc');
  const claim = token();
  save(path.join(dir,'pc-'+claim+'.claim'),String(flow.revision));
  await post('pc_start',claim);
  guard(flow.pc==='running' && flow.api_result?.batch===batch,'workbench');
  let result;
  try { result = await pc(samples ? '' : file,batch,opts.pcOnly || opts.listen,samples); }
  catch { await post('pc_stop',claim); throw Error('pc'); }
  if (!result) await post('pc_login',claim);
  else {
    save(path.join(dir,'pc-'+flow.revision+'.json'),JSON.stringify({claim,result}));
    await post('pc_finish',claim,result);
  }
  return flow;
}

async function main() {
  const opts = parse(process.argv.slice(2));
  const {chromium} = require('playwright');
  const browser = await chromium.launch({headless:false,chromiumSandbox:true});
  try {
    const request = await connect(browser,opts.id);
    const flow = await run(opts,{request,api:runAPI,pc:runPC.bind(null,browser),
      base:path.join(os.homedir(),'.midscene-nps')});
    console.log('工作台接口记录',flow.api,'后台核对',flow.pc);
    if (flow.pc==='login_required') console.log('请使用同一任务编号加 --pc-only，在新窗口登录后单独复查后台。');
    if (flow.pc!=='passed') process.exitCode = flow.pc==='failed' ? 1 : 2;
  } finally { await browser.close(); }
}
module.exports = {parse,run,connect};
if (require.main===module) main().catch(error=>{
  const messages = {
    network:'QA 网络预检未通过，预约保留。恢复连接后可继续原任务。',
    login_timeout:'独立窗口登录等待已结束。预约保留，未提交任何样本。',
    tty:'新接口任务须在本机交互终端输入测试账号和验证码。',
    usage:'用法 node deploy/web-acceptance/nps-workbench.cjs <任务编号> [--listen | --pc-only | --import <原始 JSONL>]',
    workbench:'请核对工作台登录、操作权限和任务最新状态。保留本机回执，重新连接时不会重复提交问卷。',
    checkpoint:'缺少完整断点或已有执行，请核对本机历史回执和工作台进度。不会重复写入。',
    batch:'本机样本与工作台批次不符，已停止。',no_samples:'接口尚无完整记录，请先在工作台确认任务。',
    api:'QA 接口或身份核验未完成，已停止并保留本机记录。',pc:'后台核对受阻，请稍后用 --pc-only 复查。'
  };
  console.error(messages[error.message] || '请核对工作台任务、临时登录和原始回执。');
  process.exitCode = 2;
});
