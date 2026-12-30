const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require(require.resolve('jsdom',{paths:[__dirname+'/../api-testing-ui',__dirname]}));
const tick=()=>new Promise(setImmediate);
function setup(t,request,extra={}){
 const dom=new JSDOM('<main></main>',{url:'http://localhost',runScripts:'dangerously',pretendToBeVisual:true});t.after(()=>dom.window.close());const w=dom.window;
 w.eval(fs.readFileSync('js/ui-batch-report.js','utf8'));const calls=[];let identity='a';
 const node=w.document.querySelector('main');
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
 const view=w.UiBatchReport.mount(node,{batchId:'uib_example',identity:()=>identity,request:(path,o)=>path.split('?')[0].endsWith('/deliveries')?Promise.resolve({ok:true,policy:{enabled:false},items:[]}):request(path,o),download:async(path)=>{calls.push(path);return '本人测试报告.docx';},copy:async text=>calls.push(text),...extra});
 return {w,node,view,calls,setIdentity:value=>identity=value};
}
const SNAP={presentation:{title:'应用甲 发布测试报告',owner:'执行者乙',time_range:'2026年10月13日 10:00 至 10:02',conclusion:'本次未通过，失败 1 项。',conclusion_status:'failed',case_count:1,executed_cases:1,passed_count:0,failed_count:1,incomplete_count:0,coverage:[{case_name:'首页导航',scenario:'个人中心与首页切换',expected:'首页正常显示',result:'未通过',attempt_no:1}],environments:['苹果 13，应用版本 1.19.7'],concerns:[]},app_name:'应用甲',owner_display_name:'执行者乙',status:'failed',summary:'本次通过 1，失败 1。',counts:{passed:1,failed:1},attempts:[],artifacts:[]};
test('ordinary test opens evidence metadata once without report generation or image reads',async t=>{
 const requests=[];let images=0;const f=setup(t,async(path,o={})=>{requests.push({path,...o});return path.endsWith('/evidence')?{ok:true,artifacts:[{artifact_id:'a'.repeat(64),kind:'png'}]}:{ok:true,report:{status:'not_requested',snapshot:null}};},{loadEvidenceImage:async()=>{images++;}});await tick();
 assert.match(f.node.textContent,/普通测试，未申请发版报告/);assert.equal(f.node.querySelector('[data-report-generate]'),null);
 assert.equal(f.node.querySelectorAll('[data-evidence-preview]').length,1);assert.equal(images,0);
 f.w.Date.now=()=>Date.now()+20000;await f.view.refresh();await f.view.refresh();
 assert.equal(requests.filter(r=>r.path.endsWith('/evidence')).length,1);assert.equal(requests.filter(r=>r.method==='POST').length,0);
 assert.equal(f.node.querySelector('[data-report-download="docx"]').hidden,true);
});
test('ordinary screenshots reuse private preview and do not reload during parent refresh',async t=>{
 let imageReads=0,metadataReads=0;const f=setup(t,async path=>{
  if(path.endsWith('/evidence')){metadataReads++;return {ok:true,artifacts:[{artifact_id:'a'.repeat(64),kind:'jpg'}]};}
  return {ok:true,report:{status:'not_requested',snapshot:null}};
 },{loadEvidenceImage:async()=>{imageReads++;return new Blob(['jpeg'],{type:'image/jpeg'});}});
 f.w.URL.createObjectURL=()=> 'blob:ordinary';f.w.URL.revokeObjectURL=()=>{};await tick();f.node.querySelector('[data-evidence-preview]').click();await tick();
 const dialog=f.node.querySelector('dialog');assert.equal(dialog.open,true);assert.equal(imageReads,1);
 f.w.Date.now=()=>Date.now()+20000;await f.view.refresh();await f.view.refresh();assert.equal(f.node.querySelector('dialog'),dialog);assert.equal(metadataReads,1);assert.equal(imageReads,1);
 dialog.querySelector('[data-evidence-close]').click();f.node.querySelector('[data-report-evidence-refresh]').click();await tick();assert.equal(metadataReads,2);assert.equal(imageReads,1);
});
test('ordinary evidence metadata failure is retryable and revoked access removes private artifacts',async t=>{
 let failure=true,denied=false;const f=setup(t,async path=>{
  if(path.endsWith('/evidence')){if(denied)throw Object.assign(new Error('无权访问证据'),{status:403});if(failure)throw new Error('证据暂时不可用');return {ok:true,artifacts:[{artifact_id:'a'.repeat(64),kind:'png'}]};}
  return {ok:true,report:{status:'not_requested',snapshot:null}};
 });await tick();assert.match(f.node.textContent,/证据暂时不可用/);failure=false;f.node.querySelector('[data-report-evidence-refresh]').click();await tick();assert.equal(f.node.querySelectorAll('[data-evidence-preview]').length,1);
 denied=true;await f.view.refresh(true);assert.equal(f.node.querySelectorAll('[data-evidence-preview]').length,0);assert.match(f.node.textContent,/无法访问/);
});
test('ordinary evidence refresh retains expanded section and focused retained preview',async t=>{
 let artifacts=[{artifact_id:'a'.repeat(64),kind:'png'}];const f=setup(t,async path=>path.endsWith('/evidence')?{ok:true,artifacts}:{ok:true,report:{status:'not_requested',snapshot:null}});await tick();
 f.node.querySelector('details').open=true;f.node.querySelector('[data-evidence-preview]').focus();artifacts=[...artifacts,{artifact_id:'b'.repeat(64),kind:'png'}];await f.view.refresh(true);
 assert.equal(f.node.querySelector('details').open,true);assert.equal(f.w.document.activeElement,f.node.querySelector('[data-evidence-preview]'));
});
test('report renders frozen executor and real failure, escapes labels and downloads pinned revision',async t=>{
 const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:'rev-1',snapshot:{...SNAP,app_name:'<img src=x onerror=alert(1)>'}}}));await tick();
 assert.match(f.node.textContent,/执行者乙/);assert.match(f.node.textContent,/失败 1/);assert.equal(f.node.querySelector('img'),null);
 f.node.querySelector('[data-report-download="docx"]').click();await tick();assert.equal(f.calls[0],'/ui-executions/uib_example/report/download?format=docx&revision=rev-1');
});
test('report retry only queues report generation and copy uses exact snapshot summary',async t=>{
 const calls=[];let ready=false;const f=setup(t,async(path,o={})=>{calls.push([path,o.method]);if(o.method==='POST')ready=true;return {ok:true,report:{status:ready?'ready':'failed',report_revision:'1',snapshot:ready?SNAP:null,error:'生成中断'}};});await tick();
 f.node.querySelector('[data-report-retry]').click();await tick();assert.ok(calls.some(([p,m])=>p.endsWith('/report')&&m==='POST'));assert.equal(calls.some(([p])=>p.endsWith('/rerun')),false);
 f.node.querySelector('[data-report-copy]').click();await tick();assert.equal(f.calls[0],SNAP.summary);
});
test('late report from previous account is discarded',async t=>{
 let resolve;const f=setup(t,()=>new Promise(r=>resolve=r));f.setIdentity('b');resolve({ok:true,report:{status:'ready',snapshot:SNAP}});await tick();assert.doesNotMatch(f.node.textContent,/执行者乙/);
});
test('ready report refresh is rate bounded and unchanged revision preserves DOM and focus',async t=>{
 let count=0;const f=setup(t,async()=>{count++;return {ok:true,report:{status:'ready',report_revision:'1',snapshot:SNAP}};});await tick();
 const button=f.node.querySelector('[data-report-copy]');button.focus();await f.view.refresh();assert.equal(count,1);assert.equal(f.w.document.activeElement,button);
 const table=f.node.querySelector('table');f.w.Date.now=()=>Date.now()+16000;await f.view.refresh();
 assert.equal(count,2);assert.equal(f.node.querySelector('table'),table);assert.equal(f.w.document.activeElement,button);
});

