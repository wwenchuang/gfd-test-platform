'use strict';
const assert=require('node:assert/strict');
const {reconcile}=require('../deploy/web-acceptance/nps-evidence.cjs');
const sample={sample:'QA-NPS-bbbbbbbb-01',status:'accepted',feature:'stamp',scene:'stamp_home',client:'phone',version:'1',tag:'可用',score:5};
const db={content:sample.sample,featureCode:'stamp',sceneName:'印章主页',platform:'app',score:5,scoreLevel:'negative',tags:[{name:'可用'}],sn:'first',userSn:'test',action:'submit',ruleVersion:1,triggerEvent:'测试账号触发'};
for(const [rows,ok] of [[[db,db],true],[[db,{...db,sn:'new'}],false],[[{...db,score:6}],false],[[{...db,platform:'pad'}],false],[[{...db,sceneName:'other'}],false],[[],false]]) {
 const checks=reconcile([sample],rows);
 assert.equal(checks[0].matched,ok);
 assert.ok(!JSON.stringify(checks).includes('first'));
}
console.log('QA NPS sample reconciliation OK');
const {samplesFromFile}=require('../deploy/web-acceptance/nps-evidence.cjs');
const fs=require('node:fs');
const path=require('node:path');
const tmp=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'nps-'));
try {
  const file=path.join(tmp,'receipt');
  const events=(client,paths)=>paths.map(name=>({path:name,client,http:200,code:'0'}));
  const identity={status:'identity_matched',events:events('phone',['auth/phoneLogin','users/info'])};
  const common=['home','stamp_home','sign_edit','ai_model_home','import_closed','puzzle_home','cloisonne_home'];
  const pad=[...common,'sculptgl_home','sculptgl_edit','pixel_model_edit','cad_work_home','cad_work_edit','graffiti_home','graffiti_edit'];
  const items=[...pad,...common,'stamp_home'].map((scene,i)=>{
    const client=i<pad.length?'tablet':'phone';
    return {...sample,sample:'QA-NPS-aaaabbbb-'+String(i+1).padStart(2,'0'),client,scene,
      feature:scene.replace(/_(home|edit)$/,''),exposed:true,submitted:true,shown:true,
      events:events(client,['nps/check','nps/exposure','nps/submit'])};
  });
  const load=rows=>{
    fs.writeFileSync(file,[identity,...rows].map(r=>JSON.stringify(r)).join('\n'));
    return samplesFromFile(file);
  };
  assert.equal(load(items).length,22);
  assert.throws(()=>load(items.slice(0,3)),/invalid_receipt/);
  assert.throws(()=>load([{...items[0],shown:false},...items.slice(1)]),/invalid_receipt/);
  assert.throws(()=>load([{...items[0],sample:'QA-NPS-eeeeeeee-01'},...items.slice(1)]),/invalid_receipt/);
} finally {fs.rmSync(tmp,{recursive:true,force:true})}
