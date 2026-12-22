const {test} = require('node:test');
const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const path = require('node:path');
require('../js/workbench-companion.js');
const wb = globalThis.WorkbenchCompanion;
const script = path.resolve(__dirname,'../skills/feishu-qa-companion/scripts/workbench_link.py');
const link = 'https://project.feishu.cn/qa_team-a/story/detail/787';
const item = {id:'787',link, title:'示例',status:'done'};
const version = {id:'687',title:'家庭 V2.0.6',requirements:[item]};
const invoke = (source, args=[]) => spawnSync('python3',[script,...args],{encoding:'utf8',input:source});

test('Feishu skill and workbench agree on deep links and never forward query data',()=>{
  const shared = link+'/?source=chat#extra';
  const generated = invoke(shared,['--version-id','687']);
  assert.equal(generated.status,0);
  assert.equal(generated.stdout.trim(),wb.storyLink(item,version));
  const url = new URL(generated.stdout);
  assert.equal(url.origin,'https://qa-workbench.gongfudou.com');
  assert.equal(url.search,'?workbench_view=home');
  assert.equal(url.hash,'#qa-story=qa_team-a/787/687');
  assert.deepEqual(wb.resolve([version],wb.parse(url.hash)),[{item,version}]);
  assert.equal(invoke(shared).stdout.trim(),generated.stdout.trim().slice(0,-4));
  assert.equal(wb.storyLink({...item,id:'999'},version),'');
  assert.deepEqual(wb.resolve([version],wb.parse('#qa-story=qa_team-a/787/987')),[]);
});

test('Feishu skill only accepts the intended kind, authority and numeric identifiers',()=>{
  for (const source of [link.replace('story','version'),link.replace('project.',''),
      link.replace('cn/','cn.example/'),link.replace('787','0787'),link.replace('https','http'),
      link+'?share=1\nmore',link+'/unrelated',link.replace('787','1'.repeat(21))]) {
    assert.equal(wb.parse(source),null);
    const result = invoke(source);
    assert.notEqual(result.status,0);
    assert.equal(result.stdout,'');
    assert.ok(!result.stderr.includes(source));
  }
  assert.notEqual(invoke(link,['--version-id','v2.0.6']).status,0);
});

test('companion excludes ambiguous releases, unverified batches and unauthorized API results',()=>{
  const other = {platform:'ios',version:'2.0.5',batches:{smoke:{id:'uib_'+'a'.repeat(32),status:'failed'}}};
  const sample = {...item,commands:{run_api_tests:{status:'api_failed'}},
    runs:[other,{...other,version:'2.0.6',batches:{regression:{id:'unconfirmed',status:'passed'}}}]};
  const assessment = wb.assessment(sample,version,false);
  assert.equal(assessment.flag,false);
  assert.equal(wb.assessment(sample,version,true).flag,true);
  assert.doesNotMatch(wb.summary(sample,version,assessment),/失败|通过|接口/);
  assert.equal(wb.buildScope(other,wb.releaseNumber('2.0.5 / 2.0.6')),'unknown');
  assert.equal(wb.buildScope(other,wb.releaseNumber(version.title)),'other');
});

test('companion never treats a generated draft as a Feishu writeback',()=>{
  const draft = {...item,commands:{qa_report:{status:'qa_report_ready'}}};
  assert.match(wb.summary(draft,version,wb.assessment(draft,version)),/已生成，尚未确认回写/);
  const synced = {...item,commands:{design_cases:{status:'qa_completed',full_lifecycle:true}}};
  assert.match(wb.summary(synced,version,wb.assessment(synced,version)),/已回写飞书/);
});

test('companion retains both failed batches while linking to the later regression and excluding old iOS builds',()=>{
  const failed = digit => ({id:'uib_'+digit.repeat(32),status:'failed',settled:true});
  const sample = {...item,runs:[
    {platform:'ios',version:'2.0.4',batches:{smoke:failed('1')}},
    {platform:'android',version:'2.0.6',batches:{smoke:failed('2'),regression:failed('3')}},
  ]};
  const assessment=wb.assessment(sample,version,false);
  assert.equal(assessment.issue.batch.id,failed('3').id);
  const summary=wb.summary(sample,version,assessment);
  assert.match(summary,/Android · 冒烟 批次失败，回归 批次失败/);
  assert.match(summary,/iOS · 冒烟 暂无本版记录，回归 暂无本版记录/);
});

