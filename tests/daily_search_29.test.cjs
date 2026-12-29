'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {bindDaily}=require('../deploy/3d-daily/runner/entry_guard.cjs');
const start='创作记录页面，搜索框为空，列表有「UI自动化硬币」记录';
const hit='搜索框仅有单字「版」，结果至少一条「Q版硬币」，所有可见结果标题都含「版」，不含「UI自动化硬币」';
const clear='仍在创作记录，搜索框显示「搜索创作标题」占位文字，没有已输入的「版」字，恢复显示「UI自动化硬币」记录';
const after='仍在创作记录，键盘已收起，搜索框已清空，灰色占位文字以「搜索创作标题」开头，末尾可有波浪号，列表恢复显示不含「版」字的「UI自动化硬币」记录，未找到相关创作记录提示已消失';
const back='重新进入创作记录，搜索框已清空，灰色占位文字以「搜索创作标题」开头，末尾可有波浪号，按今天或月份分组显示UI自动化硬币';
const row=(text,y)=>({text,y,x:.22});
const list=(...names)=>[row('＜ 创作记录',.09),row('Q 搜索创作标题～',.14),
  ...names.flatMap((n,i)=>[row(n,.24+i*.1),row('自由创作',.27+i*.1)])];
const base=list('硬币','Q版小猫'),hits=list('Q版小猫');
hits[1].text='Q版';
function bind(...frames){
  const seen=[];
  const save=async p=>seen.push(p);
  const agent={aiWaitFor:save,aiTap:save,aiAssert:save};
  bindDaily(agent,'D42',async()=>{},async()=>frames.shift(),{});
  return {agent,seen};
}
test('D42 anchors both clear operations and reopen to a visible pre-search control',async()=>{
  const {agent,seen}=bind(base,hits,[...base,row('版',.72)],base,base);
  await agent.aiWaitFor(start);
  await agent.aiAssert(hit);
  await agent.aiWaitFor(clear);
  const zero='创作记录的搜索框仅有数字9，内容区明确显示「未找到相关创作记录」和空盒子，没有原列表或网络错误';
  await agent.aiAssert(zero);
  await agent.aiAssert(after);
  await agent.aiAssert(back);
  assert.equal(seen[3],zero);
  assert.match(seen[1],/所有可见结果标题都含/);
  assert.doesNotMatch(seen.join(),/硬币|小猫/);
  assert.equal(seen.length,6);
});
test('D42 rejects weak samples, changed results and suggestions outside the application',async()=>{
  await assert.rejects(bind(hits).agent.aiWaitFor(start),/not_clear/);
  await assert.rejects(bind(list('硬币')).agent.aiWaitFor(start),/sample/);
  for(const [prompt,frame] of [[hit,base],[hit,list('Q版鱼')],[clear,hits],[after,list('新名字')],[back,list('新名字')]]){
    const {agent}=bind(base,frame);
    await agent.aiWaitFor(start);
    await assert.rejects(agent.aiAssert(prompt),/ZXB_SEARCH/);
  }
});
test('D42 accepts a magnifier split from the exact placeholder, never extra search text',async()=>{
  // The same empty field is one OCR box in JPEG and two boxes in iPhone PNG.
  const icon={x:.1038,y:.1388,text:'Q'},placeholder={x:.2956,y:.1367,text:'搜索创作标题～'};
  const split=[base[0],placeholder,icon,...base.slice(2)];
  const iosClear='搜索框已清空，灰色占位文字以「搜索创作标题」开头，末尾可有波浪号，列表恢复显示UI自动化硬币';
  const {agent}=bind(split,hits,split,split,split);
  await agent.aiWaitFor(start);
  await agent.aiAssert(hit);
  await agent.aiWaitFor(iosClear);
  await agent.aiAssert(after);
  await agent.aiAssert(back);
  for(const pair of [[{...icon,text:'版'},placeholder],[{...icon,x:.51},placeholder],
    [{...icon,y:.16},placeholder],[icon,{...placeholder,text:'搜索创作标题～9'}],
    [icon,{...placeholder,text:'版'}],[icon,placeholder,row('9',.136)]]){
    const altered=[base[0],...pair,...base.slice(2)];
    await assert.rejects(bind(altered).agent.aiWaitFor(start),/not_clear/);
  }
});

test('D42 unfiltered views accept mixed names while OCR still proves the original negative returned',async()=>{
  const androidBack='创作记录页顶部搜索框为空，显示「搜索创作标题」，下方按月份或今天分组展示创作记录，包含「UI自动化硬币」';
  for(const prompt of [clear,after,back,androidBack]){
    const {agent,seen}=bind(base,hits,base,list('别的记录','Q版小猫'));
    await agent.aiWaitFor(start);
    await agent.aiAssert(hit);
    await agent.aiAssert(prompt);
    assert.match(seen[2],/至少一条.*标题.*不含「版」/);
    assert.match(seen[2],/其他标题可以含「版」/);
    assert.doesNotMatch(seen[2],/硬币|小猫/);
    if([back,androidBack].includes(prompt))assert.match(seen[2],/分组/);
    await assert.rejects(agent.aiAssert(prompt),/lost_sample/);
  }
});
