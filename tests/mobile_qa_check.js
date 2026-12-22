'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {createRequire}=require('node:module');
const {JSDOM}=createRequire(path.resolve(__dirname,'../api-testing-ui/package.json'))('jsdom');
const source=fs.readFileSync(path.resolve(__dirname,'../js/mobile-qa.js'),'utf8');
const endpoint='/platform/requirement-design/intake/mobile-builds/special';
const build={edition:'phone',platform:'ios',build:'250',message_id:'om_abc&1'};
const snapshot=(runs=[])=>({ok:true,special:{
  stories:[
    {story_id:'medal',title:'勋章',models:[],prerequisites:['需要已获得勋章'],differences:['实际入口为炫一下']},
    {story_id:'dress',title:'机器装扮',models:['EPONE','EP7'],prerequisites:['预选设备'],differences:[]},
  ],
  devices:[{device_id:'d1',name:'测试手机',ready:true,detail:'就绪'},
           {device_id:'d2',name:'备用机',ready:false,detail:'离线'}],
  runs,
}});
const run={id:'op',story_id:'medal',model:'',device_name:'测试手机',status:'running',
           detail:'核对海报',batches:[{label:'冒烟',id:'x&y=1',status:'passed'}]};
const settle=()=>new Promise(resolve=>setImmediate(resolve));

function setup(t,respond){
  const dom=new JSDOM('<main></main>',{url:'https://qa.invalid/',runScripts:'outside-only',pretendToBeVisual:true});
  t.after(()=>dom.window.close());
  const w=dom.window;
  w.eval(source);
  const requests=[], timers=new Map(), card=w.document.querySelector('main');
  let token=0, alive=true;
  w.setTimeout=callback=>{ timers.set(++token,callback);return token; };
  w.clearTimeout=id=>timers.delete(id);
  const request=async (url,opts={})=>{
    const item={url,method:opts.method||'GET',body:opts.body};
    requests.push(item);
    return respond(item);
  };
  const mount=(identity='user')=>{
    card.replaceChildren();
    w.MobileQA.mount(card,build,request,()=>alive,identity);
  };
  mount();
  const get=selector=>card.querySelector(selector);
  const select=(name,value)=>{
    const field=get('[name="'+name+'"]');
    field.value=value;
    field.dispatchEvent(new w.Event('change',{bubbles:true}));
  };
  async function open(){
    get('[data-mobile-qa]').open=true;
    await new Promise(resolve=>setTimeout(resolve,8));
  }
  function choose(story='medal',mode='installed'){
    select('story_id',story);
    select('device_id','d1');
    select('mode',mode);
  }
  async function tick(){
    assert.equal(timers.size,1);
    const [[id,fn]]=timers;timers.delete(id);fn();
    await settle();
  }
  return {requests,card,get,mount,open,select,choose,timers,tick,stop:()=>{alive=false;},
          send:()=>get('[data-mobile-qa-start]')};
}

test('展开后读取当前构建，机型和手机必须明确选择，忙碌手机不能提交',async t=>{
  const s=setup(t,()=>snapshot());
  assert.equal(s.requests.length,0);
  await s.open();
  assert.equal(s.requests[0].url,endpoint+'?message_id=om_abc%261');
  assert.equal(s.get('[name=device_id]').value,'');
  assert.equal(s.get('[value=d2]').disabled,true);
  assert.ok(s.send().disabled);
  s.choose('dress','overlay');
  assert.ok(s.send().disabled);
  s.select('model','EP7');
  assert.equal(s.send().disabled,false);
  s.select('device_id','d2');s.send().click();
  assert.equal(s.requests.length,1);
  s.select('device_id','d1');s.select('story_id','medal');
  assert.ok(s.get('[name=model]').disabled);
  assert.match(s.card.textContent,/实际入口为炫一下/);
  assert.match(s.card.textContent,/QA/);
  s.send().click();s.send().click();await settle();
  const posts=s.requests.filter(q=>q.method==='POST');
  assert.equal(posts.length,1);
  assert.equal(posts[0].url,endpoint);
  const body=posts[0].body;
  assert.match(body.operation_id,/^[0-9a-f]{32}$/);
  assert.deepEqual({...body},{message_id:build.message_id,story_id:'medal',mode:'overlay',
                              model:'',device_id:'d1',operation_id:body.operation_id});
});