test('release report shows business coverage but no action transcript or internal identifiers',async t=>{
 const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:'1',snapshot:{...SNAP,attempts:[{case_id:'private-case-id',steps:[{label:'aiTap · 我的'}]}]}}}));await tick();
 assert.match(f.node.textContent,/发布测试报告/);assert.match(f.node.textContent,/测试时间/);assert.match(f.node.textContent,/个人中心与首页切换/);
 assert.doesNotMatch(f.node.textContent,/aiTap|private-case-id|具体步骤/);assert.equal(f.node.querySelectorAll('tbody tr').length,1);
});

test('report puts tested versions beside execution metadata and preserves unavailable state',async t=>{
 let denied=false;
 const f=setup(t,async()=>{if(denied)throw Object.assign(new Error('当前无权访问'),{status:403});
  return {ok:true,report:{status:'ready',report_revision:'1',snapshot:{...SNAP,presentation:{...SNAP.presentation,
   test_versions:['苹果端 1.19.7（构建号 70）','安卓端 2.0.0（构建号 51）']}}}};
 });await tick();
 assert.match(f.node.querySelector('[data-report-owner]').textContent,/测试版本：苹果端 1.19.7.*安卓端 2.0.0/);
 denied=true;await f.view.refresh(true);
 assert.match(f.node.querySelector('[data-report-state]').textContent,/无法访问/);
 assert.doesNotMatch(f.node.textContent,/1.19.7|个人中心与首页切换/);
 assert.equal(f.node.querySelector('[data-report-download="docx"]').hidden,true);
});

test('cross-platform same case labels bind each result to its Chinese target',async t=>{
 const coverage=['苹果系统','安卓系统'].map((platform_label,i)=>({...SNAP.presentation.coverage[0],
  platform:i?'android':'ios',platform_label,target_label:platform_label,result:i?'通过':'未通过'}));
 const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:'1',snapshot:{...SNAP,presentation:{...SNAP.presentation,coverage}}}}));await tick();
 const rows=[...f.node.querySelectorAll('tbody tr')];assert.equal(rows.length,2);
 assert.match(rows[0].textContent,/苹果系统.*未通过/);assert.match(rows[1].textContent,/安卓系统.*通过/);
 assert.equal(rows[0].children.length,3);
});

test('multiple phone rows keep compact target labels and bind full frozen versions in overview',async t=>{
 const coverage=[1,2].map(i=>({...SNAP.presentation.coverage[0],target_label:`苹果系统，设备 ${i}`,result:i===1?'通过':'未通过'}));
 const environments=['设备 1：苹果 13，苹果系统 26.6；应用版本 1.19.7（构建号 70）','设备 2：苹果 15，苹果系统 26.6；应用版本 1.20.0（构建号 71）'];
 const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:'1',snapshot:{...SNAP,
  presentation:{...SNAP.presentation,coverage,environments,concerns:['首页导航（苹果系统，设备 2）：未通过。请复测。']},
  attempts:[{device_id:'private-device',runner_id:'private-runner'}]}}}));await tick();
 const rows=[...f.node.querySelectorAll('tbody tr')];assert.match(rows[0].textContent,/苹果系统，设备 1/);assert.match(rows[1].textContent,/苹果系统，设备 2/);
 for(const row of rows)assert.doesNotMatch(row.textContent,/应用版本|构建号|1\.19\.7|1\.20\.0|苹果 13|苹果 15/);
 for(const environment of environments)assert.ok(f.node.textContent.includes(environment));
 assert.doesNotMatch(f.node.textContent,/private-device|private-runner/);assert.equal(rows[0].children.length,3);
});