test('Skill refuses incomplete or denied connector responses and never guesses a release',()=>{
  const progress = require('../skills/feishu-qa-companion/scripts/progress.cjs');
  const snapshot = {ok:true,status:'ready',versions:[version,{...version,id:'677',title:'V2.0.5'}],checked_at:1797000000000};
  const input = {story:link,snapshot};
  for (const override of [{ok:false},{status:'partial'},{status:'not_connected'},{checked_at:null}]) {
    const result = progress({...input,snapshot:{...snapshot,...override}});
    assert.equal(result.status,'unavailable');
    assert.ok(!result.summary && !result.choices);
  }
  const result = progress(input);
  assert.equal(result.status,'ambiguous');
  assert.equal(result.choices.length,2);
  assert.equal(progress({...input,version_id:'1'}).status,'unmatched');
  const single = progress({...input,version_id:'687'});
  assert.equal(single.status,'ready');
  assert.equal(single.summary,wb.summary(item,version,wb.assessment(item,version,true),
    new Date(snapshot.checked_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})));
});

test('packaged Skill runs independently with the same browser rules and prints only the requested requirement', t=>{
  const fs = require('node:fs');
  const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(),'wb-skill-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const archive = path.join(dir,'companion.zip');
  const pack = path.resolve(__dirname,'../scripts/package_feishu_qa_companion.py');
  assert.equal(spawnSync('python3',[pack,archive]).status,0);
  assert.equal(spawnSync('python3',['-m','zipfile','-e',archive,dir]).status,0);
  const scripts = path.join(dir,'feishu-qa-companion','scripts');
  assert.deepEqual(fs.readFileSync(path.join(scripts,'workbench-companion.js')),
    fs.readFileSync(path.join(__dirname,'../js/workbench-companion.js')));
  const restricted = {...item, id:'999',title:'无关需求',link:link.replace('787','999')};
  const input = {story:link,snapshot:{ok:true,status:'ready',checked_at:1797000000000,
    versions:[{...version,requirements:[item,restricted]}]}};
  const result=spawnSync(process.execPath,[path.join(scripts,'progress.cjs')],{input:JSON.stringify(input),encoding:'utf8'});
  assert.equal(result.status,0);
  assert.equal(JSON.parse(result.stdout).status,'ready');
  assert.doesNotMatch(result.stdout,/无关需求|999/);
});

test('scope follows configured targets and never paints an absent phase or API result green',()=>{
  const batch={id:'uib_'+'2'.repeat(32),status:'passed',settled:true,archived:true};
  const sample={...item,required_platforms:['android','ios'],runs:[
    {platform:'android',version:'2.0.6',batches:{smoke:batch,regression:batch}}]};
  const a=wb.assessment(sample,version,false);
  assert.equal(a.results[0].entries[1].state,'unverified');
  assert.equal(a.gaps.length,3);
  assert.equal(a.gaps[1].platform,'iOS');
  assert.equal(wb.assessment({...sample,required_platforms:['android']},version,false).results.length,1);
  const pc=wb.assessment({...item,required_platforms:['windows']},version,true);
  assert.deepEqual(pc.results.map(x=>x.platform),['Windows']);
  assert.equal(pc.gaps.length,0);
  assert.equal(wb.apiStatus({status:'api_passed',api_cases:[]}), 'unverified');
  assert.equal(wb.apiStatus({status:'api_passed',api_cases:[{status:'PASSED'}]}), 'unverified');
  assert.equal(wb.apiStatus({status:'api_passed',api_execution_id:'12345678-aaaa-bbbb-cccc-123456789012',
      api_cases:[{status:'PASSED'}]}), 'unverified');
  assert.equal(wb.apiStatus({status:'api_passed',api_execution_id:'12345678-aaaa-bbbb-cccc-123456789012',
      api_evidence_verified:true,api_cases:[{status:'PASSED'}]}), 'passed');
});

test('cancelled, unpublished reports and in-flight results are distinct from passing evidence',()=>{
  const sample={...item,required_platforms:['ios'],runs:[
    {platform:'ios',version:'2.0.6',batches:{smoke:{id:'uib_'+'a'.repeat(32),status:'cancelled'},
      regression:{id:'uib_'+'b'.repeat(32),status:'passed',settled:false}}}]};
  const a=wb.assessment(sample,version,false);
  assert.equal(a.results[0].entries[1].state,'unverified');
  assert.ok(a.gaps.length);
  assert.doesNotMatch(wb.summary(sample,version,a),/批次失败|回归 通过/);
  const b=wb.assessment({...sample,runs:[{platform:'ios',version:'2.0.6',batches:{
    smoke:{id:'uib_'+'1'.repeat(32),status:'passed',archived:false,report_status:'failed'}
  }}]},version,false);
  assert.match(b.results[0].entries[0].text,/报告生成失败/);
});

