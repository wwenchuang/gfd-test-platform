'use strict';
// Only test labels and comparison results leave this collector.
const fs=require('node:fs');
const places={
  stamp_home:'印章主页',home:'首页（打印机空闲）',ai_model_home:'AI建模主页',
  cloisonne_home:'掐丝珐琅主页',puzzle_home:'拼图主页',graffiti_home:'涂鸦主页',
  graffiti_edit:'涂鸦编辑页',cad_work_home:'积木主页',cad_work_edit:'积木编辑页',
  pixel_model_edit:'叠叠乐编辑页',sculptgl_home:'捏捏乐主页',sculptgl_edit:'捏捏乐编辑页',
  sign_edit:'标牌编辑页',import_closed:'模型导入弹窗关闭'
};
function samplesFromFile(path) {
  if(!path) return [];
  if(fs.statSync(path).size>256*1024) throw Error('receipt_size');
  const rows=fs.readFileSync(path,'utf8').trim().split('\n').map(x=>JSON.parse(x));
  const identity=rows.shift();
  // A paused run must not become a green full-matrix receipt on a partial file.
  const batch=rows[0]?.sample?.slice(0,-3);
  const pairs=new Set(rows.map(d=>d.client+'/'+d.scene));
  if(identity.status!=='identity_matched' ||
    identity.events?.map(e=>e.path).join(',')!=='auth/phoneLogin,users/info' ||
    !identity.events.every(e=>e.http===200 && e.code==='0') ||
    rows.length!==22 || pairs.size!==21 || new Set(rows.map(d=>d.feature)).size!==11 ||
    !Object.keys(places).every(scene=>pairs.has('tablet/'+scene)) ||
    !['stamp_home','home','ai_model_home','cloisonne_home','puzzle_home','sign_edit','import_closed']
      .every(scene=>pairs.has('phone/'+scene)) ||
    rows.filter(d=>d.scene==='stamp_home' && d.client==='phone').length!==2 ||
    rows.some((d,i)=>d.sample!==batch+'-'+String(i+1).padStart(2,'0')) ||
    rows.some(d=>!/^QA-NPS-[a-f0-9]{8}-\d{2}$/.test(d.sample) || !Object.hasOwn(places,d.scene) ||
    !['phone','tablet'].includes(d.client) || d.status!=='accepted'|| d.shown!==true || d.submitted!==true || d.exposed!==true ||
    !Number.isInteger(d.score) || d.score<1 || d.score>10 ||
    d.events?.map(e=>e.path).join(',')!=='nps/check,nps/exposure,nps/submit' ||
    !d.events.every(e=>e.http===200 && e.code==='0' && e.client===d.client))) throw Error('invalid_receipt');
  return rows;
}
function reconcile(samples,rows){
  const ids=new Set(rows.filter(r=>r.userSn!=null).map(r=>r.userSn));
  return samples.map(s=>{
    const matches=new Map(rows.filter(r=>r.content===s.sample).map(r=>[r.sn,r]));
    const d=matches.values().next().value;
    const flags=!d?{missing:false}:{
      unique:matches.size===1 && d.sn!=null, sameAccount:ids.size===1 && d.userSn!=null,
      platform:d.platform===(s.client==='phone'?'app':'pad'), action:d.action==='submit',
      question:d.featureCode===s.feature, location:d.sceneName===places[s.scene],
      score:d.score===s.score, label:d.scoreLevel===(s.score<6?'negative':s.score<9?'neutral':'positive'),
      tag:d.tags?.length===1 && d.tags[0].name===s.tag,
      version:String(d.ruleVersion)===s.version, whitelist:d.triggerEvent==='测试账号触发'
    };
    return {sample:s.sample,matched:Object.values(flags).every(Boolean),mismatches:Object.keys(flags).filter(k=>!flags[k])};
  });
}
module.exports={samplesFromFile,reconcile};
