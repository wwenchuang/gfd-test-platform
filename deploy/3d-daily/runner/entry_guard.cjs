'use strict';
// Runs only at the first home navigation of a verified daily script.
const {setTimeout:wait}=require('node:timers/promises');
const clean=s=>String(s).replace(/[\s“”"'「」]/g,'');
const camera=/^允许智小白3D访问相机[?？]/;
function detect(rows,platform){
  const match=re=>rows.filter(r=>re.test(clean(r.text)));
  const update=match(/^发布新版本啦[！!]?$/);
  if(update.length || match(/^立即更新$/).length){
    const later=match(/^下次再说$/),now=match(/^立即更新$/);
    return update.length===1 && match(/^更新内容$/).length===1 && later.length===1 &&
      now.length===1 && later[0].x>0 && later[0].x<.48 && now[0].x>.52 &&
      later[0].y>update[0].y+.08 && later[0].y<.9 && Math.abs(later[0].y-now[0].y)<.02 &&
      !match(/不允许|开心收下|允许访问|强制更新/).length ?
      {kind:'update',x:later[0].x,y:later[0].y} : {kind:'update',blocked:true};
  }
  if(platform==='ios'){
    const titles=match(camera);
    if(!titles.length)return null;
    const yes=match(/^允许$/),no=match(/^不允许$/);
    return titles.length===1 && yes.length===1 && no.length===1 && yes[0].x>no[0].x &&
      Math.abs(yes[0].y-no[0].y)<.03 && yes[0].y>titles[0].y ?
      {kind:'camera'} : {kind:'camera',blocked:true};
  }
  const title=match(/恭喜完成新成就/);
  if(!title.length)return null;
  const cross=match(/^[×✕✖xX]$/).filter(r=>r.x>title[0].x+.16 && Math.abs(r.y-title[0].y)<.045);
  const reward=match(/^开心收下$/);
  return title.length===1 && reward.length===1 && reward[0].y>title[0].y+.2 &&
    cross.length===1 && match(/勋章/).length && cross[0].x<1 && cross[0].y>0 ?
    {kind:'achievement',x:cross[0].x,y:cross[0].y} : {kind:'achievement',blocked:true};
}
// Retry capture only. Never replay taps or accept stale coordinates.
function freshRead(read,signal,clock=Date.now){
  return async()=>{
    for(let i=0;i<2;i++){
      signal?.throwIfAborted();
      const at=clock();
      try{
        const rows=await read();
        signal?.throwIfAborted();
        if(Array.isArray(rows) && rows.length && clock()-at<=4200)return rows;
      }catch(e){signal?.throwIfAborted();}
    }
    throw Error('ZXB_ENTRY_BLOCKED capture');
  };
}
async function recover({phone,platform,read,signal,sleep=wait,seen=new Set(),clock=Date.now,refresh=false}){
  let initial;
  try { initial=detect(await read(),platform); }
  catch(e){signal?.throwIfAborted();throw Error('ZXB_ENTRY_BLOCKED capture');}
  if(!initial)return;
  const {kind}=initial;
  const stop=()=>{throw Error('ZXB_ENTRY_BLOCKED '+kind);};
  try{
    if(initial.blocked || seen.has(kind))stop();
    seen.add(kind);
    const size=kind==='camera'?null:await phone.size();
    let at=clock(), next=detect(await read(),platform);
    if(!next||next.blocked||next.kind!==kind)stop();
    if(refresh && clock()-at>4200){
      initial=detect(await read(),platform);
      if(!initial||initial.blocked||initial.kind!==kind)stop();
      at=clock();
      next=detect(await read(),platform);
    }
    if(!next||next.blocked||next.kind!==kind||clock()-at>4200)stop();
    signal?.throwIfAborted();
    if(kind==='camera'){
      const alert=await phone.runWdaRequest('GET','/alert/text');
      if(!camera.test(clean(alert?.value??alert)))stop();
      signal?.throwIfAborted();
      await phone.runWdaRequest('POST','/alert/accept',{name:'允许'});
    }else{
      if(!(size.width>0&&size.height>0)||Math.hypot(next.x-initial.x,next.y-initial.y)>.012)stop();
      const x=Math.round(size.width*next.x), y=Math.round(size.height*next.y);
      if(platform==='ios')await phone.tap(x,y);
      else await phone.tapPoint({x,y});
    }
    // An achievement can be delivered after the home feed first becomes visible.
    let cleanFrames=0;
    const required=kind==='update'?3:1;
    for(let i=0;i<required+2;i++){
      await sleep(cleanFrames?950:380,undefined,{signal});
      const rows=await read();
      const following=detect(rows,platform);
      if(following && cleanFrames && seen.has(following.kind))stop();
      if(following && !seen.has(following.kind)){
        let first=true;
        const rest=await recover({phone,platform,signal,sleep,seen,refresh,clock,read:()=>{
          if(first){first=false;return rows;}
          return read();
        }});
        if(!rest)stop();
        return kind+'+'+rest;
      }
      if(rows?.length && !following &&
          rows.filter(r=>/^(创作|我的|成长|广场|首页|[AＡ][Iil]建模|印章|推荐|趣味拼图)$/.test(clean(r.text))).length>=2 &&
          !rows.some(r=>/访问相机|不允许|开心收下|下次再说|立即更新/.test(clean(r.text)))){
        if(++cleanFrames>=required)return kind;
      }else cleanFrames=0;
    }
    stop();
  }catch(e){
    signal?.throwIfAborted();
    if(e.message==='ZXB_ENTRY_BLOCKED capture')throw e;
    stop();
  }
}
// D44 verifies history for a single device. Only interact with the read-only
// record filter. Never use the device manager, a card, or a default selection.
const target='EP3-9888E0094F2A';
function historyControl(rows,menu){
  const only=re=>rows.filter(r=>re.test(clean(r.text)));
  const header=only(/^打印记录$/).filter(r=>r.y<.14);
  // Vision sometimes joins the funnel glyph to the label as 子. Never tap it.
  const hasFilter=only(/^子?筛选$/).filter(r=>r.x>.72&&r.y<.22);
  const devices=only(/^E(?:plus|P[0-9]+|Pone(?:Pro)?)-[0-9A-Z]{12}[~～∨⌄、]?$/i);
  if(menu){
    // A device can have a custom display name. Row geometry is sufficient for
    // scrolling; tapping still requires the exact unaliased EP3 label twice.
    const list=only(/^[^<>]{1,32}-[0-9A-Z]{12}$/i).filter(r=>r.y>.195 && r.y<.46 && r.x>.1 && r.x<.7).sort((a,b)=>a.y-b.y);
    if(header.length!==1||hasFilter.length!==1||list.length<2||
       only(/绑定设备|解绑|设为默认|确认打印|开始打印/).length)return null;
    const choices=list.filter(r=>clean(r.text)===target);
    if(choices.length===1 && only(/9888E0094F2A/).length===1)return choices[0];
    if(choices.length || only(/9888E0094F2A/).length || list.length<3 ||
       list.some((r,i)=>i && (r.y-list[i-1].y<.04 || r.y-list[i-1].y>.085)))return null;
    return {scroll:true,text:list.map(r=>clean(r.text).slice(-12)).join('|'),x:list[1].x,y:list.at(-1).y,end:list[0].y};
  }
  if(devices.some(r=>r.y>.21 && r.y<.46))return null;
  const labels=devices.filter(r=>r.y>.115&&r.y<.21&&r.x<.65);
  if(header.length!==1||hasFilter.length!==1||labels.length!==1||
     Math.abs(labels[0].y-hasFilter[0].y)>.025||!only(/打印编号/).length)return null;
  return clean(labels[0].text).startsWith(target)?'ready':labels[0];
}
// A busy iOS worker can spend most of the freshness window on text recognition.
// Renew the timestamp only after capturing an identical entire image, never by
// matching a title, a crop or an old OCR result against itself.
function historyReader(capture,recognize,signal,clock=Date.now){
  let sampledAt;
  const read=async()=>{
    for(let i=0;i<2;i++){
      signal?.throwIfAborted();
      try{
        let at=clock();
        const image=await capture();
        signal?.throwIfAborted();
        if(typeof image!=='string'||!image)continue;
        const rows=await recognize(image);
        signal?.throwIfAborted();
        if(!Array.isArray(rows)||!rows.length)continue;
        if(clock()-at>4200){
          at=clock();
          const current=await capture();
          signal?.throwIfAborted();
          if(current!==image||clock()-at>4200)continue;
        }
        sampledAt=at;
        return rows;
      }catch(e){signal?.throwIfAborted();}
    }
    throw Error('ZXB_ENTRY_BLOCKED capture');
  };
  read.sampledAt=()=>sampledAt;
  return read;
}
async function selectHistory({phone,platform,read,sleep=wait,signal,clock=Date.now}){
  const size=await phone.size();
  const seen=new Set();
  let menu=false;
  while(true){
    let first=historyControl(await read(),menu);
    for(let retry=0;!first && retry<3;retry++){
      await sleep(500,undefined,{signal});
      first=historyControl((await read())||[],menu);
    }
    if(first==='ready')return false;
    if(!first)throw Error('ZXB_ENTRY_BLOCKED history');
    const at=clock(), second=historyControl((await read())||[],menu);
    if(!first||!second||second==='ready'||second.text!==first.text||clock()-(read.sampledAt?.()??at)>4200||
        ![first,second].every(r=>r.x>0&&r.x<.9&&r.y>0&&r.y<1)||
        Math.hypot(first.x-second.x,first.y-second.y)>.01)throw Error('ZXB_ENTRY_BLOCKED history');
    const x=Math.round(second.x*size.width),y=Math.round(second.y*size.height);
    if(first.scroll||second.scroll){
      if(!menu||!first.scroll||!second.scroll||Math.abs(first.end-second.end)>.01||
         seen.size>=4||seen.has(second.text))throw Error('ZXB_ENTRY_BLOCKED history');
      seen.add(second.text);
      signal?.throwIfAborted();
      // Keep the gesture between visible device labels, with overlapping pages.
      await phone.swipePoint({x,y},{x,y:Math.round((second.end+.015)*size.height)},620);
      await sleep(750,undefined,{signal});
      continue;
    }
    signal?.throwIfAborted();
    if(platform==='ios')await phone.tap(x,y);
    else await phone.tapPoint({x,y});
    await sleep(750,undefined,{signal});
    if(menu)break;
    menu=true;
  }
  for(let i=0;i<3;i++){
    if(historyControl(await read(),false)==='ready')return true;
    await sleep(450,undefined,{signal});
  }
  throw Error('ZXB_ENTRY_BLOCKED history');
}
async function stableWorks(read,sleep=wait,signal){
  let previous;
  for(let i=0;i<5;i++){
    await sleep(i?350:800,undefined,{signal});
    const rows=await read();
    const works=rows.filter(r=>clean(r.text)==='作品');
    const current=works.length===1 && rows.some(r=>clean(r.text)==='我的设备' && r.y<works[0].y)
      ?works[0]:null;
    if(previous&&current&&Math.hypot(previous.x-current.x,previous.y-current.y)<.01)return;
    previous=current;
  }
  throw Error('ZXB_ENTRY_BLOCKED layout');
}
function scopeSearchWait(prompt,platform,key){
  if(platform==='android' && key==='D42' &&
     prompt==='仍在创作记录，搜索框显示「搜索创作标题」占位文字，没有已输入的「版」字，恢复显示「UI自动化硬币」记录'){
    return prompt+'。输入内容只核对页面上方搜索框，区分输入法候选、剪贴板建议和列表标题。仍须同时核对占位文字和列表恢复。';
  }
  return prompt;
}
// Check data after selecting the device, before operating the filter.
// Unknown OCR text cannot establish business failure or justify tapping a card.
function historySample(rows, owner){
  if (!owner || historyControl(rows,false)!=='ready') return 'unreadable';
  const dates=rows.filter(r=>/^20[0-9]{2}-[0-9]{2}-[0-9]{2}[0-9]{2}:[0-9]{2}:[0-9]{2}$/.test(clean(r.text)));
  const names=dates.flatMap(t=>rows.filter(r=>r.x<.55 && r.y-t.y>.025 && r.y-t.y<.09))
    .map(r=>clean(r.text).replace(/^[•·●]+/,'')).filter(Boolean);
  if (!names.length) return 'unreadable';
  return names.some(name=>name!==owner)?'ready':'sample';
}
function install(agent,sharp,platform){
  require(process.env.ZXB_ENTRY_BASE).install(agent,sharp,platform);
  const phone=platform==='ios'?(agent.interface??agent.page):agent.page;
  const {readText}=require('./frame_ocr.cjs');
  const refresh=process.env.ZXB_SAMPLE_GUARD==='1';
  const reader=(read,signal)=>refresh?freshRead(read,signal):read;
  let checked=false, historyChecked=false;
  const originalWait=agent.aiWaitFor.bind(agent);
  agent.aiWaitFor=async function(prompt,...args){
    if(!historyChecked && process.env.ZXB_ENTRY_HISTORY==='1' && typeof prompt==='string' &&
        prompt.startsWith('打印记录页当前设备完整显示 '+target)){
      historyChecked=true;
      const signal=args[0]?.abortSignal??args[0]?.signal;
      let frame;
      const capture=async()=>{signal?.throwIfAborted();frame=await phone.screenshotBase64();return frame;};
      const read=refresh && platform==='ios' ?
        historyReader(capture,image=>readText(image,10000),signal) :
        reader(async()=>readText(await capture(),4500),signal);
      await wait(900,undefined,{signal});
      let selected;
      try {
        selected=await selectHistory({phone,platform,signal,read});
      } catch(e){
        signal?.throwIfAborted();
        if(frame)await agent.recordToReport('打印记录筛选受阻',{
          content:'未能确认指定设备的历史记录，停止操作',
          screenshots:[{base64:frame,description:'最后一次筛选核对'}],
        });
        throw e;
      }
      if(process.env.ZXB_HISTORY_OWNER){
        const sample=historySample(await read(),process.env.ZXB_HISTORY_OWNER);
        if(sample!=='ready'){
          await agent.recordToReport('打印记录对照样本待核',{
            content:sample==='sample'?'首屏缺少不同显示名的对照记录':'日期或记录归属无法确认',
            screenshots:[{base64:frame,description:'筛选前记录'}]});
          throw Error(sample==='sample'?'ZXB_DATA_SAMPLE D44':'ZXB_DATA_UNREADABLE D44');
        }
      }
      if(selected){
        process.stdout.write('ZXB_ENTRY_RECOVERED history\n');
        await agent.recordToReport('打印记录已筛选指定设备',{content:target,screenshots:[{base64:frame,description:'筛选回读'}]});
      }
    }
    return originalWait(scopeSearchWait(prompt,platform,process.env.ZXB_ENTRY_CASE),...args);
  };
  const original=agent.aiTap.bind(agent);
  agent.aiTap=async function(prompt,...args){
    if(!checked){
      checked=true;
      if(typeof prompt==='string' && /底部导航|底部.*我的/.test(prompt)){
        const signal=args[0]?.abortSignal??args[0]?.signal;
        let frame;
        const read=reader(async()=>{signal?.throwIfAborted();frame=await phone.screenshotBase64();return readText(frame,4500);},signal);
        await wait(450,undefined,{signal});
        const kind=await recover({phone,platform,signal,read,refresh});
        if(kind){
          process.stdout.write('ZXB_ENTRY_RECOVERED '+kind+'\n');
          await agent.recordToReport('启动遮挡已解除',{content:kind.split('+').map(key=>({
            camera:'已核实智小白 3D 相机授权',update:'已选择下次再说，未升级',achievement:'已关闭成就弹窗，未点击领取'
          })[key]).join('，'),
            screenshots:[{base64:frame,description:'恢复后重新取图'}]});
        }
        signal?.throwIfAborted();
      }
    }
    if(platform==='ios' && prompt==='个人内容区的「作品」标签'){
      // The asynchronously loaded medal card moves Works down after first paint.
      await stableWorks(async()=>readText(await phone.screenshotBase64(),4500),wait,
        args[0]?.abortSignal??args[0]?.signal);
    }
    return original(prompt,...args);
  };
}
module.exports={historyReader,freshRead,historySample,install,detect,recover,selectHistory,stableWorks,scopeSearchWait};
