const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const path = require('node:path');
const origin='http://127.0.0.1:'+process.argv[2];
const base='/api/platform/requirement-design/knowledge/deliveries';
const visual='/api/visual-regression';
const web='/api/platform/web-acceptance';

async function verify(page){
  const calls=[],errors=[];
  page.setDefaultTimeout(9000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
    sessionStorage.setItem('sessionToken','local-session');
    sessionStorage.setItem('midscene_active_workflow','ai_practice');
  });
  await page.route('**/*',async route=>{
    const req=route.request(), url=new URL(req.url()), key=url.pathname;
    if(url.origin!==origin) return route.abort();
    if(key==='/task-manager.html' || /^\/(css|js|assets)\//.test(key)) {
      return route.fulfill({path:path.join(process.cwd(),key)});
    }
    if([base,visual,web].some(p=>key===p || key.startsWith(p+'/'))) {
      calls.push([req.method(),key]);
      return route.continue();
    }
    if(key==='/api/auth/me') return route.fulfill({json:{ok:true,user:'tester',profile:{
      user_id:'me',username:'tester',permissions:['ui.view','ui.edit','ui.execute','platform.configure'],scope:{ui_apps:'*'}}}});
    if(key==='/api/platform/requirement-design/my-versions') return route.fulfill({json:{ok:true,status:'ready',versions:[
      {project:'qa-team',id:'205',title:'本地验收 V2.0.8',status:'in_progress',requirements:[
        {id:'101',title:'模型查询',status:'todo',required_platforms:['windows'],link:'https://project.feishu.cn/qa-team/story/detail/101',steps:[]},
      ]}]}});
    return route.fulfill({json:{ok:true,enabled:true,items:[],runs:[],reports:[],groups:[],schedules:[],apps:[],sources:[]}});
  });
  await page.goto(origin+'/task-manager.html');
  const root=page.locator('[data-delivery]');
  const click=label=>root.getByRole('button',{name:label,exact:true}).first().click();
  const see=label=>root.getByText(label).filter({visible:true}).first().waitFor({timeout:22000});
  const shot=async name=>{
    if(!process.env.DELIVERY_SCREENSHOTS) return;
    const old=page.viewportSize();
    const height=await root.evaluate(n=>n.scrollHeight);
    try{
      if(height+290>old.height) await page.setViewportSize({...old,height:height+290});
      await root.screenshot({path:path.join(process.env.DELIVERY_SCREENSHOTS,name+'.png')});
    } finally {await page.setViewportSize(old);}
  };
  page.on('dialog',d=>d.accept());
  page.on('response',r=>{if(r.status()>=400) errors.push(r.url()+' '+r.status());});
  try {
    await page.locator('[data-practice-workbench][data-workbench-view]').waitFor();
    await page.getByRole('navigation',{name:'平台导航'}).getByRole('button',{name:'需求与发版'}).click();
    await root.waitFor();
    assert.equal(calls.length,0);
    await click('业务经验库');await see('显示保存成功提示');await shot('experience');
    await click('撤回');await see('已撤回。');
    await click('补录已确认记录');await see('新增 0');
    await click('视觉回归');
    await root.getByRole('button',{name:'设为基准'}).last().click();
    await see('查看原图');await click('确认基准');await see('已设为基准');
    await click('对比 · 切片预览');await see('有变化，需核对');
    await click('查看对比图');
    await root.getByText('差异 · 查看原图').waitFor();
    await shot('visual');
    const story=page.locator('.workbench-version-story').first();
    if(!await story.getByText('核对网页测试').isVisible()) await story.locator('.wb-story-toggle').click();
    await story.getByText('核对网页测试').click();
    await see('构建 web-87');
    await click('开始网页测试');
    await see('第 3 步');await click('查看失败截图');await see('失败现场 · 查看原图');
    await shot('failure');await click('按原构建重试');
    await see('重试来源');await see('模型查询 · 通过');
    await shot('retry');
    await page.setViewportSize({width:390,height:844});
    await shot('mobile');
    assert.equal(await root.evaluate(n=>n.scrollWidth>n.clientWidth+1 || n.getBoundingClientRect().right>innerWidth+1),false);
    await click('查看原任务');await see('第 3 步');
    assert.equal(calls.filter(([m,p])=>m==='POST' && p===web+'/runs').length,2);
    assert.deepEqual(errors,[]);
  }catch(e){
    console.error('HTTP',calls,errors,await root.innerText({timeout:1000}).catch(()=>'missing panel'));
    throw e;
  }
}
(async()=>{
  const browser=await chromium.launch();
  try{await verify(await browser.newPage({viewport:{width:1340,height:960}}));}
  finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
