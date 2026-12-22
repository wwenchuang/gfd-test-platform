const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const {execFileSync}=require('node:child_process');
const {chromium}=require('playwright');

test('private workbench attachment opens 16 independent page rows, a captured image and nested trace',async t=>{
  const document=execFileSync('python3',['-c',`
from tempfile import TemporaryDirectory
from pathlib import Path
from base64 import b64decode
from runner_page_loading import PAGES,render
from task_server.services.ui_report_html import inert_evidence_html
import sys
with TemporaryDirectory() as temp:
    root=Path(temp)
    (root/'frame.png').write_bytes(b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/nS8AAAAASUVORK5CYII='))
    (root/'trace.json').write_text('{"navigation_ms": 512}')
    rows=[dict(page=page,directory='.',duration_ms=512,animation='seen',status='observed',detail='测试数据',evidence=['frame.png','trace.json']) for page in PAGES]
    sys.stdout.buffer.write(inert_evidence_html(render('测试设备','Android','测试构建',rows,root).encode()))
`],{cwd:path.join(__dirname,'..')});
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage(),batch='uib_'+'1'.repeat(32),id='a'.repeat(64),root='http://127.0.0.1';
  const hits=[];
  await page.route(root+'/**',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.pathname==='/task-manager.html')return route.fulfill({contentType:'text/html',body:`<!doctype html><meta charset="utf-8"><div id="app"><main id="editor-area"></main></div>
      <script>window.currentAccessProfile={user_id:'fixture'};window.authHeaders=()=>({'Authorization':'Bearer fixture'});window.nativeFetch=fetch.bind(window);
      window.toggleLibrary=()=>{};window.hasPermission=p=>p==='ui.view';window.activeWorkflow='dashboard';
      window.apiRequest=async path=>path.includes('/deliveries')?{ok:true,items:[],policy:{enabled:false}}:path.includes('/report')?{ok:true,report:{status:'ready',report_revision:'1',snapshot:{artifacts:[{artifact_id:'${id}',kind:'html'}]}}}:{ok:true,items:[]};</script>
      <script src="/js/ui-simple-entry.js"></script><script src="/js/ui-batch-report.js"></script><script src="/js/ui-test-home.js"></script>
      <script>uiSimpleEvidenceAvailable=true;preferUiSimpleReport();showUiSimpleWorkflow();</script>`});
    if(['/js/ui-simple-entry.js','/js/ui-batch-report.js','/js/ui-test-home.js'].includes(url.pathname))
      return route.fulfill({path:path.join(__dirname,'..',url.pathname)});
    hits.push([url.pathname,req.headers().authorization]);
    assert.equal(url.pathname,'/api/ui-executions/'+batch+'/artifacts/'+id);
    return route.fulfill({contentType:'text/html; charset=utf-8',body:document});
  });
  await page.goto(root+'/task-manager.html?ui_batch='+batch);
  await page.getByText('执行证据（1 份）').click();
  assert.deepEqual(hits,[]);
  await page.getByRole('button',{name:'查看原始报告'}).click();
  const iframe=page.locator('iframe[title="原始报告 1"]');
  await iframe.waitFor();
  assert.equal(await iframe.getAttribute('sandbox'),'');
  const frame=page.frameLocator('iframe'),summary=frame.locator('body > details > summary');
  await summary.first().waitFor();
  assert.equal(await summary.count(),16);
  await summary.first().click();
  assert.equal(await frame.locator('body > details[open]').count(),1);
  await frame.getByRole('img',{name:'frame.png'}).first().evaluate(async img=>{await img.decode();if(img.naturalWidth!==1)throw Error('indecodable');});
  await frame.locator('body > details[open] details > summary').click();
  assert.equal(await frame.locator('details[open] details[open] pre').innerText(),'{"navigation_ms": 512}');
  await summary.first().click();assert.equal(await frame.locator('body > details[open]').count(),0);
  await page.getByRole('button',{name:'关闭预览'}).click();
  assert.equal(await page.locator('iframe').count(),0);
  assert.deepEqual(hits,[['/api/ui-executions/'+batch+'/artifacts/'+id,'Bearer fixture']]);
});