test('release review makes one decision per assigned story and carries all evidence gaps',()=>{
  const phase = n => ({id:'uib_'+n.repeat(32),status:'passed',settled:true,archived:true,report_status:'ready'});
  const story={...item,required_platforms:['android'],steps:[{mine:true,status:'done',phase:'design'}],
    runs:[{platform:'android',version:'2.0.6',batches:{smoke:phase('a'),regression:phase('b')}}]};
  const check=(what,api=false)=>wb.releaseReview({...version,readAt:'2026-12-14 10:00:00',requirements:[what]},api);
  assert.equal(check(story).counts.recorded,1);
  assert.equal(check({...story,required_platforms:[]}).counts.gap,1);
  assert.equal(check({...story,runs:[]}).counts.gap,1);
  assert.equal(check({...story,runs:[{...story.runs[0],version:'2.0.5'}]}).counts.gap,1);
  assert.equal(check({...story,runs:[...story.runs,...story.runs]}).counts.gap,1);
  assert.equal(check({...story,runs:[{...story.runs[0],batches:{smoke:phase('a'),regression:phase('a')}}]}).counts.gap,1);
  assert.equal(check({...story,runs:[{...story.runs[0],batches:{smoke:phase('a'),regression:{...phase('b'),archived:undefined}}}]}).counts.gap,1);
  assert.equal(check({...story,steps:[{mine:false}]}),null);
  const both={...story,required_platforms:['android','ios'],runs:[story.runs[0],{...story.runs[0],platform:'ios'}]};
  assert.equal(check(both).counts.gap,1);
  const hidden={...story,commands:{run_api_tests:{status:'api_failed'}}};
  assert.equal(check(hidden,true).counts.issue,1);
  assert.doesNotMatch(check(hidden,false).summary,/接口|api_failed|通过发布/);
  const failed={...story,required_platforms:['android','ios'],runs:[{...story.runs[0],
    batches:{smoke:phase('a'),regression:{...phase('b'),status:'failed'}}}]};
  assert.match(check(failed).summary,/Android 回归 失败.*iOS 冒烟.*iOS 回归/);
  assert.equal(check(failed).counts.issue,1);
  assert.equal(wb.releaseReview({...version,readAt:'now',requirements:[story,story]},true),null);
});

test('joint evidence controls the next step even if a separate API debug run passed',()=>{
  const command={status:'api_passed',api_execution_id:'a8bf6d83-0000-0000-0000-000000000008',
    api_execution_type:'debug',api_evidence_verified:true,api_cases:[{status:'PASSED'}]};
  const sample={...item,commands:{run_api_tests:command,run_tests:{status:'joint_api_blocked',
    joint_api:{status:'api_scope_unconfigured'}}}};
  const result=wb.assessment(sample,version,true);
  assert.equal(result.apiState,'blocked');
  assert.match(result.next,/接口/);
  assert.equal(wb.assessment(sample,version,false).apiState,false);
});

test('joint latest task without a receipt cannot borrow an older pass or online debug',()=>{
  const passed={status:'api_passed',api_execution_id:'a8bf6d83-0000-0000-0000-000000000008',
    api_evidence_verified:true,api_cases:[{status:'PASSED'}]};
  for (const t of [20,21]) {
    const sample={...item, commands:{run_api_tests:{...passed,api_execution_type:'debug'},
      design_cases:{full_lifecycle:true,updated_at:20,joint_api:passed},
      run_tests:{joint_required:true,updated_at:t,id:'new'}}};
    const result=wb.assessment(sample,version,true);
    assert.equal(result.apiState,'unverified');
    assert.equal(result.api.api_execution_id,undefined);
    assert.equal(result.api.joint,true);
  }
});

test('joint story never puts a standalone debug pass in the required API column',()=>{
  const api={api_evidence_verified:true,status:'api_passed',api_cases:[{status:'PASSED'}],
    api_execution_type:'debug',api_execution_id:'00000000-0000-4000-8000-000000000001'};
  for(const current of [{},{run_tests:{id:'d'.repeat(64),status:'completed'}}]){
    const input={...item,commands:{...current,run_api_tests:api}};
    const state=wb.assessment(input,version,true);
    assert.equal(state.apiState,'unverified');
    assert.ok(state.gaps.find(g=>g.platform==='API'));
    assert.doesNotMatch(wb.summary(input,version,state),/接口 · 通过/);
    assert.match(wb.summary(input,version,state),/未见本版联测记录/);
  }
});