test('ready refresh discovers delayed evidence and downloads new revision without an interval',async t=>{
 let report={status:'ready',report_revision:'rev-1',snapshot:SNAP},count=0,now=100000;
 const f=setup(t,async()=>{count++;return {ok:true,report};});f.w.Date.now=()=>now;await tick();
 const button=f.node.querySelector('[data-report-copy]');button.focus();
 report={status:'pending',report_revision:'rev-1',snapshot:null};now+=16000;await f.view.refresh();assert.equal(count,2);
 report={status:'ready',report_revision:'rev-2',snapshot:{...SNAP,artifacts:[{artifact_id:'a'.repeat(64),kind:'png'}]}};
 now+=5000;await f.view.refresh();assert.equal(count,3);assert.match(f.node.textContent,/执行证据（1 份）/);
 assert.equal(f.w.document.activeElement,button);
 f.node.querySelector('[data-report-download="docx"]').click();await tick();assert.match(f.calls[0],/revision=rev-2$/);
 assert.doesNotMatch(fs.readFileSync('js/ui-batch-report.js','utf8'),/setInterval/);
});

test('hidden or disposed report never requests background refresh',async t=>{
 let count=0;const f=setup(t,async()=>{count++;return {ok:true,report:{status:'ready',report_revision:'1',snapshot:SNAP}};});await tick();
 f.w.Date.now=()=>Date.now()+16000;Object.defineProperty(f.w.document,'hidden',{value:true,configurable:true});await f.view.refresh(true);assert.equal(count,1);
 Object.defineProperty(f.w.document,'hidden',{value:false,configurable:true});f.node.hidden=true;await f.view.refresh(true);assert.equal(count,1);
 f.node.hidden=false;f.view.dispose();await f.view.refresh(true);assert.equal(count,1);
});

for(const status of [401,403,404])test(`HTTP ${status} clears private title outcome and content`,async t=>{
 let denied=false;const f=setup(t,async()=>{if(denied)throw Object.assign(new Error('无法访问'),{status});return {ok:true,report:{status:'ready',report_revision:'1',snapshot:SNAP}};});await tick();
 denied=true;await f.view.refresh(true);
 assert.equal(f.node.querySelector('[data-report-title]').textContent,'本次报告');
 assert.equal(f.node.querySelector('[data-report-summary]').dataset.outcome,undefined);
 assert.doesNotMatch(f.node.textContent,/应用甲|执行者乙|个人中心/);
});

test('new revision preserves focus on retained evidence and its expanded section',async t=>{
 const original={artifact_id:'a'.repeat(64),kind:'png'};let revision='1',artifacts=[original];
 const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:revision,snapshot:{...SNAP,artifacts}}}));await tick();
 const details=f.node.querySelector('details');details.open=true;details.querySelector('button').focus();
 revision='2';artifacts=[original,{artifact_id:'b'.repeat(64),kind:'png'}];await f.view.refresh(true);
 assert.equal(f.node.querySelector('details').open,true);
 assert.equal(f.w.document.activeElement,f.node.querySelector('details button'));
});

test('pending update restores a hidden control focus without taking it from another control',async t=>{
 let report={status:'ready',report_revision:'1',snapshot:SNAP};const f=setup(t,async()=>({ok:true,report}));await tick();
 const copy=f.node.querySelector('[data-report-copy]');copy.focus();report={status:'pending',snapshot:null};await f.view.refresh(true);
 // Browsers blur a control when it is hidden; jsdom keeps it focused.
 copy.blur();report={status:'ready',report_revision:'2',snapshot:SNAP};await f.view.refresh(true);
 assert.equal(f.w.document.activeElement,copy);
 report={status:'pending',snapshot:null};await f.view.refresh(true);copy.blur();const close=f.node.querySelector('[data-report-close]');close.focus();
 report={status:'ready',report_revision:'3',snapshot:SNAP};await f.view.refresh(true);assert.equal(f.w.document.activeElement,close);
});

test('evidence summary keyboard focus survives revision and pending updates without stealing focus',async t=>{
 const artifacts=[{artifact_id:'a'.repeat(64),kind:'png'}];let report={status:'ready',report_revision:'1',snapshot:{...SNAP,artifacts}};
 const f=setup(t,async()=>({ok:true,report}));await tick();
 f.node.querySelector('details').open=true;f.node.querySelector('details summary').focus();
 report={...report,report_revision:'2'};await f.view.refresh(true);
 assert.equal(f.w.document.activeElement,f.node.querySelector('details summary'));assert.equal(f.node.querySelector('details').open,true);
 const snapshot=report.snapshot;report={status:'pending',snapshot:null};await f.view.refresh(true);
 report={status:'ready',report_revision:'3',snapshot};await f.view.refresh(true);
 assert.equal(f.w.document.activeElement,f.node.querySelector('details summary'));
 report={status:'pending',snapshot:null};await f.view.refresh(true);const copy=f.node.querySelector('[data-report-close]');copy.focus();
 report={status:'ready',report_revision:'4',snapshot};await f.view.refresh(true);assert.equal(f.w.document.activeElement,copy);
});

