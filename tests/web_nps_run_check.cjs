'use strict';
// Exercises policy and business results without connecting to a QA system.
const assert = require('node:assert/strict');
const {run,classify,monitor}=require('../deploy/web-acceptance/nps.cjs');
const api='https://qa-print.wisebeginner3d.com/app/print3d/manage/v1/nps/';
const site='https://qa-system3d.wisebeginner3d.com';
for(const [key,method] of Object.entries({'overview':'POST','feedback/summary':'POST',
  'feedback/page':'POST','rule/list':'GET','feedback/info':'GET'})) {
  assert.equal(classify(api+key,method),key);
  assert.equal(classify(api+key,'OPTIONS'),'preflight');
  assert.equal(classify(api+key,method==='POST'?'GET':'POST'),null);
}
assert.equal(classify(api+'feedback/info?sn=42','GET'),'feedback/info');
assert.equal(classify(site+'/static/js/app.js?v=3','GET'),'asset');
assert.equal(classify(site+'/favicon_logo.png','GET'),'asset');
assert.equal(classify(site+'/favicon_logo.png','POST'),null);
for(const url of [site+'/favicon_logo.png?x=1',site+'/favicon.png',site+'/static/script.html',site+'/app/config',site+'/#/npsOverview',
  api+'feedback/export',api+'rule/update',api+'rule/list/',api+'rule%2Flist',
  api.replace('qa-print.','print.')+'overview',api.replace('qa-print','user@qa-print')+'overview',
  api.replace('qa-print','qa-print.attacker')+'feedback/info',api+'other/../overview']) {
  for(const method of ['GET','POST','PATCH','DELETE','OPTIONS']) assert.equal(classify(url,method),null);
}
const secret='private-test-value';
function sample() {
  const m=monitor();
  const good=(key,data)=>m.record(key,true,{code:0,data});
  good('overview',{exposureCount:12,recommendExposureCount:8,featureExposureCount:4,
    submitCount:2,closeCount:1,validSubmitCount:1,recommendValidCount:0,featureValidCount:1});
  good('rule/list',Array.from({length:11},(_,i)=>({sn:i,config:secret})));
  good('feedback/summary',{validCount:1,positiveCount:1,neutralCount:0,negativeCount:0});
  good('feedback/page',{current:1,size:10,total:2,pages:1,
    records:[{sn:1,score:0},{sn:secret,score:10,userSn:secret,content:secret}]});
  good('feedback/info',{sn:secret,score:10,userSn:secret});
  return m;
}
const cards={checks:[{key:'overview_totals',actual:[12,2,1],expected:[12,2,1]}]};
const m=sample();
assert.equal(m.report(cards,0).status,'passed');
assert.equal(m.report(cards,1).status,'blocked');
m.record('feedback/info',true,{code:0,data:{sn:secret,score:9}});
assert.equal(m.report(cards,0).checks.find(c=>c.key==='detail_record_score').status,'failed');
m.record('overview',true,{code:401,data:{message:secret}});
m.record('feedback/page',false,{code:0});
m.record('feedback/summary',true,{code:0,data:{}});
const failed=m.report(cards,0);
assert.equal(failed.counts.failed,4);
assert.equal(JSON.stringify(failed).includes(secret),false);
assert.equal(monitor().report({checks:[]},0).counts.blocked,5);
(async()=>{
  const unexpected=await run({url:()=>site+'/#/other'});
  assert.equal(unexpected.status,'blocked');
  console.log('NPS local run offline checks passed');
})().catch(e=>{console.error(e);process.exitCode=1});