test('joint mismatched task, debug, missing and contradictory evidence stay out of the result',()=>{
  const good={status:'api_passed',api_evidence_verified:true,api_job_id:'f'.repeat(64),
    api_execution_id:'00000000-0000-4000-8000-000000000001',api_cases:[{status:'PASSED',execution_case_id:'c1',assertions_checked:1}]};
  const assess=overrides=>wb.assessment({...item,commands:{run_tests:{id:'f'.repeat(64),
    joint_required:true,joint_api:{...good,...overrides}}}},version,true);
  assert.equal(assess({}).apiState,'passed');
  for(const invalid of [{api_job_id:'a'.repeat(64)},{api_execution_type:'debug'},{api_execution_source:'online_debug'},
    {api_cases:[]},{api_cases:[null]},{api_evidence_verified:false},{api_cases:[{status:'BLOCKED'}]},
    {api_scenario_coverage:{total:2,failed:0,passed:1,unverified:1}}]){
    const result=assess(invalid);
    assert.equal(result.apiState,'unverified',JSON.stringify(invalid));
    assert.ok(result.gaps.some(g=>g.platform==='API'));
  }
});

test('joint story review distinguishes a missing API receipt, waiting for builds and an explicit exemption',()=>{
  const phase=n=>({id:'uib_'+n.repeat(32),status:'passed',settled:true,archived:true,report_status:'ready'});
  const finished={...item,steps:[{mine:true,phase:'design',status:'done'}],required_platforms:['android'],
    runs:[{platform:'android',version:'2.0.6',batches:{smoke:phase('a'),regression:phase('b')}}]};
  const review=record=>wb.releaseReview({...version,readAt:'now',requirements:[record]},true);
  assert.equal(review(finished).counts.gap,1);
  const exempt={...finished,commands:{run_tests:{joint_api:{status:'api_not_applicable',reason:'纯本地布局变更'}}}};
  assert.equal(review(exempt).counts.recorded,1);
  assert.match(wb.summary(exempt,version,wb.assessment(exempt,version,true)),/纯本地布局变更/);
  const awaiting={...finished,runs:[],status:'waiting',commands:{design_cases:{full_lifecycle:true,lifecycle_status:'awaiting_qa_build'}}};
  assert.equal(review(awaiting).counts.waiting,1);
  assert.equal(wb.assessment(awaiting,version,true).next,'等待 QA 测试包');
});

test('current device evidence makes absent API runs visible to both follow-up and evidence filters',()=>{
  const phase=n=>({id:'uib_'+n.repeat(32),status:'passed',settled:true,archived:true,report_status:'ready'});
  const complete={...item,steps:[{mine:true,phase:'design',status:'done'}],required_platforms:['ios'],
    runs:[{platform:'ios',version:'2.0.6',batches:{smoke:phase('a'),regression:phase('b')}}]};
  const api={status:'api_passed',api_execution_id:'00000000-0000-4000-8000-000000000001',
    api_evidence_verified:true,api_cases:[{status:'PASSED'}]};
  for(const standalone of [undefined,api,{...api,api_execution_source:'online_debug'},{...api,api_execution_type:'debug',status:'api_failed'}]) {
    const record={...complete,commands:standalone?{run_api_tests:standalone}:{}};
    const check=wb.assessment(record,version,true);
    assert.equal(check.apiState,'unverified');
    assert.deepEqual(check.gaps.map(g=>g.platform),['API']);
    assert.equal(check.flag,true);
    assert.match(check.next,/接口/);
    assert.match(wb.summary(record,version,check),/未见本版联测记录/);
    const totals=wb.releaseReview({...version,readAt:'now',requirements:[record]},true).counts;
    assert.equal(totals.gap,1);
    assert.equal(totals.issue,0);
    const hidden=wb.assessment(record,version,false);
    assert.deepEqual(hidden.gaps,[]);
    assert.equal(hidden.flag,false);
    assert.doesNotMatch(wb.summary(record,version,hidden),/接口/);
  }
  const old={...complete,status:'waiting',runs:[{...complete.runs[0],version:'2.0.5'}]};
  assert.deepEqual(wb.assessment(old,version,true).gaps,[]);
  const blocked=wb.assessment({...complete,runs:[{...complete.runs[0],batches:{smoke:{...phase('d'),status:'failed'}}}]},version,true);
  assert.match(blocked.next,/iOS.*失败/);
  assert.ok(blocked.gaps.some(g=>g.platform==='API'));
});