test('notification-pinned report cannot drift to current head and exports cited revision',async t=>{
 const paths=[],dom=new JSDOM('<main></main>',{url:'http://localhost',runScripts:'dangerously',pretendToBeVisual:true});t.after(()=>dom.window.close());const w=dom.window;w.eval(fs.readFileSync('js/ui-batch-report.js','utf8'));
 const revision='a'.repeat(64),node=w.document.querySelector('main');const view=w.UiBatchReport.mount(node,{batchId:'uib_link',revision,identity:()=> 'a',request:async(path)=>{paths.push(path);return {ok:true,report:{status:'ready',report_revision:revision,snapshot:SNAP}};},download:async p=>paths.push(p),copy:()=>{},canNotify:()=>false});await tick();
 assert.ok(paths.includes('/ui-executions/uib_link/report?revision='+revision));node.querySelector('[data-report-download="docx"]').click();await tick();assert.ok(paths.includes('/ui-executions/uib_link/report/download?format=docx&revision='+revision));view.dispose();
});
test('notification retry is permission gated and unknown requires explicit receipt confirmation',async t=>{
 const dom=new JSDOM('<main></main>',{url:'http://localhost',runScripts:'dangerously',pretendToBeVisual:true});t.after(()=>dom.window.close());const w=dom.window;w.eval(fs.readFileSync('js/ui-batch-report.js','utf8'));const node=w.document.querySelector('main'),calls=[];let permission=false,confirmed=false;
 w.confirm=()=>confirmed;
 const view=w.UiBatchReport.mount(node,{batchId:'uib_link',identity:()=> 'a',canNotify:()=>permission,request:async(path,options={})=>{calls.push({path,options});return path.split('?')[0].endsWith('/deliveries')?{ok:true,policy:{enabled:true,target_label:'专属群'},items:[{delivery_key:'d1',report_revision:'1',status:'unknown',message:'送达未知，请核对'}]}:{ok:true,report:{status:'ready',report_revision:'1',snapshot:SNAP}};},download:()=>{},copy:()=>{}});await tick();await tick();
 assert.equal(node.querySelector('[data-delivery-retry]'),null);permission=true;await view.refresh(true);await tick();
 node.querySelector('[data-delivery-retry]').click();await tick();assert.equal(calls.filter(c=>c.options.method==='POST').length,0);
 permission=false;confirmed=true;node.querySelector('[data-delivery-retry]').click();await tick();assert.equal(calls.filter(c=>c.options.method==='POST').length,0);
 await view.refresh(true);await tick();assert.equal(node.querySelector('[data-delivery-retry]'),null);
 permission=true;await view.refresh(true);await tick();node.querySelector('[data-delivery-retry]').click();await tick();assert.equal(calls.filter(c=>c.options.method==='POST')[0].options.body.confirmed_not_received,true);view.dispose();
});

test('notification view refuses a mismatched server revision',async t=>{
 const dom=new JSDOM('<main></main>',{url:'http://localhost',runScripts:'dangerously',pretendToBeVisual:true});t.after(()=>dom.window.close());const w=dom.window;w.eval(fs.readFileSync('js/ui-batch-report.js','utf8'));const node=w.document.querySelector('main');
 const view=w.UiBatchReport.mount(node,{batchId:'uib_link',revision:'a'.repeat(64),identity:()=> 'a',request:async()=>({ok:true,report:{status:'ready',report_revision:'b'.repeat(64),snapshot:SNAP}}),download:()=>{},copy:()=>{}});await tick();
 assert.doesNotMatch(node.textContent,/执行者乙/);assert.match(node.textContent,/版本/);view.dispose();
});

test('old pinned report shows and resends only its own revision notification',async t=>{
 const dom=new JSDOM('<main></main>',{url:'http://localhost',runScripts:'dangerously',pretendToBeVisual:true});t.after(()=>dom.window.close());const w=dom.window;w.eval(fs.readFileSync('js/ui-batch-report.js','utf8'));const node=w.document.querySelector('main'),calls=[],old='a'.repeat(64),latest='b'.repeat(64);
 const view=w.UiBatchReport.mount(node,{batchId:'uib_link',revision:old,identity:()=> 'a',canNotify:()=>true,request:async(path,options={})=>{calls.push({path,options});return path.includes('/deliveries')?{ok:true,policy:{enabled:true,target_label:'专属群'},items:[{delivery_key:'old',report_revision:old,status:'failed',message:'历史报告发送失败'},{delivery_key:'latest',report_revision:latest,status:'sent',message:'新版已发送'}]}:{ok:true,report:{status:'ready',report_revision:old,snapshot:SNAP}};},download:()=>{},copy:()=>{}});await tick();await tick();
 assert.ok(calls.some(c=>c.path.endsWith('/deliveries?revision='+old)));assert.doesNotMatch(node.textContent,/新版已发送/);assert.equal(node.querySelectorAll('[data-delivery-retry]').length,1);
 node.querySelector('[data-delivery-retry]').click();await tick();assert.ok(calls.some(c=>c.path.endsWith('/deliveries/old/retry')));assert.equal(calls.some(c=>c.path.endsWith('/deliveries/latest/retry')),false);view.dispose();
});

test('successful refresh clears its prior error while preserving action feedback',async t=>{
 let failed=true;const f=setup(t,async()=>{if(failed)throw new Error('本轮临时读取失败');return {ok:true,report:{status:'ready',report_revision:'1',snapshot:SNAP}};});await tick();
 assert.equal(f.node.querySelector('[data-report-message]').textContent,'本轮临时读取失败');failed=false;await f.view.refresh(true);
 assert.equal(f.node.querySelector('[data-report-message]').textContent,'');
 f.node.querySelector('[data-report-copy]').click();await tick();assert.equal(f.node.querySelector('[data-report-message]').textContent,'测试摘要已复制。');
 await f.view.refresh(true);assert.equal(f.node.querySelector('[data-report-message]').textContent,'测试摘要已复制。');
});

