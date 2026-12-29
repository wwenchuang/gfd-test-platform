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

test('D29 fast screen accepts only a complete native portrait RGBA frame on the approved phone',async()=>{
 const {screenPixels,lessonCapture}=require('../deploy/3d-daily/runner/lesson_motion.cjs');
 const bytes=1200*2640*4;
 const raw=Buffer.alloc(16+bytes);
 raw.writeUInt32LE(1200,0);raw.writeUInt32LE(2640,4);raw.writeUInt32LE(1,8);
 assert.equal(screenPixels(raw).length,bytes);
 assert.equal(screenPixels(raw.subarray(0,12+bytes)).length,bytes);
 for(const [offset,value] of [[0,1199],[4,1200],[8,3]]){
   const bad=Buffer.from(raw);bad.writeUInt32LE(value,offset);
   assert.equal(screenPixels(bad),null);
 }
 assert.equal(screenPixels(raw.subarray(0,-1)),null);
 let native=0,fallback=0;
 const slow=async()=>{fallback++;return 'original'};
 const capture=async()=>{native++;return {stdout:raw}};
 const sharp=()=>({png:()=>({toBuffer:async()=>Buffer.from('frame')})});
 const env={ANDROID_SERIAL:'UQG0220513008845',ZXB_ENTRY_CASE:'D29',ZXB_DAILY_GUARD:'1'};
 for(const change of [{ANDROID_SERIAL:'other'},{ZXB_ENTRY_CASE:'D59'},{ZXB_DAILY_GUARD:'0'}])
   assert.equal(await lessonCapture(sharp,slow,{...env,...change},capture),'original');
 assert.equal(native,0);
 assert.match(await lessonCapture(sharp,slow,env,capture),/^data:image\/png;base64,/);
 assert.equal(native,1);
 assert.equal(await lessonCapture(sharp,slow,env,async()=>({stdout:Buffer.alloc(0)})),'original');
 assert.equal(fallback,4);
});

test('D14 only acknowledges the verified empty import crash once while WeChat stays foreground',async()=>{
 const {confirmImportError}=require('../deploy/3d-daily/runner/entry_guard.cjs');
 const r=(text,y)=>({text,x:.5,y});
 const empty=[r('导入微信文件',.08),r('导入模型',.617),r('暂无内容，点击按钮上传吧',.653),r('选择文件',.922)];
 const before=[...empty,r('提示',.445),r('小程序意外退出，请稍候重试',.492),r('确定',.573)];
 async function check(frames,bundle='com.tencent.xin'){
  let taps=0;
  const active=async()=>bundle,read=async()=>frames.shift(),tap=async()=>taps++;
  const result=await confirmImportError({read,active,tap,sleep:async()=>{}});
  return [result,taps];
 }
 assert.deepEqual(await check([before,before,empty]),['acknowledged',1]);
 assert.deepEqual(await check([before,before,before]),['blocked',1]);
 assert.deepEqual(await check([before,before,empty],'com.kfb.3d'),['blocked',0]);
 assert.deepEqual(await check([before,[...before,r('取消',.57)]]),['blocked',0]);
 assert.deepEqual(await check([empty]),['absent',0]);
 assert.deepEqual(await check([[...before,r('发送',.4)]]),['blocked',0]);
 assert.deepEqual(await check([before,before.slice(0,-1)]),['blocked',0]);
});
test('D62 compares the first recommendation with the main title, not a plate filename',async()=>{
  const card='当前设备的「今天想打印点什么」下方第一张卡片有清晰的模型封面和模型名，下面还有最近打印区域';
  const ready='详情页顶部大图下方有主模型标题，中部「模型文件」卡片已显示文件名、材料和三轴尺寸';
  const detail='只核对详情页顶部大图下的主模型。标题清晰，中部「模型文件」卡片中的文件名包含有效扩展名，预计打印用时、材料克数和按 X、Y、Z 标出的三项毫米尺寸均大于零';
  for(const pair of [['多样花盆系列','多样花盆系列'],['花盆','花盆二'],['花盆','NONE'],['多样…','多样…']]){
    const calls=[],agent=attach('D62',async p=>calls.push(p),pair.slice());
    const check=async()=>{await agent.aiAssert(card);await agent.aiWaitFor(ready);await agent.aiAssert(detail);};
    if(pair[0]==='多样花盆系列'){
      await check();
      assert.match(calls[1],/打印分盘/);assert.match(calls[2],/缩略图.*名称/);
      assert.doesNotMatch(calls.join(),/扩展名|三轴|材料克数|多样花盆系列/);
    }else await assert.rejects(check(),/ZXB_RECOMMEND/);
  }
  await assert.rejects(attach('D62',async()=>{},['花盆']).aiAssert(detail),/ZXB_RECOMMEND order/);
  assert.equal(dailyPrompt('D13',detail),detail);
  assert.equal(dailyPrompt('D62',detail+'另测'),detail+'另测');
});
test('D07 distinguishes the editable conversation from the IME suggestion strip',()=>{
  const prompt='当前为可编辑的空白创作会话，输入区域没有预填文字、用户消息或已生成模型，未提示付费或余额不足';
  const rewritten=dailyPrompt('D07',prompt);
  assert.match(rewritten,/输入法.*剪贴板/);
  assert.match(rewritten,/预填文字、用户消息或已生成模型，未提示付费或余额不足/);
  assert.equal(dailyPrompt('D07',prompt+'?'),prompt+'?');
  assert.equal(dailyPrompt('D08',prompt),prompt);
});
test('D07 rechecks a malformed answer once, never resends or repeats a business failure',async()=>{
  const reply='本次硬币助手回复显示主体、细节、用途三个标签，正下方有一个可继续生成的长按钮。出现购买、额度不足或扣费提示时停止';
  const malformed='XML parse error: Missing required field: data-json';
  for (const [key,op,text,message,n] of [
    ['D07','aiWaitFor',reply,malformed,2],['D07','aiTap',reply,malformed,1],
    ['D07','aiWaitFor',reply,'余额不足',1],['D07','aiWaitFor',reply+'!',malformed,1],
    ['D16','aiWaitFor',reply,malformed,1]]){
    let calls=0;
    const a=attach(key,async()=>{calls++;throw Error(message);});
    await assert.rejects(a[op](text,{timeoutMs:240000}),e=>e.message===message);
    assert.equal(calls,n);
  }
});
test('D44 accepts a joined disclosure arrow only on the exact selected label',()=>{
  const {historySample}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  const state=(text,y=.15)=>historySample([{text,x:.3,y},{text:'打印记录',x:.47,y:.075},
    {text:'筛选',x:.8,y:.15},{text:'2026-12-27 13:30:59',x:.2,y:.3},
    {text:'打印编号：1584507286230827008',x:.4,y:.465},{text:'其他用户',x:.2,y:.36}],'本人');
  const id='EP3-9888E0094F2A';
  assert.equal(state(id+'v'),'ready');
  for(const label of [id+'V',id+'vv',id+'9',id.slice(0,-1)+'v','其他名称-9888E0094F2Av'])
    assert.equal(state(label),'unreadable');
  assert.equal(state(id+'v',.29),'unreadable');
});

