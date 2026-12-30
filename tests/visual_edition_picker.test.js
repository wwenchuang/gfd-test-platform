'use strict';
const {test,before,after}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');

let browser;
before(async()=>{browser=await chromium.launch();});
after(async()=>browser?.close());

async function picker(t){
  const page=await browser.newPage({offline:true});
  t.after(()=>page.close());
  page.setDefaultTimeout(2000);
  await page.setContent('<main></main>');
  await page.addScriptTag({path:path.resolve(__dirname,'../js/workbench-project.js')});
  await page.evaluate(async()=>{
    const phone='手机版',pad='HD 平板版';
    const boards=['手机','平板','未知','旧画板'].map((name,i)=>({name,id:'1:'+i,width:800,height:800}));
    boards[0].design_edition=phone;
    boards[1].design_edition=pad;
    boards[2].design_edition=null;
    const steps=[phone,pad,null,'旧端别'].map((app_edition,i)=>({app_edition,id:String(i),label:'首页'}));
    Object.assign(window,{writes:[],hasPermission:k=>['platform.configure','ui.view'].includes(k),
      currentAccessProfile:{is_superuser:true},apiRequest:async(url,opts)=>{
        if(url==='/platform/requirement-design')return {sources:[{id:'r',title:'问卷'}]};
        if(url.includes('/visual/context?'))return {refs:[{file_key:'test',node_id:'1:0'}],
          jobs:[{id:'a',name:'实测'}],history:boards.slice(0,3).map((board,i)=>({board,id:i}))};
        if(url.endsWith('/boards'))return {file_name:'测试',design_edition:phone,version:'v1',boards};
        if(url.includes('/steps?'))return {steps};
        if(url.endsWith('/compare')){
          writes.push(opts.body);
          return new Promise(resolve=>{window.complete=()=>resolve({id:0});});
        }
        if(url.includes('/result?')){
          const id=Number(url.split('=').pop());
          return {id,design_edition:phone,board:boards[id],step:steps[0],title:'报告 '+id,
            api_investigation_supported:true,api_investigation:{conclusion:'已有核验结果'},
            size:[800,800],findings:{},device_image:'data:,',board_image:'data:,'};
        }
        return {items:[]};
      }});
    const host=document.querySelector('main');
    WorkbenchProject.attach(host,()=>true);
    const open=Array.from(host.querySelectorAll('button')).find(b=>b.textContent==='设计稿与真机对照');
    await open.onclick();
    const root=open.parentElement;
    root.id='picker';
    const [source,board,job,step,env]=root.querySelectorAll('select');
    source.value='r';await source.onchange();
    job.value='a';await job.onchange();
    env.value='测试';env.onchange();
  });
  const root=page.locator('#picker');
  const selects=root.locator('select');
  return {page,root,board:selects.nth(1),step:selects.nth(3),run:root.getByText('对照两张图并保存分析')};
}

test('同一文件的手机和平板画板按实际端别配对，未确认时不能对照',async t=>{
  const {page,root,board,step,run}=await picker(t);
  await board.selectOption('1:1');await step.selectOption('0');
  assert.ok(await run.isDisabled());
  assert.match(await root.innerText(),/同一端/);
  assert.match(await board.locator('option:checked').innerText(),/HD 平板版/);
  assert.match(await step.locator('option:checked').innerText(),/手机版/);
  await step.selectOption('1');
  assert.equal(await board.inputValue(),'1:1');assert.ok(await run.isEnabled());
  await board.selectOption('1:2');await step.selectOption('0');
  assert.ok(await run.isDisabled());assert.match(await root.innerText(),/端别待确认/);
  await board.selectOption('1:3');
  assert.ok(await run.isEnabled());
  for(const id of ['2','3']){
    await step.selectOption(id);assert.ok(await run.isDisabled());
  }
  assert.deepEqual(await page.evaluate(()=>writes),[]);
});

test('跨端与端别不明的旧报告明确标注仅供参考',async t=>{
  const {root}=await picker(t);
  for(const [i,warning] of [[1,/跨端历史对照.*仅供参考/],[2,/端别待确认.*仅供参考/],[0,/设计稿：手机版.*执行应用：手机版/]]){
    await root.getByText(/查看已存对照/).nth(i).click();
    assert.match(await root.innerText(),warning);
    assert.match(await root.innerText(),/已有核验结果/);
    assert.equal(await root.getByText('重新核对接口').count(),i===0?1:0);
  }
});

test('同端对照保留用户的画板选择，回执标注两张图的端别',async t=>{
  const {page,root,board,step,run}=await picker(t);
  await board.selectOption('1:0');await step.selectOption('0');
  await root.getByText('读取 Figma 画板').click();
  assert.equal(await board.inputValue(),'1:0');assert.ok(await run.isEnabled());
  await run.click();await page.evaluate(()=>complete());
  assert.match(await root.innerText(),/已保存，可重新打开查看/);
  assert.equal(await root.locator('figcaption').filter({hasText:'手机版'}).count(),2);
  await step.selectOption('1');
  assert.ok(await run.isDisabled());assert.equal(await root.locator('figure').count(),0);
});

test('发起对照后换图，迟到的结果不能覆盖新选择',async t=>{
  const {page,root,board,step,run}=await picker(t);
  await board.selectOption('1:0');await step.selectOption('0');await run.click();
  await board.selectOption('1:1');await step.selectOption('1');
  await page.evaluate(()=>complete());
  assert.equal(await root.locator('figure').count(),0);
  assert.ok(await run.isEnabled());
  assert.equal(await board.inputValue(),'1:1');assert.equal(await step.inputValue(),'1');
  assert.deepEqual(await page.evaluate(()=>writes.map(w=>[w.board,w.step])),[['1:0','0']]);
});