test('evidence separates images from HTML, loads only clicked preview and releases on close',async t=>{
 const artifacts=[{artifact_id:'a'.repeat(64),kind:'jpg'},{artifact_id:'b'.repeat(64),kind:'html'}],loads=[],revoked=[];
 const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:'1',snapshot:{...SNAP,artifacts}}}),{loadEvidenceImage:async(...args)=>{loads.push(args);return new Blob(['jpeg'],{type:'image/jpeg'});}});
 f.w.URL.createObjectURL=()=> 'blob:private-image';f.w.URL.revokeObjectURL=url=>revoked.push(url);await tick();
 assert.equal(loads.length,0);assert.match(f.node.textContent,/报告附件/);assert.match(f.node.textContent,/网页文件/);
 assert.equal(f.node.querySelectorAll('[data-evidence-preview]').length,1);
 const trigger=f.node.querySelector('[data-evidence-preview]');trigger.click();await tick();
 assert.equal(loads.length,1);assert.equal(loads[0][0],'/ui-executions/uib_example/artifacts/'+'a'.repeat(64));assert.equal(loads[0][1],'jpg');
 const dialog=f.node.querySelector('dialog'),img=dialog.querySelector('img');assert.equal(dialog.open,true);assert.equal(img.src,'blob:private-image');
 Object.defineProperty(img,'naturalWidth',{value:1170});Object.defineProperty(img,'naturalHeight',{value:2532});img.dispatchEvent(new f.w.Event('load'));
 assert.equal(img.hidden,false);assert.match(dialog.textContent,/1170 × 2532/);
 dialog.querySelector('[data-evidence-zoom]').click();assert.equal(dialog.querySelector('[data-evidence-viewport]').classList.contains('is-zoomed'),true);
 await f.view.refresh(true);assert.equal(loads.length,1);assert.equal(f.node.querySelector('dialog'),dialog);
 dialog.querySelector('[data-evidence-close]').click();assert.equal(f.node.querySelector('dialog'),null);assert.deepEqual(revoked,['blob:private-image']);assert.equal(loads[0][2].signal.aborted,true);
});

for(const leave of ['close','dispose','account','revision'])test(`late private image cannot appear after ${leave}`,async t=>{
 let resolve,signal,version='1',created=0;
 const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:version,snapshot:{...SNAP,artifacts:[{artifact_id:'a'.repeat(64),kind:'png'}]}}}),{loadEvidenceImage:(path,kind,options)=>{signal=options.signal;return new Promise(r=>resolve=r);}});
 f.w.URL.createObjectURL=()=>{created++;return 'blob:private';};f.w.URL.revokeObjectURL=()=>{};await tick();f.node.querySelector('[data-evidence-preview]').click();
 if(leave==='close')f.node.querySelector('[data-evidence-close]').click();
 if(leave==='dispose')f.view.dispose();
 if(leave==='account')f.setIdentity('b');
 if(leave==='revision'){version='2';await f.view.refresh(true);}
 resolve(new Blob(['png'],{type:'image/png'}));await tick();assert.equal(created,0);assert.equal(f.node.querySelector('img[src]'),null);
 if(leave!=='account')assert.equal(signal.aborted,true);
});

test('failed image preview offers retry and never treats an HTML attachment as an image',async t=>{
 let failed=true;const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:'1',snapshot:{...SNAP,artifacts:[{artifact_id:'a'.repeat(64),kind:'png'}]}}}),{loadEvidenceImage:async()=>{if(failed)throw new Error('图片暂时无法读取');return new Blob(['bad png']);}});
 const revoked=[];f.w.URL.createObjectURL=()=> 'blob:invalid';f.w.URL.revokeObjectURL=url=>revoked.push(url);await tick();f.node.querySelector('[data-evidence-preview]').click();await tick();
 assert.match(f.node.querySelector('dialog').textContent,/图片暂时无法读取/);failed=false;f.node.querySelector('[data-evidence-retry]').click();await tick();
 const img=f.node.querySelector('dialog img');img.dispatchEvent(new f.w.Event('error'));assert.equal(img.hidden,true);assert.match(f.node.querySelector('dialog').textContent,/无法解码/);assert.deepEqual(revoked,['blob:invalid']);
});

test('preview download feedback remains inside the active dialog for success and failure',async t=>{
 let failed=true;const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:'1',snapshot:{...SNAP,artifacts:[{artifact_id:'a'.repeat(64),kind:'png'}]}}}),{loadEvidenceImage:async()=>new Blob(['png']),download:async()=>{if(failed)throw new Error('当前账号无权下载');return '执行截图-123.png';}});
 f.w.URL.createObjectURL=()=> 'blob:image';f.w.URL.revokeObjectURL=()=>{};await tick();f.node.querySelector('[data-evidence-preview]').click();await tick();
 const dialog=f.node.querySelector('dialog'),button=[...dialog.querySelectorAll('button')].find(b=>b.textContent==='下载图片');button.click();await tick();
 assert.equal(dialog.querySelector('[data-evidence-message]').textContent,'当前账号无权下载');assert.equal(button.disabled,false);
 failed=false;button.click();await tick();assert.match(dialog.querySelector('[data-evidence-message]').textContent,/已发起下载：执行截图-123.png/);assert.equal(f.node.querySelector('[data-report-message]').textContent,'');
});

test('preview button keyboard focus survives a new report revision for the same image',async t=>{
 let revision='1';const f=setup(t,async()=>({ok:true,report:{status:'ready',report_revision:revision,snapshot:{...SNAP,artifacts:[{artifact_id:'a'.repeat(64),kind:'jpg'}]}}}));await tick();
 f.node.querySelector('details').open=true;f.node.querySelector('[data-evidence-preview]').focus();revision='2';await f.view.refresh(true);
 assert.equal(f.w.document.activeElement,f.node.querySelector('[data-evidence-preview]'));
});
test('revoked report access closes replay and invalidates late replay loads',async t=>{
 let denied=false,opened=null,closed=0;
 const f=setup(t,async path=>{if(denied)throw Object.assign(new Error('无权访问'),{status:403});return {ok:true,report:{status:'ready',snapshot:SNAP}};});
 f.w.UiExecutionReplay={open:options=>{opened=options;},close:()=>{closed++;}};
 await tick();f.node.querySelector('[data-report-replay]').click();assert.equal(opened.isCurrent(),true);
 await f.view.refresh(true);assert.equal(closed,0);
 denied=true;await f.view.refresh(true);assert.equal(closed,1);assert.equal(opened.isCurrent(),false);assert.equal(f.node.querySelector('[data-report-replay]').hidden,true);
});

