'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const path=require('node:path');

test('joint 测试全程的接口筛选能找到真机已通过但缺接口联测的需求，独立调试不抵扣缺口',async t=>{
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage();
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>route.abort());
  await page.setContent('<main data-workbench-view="history"></main>');
  await page.evaluate(()=>{
    Object.assign(window,{currentAccessProfile:{},activeWorkflow:'ai_practice',canAccessWorkflow:()=>false,
      hasPermission:()=>true,authHeaders:()=>({}),nativeFetch:async()=>({ok:true,json:async()=>({data:{items:[]}})})});
  });
  for(const name of ['workbench-companion','workflow-trace']) {
    await page.addScriptTag({path:path.resolve(__dirname,'../js/'+name+'.js')});
  }
  await page.evaluate(()=>{
    const main=document.querySelector('main');
    WorkflowTrace.attach(main);
    const phase=n=>({id:'uib_'+n.repeat(32),status:'passed',settled:true,archived:true,report_status:'ready'});
    const story=(id,title,commands={})=>({id,title,commands,required_platforms:['ios'],status:'done',
      runs:[{platform:'ios',version:'2.0.6',batches:{smoke:phase(id),regression:phase(String(Number(id)+4))}}]});
    const debug={status:'api_passed',api_execution_type:'debug',api_evidence_verified:true,
      api_execution_id:'00000000-0000-4000-8000-000000000001',api_cases:[{status:'PASSED'}]};
    const version={project:'sample',id:'123',title:'V2.0.6',requirements:[
      story('1','仅真机'),story('2','独立调试',{run_api_tests:debug}),
      story('3','无需联测',{run_tests:{joint_api:{status:'api_not_applicable',reason:'纯本地布局变更'}}}),
      {...story('4','等待发包'),runs:[],status:'waiting'}]};
    WorkflowTrace.versions(main,{versions:[version]});
    main.dispatchEvent(new CustomEvent('workbench:section-selected',{detail:'history'}));
    window.refreshPermission=()=>{
      window.hasPermission=name=>name==='ui.view';
      WorkflowTrace.versions(main,{versions:[version]});
    };
  });
  const select=(label,value)=>page.getByLabel(label).selectOption(value);
  const titles=()=>page.locator('.trace-title strong').allTextContents();
  const gaps=['仅真机','独立调试'];
  await select('按平台筛选','api');
  await select('按进度筛选','none');
  assert.deepEqual(await titles(),gaps);
  const results=await page.locator('.trace-results-bar').allInnerTexts();
  for(const text of results)assert.match(text,/未见本版联测记录/);
  assert.match(results[1],/在线调试 仅供参考/);
  assert.doesNotMatch(results[1],/在线调试 通过/);
  await select('按平台筛选','ios');
  assert.deepEqual(await titles(),[]);
  await select('按平台筛选','');
  await select('按进度筛选','issues');
  assert.deepEqual(await titles(),gaps);
  await page.evaluate(()=>window.refreshPermission());
  assert.deepEqual(await titles(),[]);
  await select('按进度筛选','');
  assert.doesNotMatch((await page.locator('.trace-results-bar').allInnerTexts()).join(' '),/联测|调试 仅供参考|API/);
  assert.deepEqual(errors,[]);
});
