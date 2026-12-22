'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {createRequire}=require('node:module');
const {JSDOM}=createRequire(path.resolve(__dirname,'../api-testing-ui/package.json'))('jsdom');
const script=require('node:fs').readFileSync(path.join(__dirname,'../js/workbench-project.js'),'utf8');

async function logs(t,sources) {
  const {window:w}=new JSDOM('<main></main>',{url:'https://local.invalid/',runScripts:'outside-only'});
  t.after(()=>w.close());
  const urls=[];
  w.hasPermission=p=>p==='platform.configure';
  w.currentAccessProfile={is_superuser:true};
  w.apiRequest=async path=>{
    urls.push(path);
    return path==='/platform/log-monitor/status'?{sources,status:'current'}:{};
  };
  w.eval(script);
  const page=w.document.querySelector('main');
  w.WorkbenchProject.attach(page,()=>true);
  const button=[...page.querySelectorAll('button')].find(b=>b.textContent==='刷新采集状态');
  assert.ok(!urls.includes('/platform/log-monitor/status'));
  await button.onclick();
  return button.parentElement.querySelector('output').textContent;
}

test('视觉延后与网页验收积压分开，最近正常和恢复时间要可见',async t=>{
  const stamp=1800000000;
  const common={window_end:stamp,fresh:true,coverage:'complete',last_complete:stamp,last_healthy:stamp-600,last_recovered:stamp-600};
  const text=await logs(t,[
    {...common,unit:'midscene-visual-regression.service',worker:{status:'deferred',scanned:0,reviewed:0,errors:0}},
    {...common,unit:'midscene-web-acceptance.service',worker:{status:'backlog',queued:5,overdue:2,expired:1,heartbeat_fresh:false}}
  ]);
  assert.match(text,/视觉巡检.*延后.*网页验收.*积压.*排队 5.*超时 2.*执行过期 1/);
  assert.match(text,/上次正常/);
  assert.match(text,/最近恢复/);
  assert.match(text,/心跳/);
});

test('缺少日志和执行记录不应显示队列为空或成功',async t=>{
  const text=await logs(t,[{unit:'midscene-web-acceptance.service',fresh:false,coverage:'source_unavailable',worker:{status:'unknown'}}]);
  assert.match(text,/网页验收.*来源不可用.*队列.*未知/);
  assert.doesNotMatch(text,/排队 0|上次正常|最近恢复|1970|undefined|Invalid/);
});