test('ordinary test mounts failure investigation without requesting a release report', async t => {
 const dom=new JSDOM('<main></main>',{url:'http://localhost',runScripts:'dangerously',pretendToBeVisual:true});
 const w=dom.window,mounts=[],calls=[];let disposed=0;
 w.FailureAnalysis={mount:(node,options)=>{mounts.push({node,options});return {refresh:()=>{},dispose:()=>{disposed++;}};}};
 w.eval(fs.readFileSync('js/ui-batch-report.js','utf8'));
 const view=w.UiBatchReport.mount(w.document.querySelector('main'),{batchId:'uib_example',identity:()=> 'owner',request:async(path,o={})=>{calls.push([path,o.method]);return path.endsWith('/evidence')?{ok:true,artifacts:[]}:{ok:true,report:{status:'not_requested',snapshot:null}};}});
 t.after(()=>{view.dispose();dom.window.close();});await tick();
 assert.equal(mounts.length,1);assert.equal(mounts[0].options.source,'ui');assert.equal(mounts[0].options.runId,'uib_example');
 assert.equal(mounts[0].node.hidden,false);assert.equal(calls.some(([,method])=>method==='POST'),false);
 view.dispose();assert.equal(disposed,1);
});

test('screenshot names can be saved and restored in an expanded report',async t=>{
 const item={kind:'jpg',attempt_id:'try1',artifact_id:'c'.repeat(64),auto_name:'打印记录查看 · 图片 01',display_name:'打印记录查看 · 图片 01',custom_name:''};
 const writes=[];const f=setup(t,async (path,options)=>{
   if(path.endsWith('/evidence/name')){writes.push(options.body);return {ok:true,custom_name:options.body.name};}
   if(path.endsWith('/evidence'))return {ok:true,can_rename:true,artifacts:[item]};
   return {ok:true,report:{status:'not_requested'}};
 });await tick();
 f.node.querySelector('details').open=true;
 f.node.querySelector('[data-evidence-rename]').click();
 const field=f.node.querySelector('input');field.value='我的设备列表';
 f.node.querySelector('form').dispatchEvent(new f.w.Event('submit',{cancelable:true}));await tick();
 assert.equal(writes[0].attempt_id,'try1');assert.equal(writes[0].previous_name,'');
 assert.equal(f.node.querySelector('.ui-evidence-item strong').textContent,'我的设备列表');
 assert.equal(f.node.querySelector('details').open,true);
 f.node.querySelector('[data-evidence-rename]').click();f.node.querySelector('[data-name-reset]').click();await tick();
 assert.equal(writes[1].previous_name,'我的设备列表');assert.equal(f.node.querySelector('.ui-evidence-item strong').textContent,item.auto_name);
});

