const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const base = '/api/platform/requirement-design/knowledge/deliveries';
const visual = '/api/visual-regression';
const web = '/api/platform/web-acceptance';
const all = ['ui.view','ui.edit','ui.execute','platform.configure'];

async function open(t, reply, permissions=all, width=1160) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({viewport:{width,height:880}});
  page.setDefaultTimeout(2300);
  const requests = [], errors = [];
  page.on('pageerror', e => errors.push(e.message));
  t.after(() => assert.deepEqual(errors, []));
  await page.route('**/*', async route => {
    const request=route.request(), url = new URL(request.url());
    if(url.origin !== 'http://127.0.0.1') return route.abort();
    if(url.pathname === '/') return route.fulfill({contentType:'text/html',body:'<meta charset="utf-8"><main data-practice-workbench><header class="ui-simple-heading"></header></main>'});
    assert.equal(request.headers().authorization,'Bearer offline');
    const body = request.postDataJSON();
    requests.push([url.pathname,body,url.search]);
    const response = await reply(url.pathname,body,url);
    return route.fulfill(response?.statusCode ? {status:response.statusCode,json:response} : {json:response});
  });
  await page.goto('http://127.0.0.1/');
  await page.evaluate(permissions=>{
    window.currentAccessProfile={user_id:'one',permissions,scope:{ui_apps:'*'}};
    window.hasPermission = p=>currentAccessProfile.permissions.includes(p);
    window.nativeFetch=window.fetch.bind(window);
    window.authHeaders=headers=>({...headers,Authorization:'Bearer offline'});
    window.root=document.querySelector('main');
    root.dataset.workbenchView='requirements';
    root.addEventListener('workbench:section',e=>{
      root.dataset.workbenchView=e.detail;
      root.dispatchEvent(new CustomEvent('workbench:section-selected',{detail:e.detail}));
    });
  },permissions);
  await page.addStyleTag({path:path.resolve(__dirname,'../css/workbench-delivery.css')});
  for (const file of ['workbench-delivery','delivery-knowledge','visual-regression','web-acceptance']) {
    await page.addScriptTag({path:path.resolve(__dirname,'../js/'+file+'.js')});
  }
  await page.evaluate(()=>WorkbenchDelivery.attach(root));
  assert.equal(requests.length,0);
  return {page,requests,click:name=>page.getByRole('button',{name,exact:true}).click(),
    see:text=>page.getByText(text,{exact:false}).filter({visible:true}).first().waitFor()};
}

test('verified experience has provenance, pagination, explicit withdrawal and recovery', async t=>{
  let active=true;
  const {page,requests,click,see}=await open(t,(p,b,url)=>{
    if(p===base+'/withdraw'){active=false;return {ok:true,status:'withdrawn'};}
    if(p===base+'/retry')return {ok:true,scanned:4,added:1,skipped:2,failed:1};
    const second=url.searchParams.get('page')==='2';
    return {ok:true,items:active?[{id:'a',kind:'design',title:second?'设备分级':'晒单奖励',summary:'<i>运费不抵扣</i>',app_id:'app',story_id:56,version_id:12,status:'active',source_url:'javascript:alert(1)'}]:[],
      apps:[{id:'app',name:'智小白'}],total:active?21:0,page:second?2:1,page_size:20,unavailable_count:1};
  });
  await click('业务经验库'); await see('晒单奖励');await see('<i>运费不抵扣</i>');
  assert.equal(await page.locator('i,a').count(),0);
  await click('下一页');await see('设备分级');await click('上一页');await see('晒单奖励');
  await click('撤回');assert.equal(requests.length,3);
  page.once('dialog',d=>d.accept());await click('撤回');await see('没有符合条件');
  assert.deepEqual(requests[3].slice(0,2),[base+'/withdraw',{id:'a'}]);
  await click('补录已确认记录');await see('失败 1');
});
test('access denied clears former content and switching sections invalidates pending data',async t=>{
  let denied=false;
  const {page,click,see}=await open(t,()=>denied?{statusCode:403,ok:false,error:'无权限'}:{ok:true,items:[{title:'只在此处',status:'active'}]});
  await click('业务经验库');await see('只在此处');denied=true;
  await click('查询');await see('权限');
  assert.doesNotMatch(await page.locator('body').innerText(),/只在此处/);
  await page.evaluate(()=>WorkbenchDelivery.dispose());
  assert.equal(await page.locator('[data-delivery]').count(),0);
});
test('only authorized panels appear and a mixed-scope response cannot trigger an action',async t=>{
  const {page,requests,click,see}=await open(t,()=>({ok:true,can_edit:true,candidates:[],baselines:[],results:[]}),['ui.view']);
  assert.equal(await page.getByText('业务经验库').count(),0);
  await click('视觉回归');await see('截图');
  assert.equal(requests.length,1);
  assert.equal(await page.getByRole('button',{name:'设为基准'}).count(),0);
});

