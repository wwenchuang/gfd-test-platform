const test=require('node:test'), assert=require('node:assert/strict');
const {detect, recover}=require('../deploy/3d-daily/runner/entry_guard.cjs');
const row=(text,x,y)=>({text,x,y});
const badge=[row('恭喜完成新成就！',.5,.28),row('开心收下',.5,.74),row('×',.89,.27),row('我的勋章',.5,.67)];
const camera=[row('允许“智小白 3D”访问相机？',.5,.49),row('不允许',.32,.62),row('允许',.69,.62)];
const home=[row('我的',.9,.95),row('创作',.5,.95)];
test('unique title, close and reward, not reward tap',()=>{
 assert.equal(detect(badge,'android').x,.89);
 assert.equal(detect([...badge,badge[2]],'android').blocked,true);
 assert.equal(detect([badge[2]],'android'),null);
 assert.equal(detect(camera,'android'),null);
 assert.equal(detect([row('允许“其他”访问相机？',.5,.49),...camera.slice(1)],'ios'),null);
 assert.equal(detect(camera,'ios').kind,'camera');
});
function sequence(frames,platform='android',alert=camera[0].text){
 const actions=[];
 const request=async(method,path,body)=>{
   if(method==='POST')actions.push([path,body]);
   return {value:alert};
 };
 const phone={runWdaRequest:request,size:async()=>({width:500,height:1000}),tapPoint:async p=>actions.push(p)};
 return {actions,run:()=>recover({phone,platform,read:async()=>frames.shift(),sleep:async()=>{}})};
}
test('only tap after stable frames and require a readable postcondition',async()=>{
 const s=sequence([badge,badge,home]); await s.run();assert.deepEqual(s.actions,[{x:445,y:270}]);
 for(const unstable of [[badge,home],[badge,badge,badge,badge,badge],[badge,badge,[],[],[]]]){
   const a=sequence(unstable);await assert.rejects(a.run(),/ENTRY_BLOCKED/);assert.ok(a.actions.length<=1);
 }
});
test('camera authorization requires exact native system alert',async()=>{
 const s=sequence([camera,camera,home],'ios');await s.run();
 assert.deepEqual(s.actions,[['/alert/accept',{name:'允许'}]]);
 const bad=sequence([camera,camera,home],'ios','允许“智小白 3D”访问麦克风？');
 await assert.rejects(bad.run(),/ENTRY_BLOCKED/); assert.equal(bad.actions.length,0);
});
test('history filter reads back EP3, never guesses another option',async()=>{
 const {selectHistory}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const header=[row('打印记录',.5,.08),row('筛选',.9,.16),row('打印编号：1',.3,.4)];
 const other=[...header,row('Eplus-123456ABCDEF',.3,.16)];
 const target='EP3-9888E0094F2A';
 const ok=[...header,row(target,.3,.16)];
 const menu=[...header,row(target,.4,.3),row('Eplus-123456ABCDEF',.4,.4)];
 const taps=[];
 const run=frames=>selectHistory({platform:'ios',phone:{size:()=>({width:500,height:1000}),tap:(x,y)=>taps.push([x,y])},read:()=>frames.shift(),sleep:async()=>{}});
 assert.equal(await run([ok]),false);
 assert.equal(await run([other,other,menu,menu,ok]),true);
 assert.deepEqual(taps,[[150,160],[200,300]]);
 for(const invalid of [[],[...menu,menu[3]],[...menu,row('绑定设备',.4,.6)],other]){
  taps.length=0;
  await assert.rejects(run([other,other,invalid,invalid]),/BLOCKED history/);
  assert.equal(taps.length,1);
 }
});
test('D43 waits for Works to settle below the device shortcuts',async()=>{
 const {stableWorks}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const tab=y=>[row('我的设备',.2,.33),row('作品',.23,y)];
 const frames=[tab(.4),tab(.72),tab(.72)];
 await stableWorks(()=>frames.shift(),async()=>{});
 assert.equal(frames.length,0);
 await assert.rejects(stableWorks(()=>[row('作品',.2,.4)],async()=>{}),/BLOCKED layout/);
});
const update=[row('发布新版本啦',.5,.4),row('更新内容',.2,.5),row('下次再说',.3,.61),row('立即更新',.7,.61)];
test('decline optional upgrade once and recheck any subsequent achievement',async()=>{
 const s=sequence([update,update,badge,badge,home]);
 assert.equal(await s.run(),'update+achievement');
 assert.deepEqual(s.actions,[{x:150,y:610},{x:445,y:270}]);
 const mandatory=update.filter(r=>r.text!=='下次再说');
 for(const rows of [mandatory,[...update,...camera],[...update,update[2]]]){
   const blocked=sequence([rows]);
   await assert.rejects(blocked.run(),/BLOCKED update/);
   assert.deepEqual(blocked.actions,[]);
 }
 const loop=sequence([update,update,badge,badge,update]);
 await assert.rejects(loop.run(),/BLOCKED/);assert.equal(loop.actions.length,2);
});
test('a transient clean home after declining an update is not a stable entry',async()=>{
 const s=sequence([update,update,home,home,badge,badge,home]);
 assert.equal(await s.run(),'update+achievement');
 assert.deepEqual(s.actions,[{x:150,y:610},{x:445,y:270}]);
 const ok=sequence([update,update,home,home,home]);
 assert.equal(await ok.run(),'update');
 const rebound=sequence([update,update,home,update,home,home,home,home]);
 await assert.rejects(rebound.run(),/BLOCKED update/);
 assert.equal(rebound.actions.length,1);
});
test('history waits through a blank page and only then selects an exact target',async()=>{
 const {selectHistory}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const header=[row('打印记录',.5,.08),row('筛选',.9,.16),row('打印编号：1',.3,.4)];
 const other=[...header,row('Eplus-44BD8DDEA972~',.39,.16)];
 const ok=[...header,row('EP3-9888E0094F2A',.3,.16)];
 const menu=[...header,row('EP3-9888E0094F2A',.4,.3),row('Eplus-44BD8DDEA972',.4,.4)];
 const frames=[[],[],other,other,menu,menu,ok];
 const taps=[];
 assert.equal(await selectHistory({phone:{size:()=>({width:500,height:1000}),tap:(x,y)=>taps.push([x,y])},
  platform:'ios',read:()=>frames.shift(),sleep:async()=>{}}),true);
 assert.deepEqual(taps,[[195,160],[200,300]]);
});
test('known funnel glyph combined with 筛选 is a header anchor only', async()=>{
 const {selectHistory}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 for (const label of ['子筛选','子 筛选','重置筛选']){
  const frame=[row('打印记录',.5,.08),row(label,.87,.15),row('打印编号：123',.5,.36),row('Eplus-44BD8DDEA972~',.38,.15)];
  const taps=[];
  const run=selectHistory({platform:'android',phone:{size:()=>({width:1000,height:1800}),tapPoint:p=>taps.push(p)},
   read:()=>frame,sleep:async()=>{}});
  await assert.rejects(run,/BLOCKED history/);
  assert.deepEqual(taps,label==='重置筛选'?[]:[{x:380,y:270}]);
 }
});
test('D42 preserves every wait condition and separates input from keyboard candidates',()=>{
 const {scopeSearchWait}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const prompt='仍在创作记录，搜索框显示「搜索创作标题」占位文字，没有已输入的「版」字，恢复显示「UI自动化硬币」记录';
 assert.ok(scopeSearchWait(prompt,'android','D42').startsWith(prompt+'。'));
 assert.match(scopeSearchWait(prompt,'android','D42'),/输入法候选/);
 assert.equal(scopeSearchWait(prompt,'ios','D42'),prompt);
 assert.equal(scopeSearchWait(prompt,'android','D41'),prompt);
 assert.equal(scopeSearchWait('创作记录的搜索框仅有数字9','android','D42'),'创作记录的搜索框仅有数字9');
});
test('scroll only inside two identical history menus and stop on a repeated screen',async()=>{
 const {selectHistory}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const header=[row('打印记录',.5,.08),row('子筛选',.89,.16),row('打印编号：17',.3,.65)];
 const other=[...header,row('Eplus-44BD8DDEA972~',.39,.16)];
 const ok=[...header,row('EP3-9888E0094F2A',.39,.16)];
 const list=[...other,row('Eplus-44BD8DDEA972',.38,.22),row('EPONE-123456789ABC',.35,.28),
   row('EPONEPro-123456789ABC',.3,.34),row('EPONE-123456789ABD',.31,.40)];
 const next=[...list.slice(0,-1),row('EP3-9888E0094F2A',.32,.4)];
 const taps=[],swipes=[];
 const phone={size:()=>({width:500,height:1000}),tapPoint:p=>taps.push(p),swipePoint:(a,b)=>swipes.push([a,b])};
 const run=frames=>selectHistory({phone,platform:'android',sleep:async()=>{},read:()=>frames.shift()||[]});
 assert.equal(await run([other,other,list,list,next,next,ok]),true);
 assert.equal(taps.length,2);assert.equal(swipes.length,1);
 assert.ok(swipes[0][0].y<=400&&swipes[0][1].y>=220&&swipes[0][0].y>swipes[0][1].y);
 taps.length=swipes.length=0;
 await assert.rejects(run([other,other,list,list,list,list]),/BLOCKED history/);
 assert.equal(taps.length,1);assert.equal(swipes.length,1);
 for(const bad of [[...list,row('解绑',.5,.5)],list.slice(3),[...next,next.at(-1)]]){
  swipes.length=taps.length=0;
  await assert.rejects(run([other,other,bad,bad,bad,bad]),/BLOCKED history/);
  assert.equal(swipes.length,0);assert.equal(taps.length,1);
 }
});
test('mixed printer names anchor a scroll only, never a selection by similar ID or alias',async()=>{
 const {selectHistory}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const header=[row('打印记录',.5,.08),row('筛选',.87,.16),row('打印编号：123',.3,.67)];
 const page=[...header,row('Eplus-123456789ABC~',.38,.16)];
 const mixed=[...page,row('EPIus-9070692981CE',.33,.24),row('打印室AD5X-123456789ABD',.37,.3),
   row('打印室AD5M-123456789ABE',.39,.36),row('EP3-9888E0090CF6',.32,.42)];
 const actions=[];
 const phone={size:()=>({width:500,height:1000}),tap:()=>actions.push('tap'),swipePoint:()=>actions.push('scroll')};
 const run=frames=>selectHistory({phone,platform:'ios',sleep:async()=>{},read:()=>frames.shift()||[]});
 await assert.rejects(run([page,page,mixed,mixed,mixed,mixed]),/BLOCKED history/);
 assert.deepEqual(actions,['tap','scroll']);
 actions.length=0;
 const alias=[...mixed.slice(0,-1),row('其他名称-9888E0094F2A',.32,.42)];
 await assert.rejects(run([page,page,alias,alias,alias,alias]),/BLOCKED history/);
 assert.deepEqual(actions,['tap']);
});

