// The retained QA client has an interactive selector, the workspace pins one attempt.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require(require.resolve('jsdom',{paths:[__dirname+'/../api-testing-ui',__dirname]}));
const qa=process.env.QA_REPORT_SCRIPT;
const script=fs.readFileSync(qa||__dirname+'/../js/ui-batch-report.js','utf8');
const why='环境预检阻塞：测试设备未就绪。业务冒烟未执行。';
const precheck={result:{stderr:why},steps:[{status:'pending'}]};
function attempt(n,extra={}){
  return {attempt_id:'attempt-'+n,attempt_no:n,case_id:'case',case_revision:'rev',runner_id:'runner',
    device_id:'device',platform:'ios',metadata:{task_name:'首页'},status:'failed',...extra};
}
async function render(t,attempts,selected){
  const dom=new JSDOM('<main></main>',{url:'http://workbench.test',runScripts:'outside-only',pretendToBeVisual:true});
  t.after(()=>dom.window.close());
  const w=dom.window, node=w.document.querySelector('main'), cases=[];
  w.FailureAnalysis={mount:(_,{caseId})=>{cases.push(caseId);return {dispose(){}};}};
  w.eval(script);
  const snapshot={attempts,artifacts:[],presentation:{title:'定时回归',case_count:1,attempt_count:attempts.length,
    passed_count:0,failed_count:attempts.length,executed_cases:1,incomplete_count:0,concerns:[],coverage:[],
    environments:[],conclusion_status:'failed',conclusion:'本批有未通过的业务检查'}};
  const view=w.UiBatchReport.mount(node,{batchId:'uib_fixture',identity:()=>1,attemptId:selected,request:async path=>
    path.split('?')[0].endsWith('/deliveries')?{ok:true,policy:{enabled:false},items:[]}:
      {ok:true,report:{status:'ready',ui_batch_id:'uib_fixture',snapshot}}});
  await new Promise(setImmediate);
  const select=node.querySelector('[data-report-analysis-attempt]');
  assert.equal(select?.value,selected);
  assert.equal(select.disabled,!qa);
  return {node,select,cases,w,view,context:node.querySelector('[data-report-failure-context]'),
    label:select.selectedOptions[0].textContent,summary:node.querySelector('[data-report-summary]').textContent};
}
test('iOS 环境预检三次受阻，调查选项只描述预检，不算业务失败',async t=>{
  const attempts=[attempt(1,precheck),attempt(2,{block_message:why}),attempt(3,{...precheck,status:'blocked'})];
  const f=await render(t,attempts,'attempt-1');
  assert.match(f.summary,/环境预检受阻/);
  assert.match(f.label,/iOS · 第 1 次 · 预检受阻，业务未执行/);
  assert.doesNotMatch(f.select.textContent,/未通过|失败|测试设备未就绪/);
  if(qa){
    assert.equal(f.select.options.length,4);
    assert.equal([...f.select.options].filter(x=>x.value&&x.textContent.includes('业务未执行')).length,3);
    assert.equal(f.context.querySelectorAll('li').length,3);
    assert.doesNotMatch(f.context.querySelector('ul').textContent,/未通过|失败/);
  }
});
test('混合重试保留已执行的失败步骤和尝试编号，不因同批预检阻塞而改写',async t=>{
  const items=[attempt(1,precheck),attempt(2,{...precheck,steps:[{status:'failed',label:'订单金额'}]}),
    attempt(3,{status:'passed',steps:[{status:'passed'}]})];
  const f=await render(t,items,'attempt-2');
  assert.match(f.label,/第 2 次 · (失败|未通过)$/);
  assert.match(f.summary,/业务检查/);
  assert.match(f.context.textContent,/订单金额/);
  if(qa){
    const history=f.context.querySelector('ul').textContent;
    assert.match(history,/第 1 次 · 预检受阻，业务未执行.*第 2 次 · 未通过（当前）.*第 3 次 · 通过/);
    f.select.value='attempt-1';f.select.dispatchEvent(new f.w.Event('change'));
    assert.equal(f.cases.at(-1),'attempt-1');
    assert.doesNotMatch(f.context.textContent,/订单金额/);
    assert.match(f.context.textContent,/预检受阻，业务未执行（当前）/);
  }
});
for(const [name,item,expected] of [
  ['明确前置检查', {block_code:'fixture_preflight',result:{business_executed:false}},/预检受阻，业务未执行/],
  ['未知原因的前置阻塞',{status:'blocked'},/前置阻塞/],
  ['只知道业务未执行',{result:{business_executed:false}},/· 业务未执行$/],
  ['业务已执行与预检消息冲突',{result:{stderr:why,business_executed:true}},/· (失败|未通过)$/],
  ['引用预检文本的业务断言',{result:{stderr:'断言失败，实际文案为'+why}},/· (失败|未通过)$/],
  ['超时保留原结果',{status:'timeout',block_message:why},/· 超时$/]
])test(name,async t=>{
  const f=await render(t,[attempt(1,item)],'attempt-1');
  assert.match(f.label,expected);
  if(item.result?.business_executed===true)assert.doesNotMatch(f.summary,/预检受阻/);
  if(!item.block_code)assert.doesNotMatch(f.label,/预检受阻/);
});
