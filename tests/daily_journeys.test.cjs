'use strict';
const test=require('node:test'), assert=require('node:assert/strict');
const {dailyPrompt,bindDaily,pageState,selectHistory}=require('../deploy/3d-daily/runner/entry_guard.cjs');
function attach(key,original,values=[]){
  const agent={aiWaitFor:original,aiAssert:original,aiTap:original,aiString:async()=>values.shift()};
  bindDaily(agent,key,async()=>{},async()=>[],{});
  return agent;
}
test('D06 drops sample dimensions without loosening identity or calibrated imports',()=>{
  const tap='模型文件中刚核对的单球文件行，主名保龄球套装2，三轴各22mm且缩略图只有单个带指孔的球';
  const s=dailyPrompt('D06',tap);
  assert.doesNotMatch(s,/22mm/);
  assert.match(s,/保龄球套装2.*单个带指孔/);
  assert.equal(dailyPrompt('D13',tap),tap);
  assert.equal(dailyPrompt('D06',tap+'（另测）'),tap+'（另测）');
  assert.equal(pageState([{text:'无法连接到网络，请稍后重试'}]),'error');
});
test('D59 gives the entire lesson time to end and keeps replay or zero remaining evidence',async()=>{
  const calls=[],agent=attach('D59',async(...args)=>calls.push(args));
  const label='系统播放器中的智小白片尾，左下角已播 0:14，右下角剩余 -0:00 或 0:00，左上角圆形关闭叉号可见';
  const opts={timeoutMs:18000};
  await agent.aiWaitFor(label,opts);
  assert.doesNotMatch(calls[0][0],/0:14/);
  assert.match(calls[0][0],/剩余.*0:00/);
  assert.ok(calls[0][1].timeoutMs>18000);
  assert.equal(opts.timeoutMs,18000);
  await agent.aiWaitFor('返回课程目录',opts);
  assert.equal(calls[1][1].timeoutMs,18000);
});
test('D58 compares live first model across pages and refuses missing or mismatched names',async()=>{
  const recent='最近打印区域有标题为「文字建模」的记录，右侧有「查看全部」，记录以卡片下方名称识别';
  const records='打印记录页当前设备完整显示 EP3-9888E0094F2A，至少一张记录含任务状态、时间和打印编号，无错误提示，列表首条名称与最近打印的「文字建模」一致';
  const back='当前设备卡片显示绿色「在线」和「空闲」，下方同时有耗材颜色、自检校准和更多设置入口，最近打印区域恢复，'+recent;
  for(const values of [['小猫','小猫','小猫'],['小猫','小狗'],['小猫','小猫','小狗'],[''],['未知...']]){
    const calls=[],agent=attach('D58',async p=>calls.push(p),values.slice());
    const run=async()=>{for(const p of [recent,records,back])await agent.aiAssert(p);};
    if(values.join()==='小猫,小猫,小猫'){
      await run();assert.match(calls[1],/9888E0094F2A/);
      assert.doesNotMatch(calls.join(),/文字建模|小猫/);
    }else await assert.rejects(run(),/ZXB_RECENT/);
  }
});
test('D16 retries only the read after a malformed response, never a click or business failure',async()=>{
  let n=0;
  const invalid=async()=>{if(++n===1)throw Error('missing data-json');};
  const p='已返回「上传照片」，空框内仍有「点击上传照片」，下方是「选图建议」，未生成照片';
  await attach('D16',invalid).aiWaitFor(p);assert.equal(n,2);
  n=0;await assert.rejects(attach('D16',invalid).aiTap(p));assert.equal(n,1);
  n=0;await assert.rejects(attach('D16',async()=>{n++;throw Error('waitFor timeout: mismatch');}).aiWaitFor(p));assert.equal(n,1);
});
test('D44 waits out a moving list before tapping the exact history choice',async()=>{
  const row=(text,x,y)=>({text,x,y}),h=[row('打印记录',.5,.09),row('筛选',.84,.15),row('打印编号',.3,.62)];
  const label='EP3-9888E0094F2A',other=row('Eplus-123456789ABC',.4,.15);
  const base=[...h,other],menu=y=>[...base,row(label,.34,y),row('EP3-123456789ABC',.36,.36)];
  const frames=[base,base,menu(.22),menu(.26),menu(.27),menu(.27),[...h,row(label,.4,.15)]];
  const taps=[];
  await selectHistory({phone:{size:()=>({width:500,height:1000}),tapPoint:p=>taps.push(p)},platform:'android',read:async()=>frames.shift()||[],sleep:async()=>{}});
  assert.deepEqual(taps.map(p=>p.y),[150,270]);
});
test('D45 requires visible invite entry on profile before attempting any tap',async()=>{
  let sent=0;
  const agent={aiTap:async()=>sent++,aiWaitFor:async()=>{},aiAssert:async()=>{}};
  const row=text=>({text,x:.4,y:.5});
  let rows=['服务中心','我的设备','打印记录'].map(row);
  bindDaily(agent,'D45',async()=>{},async()=>rows,{});
  await assert.rejects(agent.aiTap('个人页「邀请打印」'),/ZXB_INVITE/);
  assert.equal(sent,0);
  rows.push(row('邀请打印'));
  await agent.aiTap('个人页「邀请打印」');assert.equal(sent,1);
});
const {searchRestored,hiddenByIme,selectedPrinter,verifiedCard}=require('../deploy/3d-daily/runner/entry_guard.cjs');
test('D42 accepts a low restored result only after keyboard dismissal and with row evidence',()=>{
  const row=(text,x,y)=>({text,x,y});
  const base=[row('＜ 创作记录',.2,.09),row('Q 搜索创作标题～',.28,.14),row('Q版硬币',.25,.24),row('自由创作',.25,.27)];
  const keys=['a','b','c','d'].map((t,i)=>row(t,.2+i*.1,.83));
  const full=base.concat([row('UI自动化硬币',.25,.85),row('自由创作',.25,.88)]);
  assert.equal(hiddenByIme(base.concat(keys)),true);
  assert.equal(hiddenByIme(base.concat(keys,row('版',.2,.14))),false);
  assert.equal(searchRestored(full),true);
  assert.equal(searchRestored(full.concat(keys)),false);
  assert.equal(searchRestored(full.slice(0,-1)),false);
});
test('D46 only the complete current row may prove the printer identity',()=>{
  const row=(text,x,y)=>({text,x,y});
  const labels=[row('我的设备',.49,.07),row('添加设备',.5,.94),row('当前设备',.87,.126)];
  const target=row('EP3-9888E0094F2A',.47,.147);
  assert.equal(selectedPrinter([...labels,target]),true);
  for(const other of [row('EP3-9888E00..',.47,.147),row('EP3-9888E0094F2A',.47,.28),row('EP3-9888E0094F2B',.47,.147)])
    assert.equal(selectedPrinter([...labels,other]),false);
  assert.equal(selectedPrinter([...labels,target,target]),false);
  const card=[row('当前设备',.5,.08),row('耗材颜色',.3,.32),row('更多设置',.73,.32),row('EP3-9888E00..',.31,.14)];
  assert.equal(verifiedCard(card).text,'EP3-9888E00..');
  assert.equal(verifiedCard([...card,row('取消打印',.5,.79)]),null);
});
test('approved EP3 screens require an online marker, idle text and all three controls',()=>{
 const original='当前设备卡片显示绿色「在线」和「空闲」，下方同时有耗材颜色、自检校准和更多设置入口';
 assert.match(dailyPrompt('D46',original),/绿色状态点及「空闲」.*没有离线或工作中.*耗材颜色、自检校准和更多设置/);
 assert.equal(dailyPrompt('D44',original),original);
});