test('D62 requires online idle and the visible sections on return without a negative list',async()=>{
  const ios='已返回当前设备，显示设备名下有表示在线的绿色状态点及「空闲」，没有离线或工作中标志、耗材颜色、更多设置和最近打印，今天想打印点什么区域的第一张卡片有模型名与封面';
  const android='已返回当前设备，显示在线、空闲、耗材颜色、更多设置和最近打印，今天想打印点什么区域的第一张卡片有模型名与封面';
  for(const prompt of [ios,android]){
    const calls=[],agent=attach('D62',async p=>calls.push(p));
    await agent.aiWaitFor(prompt);await agent.aiAssert(prompt);
    assert.match(calls[0],/^已返回当前设备.*绿色.*空闲。.*可见.*耗材颜色.*更多设置.*最近打印.*第一张卡片.*模型名.*封面/);
    assert.match(calls[0],/离线.*工作中.*不通过/);
    assert.equal(calls[1],calls[0]);
    assert.equal(dailyPrompt('D62',prompt+'其他'),prompt+'其他');
    assert.equal(dailyPrompt('D47',prompt),prompt);
  }
});

test('iOS D14 only retries a confirmed WeChat exit before selection, once, from the original sheet',async()=>{
  const {waitForImport}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  const wx='com.tencent.xin', home='com.apple.springboard',app='com.kfb.3d';
  const r=(text,x,y)=>({text,x,y});
  const desktop=[r('Q搜索',.5,.83),...[.15,.38,.61,.84].map(x=>r('图标',x,.29))];
  const sheet=[r('模型导入',.5,.32),r('微信导入',.38,.65),r('本地导入',.76,.65)];
  const timeout='waitFor timeout: 未进入小程序';
  async function trace({apps=[wx,home,home,app,app],frames=[desktop,desktop,sheet,sheet],
                        errors=[timeout],abort=false,clock=()=>0}={}){
    const actions=[],control=new AbortController();
    const result=await waitForImport({active:async()=>apps.shift(),read:async()=>frames.shift(),
      launch:async id=>actions.push(id),tap:async p=>actions.push(p.text),signal:control.signal,clock,
      sleep:async()=>{},record:async()=>actions.push('record'),check:async()=>{
        actions.push('check');
        if(abort)control.abort();
        if(errors.length)throw Error(errors.shift());
        return true;
      }}).catch(e=>e.message);
    return [result,actions];
  }
  const retry=['check','com.kfb.3d','微信导入','record','check'];
  assert.deepEqual(await trace(),[true,retry]);
  assert.deepEqual(await trace({errors:[timeout,timeout]}),[timeout,retry]);
  assert.deepEqual(await trace({errors:[]}),[true,['check']]);
  assert.deepEqual(await trace({errors:['network timeout']}),['network timeout',['check']]);
  for(const apps of [[app,home,home],[wx,app],[wx,home,wx]]){
    assert.deepEqual(await trace({apps}),[timeout,['check']]);
  }
  for(const label of ['打开','取消','允许','系统授权','确定','文件传输助手']){
    assert.deepEqual(await trace({frames:[desktop,[...desktop,r(label,.5,.56)]]}),[timeout,['check']]);
  }
  const noTap=['check',app];
  let time=0;
  assert.deepEqual((await trace({clock:()=>time+=3100}))[1],noTap);
  for(const bad of [[],[...sheet,r('确认导入',.5,.73)],[...sheet,sheet[1]],
                    [sheet[0],sheet[2],r('微信导入',.23,.65)]]){
    assert.deepEqual((await trace({frames:[desktop,desktop,sheet,bad]}))[1],noTap);
  }
  assert.deepEqual((await trace({apps:[wx,home,home,app,wx]}))[1],noTap);
  assert.deepEqual((await trace({abort:true}))[1],['check']);
});