const shot={id:'a',app_id:'app',match_key:'m',case_name:'切片预览',case_revision:3,step:'进入预览',batch_id:'uib_'+'b'.repeat(32),attempt_id:'aa',attempt_no:2,platform:'ios',width:100,height:200,can_approve:true};
const baseline={id:'b',name:'预览页',threshold_pct:0.5,masks:[],shot:{...shot,id:'b',attempt_id:'ab'}};
test('visual comparisons bind a single exact step, respect mask limits and show non-comparable evidence',async t=>{
  const result={status:'incomparable',message:'图片尺寸不同',name:'预览页',shot,id:'diff',threshold_pct:0.5,baseline_id:'b'};
  const {page,requests,click,see}=await open(t,(p,body)=>{
    if(p===visual+'/check') return {ok:true,result};
    if(p===visual+'/approve') return {ok:true,baseline};
    return {ok:true,can_edit:true,candidates:[shot],baselines:[baseline,{...baseline,id:'x',name:'其他端',shot:{...shot,match_key:'other'}}],results:[],limits:{max_masks:8,max_mask_pct:30,max_threshold_pct:5}};
  },all,375);
  await page.evaluate(batch_id=>WorkbenchDelivery.open('visual',{batch_id,platform:'ios'}),shot.batch_id);
  await see('切片预览');
  assert.ok(requests[0][2].includes(shot.batch_id));
  await click('对比 · 预览页');await see('图片尺寸不同');
  assert.match(await page.locator('body').innerText(),/需要核对 1 条/);
  assert.doesNotMatch(await page.locator('body').innerText(),/还没有匹配的比对结果/);
  assert.deepEqual(requests[1].slice(0,2),[visual+'/check',{candidate_id:'a',baseline_id:'b'}]);
  assert.equal(await page.getByText('对比 · 其他端').count(),0);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
});
test('visual approval includes human confirmation and exact coordinates',async t=>{
  const picture=visual+'/image?kind=candidate&id='+'b'.repeat(64);
  const {page,requests,click,see}=await open(t,p=>p===visual+'/approve'?{ok:true,baseline}:{ok:true,can_edit:true,candidates:[{...shot,preview_url:picture}],baselines:[],results:[]});
  await page.route('**/image?*',r=>r.fulfill({contentType:'image/png',body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')}));
  await click('视觉回归');await click('设为基准');await see('查看原图');
  await page.getByLabel('页面名称').fill('分享页');
  await click('添加忽略区域');
  for(const [label,value] of [['左边距',0],['上边距',10],['宽度',100],['高度',100]]) await page.getByLabel(label).fill(String(value));
  await click('确认基准');await see('忽略区域');assert.equal(requests.length,1);
  await page.getByLabel('高度').fill('20');
  page.once('dialog',d=>d.accept());await click('确认基准');await see('已设为基准');
  assert.deepEqual(requests[1][1],{candidate_id:'a',name:'分享页',masks:[{x:0,y:10,width:100,height:20}],threshold_pct:0.5,confirm:true});
});
const site={id:'pc',app_id:'app',project:'example',version_id:'23',requirement_id:'101',title:'切片页面',revision:'d'.repeat(64),build_id:'258',cases:[{id:'a',title:'首页',phase:'smoke',steps:[{action:'assert_visible',target:'首页'}]}]};
const counts={smoke:{total:1,passed:0,failed:1},regression:{total:2,not_run:2}};
const failed={...site,id:'old',site_id:'pc',status:'failed',counts,cases:[{...site.cases[0],failed_step:1,status:'failed',reason:'首页缺失'}]};
test('web scope includes project, story and version, submit and retry bind revision; failed smoke leaves regression unrun',async t=>{
  const {page,requests,click,see}=await open(t,(p,body)=>p===web?{ok:true,configured:true,worker_online:true,can_execute:true,sites:[site,{...site,title:'另一条需求',requirement_id:'102'}],runs:[]}:
    {ok:true,run:body?.retry_of?{...failed,id:'new',retry_of:'old',status:'passed',counts:{smoke:{total:1,passed:1},regression:{total:2,passed:2}},cases:[]}:failed},all,375);
  await page.evaluate(()=>WorkbenchDelivery.open('web',{project:'example',version_id:'23',requirement_id:'101'}));
  await see('切片页面');
  assert.deepEqual(Object.fromEntries(new URLSearchParams(requests[0][2])),{project:'example',requirement_id:'101',version_id:'23'});
  assert.equal(await page.getByText('另一条需求').count(),0);
  await click('查看场景');await see('确认可见');
  page.once('dialog',d=>d.accept());await click('开始网页测试');await see('首页缺失');await see('未执行 2');
  const body=requests[1][1];
  assert.match(body.request_id,/^[a-f0-9-]{36}$/);
  assert.deepEqual(body,{request_id:body.request_id,revision:site.revision,site_id:'pc'});
  page.once('dialog',d=>d.accept());await click('按原构建重试');await see('重试来源');
  assert.equal(requests[2][1].retry_of,'old');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
});
test('offline worker preserves report access but disables execution',async t=>{
  const {page,requests,click,see}=await open(t,p=>p===web?{ok:true,configured:true,worker_online:false,can_execute:true,sites:[site],runs:[failed]}:{ok:true,run:failed});
  await click('PC 网页测试');await see('离线');
  assert.equal(await page.getByRole('button',{name:'开始网页测试'}).isEnabled(),false);
  await click('查看详情');await see('首页缺失');assert.equal(requests.length,2);
});

test('a delayed response cannot cross account or workbench boundaries',async t=>{
  let unlock;
  const result=new Promise(resolve=>{unlock=resolve;});
  const {page,requests,click}=await open(t,()=>result);
  await click('业务经验库');
  await page.waitForFunction(()=>document.querySelector('.dl-panel')?.inert);
  await page.evaluate(()=>{
    currentAccessProfile={...currentAccessProfile,user_id:'two'};
    WorkbenchDelivery.attach(root);
  });
  unlock({ok:true,items:[{title:'上一账号的经验',status:'active'}]});
  await page.waitForLoadState('networkidle');
  assert.equal(requests.length,1);
  assert.equal(await page.getByText('上一账号的经验').count(),0);
  assert.equal(await page.locator('.dl-panel').count(),0);
});

test('a duplicate click enqueues one task and leaving the page cancels live updates',async t=>{
  const {page,requests,click,see}=await open(t,(p,b)=>p===web?
    {ok:true,configured:true,worker_online:true,can_execute:true,sites:[site],runs:[]}:
    {ok:true,run:{...failed,id:'pending',status:'queued',cases:[],counts:{}}});
  await click('PC 网页测试');await see('切片页面');
  page.on('dialog',d=>d.accept());
  await page.getByRole('button',{name:'开始网页测试'}).evaluate(el=>{el.click();el.click();});
  await see('排队中');
  await page.evaluate(()=>root.dispatchEvent(new CustomEvent('workbench:section-selected',{detail:'daily'})));
  assert.equal(await page.locator('.dl-panel').count(),0);
  assert.equal(requests.length,2);
});

test('PC local report rejects extra data before upload and reads back a separate receipt',async t=>{
  const history=[];
  const {page,requests,click,see}=await open(t,(path,b)=>{
    if(path===web+'/local-usage'){
      history.push({at:b.at,end:b.end,digest:'abc',rows:[{title:'今日',values:[['1'],['1']],match:true}],missing:[]});
      return {ok:true,digest:'abc'};
    }
    return {ok:true,configured:false,worker_online:false,can_execute:true,sites:[],runs:[],
      local_usage:{requirement_id:'7203799106',build:'abc',keys:['home'],history}};
  });
  await click('PC 网页测试');
  await see('本机登录验收');
  const test={at:1,finished:1,end:'2026-12-26',build:'abc',version:1,checks:{home:[['1'],['1']]}};
  const upload=data=>page.getByLabel('选择 AI 用量核对回执').setInputFiles({
    name:'receipt.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(data))});
  await upload({...test,credentials:'forbidden'});
  await see('请选择本机 PC 执行器');
  assert.equal(requests.length,1);
  await upload(test);
  await see('已回读本人历史记录');
  await see('一致 1 / 1');
  assert.equal(requests.filter(([p,b])=>b&&p===web+'/local-usage').length,1);
});
