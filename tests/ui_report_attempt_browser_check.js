// Read-only shell, query, report and schedule navigation. No live HTTP traffic.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const {chromium}=require('playwright');
const batch='uib_'+'a'.repeat(32), revision='f'.repeat(64), clip='b'.repeat(64), date='2026-12-10';
const root=path.join(__dirname,'..');
test('exact report attempt, pinned archive, missing evidence, and return to schedule',async t=>{
  const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||'chrome',headless:true});
  t.after(()=>browser.close());
  const page=await browser.newPage();
  page.setDefaultTimeout(3000);
  const writes=[], requests=[], errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>{if(window===window.top)sessionStorage.setItem('sessionToken','fixture');});
  await page.route('**/*',route=>{
    const req=route.request(), url=new URL(req.url()), p=url.pathname;
    if(url.origin!=='http://workbench.test')return route.abort();
    if(req.method()!=='GET'){writes.push(p);return route.abort();}
    if(!p.startsWith('/api/')){
      const file=path.join(root,p==='/'?'task-manager.html':p);
      return file.startsWith(root+path.sep)&&fs.existsSync(file)?route.fulfill({path:file}):route.fulfill({status:404});
    }
    requests.push(p+url.search);
    const ok=data=>route.fulfill({json:{ok:true,...data}});
    if(p==='/api/auth/me')return ok({user:'qa',profile:{user_id:'u',permissions:['ui.view'],scope:{ui_apps:['com.kfb.model']}}});
    if(p==='/api/ui-executions/availability')return ok({enabled:true});
    if(p==='/api/ui-schedules')return ok({schedules:[{platform:'android',time:'05:00',version:'v',
      target:{platform:'android',runner_id:'r',device_id:'phone'},cases:[],last_run:{date:'2026-12-11',state:'passed'},
      recent_runs:[{date:'2026-12-11',state:'passed'},{date,state:'failed'}]}]});
    if(p==='/api/ui-schedules/android/history')return ok({run:{date,state:'failed',counts:{failed:1},
      batches:[{label:'功能回归',batch_id:batch}],failures:[{name:'历史记录',status:'failed',batch_id:batch,attempt_id:'hit'}]}});
    if(p.endsWith('/artifacts/'+clip+'/replay'))return ok({document:'<p>目标回放</p>'});
    if(p.endsWith('/report'))return ok({report:{ui_batch_id:batch,status:'ready',report_revision:revision,
      snapshot:{summary:'测试归档',attempts:[
        {attempt_id:'other',platform:'android',status:'failed',metadata:{task_name:'其他记录'},steps:[{status:'failed',label:'其他步骤'}]},
        {attempt_id:'hit',platform:'android',status:'failed',metadata:{task_name:'历史记录'},attempt_no:2,
          steps:[{status:'passed',label:'启动'},{status:'failed',label:'打开分享'}]},
        {attempt_id:'ios',platform:'ios',status:'failed',steps:[]},
        {attempt_id:'ok',platform:'ios',status:'passed',metadata:{task_name:'分享海报'}},
      ],artifacts:[{kind:'html',artifact_id:'c'.repeat(64),attempt_id:'other'},{kind:'html',artifact_id:clip,attempt_id:'hit'}]}}});
    return ok({items:[],apps:[],groups:[],devices:[]});
  });
  const go=params=>page.goto('http://workbench.test/?ui_batch='+batch+'&'+params);
  await go('ui_attempt=hit&ui_origin=schedule&ui_schedule_platform=android&ui_schedule_date='+date);
  const selection=page.locator('[data-report-analysis-attempt]');
  await selection.waitFor();
  assert.equal(await selection.inputValue(),'hit');
  const pane=page.getByRole('region',{name:'本次失败证据'});
  await pane.getByText('首个已记录的失败步骤 · 第 2 步 · 打开分享',{exact:true}).waitFor();
  assert.doesNotMatch(await pane.innerText(),/其他步骤/);
  await page.locator('[data-report-replay]').click();
  await page.frameLocator('dialog iframe').getByText('目标回放').waitFor();
  await page.locator('[data-replay-close]').click();
  await page.getByRole('button',{name:'返回定时任务'}).click();
  const link=page.getByRole('link',{name:/历史记录/});
  await link.waitFor();
  assert.ok(requests.includes('/api/ui-schedules/android/history?date='+date));
  assert.equal(new URL(page.url()).search,'');
  await link.click();
  await selection.waitFor();
  assert.equal(await selection.inputValue(),'hit');
  await go('ui_attempt=ios&ui_origin=schedule');
  await pane.getByText('本次未记录可定位的失败步骤。',{exact:true}).waitFor();
  await go('ui_attempt=ok&ui_origin=visual&report_revision='+revision);
  await selection.waitFor();
  assert.equal(await selection.inputValue(),'ok');
  assert.ok(requests.includes('/api/ui-executions/'+batch+'/report?revision='+revision));
  assert.equal(await pane.count(),0);
  for(const attempt of ['missing','hit&ui_attempt=other']){
    await go('ui_attempt='+attempt);
    await page.locator('[data-report-attempt-notice]').getByText(/未找到|无效/).waitFor();
    assert.equal(await pane.count(),0);
    assert.equal(await page.locator('[data-report-replay]').isVisible(),false);
  }
  assert.deepEqual(errors,[]);
  assert.deepEqual(writes,[]);
});
