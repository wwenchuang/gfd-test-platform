const test=require('node:test'), assert=require('node:assert/strict');
const {dailyPrompt, pageState, detect, selectHistory, recover} = require('../deploy/3d-daily/runner/entry_guard.cjs');
const bar='首页设备栏完整显示 EP3-9888E0094F2A、顶部放大镜及扫一扫图标，「发现新模型」与「立即查看」提示已收起';
const version='智小白3D设置页同时有个人资料、账户安全和「版本」，版本一行右侧的完整版本号是 2.0.8，不得把清理缓存空间的数值当版本号';
const rows=(...t)=>t.map(text=>({text}));
test('only unrelated navigation can drop identity',()=>{
  const s=dailyPrompt('D01',bar);
  assert.doesNotMatch(s,/EP3/);
  assert.match(s,/放大镜及扫一扫/);
  assert.equal(dailyPrompt('D54',bar),bar);
  assert.equal(dailyPrompt('D01',bar+'核对编号'),bar+'核对编号');
  assert.match(dailyPrompt('D02','首页快捷区有 AI 建模、印章和益智拼图，顶部显示 EP3-9888E0094F2A，个人页已收起'),/益智拼图，个人页已收起/);
});
test('settings uses exact installed version and retains anti-confusion assertion',()=>{
  for(const key of ['D53','D63','D64','D65']){
    assert.equal(dailyPrompt(key,version,'2.0.10'),version.replace('2.0.8','2.0.10'));
    assert.throws(()=>dailyPrompt(key,version,''),/version/);
  }
  assert.equal(dailyPrompt('D41',version,'2.1.0'),version);
});
test('read failures and content mismatch stay distinct',()=>{
  assert.equal(pageState(rows('数据加载失败，请刷新重试～','刷新')),'error');
  assert.equal(pageState(rows('加载中...')),'loading');
  assert.equal(pageState(rows('套娃','57.8g')),'content');
  assert.equal(pageState([]),'unknown');
});
test('no camera approval in extended scope and no low power button tap',async()=>{
  for(const frame of [[{text:'允许智小白3D访问相机？',y:.3},{text:'不允许',x:.25,y:.6},{text:'允许',x:.75,y:.6}],rows('电池电量不足','低电量模式','关闭')]){
    let read=0;
    await assert.rejects(recover({platform:'ios',phone:{},read:async()=>{read++;return frame},allowCamera:false}),/BLOCKED (camera|battery)/);
    assert.equal(read,1);
  }
});
test('a separate V glyph may decorate the history menu, never the actual device id',async()=>{
  const header=[{text:'打印记录',x:.5,y:.09},{text:'筛选',x:.9,y:.16},{text:'打印编号：1',x:.2,y:.4}];
  const active=[...header,{text:'EPONEPro-123456789123 v',x:.45,y:.16}];
  const target='EP3-9888E0094F2A';
  const menu=[...header,{text:target,x:.5,y:.3},{text:'EPONEPro-123456789123',x:.5,y:.4}];
  const frames=[active,active,menu,menu,[...header,{text:target,x:.45,y:.16}]];
  const taps=[];
  await selectHistory({platform:'ios',read:async()=>frames.shift()||[],sleep:async()=>{},phone:{size:()=>({width:400,height:900}),tap:(...args)=>taps.push(args)}});
  assert.deepEqual(taps,[[180,144],[200,270]]);
});
test('only aligned version value counts, never MB or a value on another row',()=>{
  const {versionRow}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  const label={text:'版本',x:.1,y:.91}, value={text:'2.1.0>',x:.8,y:.91};
  assert.equal(versionRow([label,value]),'2.1.0');
  for(const list of [[label,{...value,text:'2.1 MB'}],[label,{...value,y:.86}],[label,value,value]])
    assert.equal(versionRow(list),null);
});
test('protected startup before wait or tap and unchanged underlying assertion',async()=>{
  const {bindDaily}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  const calls=[];
  const agent={aiWaitFor:async p=>calls.push(p),aiTap:async p=>calls.push(p),aiAssert:async p=>{calls.push(p);throw Error('wrong page')}};
  bindDaily(agent,'D04',async()=>calls.push('check'),async()=>[],{});
  await agent.aiWaitFor(bar);await agent.aiTap('入口');
  await assert.rejects(agent.aiAssert('必须有结果'),/wrong page/);
  assert.deepEqual(calls,['check',dailyPrompt('D04',bar),'check','入口','必须有结果']);
});
test('D41 both approved snapshots verify the favorite journey without material settings',()=>{
  for(const [wait,assertion] of [
    ['可爱套娃模型文件区域显示套娃.stl','可爱套娃详情的收藏星标为橙色实心，套娃.stl 文件的尺寸为47mm、47mm、77mm，预计用料63g'],
    ['可爱套娃详情的打印分盘区域可见名为「套娃」的分盘，能看到预计用料和三轴尺寸','可爱套娃详情的收藏星标为橙色实心，打印分盘共1个，分盘显示名为「套娃」，同一分盘尺寸依次为47mm、47mm、77mm，预计用料57.8g']
  ]){
    const detail=dailyPrompt('D41',wait), check=dailyPrompt('D41',assertion);
    assert.match(detail,/可爱套娃详情的打印分盘/);
    assert.match(check,/可爱套娃.*收藏星标.*已收藏.*分盘.*套娃/);
    assert.doesNotMatch(detail+check,/尺寸|用料|mm|[0-9]|\.stl/);
    assert.equal(dailyPrompt('D41',assertion+'核对'),assertion+'核对');
    assert.equal(dailyPrompt('D44',wait),wait);
  }
});
test('entry recognition retries at lower resolution only on capture failure',async()=>{
  const {entryRead}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  const formats=[];
  const capture=async()=> 'data:image/png;base64,Zm9v';
  const resize=async()=> 'data:image/png;base64,YmFy';
  const read=entryRead(capture,async shot=>{
    formats.push(shot.split(',')[1]);
    if(formats.length===1)throw Error('OCR timeout');
    return rows('首页','我的');
  },undefined,resize);
  assert.deepEqual(await read(),rows('首页','我的'));
  assert.deepEqual(formats,['Zm9v','YmFy']);
  await assert.rejects(entryRead(capture,async()=>[],undefined,resize),/BLOCKED capture/);
});
test('D42 checks search field and restored card above keyboard, ignores candidate strip',async()=>{
  const {searchRestored,verifySearchClear}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  const row=(text,x,y)=>({text,x,y});
  const base=[row('＜ 创作记录',.19,.09),row('Q 搜索创作标题～',.27,.14),row('UI自动化硬币',.22,.65),row('目版',.11,.68),row('w',.16,.76),row('e',.26,.76),row('u',.66,.76)];
  assert.equal(searchRestored(base),true);
  for(const bad of [[...base,row('版',.27,.14)],[...base,row('9',.3,.14)],base.slice(1),base.filter(r=>r.y!==.65),[...base,row('未找到相关创作记录',.5,.35)],[...base.slice(0,2),row('UI自动化硬币',.3,.79)],[...base,row('数据加载失败',.5,.55)]]){
    assert.equal(searchRestored(bad),false);
    const seq=[base,bad];
    assert.equal(await verifySearchClear(async()=>seq.shift(),undefined,async()=>{}),false);
  }
  assert.equal(await verifySearchClear(async()=>base,undefined,async()=>{}),true);
});
test('D44 recognizes the observed funnel glyph only at the filter anchor',async()=>{
  const row=(text,x,y)=>({text,x,y});
  const header=[row('打印记录',.49,.084),row('了 筛选',.867,.151),row('打印编号：123',.3,.6)];
  const other=[...header,row('EPONEPro-123456789ABC~',.43,.15)];
  const list=[...other,row('EPlus-123456789ABC',.321,.242),row('测试AD5X-123456789ABD',.379,.303),row('测试AD5M-123456789ABE',.383,.363)];
  for(const [label,n] of [['了 筛选',1],['全部筛选',0],['筛选条件',0]]){
    const menu=list.map(r=>r===header[1]?{...r,text:label}:r);
    const frames=[other,other,menu,menu,menu,menu];
    const actions=[];
    await assert.rejects(selectHistory({platform:'android',read:async()=>frames.shift()||[],sleep:async()=>{},
      phone:{size:()=>({width:500,height:1000}),tapPoint:()=>actions.push('open'),swipePoint:()=>actions.push('scroll')}}),/BLOCKED history/);
    assert.deepEqual(actions,n?['open','scroll']:['open']);
  }
});
test('D04 carousel and Android launch can leave home outside aiTap',async()=>{
  const {bindDaily}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  for(const external of [true,false]){
    const gates=[],taps=[];
    const agent={aiWaitFor:async()=>{},aiAssert:async()=>{},aiTap:async text=>taps.push(text)};
    bindDaily(agent,'D04',async(signal,first)=>gates.push(first),async()=>[],{ZXB_BATTERY:'87'});
    await agent.aiWaitFor(bar);
    if(!external)await agent.aiTap('首页中部轮播「认识你的AI宠物」横幅上的「去认识小智」按钮');
    await agent.aiWaitFor('已进入小智装扮页，底部显示主体、头饰、身饰三项，主体下方有头部和身体');
    await agent.aiAssert('装扮页面主体分类下可见头部、身体选项及至少一项装扮。');
    await agent.aiTap('主体下的「身体」分类标签');
    assert.deepEqual(gates,external?[true]:[true,false]);
    assert.equal(taps.at(-1),'主体下的「身体」分类标签');
  }
});