test('网络失败及重建卡片保持同一次操作，不能串账号、机型或安装模式',async t=>{
  const s=setup(t,q=>{if(q.method==='POST')throw Error('断网');return snapshot();});
  async function tryOnce(who,model='EP7',mode='installed'){
    s.mount(who);await s.open();s.choose('dress',mode);s.select('model',model);
    assert.equal(s.send().disabled,false);
    s.send().click();await settle();
    assert.match(s.card.textContent,/断网/);
    return s.requests.at(-1).body.operation_id;
  }
  const first=await tryOnce('a');
  s.send().click();await settle();
  assert.equal(s.requests.at(-1).body.operation_id,first);
  assert.equal(await tryOnce('a'),first);
  assert.notEqual(await tryOnce('b'),first);
  assert.notEqual(await tryOnce('a','EPONE'),first);
  assert.notEqual(await tryOnce('a','EP7','overlay'),first);
});

test('刷新只读进度且不会再次派发，保留批次定位，未恢复时不报通过',async t=>{
  let running=false;
  const s=setup(t,q=>{
    if(q.method==='POST'){running=true;return snapshot([run]);}
    if(!running)return snapshot();
    return snapshot([{...run,status:'restore_failed',detail:'<img src=x>请核实环境'}]);
  });
  await s.open();s.choose();s.send().click();await settle();
  assert.equal(s.get('a').getAttribute('href'),'?ui_batch=x%26y%3D1');
  assert.equal(s.get('a').target,'_self');
  assert.match(s.card.textContent,/核对海报/);
  assert.ok(s.send().disabled);
  await s.tick();
  assert.equal(s.requests.at(-1).method,'GET');
  assert.equal(s.requests.filter(x=>x.method==='POST').length,1);
  assert.match(s.card.textContent,/恢复.*失败/);
  assert.equal(s.get('img'),null);
  assert.equal(s.timers.size,0);
});

test('活动记录不依赖前端推进，离开当前页面后停止读数',async t=>{
  const s=setup(t,()=>snapshot([{...run,status:'restoring'}]));
  await s.open();
  assert.equal(s.timers.size,1);
  s.stop();await s.tick();
  assert.equal(s.requests.length,1);
  assert.equal(s.timers.size,0);
});

test('设备状态刷新失败后禁止使用旧状态发起任务',async t=>{
  let ready=true;
  const s=setup(t,()=>ready?snapshot():{ok:false,error:'服务繁忙'});
  await s.open();s.choose();
  assert.equal(s.send().disabled,false);
  ready=false;
  s.get('[data-mobile-qa-refresh]').click();await settle();
  assert.ok(s.send().disabled);
  assert.match(s.card.textContent,/服务繁忙/);
});

test('仅提交已评审专项的服务端指纹，刷新后范围变化必须重新选择',async t=>{
  let revision='1'.repeat(64);
  const s=setup(t,()=>{
    const result=snapshot();
    result.special.stories.push({story_id:'900019',title:'积分',models:[],review_revision:revision,
      case_titles:['查看活动规则','查看积分明细'],deferred_count:1});
    return result;
  });
  await s.open();s.choose('900019');
  assert.match(s.card.textContent,/查看积分明细/);
  assert.match(s.card.textContent,/1 条.*不在本次/);
  revision='2'.repeat(64);
  s.get('[data-mobile-qa-refresh]').click();await settle();
  assert.ok(s.send().disabled);
  s.choose('900019');s.send().click();await settle();
  const body=s.requests.at(-1).body;
  assert.equal(body.review_revision,revision);
  assert.equal(body.case_titles,undefined);
  assert.equal(body.yaml_content,undefined);
});