test('joint scope needs a reason for an exemption and preserves pending progress',()=>{
  const check=joint_api=>wb.assessment({...item,commands:{run_tests:{joint_api}}},version,true);
  for(const reason of [undefined,' ',false]) {
    const missing=check({status:'api_not_applicable',reason});
    assert.equal(missing.apiState,'unverified');
    assert.equal(missing.flag,true);
  }
  const running=check({status:'api_executing'});
  assert.equal(running.apiState,'running');
  assert.match(running.next,/进度/);
  assert.equal(running.flag,false);
  assert.deepEqual(running.gaps,[]);
});

test('joint coverage must agree with the individual scenarios before showing a pass',()=>{
  const id='b'.repeat(64);
  const row={status:'PASSED',assertions_checked:1,execution_case_id:'00000000-0000-4000-8000-000000000002',
    scenarios:[{id:'first',status:'PASSED'}]};
  const assess=(api_cases,coverage)=>wb.assessment({...item,commands:{run_tests:{id,joint_api:{
    status:'api_passed',api_evidence_verified:true,api_job_id:id,api_execution_id:'00000000-0000-4000-8000-000000000001',
    api_cases,api_scenario_coverage:coverage}}}},version,true);
  const one={total:1,passed:1,failed:0,unverified:0};
  const two={...one,total:2,passed:2};
  assert.equal(assess([row],one).apiState,'passed');
  for(const rows of [[{...row,scenarios:[{id:'first',status:'FAILED'}]}],[{...row,scenarios:[]}],
      [{...row,scenarios:[null]}],[{...row,scenarios:[{id:'first',status:'UNVERIFIED'}]}]]) {
    assert.equal(assess(rows,one).apiState,'unverified');
  }
  assert.equal(assess([row],two).apiState,'unverified');
  assert.equal(assess([row,row],two).apiState,'unverified');
  assert.equal(assess([row,{...row,scenarios:[{id:'another',status:'PASSED'}]}],two).apiState,'unverified');
  assert.equal(assess([row],undefined).apiState,'unverified');
});

test('scope blockers explain only the verified reason and do not imply that API execution started',()=>{
  const cases={planning_version_unverified:/规划版本.*完整/,planning_version_ambiguous:/多个规划版本/,
    planning_version_mismatch:/规划版本.*不一致/,design_node_unverified:/设计节点.*标识/,
    design_owner_unverified:/负责人.*身份/,design_owner_mismatch:/同步账号.*负责人/,
    design_node_inactive:/设计节点.*状态/,design_scope_unverified:/项目.*应用/,
    design_story_unverified:/飞书需求.*权限/};
  for(const reason of [...Object.keys(cases),undefined,'unexpected-detail','constructor']){
    const record={...item,status:'blocked',commands:{design_cases:{full_lifecycle:true,
      status:'version_design_scope_changed',lifecycle_status:'lifecycle_blocked',reason}}};
    const result=wb.assessment(record,version,true);
    assert.equal(result.flag,true);
    assert.match(result.next,Object.hasOwn(cases,reason)?cases[reason]:/任务范围未核实/);
    assert.doesNotMatch(result.next,/已变化|重新提交|unexpected-detail|constructor/);
    assert.equal(result.apiGap,false);
  }
});

test('联测不能借用试点、独立调试、缺失断言或未核对任务的通过结果',()=>{
  const id='f'.repeat(64);
  const row={execution_case_id:'c1',status:'PASSED',assertions_checked:1};
  const valid={api_job_id:id,status:'api_passed',api_evidence_verified:true,api_cases:[row],
    api_execution_id:'00000000-0000-4000-8000-000000000001'};
  const assess=(overrides,parent={})=>wb.assessment({...item,commands:{
    run_tests:{id,joint_required:true,...parent,joint_api:{...valid,...overrides}}}},version,true);
  assert.equal(assess({}).apiState,'passed');
  for(const fields of [{pilot_only:false},{pilot_only:true},{pilot_design_id:''},{reference_only:true},
      {api_execution_source:'online_debug'},{api_execution_type:'debug'}]){
    assert.equal(assess(fields).apiState,'unverified');
    assert.equal(assess({},fields).apiState,'unverified');
  }
  for(const invalid of [{assertions_checked:0},{assertions_checked:false},{assertions_checked:undefined},
      {execution_case_id:''},{execution_case_id:undefined}]) {
    assert.equal(assess({api_cases:[{...row,...invalid}]}).apiState,'unverified');
  }
});