test('entry failure records only the failed phase and timing, never the image or command',async()=>{
  const {historyReader}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  for(const reason of ['capture','ocr','empty','changed','slow']){
    let ms=0, seq=0;
    const events=[];
    const read=historyReader(async()=>{
      if(reason==='capture')throw Error('secret phone id');
      if(reason==='slow')ms+=5100;
      return reason==='changed'?'private'+(++seq):'private';
    },async()=>{
      if(reason==='ocr')throw Error('private path');
      if(reason==='empty')return [];
      ms+=5200;
      return rows('首页');
    },undefined,()=>ms,event=>events.push(event));
    await assert.rejects(read(),/BLOCKED capture/);
    assert.equal(events.length,2);
    assert.deepEqual(events.map(ev=>ev.reason),[reason,reason]);
    assert.deepEqual(events.map(ev=>ev.attempt),[1,2]);
    assert.ok(events.every(ev=>Number.isFinite(ev.ms)));
    assert.doesNotMatch(JSON.stringify(events),/private|secret/);
  }
});

test('D29 may reacquire a slow frame once, never after leaving the player or expiring the pair',async()=>{
  const {freshMovieFrame}=require('../deploy/3d-daily/runner/lesson_motion.cjs');
  for(const mode of ['fresh','slow','slowTwice','changed','expired','left','aborted']){
    let clock=100, reads=0, focuses=0;
    const ctl=new AbortController();
    const probe=async()=>{
      focuses++;
      return mode==='left'&&focuses>1?'other':'mCurrentFocus=Window{a u0 com.kfb.model/.Player}';
    };
    const grab=async()=>{
      const start=clock;
      reads++;
      clock+=mode==='expired'?8001:mode==='slowTwice'||(reads===1&&mode!=='fresh')?2300:110;
      if(mode==='aborted')ctl.abort();
      return {point:mode==='changed'?null:{x:10,y:25},start};
    };
    const task=freshMovieFrame(0,probe,grab,ctl.signal,()=>clock);
    if(['fresh','slow'].includes(mode)){
      assert.ok((await task).point);
    }else await assert.rejects(task,/画面|前台|abort/i);
    assert.equal(reads,['slow','slowTwice'].includes(mode)?2:1);
    assert.equal(focuses,mode==='left'?2:reads);
  }
});

test('settings tap refuses iOS notification, stale frame and app switch without replaying a tap',async()=>{
  const {guardSettingsTap}=require('../deploy/3d-daily/runner/entry_guard.cjs');
  for(const mode of ['banner','slow','other','unreadable','clear','tapError']){
    const sent=[];
    let time=0;
    const phone={
      tapPoint:async p=>{sent.push(p);if(mode==='tapError')throw Error('driver');},
      screenshotBase64:async()=>'frame'
    };
    guardSettingsTap(phone,async shot=>{
      assert.equal(shot,'frame');
      if(mode==='slow')time+=5000;
      if(mode==='unreadable')throw Error('bad image');
      return mode==='banner';
    },async()=>mode==='other'?'other.bundle':'com.kfb.3d',()=>time);
    const point={x:350,y:72};
    const action=phone.tapPoint(point);
    if(mode==='clear')await action;
    else await assert.rejects(action,mode==='tapError'?/driver/:/ZXB_IOS/);
    assert.deepEqual(sent,['clear','tapError'].includes(mode)?[point]:[]);
  }
});
