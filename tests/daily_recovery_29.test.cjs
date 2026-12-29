'use strict';
const test=require('node:test'), assert=require('node:assert/strict');
const {bindDaily,dailyPrompt,entryRead}=require('../deploy/3d-daily/runner/entry_guard.cjs');
const detail='已进入单个广场作品详情，在主作品图或视频旁可见互动数据及可识别的作品说明或关联模型信息';
test('D06 uniqueness applies to the target, not the whole list',()=>{
  const q='「模型文件」列表中只有一行完整文件名为「保龄球套装2.stl」或「保龄球套装2」，缩略图为单个带指孔的球，同一行完整显示 X、Y、Z 三轴尺寸各为 22 mm';
  const prompt=dailyPrompt('D06',q);
  assert.match(prompt,/允许.*其他文件/);
  assert.match(prompt,/保龄球套装2.*唯一.*单个带指孔.*正数/);
  assert.equal(dailyPrompt('D07',q),q);
});
test('D33 retries only an observed loading detail, never navigation or product errors',async()=>{
  for(const [label,expected,success] of [['加载中.',2,true],['加载中…',2,false],['数据加载失败',1,false],['推荐',1,false]]){
    const calls=[];
    const agent={aiWaitFor:async(q,opt)=>{
      calls.push([q,opt.timeoutMs]);
      if(calls.length===1||!success)throw Error('waitFor timeout');
      return true;
    },aiTap:assert.fail,aiAssert:assert.fail};
    bindDaily(agent,'D33',async()=>{},async()=>[{text:label}],{});
    const result=agent.aiWaitFor(detail,{timeoutMs:12000});
    if(success)assert.equal(await result,true);
    else await assert.rejects(result,label.includes('失败')?/ZXB_PAGE_ERROR/:expected===2?/ZXB_PAGE_LOADING/:/waitFor timeout/);
    assert.equal(calls.length,expected);
    if(expected===2)assert.deepEqual(calls[1],[detail,8000]);
  }
});
test('D60 and D62 startup recovery uses a newly captured reduced frame and a bounded OCR budget',async()=>{
  const seen=[];
  let i=0;
  const read=entryRead(async()=>String(++i),async(img,timeout)=>{
    seen.push([img,timeout]);
    if(i===1)throw Object.assign(Error('path'),{killed:true});
    return [{text:'首页'}];
  },undefined,async img=>'small'+img,true);
  assert.deepEqual(await read(),[{text:'首页'}]);
  assert.deepEqual(seen,[['1',6500],['small2',11000]]);
});
test('a delayed OCR startup gets one fresh confirmation with no stale hit or further retries',async()=>{
  for(const mode of ['ready','dead','cancel']){
    let shots=0;
    const stop=new AbortController();
    const read=entryRead(async()=>String(++shots),async(img,ms)=>{
      if(shots===2&&mode==='cancel')stop.abort();
      if(shots<3 || mode==='dead')throw Object.assign(Error('timeout'),{killed:true,signal:'SIGTERM'});
      assert.equal(ms,4200);
      return [{text:img}];
    },stop.signal,async img=>'small'+img,true);
    if(mode==='ready')assert.deepEqual(await read(),[{text:'small3'}]);
    else await assert.rejects(read,mode==='cancel'?/abort/i:/BLOCKED capture/);
    assert.equal(shots,mode==='cancel'?2:3);
  }
});