test('require an independent comparison user on the intended history page',()=>{
 const {historySample}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const base=[row('打印记录',.5,.08),row('EP3-9888E0094F2A ~',.3,.15),row('子 筛选',.86,.15),
  row('2026-12-21 09:46:15',.2,.2),row('打印编号：1584507286230827008',.47,.36)];
 assert.equal(historySample([...base,row('其他用户',.23,.26)],'本人'),'ready');
 assert.equal(historySample([...base,row('本人',.23,.26)],'本人'),'sample');
 assert.equal(historySample([...base,row('已完成',.83,.26)],'本人'),'unreadable');
 assert.equal(historySample(base.slice(1),'本人'),'unreadable');
});
test('transient OCR failure recaptures, persistent failure or cancellation never taps',async()=>{
  const {freshRead}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  let calls=0;
  const read=freshRead(async()=>{if(++calls===1)throw Error('ocr');return home;});
  assert.equal(await read(),home);
  assert.equal(calls,2);
  const fail=freshRead(async()=>{calls++;throw Error('private path');});
  await assert.rejects(fail(),/^Error: ZXB_ENTRY_BLOCKED capture$/);
  assert.equal(calls,4);
  const abort=new AbortController();
  await assert.rejects(freshRead(async()=>{calls++; abort.abort();return home;},abort.signal)(),/aborted/i);
  assert.equal(calls,5);
});
test('a delayed confirmation frame must be replaced by two fresh matching frames',async()=>{
  let now=0;
  for(const scenario of ['recover','different','slow']){
    let n=0, taps=0;
    const read=async()=>{
      ++n;
      if(n===2 || (n===4 && scenario==='slow'))now+=5000;
      return n>4 || (n===3 && scenario==='different') ? home : badge;
    };
    const run=recover({phone:{size:()=>({width:500,height:1000}),tapPoint:()=>{assert.equal(n,4);taps++;}},
      read,platform:'android',sleep:async()=>{},clock:()=>now,refresh:true});
    if(scenario==='recover')assert.equal(await run,'achievement');
    else await assert.rejects(run,/ZXB_ENTRY_BLOCKED/);
    assert.equal(taps,scenario==='recover'?1:0);
  }
});
test('a slow update read discards the screenshot and rechecks before a single decline',async()=>{
  const {freshRead}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  let n=0,now=0;
  const taps=[];
  const clock=()=>now;
  const read=freshRead(async()=>{
    ++n;
    if(n===2)now+=5700;
    return n<=5?update:home;
  },undefined,clock);
  const result=await recover({phone:{size:()=>({width:500,height:1000}),tapPoint:point=>taps.push({n,...point})},
    read,platform:'android',sleep:async()=>{},clock,refresh:true});
  assert.equal(result,'update');
  assert.equal(taps.length,1);
  assert.equal(taps[0].n,5);
  assert.ok(taps[0].x<240);
  assert.equal(n,8);
});
test('slow iOS history OCR needs a new identical whole screenshot before using its coordinates',async()=>{
  const {historyReader,selectHistory}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  const base=[row('打印记录',.5,.08),row('筛选',.88,.16),row('打印编号：123',.3,.39)];
  const other=[...base,row('Eplus-123456789ABC',.3,.16)];
  const menu=[...other,row('EP3-9888E0094F2A',.3,.24),row('EP7-123456789ABC',.3,.30)];
  const done=[...base,row('EP3-9888E0094F2A',.3,.16)];
  for(const mode of ['same','changed','stale','aborted','unreadable']){
    let now=0, frames=0, reads=0, taps=0;
    const ctl=new AbortController();
    const read=historyReader(async()=>{
      frames++;
      if(mode==='aborted' && frames===4)ctl.abort();
      if(mode==='stale' && frames%2===0)now+=5200;
      return mode==='changed'?String(frames):'full-screen-'+taps;
    },async()=>{
      reads++;
      now+=5000;
      if(mode==='unreadable')throw Error('timeout');
      return [other,menu,done][taps];
    },ctl.signal,()=>now);
    const run=selectHistory({phone:{size:()=>({width:400,height:900}),tap:()=>{taps++;}},
      platform:'ios',signal:ctl.signal,read,sleep:async()=>{},clock:()=>now});
    if(mode==='same'){
      assert.equal(await run,true);
      assert.deepEqual([taps,reads,frames],[2,5,10]);
    }else{
      await assert.rejects(run,mode==='aborted'?/aborted/i:/BLOCKED capture/);
      assert.equal(taps,0);
      assert.equal(reads,2);
    }
  }
});