test('review submits only explicit current assertion confirmation and links the returned real issue number',async t=>{
 const revision='9'.repeat(64),attemptId='a'.repeat(32),posted=[];
 const snapshot={...SNAP,attempts:[{attempt_id:attemptId,status:'failed'}]};
 const receipt={attempt_id:attemptId,status:'submitted',issue_id:900,issue_url:'https://project.feishu.cn/qa/issue/detail/900'};
 const fixture=setup(t,async(path,options={})=>{
  if(!path.endsWith('/project-defects'))return {ok:true,report:{status:'ready',report_revision:revision,snapshot}};
  if(options.method==='POST'){posted.push(options.body);return {ok:true,receipt};}
  return {ok:true,status:'ready',report_revision:revision,can_submit:true,
   candidates:[{attempt_id:attemptId,case_name:'订单页',platform:'android',expected:'订单合计为 10 元'}],attempts:posted.length?[receipt]:[]};
 });await tick();
 const panel=fixture.node.querySelector('[aria-label="飞书项目缺陷"]');
 assert.equal(posted.length,0);
 panel.querySelector('button').click();assert.match(panel.textContent,/订单合计为 10 元/);
 const actual=panel.querySelector('textarea');actual.value='订单页显示合计 0 元';
 const form=panel.querySelector('form');assert.equal(form.checkValidity(),false);
 assert.equal(posted.length,0);
 panel.querySelector('input[type=checkbox]').checked=true;form.requestSubmit();await tick();await tick();
 assert.equal(JSON.stringify(posted),JSON.stringify([{attempt_id:attemptId,report_revision:revision,actual:'订单页显示合计 0 元',confirmed:true}]));
 assert.match(panel.textContent,/飞书缺陷 #900 已登记/);
 assert.equal(panel.querySelector('a').href,receipt.issue_url);
 assert.equal(panel.querySelector('button'),null);
});

test('preflight failure is not a failed business assertion and does not offer empty playback',async t=>{
 const snapshot=structuredClone(SNAP);
 const why='环境预检阻塞：iPhone 前台应用不匹配。业务冒烟未执行。';
 snapshot.attempts=[{attempt_id:'ios-test',status:'failed',result:{stderr:why},steps:[{status:'pending'}]}];
 snapshot.presentation.concerns=['首页导航（苹果系统）：未通过。'+why];
 snapshot.presentation.attempt_count=1;
 snapshot.artifacts=[];
 const f=setup(t,async()=>({ok:true,report:{status:'ready',snapshot}}));await tick();
 assert.match(f.node.querySelector('[data-report-summary]').textContent,/环境预检.*业务冒烟未执行/);
 assert.match(f.node.querySelector('[data-report-summary]').textContent,/前台应用不匹配/);
 assert.doesNotMatch(f.node.querySelector('[data-report-attempts]').textContent,/已执行 1 条/);
 assert.equal(f.node.querySelector('[data-report-replay]').hidden,true);
 assert.equal(snapshot.presentation.conclusion_status,'failed');
 f.node.querySelector('[data-report-copy]').click();await tick();
 assert.match(f.calls.at(-1),/前台应用不匹配。业务冒烟未执行。/);
 assert.doesNotMatch(f.calls.at(-1),/本次通过 1/);
});
test('a mixed retry or a failed step never relabels an entire run as not executed',async t=>{
 const snapshot=structuredClone(SNAP);
 snapshot.attempts=[{status:'failed',result:{stderr:'环境预检阻塞：private-note。业务冒烟未执行。'}},
  {status:'failed',steps:[{status:'failed'}],result:{stderr:'环境预检阻塞：other。业务冒烟未执行。'}}];
 snapshot.presentation.attempt_count=2;
 const f=setup(t,async()=>({ok:true,report:{status:'ready',snapshot}}));await tick();
 const text=f.node.querySelector('[data-report-summary]').textContent;
 assert.match(text,/未通过/);
 assert.doesNotMatch(text,/private-note|业务冒烟未执行/);
 assert.equal(f.node.querySelector('[data-report-replay]').hidden,false);
});

function linkedDefect(t,platform='android',edit=()=>{}){
 const revision='a'.repeat(64),attemptId='target',posted=[];
 const attempt={attempt_id:attemptId,status:'failed',platform};
 const candidate={attempt_id:attemptId,case_name:'目标场景',platform,step_id:'check',expected:'应展示订单金额'};
 const receipt={attempt_id:attemptId,status:'submitted',issue_id:99,step_id:'check'};
 const snapshot={...SNAP,ui_batch_id:'uib_example',attempts:[attempt,{...attempt,attempt_id:'other'}]};
 const report={status:'ready',ui_batch_id:'uib_example',report_revision:revision,snapshot};
 const data={ok:true,status:'ready',can_submit:true,report_revision:revision,
   candidates:[{...candidate,attempt_id:'other',case_name:'其他场景'},candidate],
   attempts:[{attempt_id:'other',status:'submitted',issue_id:77}]};
 const state={report,data,receipt,candidate,attempt,posted};
 edit(state);
 const f=setup(t,async(path,o={})=>{
   if(!path.endsWith('/project-defects'))return {ok:true,report};
   if(o.method==='POST'){posted.push(o.body);data.attempts.push(receipt);return {ok:true,receipt};}
   if(state.error)throw state.error;
   return data;
 },{revision,attemptId});
 return {...f,state,panel:f.node.querySelector('.ui-project-defects')};
}

for(const platform of ['android','ios'])test('linked '+platform+' submits and shows only the selected attempt',async t=>{
 const {panel,state,view}=linkedDefect(t,platform);await tick();
 assert.match(panel.textContent,/目标场景/);assert.doesNotMatch(panel.textContent,/其他场景|#77/);
 panel.querySelector('button').click();
 panel.querySelector('textarea').value='未展示金额';
 await view.refresh(true);
 assert.equal(panel.querySelector('textarea').value,'未展示金额');
 panel.querySelector('input').checked=true;
 panel.querySelector('form').requestSubmit();await tick();await tick();
 assert.deepEqual(JSON.parse(JSON.stringify(state.posted)),[{attempt_id:'target',report_revision:'a'.repeat(64),actual:'未展示金额',confirmed:true}]);
 assert.match(panel.textContent,/#99/);assert.doesNotMatch(panel.textContent,/其他场景|#77/);
});

for(const [name,edit] of Object.entries({
 'missing attempt':s=>s.report.snapshot.attempts.shift(),
 'duplicate attempt':s=>s.report.snapshot.attempts.push(s.attempt),
 'passed attempt':s=>s.attempt.status='passed',
 'preflight':s=>s.attempt.result={business_executed:false},
 'missing candidate':s=>s.data.candidates.pop(),
 'duplicate candidate':s=>s.data.candidates.push(s.candidate),
 'other platform':s=>s.candidate.platform='ios',
 'stale revision':s=>s.data.report_revision='b'.repeat(64),
 'ambiguous receipt':s=>s.data.attempts.push(s.receipt,s.receipt),
 'wrong receipt step':s=>s.data.attempts.push({...s.receipt,step_id:'wrong'}),
 'unexpected platform on receipt':s=>s.data.attempts.push({...s.receipt,platform:'ios'}),
 'malformed response':s=>s.data.ok=false,
 'permission revoked':s=>s.error=Object.assign(new Error(),{status:403})
}))test('linked defect is unavailable for '+name,async t=>{
 const {panel,state,node}=linkedDefect(t,'android',edit);await tick();
 assert.equal(panel.querySelector('button'),null);
 assert.doesNotMatch(panel.textContent,/其他场景|#77|#99/);
 assert.match(panel.textContent+node.querySelector('[data-report-attempt-notice]').textContent,/无法|核对|没有|无权|未找到|未执行|更新|暂不|变更/);
 assert.equal(state.posted.length,0);
});

test('linked form cannot survive an invalidated archive or submit a stale attempt',async t=>{
 const {panel,state,view}=linkedDefect(t);await tick();
 panel.querySelector('button').click();
 const form=panel.querySelector('form');
 state.report.report_revision='c'.repeat(64);
 await view.refresh(true);
 assert.equal(form.isConnected,false);
 assert.equal(panel.querySelector('button'),null);
 assert.equal(state.posted.length,0);
});

test('linked form rejects a different attempt in the submission receipt',async t=>{
 const {panel,state}=linkedDefect(t);await tick();
 panel.querySelector('button').click();
 panel.querySelector('textarea').value='金额显示错误';
 panel.querySelector('input').checked=true;
 state.receipt.attempt_id='other';
 panel.querySelector('form').requestSubmit();await tick();await tick();
 assert.equal(state.posted.length,1);
 assert.doesNotMatch(panel.textContent,/#99|#77/);
 assert.match(panel.textContent,/回执.*核对|回执.*不一致/);
});

test('linked confirmation closes when the candidate was withdrawn, even while editing',async t=>{
 const {panel,state,view}=linkedDefect(t);await tick();
 panel.querySelector('button').click();
 state.data.can_submit=false;
 await view.refresh(true);
 assert.equal(panel.querySelector('form'),null);
 assert.equal(panel.querySelector('button'),null);
 assert.match(panel.textContent,/无权/);
 state.data.can_submit=true;
 await view.refresh(true);
 panel.querySelector('button').click();
 state.data.candidates.pop();
 await view.refresh(true);
 assert.equal(panel.querySelector('form'),null);
 assert.match(panel.textContent,/未找到/);
 assert.equal(state.posted.length,0);
});

test('linked report refuses a changed snapshot carrying the same revision',async t=>{
 const {panel,state,view}=linkedDefect(t);await tick();
 panel.querySelector('button').click();
 state.report.snapshot={...state.report.snapshot,attempts:[{...state.attempt,platform:'ios'}]};
 await view.refresh(true);
 assert.equal(panel.querySelector('form'),null);
 assert.equal(panel.querySelector('button'),null);
 assert.match(panel.textContent,/未找到|核对/);
});

test('linked form cannot confirm a missing expectation or a different failed step',async t=>{
 const {panel,state,view}=linkedDefect(t,'ios',s=>{s.candidate.expected='  ';s.attempt.steps=[{status:'failed',step_id:'check'}];});
 await tick();
 assert.equal(panel.querySelector('button'),null);
 assert.match(panel.textContent,/核对/);
 state.candidate.expected='展示退款金额';state.candidate.step_id='otherStep';
 await view.refresh(true);
 assert.equal(panel.querySelector('button'),null);
 assert.match(panel.textContent,/核对/);
});

test('expired reports stop polling and expose no replay, retry or download',async t=>{
 let n=0;
 const f=setup(t, async()=>{n++;return {ok:true,report:{ui_batch_id:'uib_example',status:'expired',snapshot:null}};});
 await tick();await tick();
 assert.match(f.node.querySelector('[data-report-state]').textContent,/报告已过期/);
 for(const el of f.node.querySelectorAll('[data-report-replay],[data-report-retry],[data-report-download],[data-report-copy]'))assert.ok(el.hidden);
 f.w.Date.now=()=>Date.now()+50000;await f.view.refresh();assert.equal(n,1);
});

test('missing pinned revision only shows expiration for that same batch',async t=>{
 for(const id of ['uib_example','uib_other']){
  const f=setup(t,async path=>{
   if(path.includes('?'))throw Object.assign(new Error('report_not_found'),{status:404});
   return {ok:true,report:{ui_batch_id:id,status:'expired',snapshot:null}};
  },{revision:'a'.repeat(64)});
  await tick();await tick();
  assert.equal(f.node.querySelector('[data-report-state]').textContent.includes('报告已过期'),id==='uib_example');
 }
});

test('historical mobile evidence follows the captured attempt, not list order, without rewriting downloads',async t=>{
 const snapshot=structuredClone(SNAP);
 snapshot.app_id='com.kfb.model.hd';
 snapshot.attempts=[{attempt_id:'first',platform:'ios',device_snapshot:{model:'iPad13,1',app_versions:[{package:'com.kfb.3dhd'}]}},
   {attempt_id:'next',platform:'ios',device_snapshot:{model:'iPad13,1',app_versions:[{package:'com.kfb.3d'}]}}];
 const artifact=(attempt_id,i)=>({artifact_id:String(i).repeat(64),kind:'png',display_name:'问卷首页',attempt_id});
 snapshot.artifacts=[artifact('next',1),artifact('first',2),artifact('missing',3)];
 const original=structuredClone(snapshot);
 const f=setup(t,async()=>({ok:true,report:{status:'ready',snapshot}}));await tick();
 const images=Array.from(f.node.querySelectorAll('[data-evidence-preview]'),b=>b.getAttribute('aria-label'));
 assert.match(images[0],/端别待核/);
 assert.match(images[1],/HD 平板版.*问卷首页/);
 assert.doesNotMatch(images[2],/HD 平板版|手机版/);
 assert.deepEqual(snapshot,original);
});
test('previous report shows phone or tablet next to OS name even when old title is generic',async t=>{
 for(const [app,packageName,edition] of [['com.kfb.model','com.kfb.3d','手机版'],['com.kfb.model.hd','com.kfb.model.hd','HD 平板版']]){
  const snapshot=structuredClone(SNAP);
  snapshot.app_id=app;
  snapshot.attempts=[{attempt_id:'a',device_snapshot:{app_versions:[{package:packageName}]}}];
  const f=setup(t,async()=>({ok:true,report:{status:'ready',snapshot}}));await tick();
  assert.ok(f.node.querySelector('[data-report-owner]').textContent.includes(edition));
  assert.ok(f.node.querySelector('[data-report-attempts] td').textContent.includes(edition));
  assert.ok(!f.node.textContent.includes(packageName));
 }
});
