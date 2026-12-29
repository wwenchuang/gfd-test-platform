'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {tapLessonControl}=require('../deploy/3d-daily/runner/lesson_motion.cjs');
function fixture(frames,{focused=true,signal}={}){
  let time=0;
  const calls=[],reports=[];
  const run=()=>tapLessonControl({
    signal,clock:()=>time,
    capture:async()=>{
      const [ms,kind]=frames.shift();
      time+=ms;
      return {shot:kind,control:kind==='倍速'?{x:33,y:44}:null,video:kind==='隐藏'?{x:11,y:22}:null};
    },
    tap:async p=>calls.push(p),
    foreground:async()=>focused,
    onResult:async(...data)=>reports.push(data),
    settle:async()=>{time+=190}
  });
  return {run,calls,reports};
}
const slow=()=>[[1690,'未知'],[2187,'隐藏'],[1924,'隐藏'],[1568,'隐藏']];
test('D29 最后一帧才唤出控件仍要重新取图验证并点击',async()=>{
  const {run,calls,reports}=fixture([...slow(),[1160,'倍速']]);
  await run();
  assert.deepEqual(calls,[{x:11,y:22},{x:33,y:44}]);
  assert.equal(reports.length,1);
  assert.equal(reports[0][0],'倍速');
  assert.equal(reports[0][1],'隐藏');
});
test('D29 唤出后仍不清晰、超时或已离开时不盲点、不重复唤出',async()=>{
  for(const last of ['隐藏','未知','倍速']){
    const {run,calls}=fixture([...slow(),[2000,last],[2000,last]]);
    await assert.rejects(run,/未点击目标播放器控件/);
    assert.deepEqual(calls,[{x:11,y:22}]);
  }
  const lost=fixture([[300,'倍速']],{focused:false});
  await assert.rejects(lost.run,/前台/);
  assert.deepEqual(lost.calls,[]);
});
test('D29 控件已可见时直接点一次，已取消时无动作',async()=>{
  const ok=fixture([[1700,'倍速']]);
  await ok.run();
  assert.deepEqual(ok.calls,[{x:33,y:44}]);
  const stop=fixture([],{signal:AbortSignal.abort()});
  await assert.rejects(stop.run,{name:'AbortError'});
  assert.deepEqual(stop.calls,[]);
});
test('D29 前台复查耗时计入有效期，检查期间取消立即停止',async()=>{
  for(const cancel of [false,true]){
    let time=0,taps=0,reads=0;
    const stop=new AbortController();
    const options={
      signal:stop.signal,clock:()=>time,
      capture:async()=>{reads++;time+=1650;return {control:{x:10,y:12},shot:'过期控件'};},
      foreground:async()=>{time+=250;if(cancel)stop.abort();return true;},
      tap:async()=>{taps++}
    };
    await assert.rejects(tapLessonControl(options),cancel?{name:'AbortError'}:/未点击目标播放器控件/);
    assert.equal(taps,0);
    assert.equal(reads,cancel?1:4);
  }
});
