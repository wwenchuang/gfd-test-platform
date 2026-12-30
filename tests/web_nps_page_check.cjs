'use strict';
// No browser, credentials, business records or network required.
const assert = require('node:assert/strict');
const {collect,overviewStats,feedbackStats,scoreStats,checkOverview,checkScores,checkFilter,receipt,checkDistribution,comparePeriods} =
  require('../deploy/web-acceptance/nps-page.cjs');

const home = overviewStats('曝光量 60 推荐 19 · 功能 41 提交量 59 其中关闭 25 '+
  '正常评价 34 推荐 10 · 功能 24 提交率 57.6% 正常评价 ÷（正常评价 + 关闭） APP 推荐 NPS 0');
assert.deepEqual(home, {shown:60,appShown:19,featureShown:41,sent:59,closed:25,
  valid:34,appValid:10,featureValid:24,rate:57.6,nps:0});
const distribution='APP 推荐评分分布 NPS = 好评占比 − 差评占比，范围 −100 到 100 '+
  '好评 9–10 分 6 份 · 42.9% 中评 6–8 分 4 份 · 28.6% 差评 1–5 分 4 份 · 28.6% 功能反馈 Top 5';
const dashboard=receipt();
checkDistribution(dashboard,distribution,{appValid:14,nps:14.3});
assert.equal(dashboard.finish().counts.passed,3);
const inconsistent=receipt();
checkDistribution(inconsistent,distribution.replace('42.9%','40%'),{appValid:15,nps:14});
assert.equal(inconsistent.finish().counts.failed,3);
const periods=receipt();
comparePeriods(periods,'same',[1,2],[1,2]);
comparePeriods(periods,'delayed',[1,2],[2,3]);
assert.deepEqual(periods.finish().counts,{passed:1,failed:0,blocked:1,skipped:0});
assert.equal(periods.finish().checks[1].reason,'exposure_vs_submission_dates');
const cards=feedbackStats('有效反馈 34 好评 9–10 分 14.7% 5 份 中评 6–8 分 44.1% 15 份 差评 1–5 分 41.2% 14 份 NPS -26.5');
const samples = (count,score) => Array.from({length:count},()=>({score}));
const data = [...samples(25,0),...samples(14,1),...samples(15,6),...samples(5,10)];
assert.deepEqual(scoreStats(data),cards);
assert.deepEqual(scoreStats([0,1,5,6,8,9,10].map(score=>({score}))),
  {valid:6,good:2,neutral:2,bad:2,goodPct:33.3,neutralPct:33.3,badPct:33.3,nps:0});
assert.throws(()=>scoreStats([{score:null}]),/page_state/);
assert.throws(()=>scoreStats([{score:11}]),/page_state/);
assert.throws(()=>overviewStats('未授权'),/page_state/);
const good=receipt();
checkOverview(good,'overview',home);
checkScores(good,'feedback',cards,data);
assert.equal(good.finish().status,'passed');
const bad=receipt();
checkOverview(bad,'overview',{...home,appShown:18,rate:99});
checkScores(bad,'feedback',{...cards,nps:0},data);
assert.equal(bad.finish().counts.failed,3);
const empty=receipt();
checkScores(empty,'feedback',scoreStats([]),[]);
assert.equal(empty.finish().status,'partial');
// Expected rows are hand-selected to test score boundaries independently.
const rows=[0,1,5,6,8,9,10].map((score,i)=>({
  score, closed:i===0, recommend:i<3, feature:i>=3,
  survey:i<3?undefined:i<5?'印章':'涂鸦', app:i%2===0, pad:i%2!==0
}));
const unfiltered=scoreStats(rows);
const groups={platform_app:[0,2,4,6],platform_pad:[1,3,5],
  type_recommend:[0,1,2],type_feature:[3,4,5,6],
  feature_stamp:[3,4],feature_doodle:[5,6],
  score_good:[5,6],score_neutral:[3,4],score_bad:[1,2],score_closed:[0]};
for (const [key,indexes] of Object.entries(groups)) {
  const matches=indexes.map(i=>rows[i]);
  const part={total:matches.length,rows:matches.slice(0,2)};
  const summary=key.startsWith('score_')?unfiltered:scoreStats(matches);
  const ok=receipt();
  checkFilter(ok,key,rows,part,summary,unfiltered,2);
  assert.equal(ok.finish().status,'passed',key);
  const invalid=receipt();
  const unrelated=rows.find((_,i)=>!indexes.includes(i));
  checkFilter(invalid,key,rows,{total:part.total+1,rows:[unrelated]},
    {...summary,valid:99},unfiltered,2);
  assert.equal(invalid.finish().counts.failed,3,key);
}
(async()=>{
  for(const url of ['https://prod.invalid/#/npsOverview','https://qa-system3d.wisebeginner3d.com/#/npsOverviewConfig']){
    const result=await collect({url:()=>url},{overviewUrl:url,keyword:'private-sample',userId:'private-id'});
    assert.equal(result.status,'blocked');
    assert.equal(JSON.stringify(result).includes('private'),false);
  }
  console.log('NPS page offline checks passed');
})().catch(error=>{console.error(error);process.exitCode=1});

const {topFeatures,trend}=require('../deploy/web-acceptance/nps-dashboard.cjs');
const item={featureName:'A',platform:'pad',exposureCount:5,validSubmitCount:2,submitRate:40,averageScore:6,topTags:['甲','乙']};
const visible=[['A','Pad','5','2','40%','6','甲、乙']];
const daily=[{day:'2026-12-24',recommend:1,feature:0}];
const logs=[{day:daily[0].day,score:8,recommend:true,feature:false},{day:daily[0].day,score:0}];
for (const ok of [true,false]) {
  const test=receipt();
  topFeatures(test,[{...item,platform:ok?'pad':'app'}],visible);
  trend(test,ok?daily:[{...daily[0],feature:1}],logs);
  assert.equal(test.finish().counts.failed,ok?0:2);
}

// Even if the total is correct, a stale second page, duplicate or wrong score must fail.
{
  const {matchedRows}=require('../deploy/web-acceptance/nps-page.cjs');
  const samples=Array.from({length:22},(_,i)=>({sample:'QA-NPS-1234abcd-'+String(i+1).padStart(2,'0'),
    client:i<8?'phone':'tablet',score:i%10+1,tag:'样本标签',feature:i===1?'recommend':'stamp'}));
  const rows=samples.map((s,i)=>({sample:s.sample,validRow:true,match:true,app:i<8,pad:i>=8,
    score:s.score,recommend:i===1,feature:i!==1,survey:i===1?'APP推荐':'印章',
    level:s.score<6?'差评':s.score<9?'中评':'好评',tag:'样本标签'}));
  assert.equal(matchedRows(samples,rows.slice().reverse()),22);
  assert.equal(matchedRows(samples,rows.slice(0,10)),10);
  assert.equal(matchedRows(samples,rows.concat(rows[20])),21);
  for (const change of [{level:'好评'},{tag:'其他'},{survey:'涂鸦'},{app:true,pad:false},{score:10},{feature:false,recommend:true},{match:false},{sample:undefined}]) {
    assert.equal(matchedRows(samples,rows.map((r,i)=>i===21?{...r,...change}:r)),21);
  }
}
