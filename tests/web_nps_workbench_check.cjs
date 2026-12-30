'use strict';
// Offline only. Neither Playwright nor the Python API client is launched.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');
const {parse,run,connect} = require('../deploy/web-acceptance/nps-workbench.cjs');

const id = 'a'.repeat(64);
const mask = '189****9095';
const batch = 'QA-NPS-aabbccdd';
const temp = fs.mkdtempSync(path.join(os.tmpdir(),'nps-bridge-'));
function receipt(label) {
  const events = (client,paths)=>paths.map(path=>({client,path,http:200,code:'0',at:'2026-12-29T10:00:00+08:00'}));
  const common = ['home','stamp_home','sign_edit','ai_model_home','import_closed','puzzle_home','cloisonne_home'];
  const tabs = ['sculptgl_home','sculptgl_edit','pixel_model_edit','cad_work_home','cad_work_edit','graffiti_home','graffiti_edit'];
  return [{status:'identity_matched',events:events('phone',['auth/phoneLogin','users/info'])},
    ...[...common,'stamp_home',...common,...tabs].map((scene,i)=>{
      const client = i<8?'phone':'tablet';
      const feature = scene==='home' ? 'recommend' : scene.replace(/_(home|edit|closed)$/,'');
      return {sample:label+'-'+String(i+1).padStart(2,'0'),client,feature,scene,score:6,
        shown:true,exposed:true,submitted:true,version:'1',tag:'可用',action:'submit',status:'accepted',
        events:events(client,['nps/check','nps/exposure','nps/submit'])};
    })];
}
const encode = rows=>rows.map(row=>JSON.stringify(row)).join('\n')+'\n';
function harness(overrides={}) {
  const base = fs.mkdtempSync(path.join(temp,'state-'));
  const flow = {revision:1,can_edit:true,api:'queued',pc:'pending',account_mask:mask,...overrides};
  const calls = [],apis = [],pcs = [];
  const request = async body=>{
    if (!body) return {...flow};
    calls.push(body.action);
    assert.equal(body.revision,flow.revision);
    if (body.action!=='api_import') assert.match(body.claim,/^[0-9a-f]{32}$/);
    else assert.equal(body.claim,undefined);
    if (body.action==='api_start') flow.api='running';
    if (body.action==='api_stop') flow.api='attention';
    if (['api_finish','api_import'].includes(body.action)) {
      assert.equal(body.evidence.length,23);
      flow.api='recorded';
      flow.api_result={batch:body.evidence[1].sample.slice(0,-3)};
    }
    if (body.action==='pc_start') flow.pc='running';
    if (body.action==='pc_login') flow.pc='login_required';
    if (body.action==='pc_stop') flow.pc='blocked';
    if (body.action==='pc_finish') flow.pc=body.evidence.status;
    flow.revision++;
    return {...flow};
  };
  const api = (file,expected,label)=>{
    assert.equal(expected,mask);
    assert.equal(fs.readFileSync(path.join(base,id,'api.claim'),'utf8').slice(0,8),label.slice(-8));
    apis.push(label);
    fs.writeFileSync(file,encode(receipt(label)),{flag:'wx',mode:0o600});
  };
  const pc = (file,label,interactive)=>{
    assert.equal(label,flow.api_result.batch);
    pcs.push(interactive);
    return interactive ? {status:'passed'} : null;
  };
  const invoke = (args=[],opts={})=>run(parse([id,...args]),{base,request,api,pc,...opts});
  return {base,invoke,calls,apis,pcs,flow,request};
}
async function check() {
  for (const args of [[],['0'.repeat(63)],['../'+id],[id,'--import'],[id,'--pc-only','--import','receipt'],
    [id,'--host','https://other.invalid']]) assert.throws(()=>parse(args),/usage/);

  const live = harness();
  assert.equal((await live.invoke(['--listen'])).pc,'passed');
  await live.invoke(['--listen']);
  assert.equal(live.apis.length,1);
  assert.deepEqual(live.pcs,[true]);
  const a = harness();
  assert.equal((await a.invoke()).pc,'login_required');
  await a.invoke();
  assert.deepEqual(a.calls,['api_start','api_finish','pc_start','pc_login']);
  assert.equal((await a.invoke(['--pc-only'])).pc,'passed');
  await a.invoke(['--pc-only']);
  await a.invoke();
  assert.deepEqual(a.pcs,[false,true]);
  assert.equal(a.apis.length,1);

  const source = path.join(temp,'source.jsonl');
  fs.writeFileSync(source,encode(receipt(batch)));
  const old = harness({can_import:true,api:'not_started',pc:'deferred'});
  const rejected = body=>body?.action==='api_import' ? Promise.reject(Error('wrong prior task')) : old.request(body);
  await assert.rejects(old.invoke(['--import',source],{request:rejected}),/wrong prior task/);
  assert.equal(fs.existsSync(path.join(old.base,id,'samples.jsonl')),false);
  await old.invoke(['--import',source]);
  await old.invoke(['--pc-only']);
  assert.deepEqual(old.calls,['api_import']);
  assert.equal(old.apis.length,0);
  old.flow.pc='queued';
  await old.invoke(['--pc-only']);
  assert.deepEqual(old.calls,['api_import','pc_start','pc_finish']);
  assert.equal(old.apis.length,0);

  for (const [overrides,args] of [[{can_edit:false},[]],[{api:'not_started'},[]],[{can_import:true},[]],
    [{account_mask:''},[]],[{account_mask:'invalid'},[]],[{},['--pc-only']],[{api:'running'},[]],[{},['--import',source]],
    [{api:'recorded',pc:'queued'},['--pc-only']]]) {
    const b = harness(overrides);
    await assert.rejects(b.invoke(args));
    assert.deepEqual([b.calls,b.apis,b.pcs],[[],[],[]]);
  }

  // Lost outbound receipts may resume from this machine, never by recreating samples.
  for (const action of ['api_finish','attention','pc_finish']) {
    const c = harness();
    const lostAction = action==='attention' ? 'api_finish' : action;
    const lose = body=>body?.action===lostAction ? Promise.reject(Error('lost')) : c.request(body);
    await assert.rejects(c.invoke([],{request:lose,pc:()=>({status:'passed'})}),/lost/);
    if (action==='attention') {
      c.flow.api='attention';
      await assert.rejects(c.invoke(['--pc-only']),/no_samples/);
      assert.deepEqual(c.calls,['api_start']);
    }
    await c.invoke();
    assert.equal(c.apis.length,1);
    assert.equal(c.calls.filter(x=>x===lostAction).length,1);
    if (action==='pc_finish') assert.deepEqual(c.pcs,[]);
  }
  const samples = receipt(batch).slice(1).map(({sample,client,scene,feature,score,tag,version,action})=>
    ({sample,client,scene,feature,score,tag,version,action}));
  const remote = {api:'recorded',pc:'queued',api_result:{batch},samples};
  old.flow.pc='queued';
  old.flow.samples=[{...samples[0],score:1},...samples.slice(1)];
  await assert.rejects(old.invoke(['--pc-only']),/batch/);
  assert.deepEqual(old.calls,['api_import','pc_start','pc_finish']);
  const other = harness(remote);
  let checked = false;
  await other.invoke(['--pc-only'],{pc:(file,label,interactive,rows)=>{
    assert.equal(file,'');
    assert.equal(label,batch);
    assert.equal(interactive,true);
    assert.deepEqual(rows,samples);
    checked=true;
    return {status:'passed'};
  }});
  assert.equal(checked,true);
  assert.deepEqual(other.calls,['pc_start','pc_finish']);
  assert.equal(other.apis.length,0);
  assert.equal(fs.existsSync(path.join(other.base,id,'samples.jsonl')),false);
  for (const invalid of [samples.slice(1),samples.slice().reverse(),
    [{...samples[0],sample:'QA-NPS-eeeeeeee-01'},...samples.slice(1)],
    [{...samples[0],token:'private'},...samples.slice(1)]]) {
    const stale = harness({...remote,samples:invalid});
    await assert.rejects(stale.invoke(['--pc-only']),/invalid_sample_projection/);
    assert.deepEqual([stale.calls,stale.pcs,stale.apis],[[],[],[]]);
  }
  const runner = require('../deploy/web-acceptance/nps.cjs');
  await assert.rejects(runner.run(null,{sampleReceipt:source,keyword:batch,samples}),/ambiguous_receipt/);
  await assert.rejects(runner.run(null,{keyword:'other',samples}),/invalid_sample_projection/);

  const d = harness();
  await assert.rejects(d.invoke([],{api:file=>fs.writeFileSync(file,encode(receipt(batch).slice(0,2)))}),/api/);
  d.flow.api='queued';
  await assert.rejects(d.invoke(),/checkpoint/);
  assert.deepEqual(d.calls,['api_start','api_stop']);
  assert.equal(d.apis.length,0);

  const blocked = harness();
  await assert.rejects(blocked.invoke([],{pc:()=>{throw Error('offline');}}),/pc/);
  assert.equal(blocked.flow.pc,'blocked');
  await blocked.invoke(['--pc-only']);
  assert.equal(blocked.apis.length,1);
  assert.equal(blocked.flow.pc,'passed');

  const unsafe = harness({can_import:true,api:'not_started'});
  const rows = receipt(batch);
  rows[0].token='private';
  fs.writeFileSync(source,encode(rows));
  await assert.rejects(unsafe.invoke(['--import',source]),/receipt/);
  assert.deepEqual(unsafe.calls,[]);

  // Browser policy and request transport are isolated from the application login.
  const site = 'https://qa-workbench.gongfudou.com';
  let guard,url,received;
  const page = {goto:addr=>{url=addr;},waitForFunction:()=>{},url:()=>url,
    evaluate:async(fn,params)=>{
      global.location={origin:site};
      global.authHeaders=()=>new Headers({Authorization:'Bearer private'});
      const prev=global.fetch;
      global.fetch=async(endpoint,opts)=>{
        received={endpoint,opts};
        return {ok:true,json:async()=>({ok:true,nps_flow:{revision:3,can_edit:true}})};
      };
      try {return await fn(params);}
      finally {delete global.location;delete global.authHeaders;global.fetch=prev;}
    }};
  const request = await connect({newContext:async opts=>{
    assert.equal(opts.storageState,undefined);
    return {route:(_,cb)=>{guard=cb;},newPage:()=>page};
  }},id);
  assert.equal(url,site+'/task-manager.html');
  assert.equal(guard({request:()=>({url:()=>site+'.invalid'}),abort:()=>false}),false);
  await request();
  assert.equal(received.endpoint,'/api/platform/requirement-design/command/nps-flow?id='+id);
  await request({revision:3,action:'pc_login',claim:'a'.repeat(32)});
  assert.equal(received.opts.redirect,'error');
  assert.equal(received.opts.mode,'same-origin');
  assert.equal(JSON.parse(received.opts.body).id,id);
  assert.equal(received.opts.body.includes('private'),false);
  url=site+'.invalid';
  await assert.rejects(request(),/workbench/);
}
check().then(()=>console.log('Local NPS workbench checks passed')).finally(()=>{
  fs.rmSync(temp,{recursive:true,force:true});
}).catch(err=>{console.error(err);process.exitCode=1;});
