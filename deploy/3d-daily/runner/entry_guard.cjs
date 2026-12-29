'use strict';
// Runs only at the first home navigation of a verified daily script.
const {setTimeout:wait}=require('node:timers/promises');
const clean=s=>String(s).replace(/[\s“”"'「」]/g,'');
const camera=/^允许智小白3D访问相机[?？]/;
function detect(rows,platform){
  const match=re=>rows.filter(r=>re.test(clean(r.text)));
  if(platform==='ios' && match(/^(电池电量不足|低电量提醒|电量不足)$/).length)return {kind:'battery',blocked:true};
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
async function recover({phone,platform,read,signal,sleep=wait,seen=new Set(),clock=Date.now,refresh=false,allowCamera=true}){
  let initial;
  try { initial=detect(await read(),platform); }
  catch(e){signal?.throwIfAborted();throw Error('ZXB_ENTRY_BLOCKED capture');}
  if(!initial)return;
  const {kind}=initial;
  const stop=()=>{throw Error('ZXB_ENTRY_BLOCKED '+kind);};
  try{
    if(initial.blocked || seen.has(kind) || (kind==='camera' && !allowCamera))stop();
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
        const rest=await recover({phone,platform,signal,sleep,seen,refresh,allowCamera,clock,read:()=>{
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
  // Vision sometimes joins the funnel glyph to the label as 子 or 了. Never tap it.
  const hasFilter=only(/^[子了]?筛选$/).filter(r=>r.x>.72&&r.y<.22);
  // Vision can join the disclosure glyph to this exact history header.
  // Keep the menu choices, device identity and all other labels unchanged.
  const devices=rows.filter(r=>(!menu && r.y>.115 && r.y<.21 && r.x<.65 &&
    String(r.text).trim()===target+'v') || /^E(?:plus|P[0-9]+|Pone(?:Pro)?)-[0-9A-Z]{12}[~～∨⌄、]?$/i.test(clean(String(r.text).replace(/\s+[vV]$/,''))));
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
function recordCapture(event){
  process.stdout.write('ZXB_READ_RETRY '+JSON.stringify(event)+'\n');
}
function historyReader(capture,recognize,signal,clock=Date.now,diagnose=recordCapture,recoverSlow=false){
  let sampledAt;
  const read=async()=>{
    let limit=2;
    for(let i=0;i<limit;i++){
      signal?.throwIfAborted();
      const start=clock();
      let at=start, reason='capture';
      const missed=kind=>{
        // A cold recognizer may finish after the screen changed. Discard
        // its rows and take one last fresh sample, never a second action.
        if(recoverSlow && i===1 && ['ocr_terminated','changed','slow'].includes(kind))limit=3;
        diagnose({attempt:i+1,reason:kind,ms:clock()-start});
      };
      try{
        const image=await capture();
        signal?.throwIfAborted();
        if(typeof image!=='string'||!image){missed('capture');continue;}
        reason='ocr';
        const rows=await recognize(image,i);
        signal?.throwIfAborted();
        if(!Array.isArray(rows)||!rows.length){missed('empty');continue;}
        if(clock()-at>4200){
          at=clock();
          reason='capture';
          const current=await capture();
          signal?.throwIfAborted();
          if(current!==image){missed('changed');continue;}
          if(clock()-at>4200){missed('slow');continue;}
        }
        sampledAt=at;
        return rows;
      }catch(e){
        signal?.throwIfAborted();
        missed(reason==='ocr' && e?.killed && e.signal==='SIGTERM'?'ocr_terminated':reason);
      }
    }
    throw Error('ZXB_ENTRY_BLOCKED capture');
  };
  read.sampledAt=()=>sampledAt;
  return read;
}
async function selectHistory({phone,platform,read,sleep=wait,signal,clock=Date.now}){
  const size=await phone.size();
  const seen=new Set();
  let menu=false, moving=0;
  while(true){
    let first=historyControl((await read())||[],menu);
    for(let retry=0;!first && retry<3;retry++){
      await sleep(500,undefined,{signal});
      first=historyControl((await read())||[],menu);
    }
    if(first==='ready')return false;
    if(!first)throw Error('ZXB_ENTRY_BLOCKED history');
    const at=clock(), second=historyControl((await read())||[],menu);
    if(!first||!second||second==='ready'||second.text!==first.text||clock()-(read.sampledAt?.()??at)>4200||
        ![first,second].every(r=>r.x>0&&r.x<.9&&r.y>0&&r.y<1)||
        Math.hypot(first.x-second.x,first.y-second.y)>.01){
      // The overlay can still be settling. Discard both positions. Retry only
      // observation of the same row, never the preceding gesture.
      if(menu && second && first.text===second.text && moving++<2){
        await sleep(350,undefined,{signal});
        continue;
      }
      throw Error('ZXB_ENTRY_BLOCKED history');
    }
    moving=0;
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
function clearedSearch(rows){
  if(!Array.isArray(rows)||pageState(rows)!=='content')return false;
  const has=(re,check)=>rows.some(r=>re.test(clean(r.text)) && check(r));
  if(!has(/^[<＜〈‹]?创作记录$/,r=>r.y<.115 && r.x<.65))return false;
  const fields=rows.filter(r=>r.y>=.115 && r.y<.17 && r.x>.08 && r.x<.92);
  // iOS OCR may return the magnifier as a separate box to the left of the placeholder.
  if(fields.length===2){
    const [icon,label]=fields.sort((a,b)=>a.x-b.x);
    if(icon.x>=.14 || label.x<=.18 || Math.abs(icon.y-label.y)>.01 ||
       !/^[QO〇]$/.test(clean(icon.text)) || !/^搜索创作标题[~～]?$/.test(clean(label.text)))return false;
  }else if(fields.length!==1 || !/^[QO〇]?搜索创作标题[~～]?$/.test(clean(fields[0].text)))return false;
  if(rows.some(r=>/未找到相关创作记录|网络异常|加载失败|加载中/.test(clean(r.text))))return false;
  return true;
}
function keyboard(rows){
  return rows.filter(r=>r.y>.67 && /^[a-z]$/i.test(clean(r.text))).length>=3 ||
    rows.some(r=>r.y>.7 && /^(换行|英中|中英|[?？]123)$/.test(clean(r.text)));
}
function hiddenByIme(rows){
  return clearedSearch(rows) && keyboard(rows) &&
    rows.some(r=>r.y>.2 && r.y<.62 && clean(r.text)==='自由创作');
}
function searchRestored(rows){
  if(!clearedSearch(rows))return false;
  return rows.some(r=>{
    if(r.y<=.18 || r.x>=.6 || clean(r.text)!=='UI自动化硬币')return false;
    if(r.y<.665)return true;
    return !keyboard(rows) && r.y<.94 &&
      rows.some(s=>clean(s.text)==='自由创作' && Math.abs(r.x-s.x)<.1 && s.y>r.y && s.y-r.y<.06);
  });
}
async function androidKey(key,signal){
  const {ADB_BIN,ANDROID_SERIAL}=process.env;
  if(!ANDROID_SERIAL || !['keyboard','list'].includes(key))throw Error('ZXB_UNCONFIRMED phone');
  const run=require('node:util').promisify(require('node:child_process').execFile);
  const command="dumpsys activity activities | awk '/mResumedActivity:/ {n++; if ($0 ~ / u0 com[.]kfb[.]model\\//) ok++} END {exit !(n==1 && ok==1)}' && "+
    (key==='keyboard'?"dumpsys input_method | grep -qw 'mInputShown=true' && ":"")+'input keyevent KEYCODE_BACK';
  await run(ADB_BIN||'adb',['-s',ANDROID_SERIAL,'shell',command],{timeout:3600,signal});
}
function selectedPrinter(rows){
  const only=(label,match)=>rows.filter(r=>clean(r.text)===label && match(r));
  const badge=only('当前设备',r=>r.x>.72 && r.y<.21);
  const id=only(target,r=>r.x<.7 && r.y>.1 && r.y<.22);
  return only('我的设备',r=>r.y<.12).length===1 && only('添加设备',r=>r.y>.86).length===1 &&
    badge.length===1 && id.length===1 && rows.filter(r=>clean(r.text).includes('9888E0094F2A')).length===1 &&
    Math.abs(badge[0].y-id[0].y)<.035 && !rows.some(r=>/^(确认|取消|确定|绑定设备|解除绑定)$/.test(clean(r.text)));
}
function verifiedCard(rows){
  const labels=rows.map(r=>clean(r.text));
  if(!['当前设备','耗材颜色','更多设置'].every(s=>labels.includes(s)) ||
     labels.some(t=>/打印中|工作中|取消打印|暂停打印|确认|绑定设备|立即更新/.test(t)))return null;
  const ids=rows.filter(r=>r.x>.12 && r.x<.68 && r.y>.1 && r.y<.18 &&
    /^(?:EP3-9888E00(?:[.。]{2,3}|…)|EP3-9888E0094F2A[、]?)$/.test(clean(r.text)));
  return ids.length===1?ids[0]:null;
}
async function verifyCurrent(agent,phone,signal){
  let frame;
  const read=historyReader(async()=>frame=await phone.screenshotBase64(),
    image=>require('./frame_ocr.cjs').readText(image,4500),signal);
  const size=await phone.size();
  const first=verifiedCard(await read()), at=Date.now(), second=verifiedCard(await read());
  if(!first || !second || first.text!==second.text || Math.hypot(first.x-second.x,first.y-second.y)>.01 ||
    Date.now()-at>4200)throw Error('ZXB_UNCONFIRMED card');
  signal?.throwIfAborted();
  await phone.tapPoint({x:Math.round(second.x*size.width),y:Math.round(second.y*size.height)});
  await wait(1100,undefined,{signal});
  if(!selectedPrinter(await read()) || !selectedPrinter(await read()))throw Error('ZXB_UNCONFIRMED current');
  const evidence=frame;
  await androidKey('list',signal);
  await wait(850,undefined,{signal});
  if(!verifiedCard(await read()))throw Error('ZXB_UNCONFIRMED return');
  await agent.recordToReport('指定设备完整编号核对',{content:'当前设备标记同行完整显示 '+target+'，已返回设备详情',
    screenshots:[{base64:evidence,description:'当前设备选中行'},{base64:frame,description:'返回后设备详情'}]});
  process.stdout.write('ZXB_CURRENT_VERIFIED '+target+'\n');
}
async function verifySearchClear(read,signal,sleep=wait){
  if(!searchRestored(await read()))return false;
  await sleep(320,undefined,{signal});
  const rows=await read();
  signal?.throwIfAborted();
  return searchRestored(rows);
}
// Keep the comparison within this single execution. Never put OCR text into model prompts.
const searchStages=new Map([
  ['创作记录页面，搜索框为空，列表有「UI自动化硬币」记录','start'],
  ['搜索框仅有单字「版」，结果至少一条「Q版硬币」，所有可见结果标题都含「版」，不含「UI自动化硬币」','filtered'],
  ['仍在创作记录，搜索框显示「搜索创作标题」占位文字，没有已输入的「版」字，恢复显示「UI自动化硬币」记录','clear'],
  ['仍在创作记录，搜索框已恢复「搜索创作标题」占位文案，列表恢复显示不含「版」字的「UI自动化硬币」记录，未找到相关创作记录提示已消失','restore'],
  ['创作记录页顶部搜索框为空，显示「搜索创作标题」，下方按月份或今天分组展示创作记录，包含「UI自动化硬币」','return'],
  ['搜索框已清空，灰色占位文字以「搜索创作标题」开头，末尾可有波浪号，列表恢复显示UI自动化硬币','clear'],
  ['仍在创作记录，键盘已收起，搜索框已清空，灰色占位文字以「搜索创作标题」开头，末尾可有波浪号，列表恢复显示不含「版」字的「UI自动化硬币」记录，未找到相关创作记录提示已消失','restore'],
  ['重新进入创作记录，搜索框已清空，灰色占位文字以「搜索创作标题」开头，末尾可有波浪号，按今天或月份分组显示UI自动化硬币','return'],
]);
function searchPrompt(stage,prompt){
  const scope='。只核对应用顶部搜索框和记录列表，忽略输入法候选、剪贴板建议和键盘字符。网络错误或内容不可辨认均不通过。';
  if(stage==='start')return '创作记录页面，搜索框显示搜索创作标题占位文字，列表同时有含「版」和不含「版」的记录'+scope;
  if(stage==='filtered')return '搜索框仅有单字「版」，结果至少一条，所有可见结果标题都含「版」，无不含「版」的记录'+scope;
  // Clearing removes the filter. A mixed list is expected. searchComparison
  // independently checks the exact control sampled before the search.
  const visible=prompt.replace(/(?:不含「版」字的)?「?UI自动化硬币」?(?:记录)?/, '创作记录');
  return visible+'。列表中至少一条记录的标题不含「版」，其他标题可以含「版」。'+scope.slice(1);
}
function searchComparison(){
  let negative,positive;
  return (stage,rows)=>{
    const hit=stage==='filtered';
    if(!hit && !clearedSearch(rows))throw Error('ZXB_SEARCH not_clear');
    if(hit && (pageState(rows)!=='content' || rows.some(r=>/未找到相关创作记录/.test(r.text))))
      throw Error('ZXB_SEARCH no_results');
    const cutoff=keyboard(rows) ? .64 : .995;
    const labels=rows.filter(r=>r.y>.2 && r.y<cutoff && r.x<.55 && clean(r.text)==='自由创作');
    const titles=labels.map(label=>{
      const names=rows.filter(r=>r.x<.61 && r.x>.06 && label.y-r.y>.017 && label.y-r.y<.048);
      return names.length===1?String(names[0].text).trim():'';
    });
    const readable=t=>t && !/…|\.\.\.|[\r\n]|^(?:今天|自由创作|管理|\d+年\d+月)$/.test(t);
    if(stage==='start'){
      negative=titles.find(t=>readable(t)&&!t.includes('版'));
      positive=titles.find(t=>readable(t)&&t.includes('版'));
      if(!negative || !positive)throw Error('ZXB_SEARCH sample');
    }else if(!negative || !positive)throw Error('ZXB_SEARCH order');
    else if(hit){
      if(!titles.includes(positive)||!titles.every(t=>t.includes('版')))throw Error('ZXB_SEARCH mismatch');
    }else if(!titles.includes(negative))throw Error('ZXB_SEARCH lost_sample');
  };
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
const independent = new Set(['D01','D04','D05','D06','D14','D21','D22','D27','D32','D56']);
const settings = new Set(['D53','D63','D64','D65']);
const versionPrefix='智小白3D设置页同时有个人资料、账户安全和「版本」，版本一行右侧的完整版本号是 ';
const recent='最近打印区域有标题为「文字建模」的记录，右侧有「查看全部」，记录以卡片下方名称识别';
const recentBack='当前设备卡片显示绿色「在线」和「空闲」，下方同时有耗材颜色、自检校准和更多设置入口，最近打印区域恢复，';
const records='打印记录页当前设备完整显示 EP3-9888E0094F2A，至少一张记录含任务状态、时间和打印编号，无错误提示';
const firstRecord=records+'，列表首条名称与最近打印的「文字建模」一致';
const recentContent='最近打印区域第一张卡片下方有完整可读的模型名，右侧有「查看全部」';
const coinReply='本次硬币助手回复显示主体、细节、用途三个标签，正下方有一个可继续生成的长按钮。出现购买、额度不足或扣费提示时停止';
const emptyConversation='当前为可编辑的空白创作会话，输入区域没有预填文字、用户消息或已生成模型，未提示付费或余额不足';
const scanReturn='已返回「上传照片」，空框内仍有「点击上传照片」，下方是「选图建议」，未生成照片';
const lessonEnd='系统播放器中的智小白片尾，左下角已播 0:14，右下角剩余 -0:00 或 0:00，左上角圆形关闭叉号可见';
const replayEnd='本节取放打印平台教学视频自然播放结束，出现圆形重播标记和重播文字';
const recommendation='当前设备的「今天想打印点什么」下方第一张卡片有清晰的模型封面和模型名，下面还有最近打印区域';
const recommendationDetail='只核对详情页顶部大图下的主模型。标题清晰，中部「模型文件」卡片中的文件名包含有效扩展名，预计打印用时、材料克数和按 X、Y、Z 标出的三项毫米尺寸均大于零';
const journeyChecks={
  D62:new Map([
    ['详情页顶部大图下方有主模型标题，中部「模型文件」卡片已显示文件名、材料和三轴尺寸',
     '详情页顶部大图下有主模型标题，打印分盘或模型文件区域至少一张卡片已加载，页面无错误提示'],
    [recommendationDetail,'主模型大图和标题清晰，打印分盘或模型文件区域至少一张卡片有实际模型缩略图和名称，不能用下方其他推荐替代，没有加载失败或空白占位']
  ]),
  D06:new Map([
    ['「模型文件」列表中只有一行完整文件名为「保龄球套装2.stl」或「保龄球套装2」，缩略图为单个带指孔的球，同一行完整显示 X、Y、Z 三轴尺寸各为 22 mm',
     '「模型文件」列表允许同时显示其他文件。主名完整等于「保龄球套装2」（可带 .stl）的匹配行必须唯一，该行缩略图为单个带指孔的球，同一行 X、Y、Z 三轴尺寸清晰且均为正数'],
    ['模型文件中刚核对的单球文件行，主名保龄球套装2，三轴各22mm且缩略图只有单个带指孔的球',
     '模型文件中唯一主名为保龄球套装2、缩略图只有单个带指孔的球的文件行，不能选择球瓶或整套'],
    ...['构建板只显示一个保龄球球体，没有球瓶。底部缩放为 100%，模型尺寸 X、Y、Z 各为22mm，三项必须清晰可读。',
        '构建板内仅有一个选中的保龄球球体，没有球瓶。底部缩放为 100%，「模型尺寸」完整显示 X、Y、Z 三轴的数值各为 22 mm；三个数值都清楚可见。']
      .map(p=>[p,'构建板只有一个保龄球球体，没有球瓶。底部缩放为 100%，X、Y、Z 三轴尺寸清晰可读且均为正数，页面无加载错误'])
  ]),
  D58:new Map([[recent,recentContent],[recentBack+recent,recentBack+recentContent],
               [firstRecord,records+'，列表首条记录的模型名清晰可读']]),
  D59:new Map([[lessonEnd,'取放打印平台教学视频已播完，系统播放器显示已播时长大于零、剩余为 0:00 或 -0:00，左上角关闭按钮可见。仅出现智小白标志不算结束'],
    ['教学片尾中央是三角形播放键，已经播放 0:14，剩余 -0:00 或 0:00，画面是智小白片尾',
     '教学片尾显示播放键，已播时长大于零，剩余为 0:00 或 -0:00，画面是智小白片尾，不能是暂停在中途']])
};
function dailyPrompt(key,prompt,version){
  if(typeof prompt!=='string')return prompt;
  if(['D46','D47','D58','D62'].includes(key) && prompt.startsWith('当前设备卡片显示绿色「在线」和「空闲」，下方同时有耗材颜色、自检校准和更多设置入口')){
    const adjusted=journeyChecks[key]?.get(prompt)??prompt;
    return adjusted.replace('显示绿色「在线」和「空闲」','设备名下有表示在线的绿色状态点及「空闲」，没有离线或工作中标志');
  }
  if(key==='D62' && (
      prompt==='已返回当前设备，显示在线、空闲、耗材颜色、更多设置和最近打印，今天想打印点什么区域的第一张卡片有模型名与封面' ||
      prompt==='已返回当前设备，显示设备名下有表示在线的绿色状态点及「空闲」，没有离线或工作中标志、耗材颜色、更多设置和最近打印，今天想打印点什么区域的第一张卡片有模型名与封面'))
    return '已返回当前设备，设备名称下方有绿色在线状态点，状态文字为空闲。页面同时可见「耗材颜色」「更多设置」和「最近打印」。「今天想打印点什么」下方第一张卡片显示模型名与封面。离线、工作中或状态无法辨认均不通过。';
  if(key==='D07' && prompt===emptyConversation)
    return prompt+'。只读取应用内描述输入框及对话区，灰色占位提示不算输入。排除系统输入法候选栏与剪贴板。输入框被遮挡、已有实际内容或无法辨认时不能通过。';
  if(journeyChecks[key]?.has(prompt))return journeyChecks[key].get(prompt);
  if(independent.has(key) && prompt==='首页设备栏完整显示 EP3-9888E0094F2A、顶部放大镜及扫一扫图标，「发现新模型」与「立即查看」提示已收起')
    return '已进入智小白3D首页，没有登录或注册提示，顶部放大镜及扫一扫图标可见，「发现新模型」与「立即查看」提示已收起';
  if(key==='D02' && prompt==='首页快捷区有 AI 建模、印章和益智拼图，顶部显示 EP3-9888E0094F2A，个人页已收起')
    return '首页快捷区有 AI 建模、印章和益智拼图，个人页已收起，未显示登录或注册提示';
  if(settings.has(key) && prompt.startsWith(versionPrefix)){
    if(!/^[0-9]+(?:\.[0-9]+){1,3}$/.test(version||''))throw Error('ZXB_ENTRY_BLOCKED version');
    return prompt.replace(/完整版本号是 [0-9.]+，/, '完整版本号是 '+version+'，');
  }
  if(key==='D41'){
    // Match only the two released forms. The sample's slicing parameters vary by printer.
    if(prompt==='可爱套娃模型文件区域显示套娃.stl' ||
       prompt==='可爱套娃详情的打印分盘区域可见名为「套娃」的分盘，能看到预计用料和三轴尺寸')
      return '可爱套娃详情的打印分盘区域已加载，能看到「套娃」分盘';
    if(prompt==='可爱套娃详情的收藏星标为橙色实心，套娃.stl 文件的尺寸为47mm、47mm、77mm，预计用料63g' ||
       prompt==='可爱套娃详情的收藏星标为橙色实心，打印分盘共1个，分盘显示名为「套娃」，同一分盘尺寸依次为47mm、47mm、77mm，预计用料57.8g')
      return '可爱套娃详情的收藏星标为橙色实心（已收藏），打印分盘区域可见「套娃」分盘，页面没有加载失败提示';
  }
  return prompt;
}
function pageState(rows){
  if(!rows?.length)return 'unknown';
  if(rows.some(r=>/数据加载失败|网络连接失败|无法连接到网络/.test(clean(r.text))))return 'error';
  if(rows.some(r=>/^(正在)?加载中[.。…]*$/.test(clean(r.text))))return 'loading';
  return 'content';
}
function versionRow(rows){
  const labels=rows.filter(r=>clean(r.text)==='版本' && r.x<.5);
  if(labels.length!==1)return null;
  const values=rows.filter(r=>r.x>.5 && Math.abs(r.y-labels[0].y)<.018)
    .map(r=>clean(r.text).replace(/[>›〉]$/,'')).filter(t=>/^[0-9]+(?:\.[0-9]+){1,3}$/.test(t));
  return values.length===1?values[0]:null;
}
// Wrap the existing navigation and per-case adapters, keeping every business step.
const squareDetail='已进入单个广场作品详情，在主作品图或视频旁可见互动数据及可识别的作品说明或关联模型信息';
function bindDaily(agent,key,guard,read,env){
  let first=true, leftEntry=false, recentName, compared=false;
  let recommended;
  const checkSearch=key==='D42' ? searchComparison() : null;
  async function checkRecommendation(prompt,signal){
    const detail=prompt===recommendationDetail;
    if(detail && !recommended)throw Error('ZXB_RECOMMEND order');
    signal?.throwIfAborted();
    const raw=await agent.aiString((detail?'大图下方的主模型标题，不要读取分盘名或文件名':
      '今天想打印点什么区域最左侧第一张推荐封面上的模型名，不要读取最近打印')+
      '。仅返回完整名称原文。截断、空白或无法识别时只返回 NONE。',{abortSignal:signal});
    signal?.throwIfAborted();
    const name=typeof raw==='string'?raw.trim():'';
    if(!name || name.length>120 || /[\r\n…]|\.\.\.|^(?:NONE|null|undefined|未知)$/i.test(name))throw Error('ZXB_RECOMMEND unreadable');
    if(!detail)recommended=name;
    else if(name!==recommended)throw Error('ZXB_RECOMMEND mismatch');
    process.stdout.write('ZXB_RECOMMEND '+(detail?'matched':'captured')+'\n');
  }
  async function checkName(prompt,signal){
    const list=prompt===firstRecord;
    if((list && !recentName) || (prompt===recentBack+recent && !compared))throw Error('ZXB_RECENT order');
    signal?.throwIfAborted();
    // Never interpolate content read from a record into an instruction.
    const raw=await agent.aiString((list?'打印记录列表首条的模型名':'最近打印区域左起第一张卡片下方的模型名')+
      '。只返回完整名称原文，不要附加说明。截断、空白、加载中或无法识别时只返回 NONE。',{abortSignal:signal});
    signal?.throwIfAborted();
    const name=typeof raw==='string'?raw.trim():'';
    if(!name || name.length>120 || /[\r\n…]|\.\.\.|^(?:NONE|null|undefined|未知)$/i.test(name))throw Error('ZXB_RECENT unreadable');
    if(prompt===recent)recentName=name;
    else if(name!==recentName)throw Error('ZXB_RECENT mismatch');
    if(list)compared=true;
  }
  for(const method of ['aiWaitFor','aiTap','aiAssert']){
    const original=agent[method].bind(agent);
    agent[method]=async function(prompt,...args){
      const signal=args[0]?.abortSignal??args[0]?.signal;
      if(first || (!leftEntry && method==='aiTap')){
        if(env.ZXB_BATTERY==='unknown')throw Error('ZXB_ENTRY_BLOCKED power');
        if(Number(env.ZXB_BATTERY)<=20)throw Error('ZXB_ENTRY_BLOCKED battery');
        if(settings.has(key)&&(!env.ZXB_INSTALLED_VERSION||!env.ZXB_INSTALLED_BUILD))
          throw Error('ZXB_ENTRY_BLOCKED version');
        await guard(signal,first);
        first=false;
        if(method==='aiTap')leftEntry=true;
      }
      if(key==='D45' && method==='aiTap' && prompt==='个人页「邀请打印」'){
        const labels=(await read(signal)).map(r=>clean(r.text));
        if(labels.filter(t=>t==='邀请打印').length!==1 ||
            !labels.some(t=>['打印记录','我的设备','服务中心','我的成长','耗材商城'].includes(t)))
          throw Error('ZXB_INVITE unavailable');
      }
      const stage=checkSearch && method!=='aiTap' && searchStages.get(prompt);
      const next=stage ? searchPrompt(stage,prompt) : dailyPrompt(key,prompt,env.ZXB_INSTALLED_VERSION);
      if(next!==prompt)process.stdout.write('ZXB_DAILY_CHECK '+key+' '+method+' '+next+'\n');
      const square=key==='D33' && method==='aiWaitFor' && next===squareDetail;
      const detail=method==='aiWaitFor' && typeof next==='string' &&
        (square || (key==='D06' && next.includes('迷你保龄球套装')) ||
         (key==='D30' && next.startsWith('掐丝珐琅专区中')) ||
         (key==='D41' && next.startsWith('可爱套娃详情的打印分盘')));
      signal?.throwIfAborted();
      let result;
      try{
        if(key==='D59' && method==='aiWaitFor' && [lessonEnd,replayEnd].includes(prompt)){
          args[0]={...args[0],timeoutMs:45000};
        }
        try{
          result=await original(next,...args);
        }catch(e){
          // Re-read only these two views. The preceding send is never replayed.
          const readable=(key==='D16' && prompt===scanReturn) || (key==='D07' && prompt===coinReply);
          if(!readable || method!=='aiWaitFor' ||
             !/^(?:XML parse error: )?Missing (?:required field: )?data-json$/i.test(e.message))throw e;
          signal?.throwIfAborted();
          process.stdout.write('ZXB_READ_RETRY '+key+' response_format\n');
          result=await original(next,...args);
        }
        if(stage){
          signal?.throwIfAborted();
          checkSearch(stage,await read(signal));
          signal?.throwIfAborted();
          process.stdout.write('ZXB_SEARCH_CHECK '+stage+'\n');
        }
        if(key==='D62' && method==='aiAssert' && [recommendation,recommendationDetail].includes(prompt)){
          await checkRecommendation(prompt,signal);
        }
        if(key==='D58' && method==='aiAssert' && journeyChecks.D58.has(prompt)){
          await checkName(prompt,signal);
          process.stdout.write('ZXB_RECENT_CHECK '+(prompt===recent?'captured':prompt===firstRecord?'list':'return')+'\n');
        }
        // Native carousel navigation can bypass aiTap on both phones. The
        // verified customization screen is no longer a launch surface.
        if(key==='D04' && method==='aiAssert' &&
           next==='装扮页面主体分类下可见头部、身体选项及至少一项装扮。')leftEntry=true;
      }catch(error){
        signal?.throwIfAborted();
        if(detail && /waitFor timeout/.test(error.message)){
          let state='unknown';
          try{state=pageState(await read(signal));}catch{signal?.throwIfAborted();}
          // Only recheck a still-loading media view. Never reopen the card.
          if(square && state==='loading'){
            signal?.throwIfAborted();
            process.stdout.write('ZXB_READ_RETRY D33 loading\n');
            try{return await original(next,{...args[0],timeoutMs:8000},...args.slice(1));}
            catch(retryError){
              signal?.throwIfAborted();
              if(!/waitFor timeout/.test(retryError.message))throw retryError;
              error=retryError;
              state=pageState(await read(signal));
              signal?.throwIfAborted();
            }
          }
          if(state==='loading'||state==='error')throw Error('ZXB_PAGE_'+state.toUpperCase()+' '+key+' '+error.message);
        }
        throw error;
      }
      if(method==='aiWaitFor' && settings.has(key) && typeof next==='string' && next.startsWith(versionPrefix)){
        const actual=versionRow(await read(signal));
        if(!actual)throw Error('ZXB_DATA_UNREADABLE version');
        if(actual!==env.ZXB_INSTALLED_VERSION)throw Error('ZXB_VERSION_MISMATCH '+actual+' expected '+env.ZXB_INSTALLED_VERSION);
        await agent.recordToReport('设置页版本核对',{content:actual+' · 安装构建 '+env.ZXB_INSTALLED_BUILD});
      }
      return result;
    };
  }
}

// Keep raw captures for freshness comparison and reports. Only resize the
// retried recognition inputs. Full-frame aspect ratio preserves normalized points.
function entryRead(capture,recognize,signal,resize,recoverSlow=false){
  return historyReader(capture,async (image,retry)=>{
    const input=retry?await resize(image):image;
    signal?.throwIfAborted();
    return recognize(input,recoverSlow?[6500,11000,4200][retry]:6500);
  },signal,Date.now,recordCapture,recoverSlow);
}
function protectDaily(agent,phone,platform,readText,sharp){
  const seen=new Set();
  let frame;
  const capture=async()=>{frame=await phone.screenshotBase64();return frame;};
  const resize=async shot=>{
    const data=/^data:image\/(?:png|jpe?g);base64,(.+)$/s.exec(shot);
    if(!data)return shot;
    const smaller=await sharp(Buffer.from(data[1],'base64'))
      .resize({width:750,withoutEnlargement:true}).png().toBuffer();
    return 'data:image/png;base64,'+smaller.toString('base64');
  };
  const slowEntry=platform==='android' && ['D60','D62'].includes(process.env.ZXB_ENTRY_CASE);
  const reader=(signal,startup=false)=>entryRead(capture,readText,signal,resize,slowEntry && startup);
  const guard=async(signal,first)=>{
    const read=reader(signal,true);
    // The splash screen is not interactive. Never tap through it.
    let rows;
    for(let i=0;i<4;i++){
      if(first||i)await wait(420,undefined,{signal});
      rows=await read();
      if(detect(rows,platform) || rows.some(r=>/^(我的|创作|广场|成长|首页|印章|益智拼图|推荐|个人资料)$/.test(clean(r.text))))break;
      if(i===3)throw Error('ZXB_ENTRY_BLOCKED startup');
    }
    let initial=true;
    const kind=await recover({phone,platform,signal,seen,refresh:true,
      allowCamera:process.env.ZXB_ALLOW_CAMERA==='1',read:async()=>{
        if(initial){initial=false;return rows;}
        return read();
      }});
    if(kind){
      process.stdout.write('ZXB_ENTRY_RECOVERED '+kind+'\n');
      await agent.recordToReport('启动遮挡已解除',{content:kind,screenshots:[{base64:frame,description:'恢复后重新取图'}]});
    }
  };
  bindDaily(agent,process.env.ZXB_ENTRY_CASE,guard,signal=>reader(signal)(),process.env);
}
// Do not forward a planned tap if an iOS banner won the race after locating.
function guardSettingsTap(phone,covered,activeBundle,clock=Date.now){
  const tap=phone.tapPoint.bind(phone);
  phone.tapPoint=async function(point,...args){
    const start=clock();
    let banner,bundle;
    try{
      banner=await covered(await phone.screenshotBase64());
      bundle=await activeBundle();
    }catch{throw Error('ZXB_IOS unreadable');}
    if(bundle!=='com.kfb.3d')throw Error('ZXB_IOS foreground');
    if(banner!==false)throw Error('ZXB_IOS banner');
    if(clock()-start>2200)throw Error('ZXB_IOS stale');
    return tap(point,...args);
  };
}
async function activeIosBundle(phone){
  const {wdaHost,wdaPort}=phone.options||{};
  if(wdaHost!=='127.0.0.1'||!Number.isInteger(wdaPort)||wdaPort<1||wdaPort>65535)
    throw Error('invalid local device port');
  const res=await fetch('http://127.0.0.1:'+wdaPort+'/wda/activeAppInfo',
    {redirect:'error',signal:AbortSignal.timeout(1200)});
  if(!res.ok)throw Error('foreground unavailable');
  return (await res.json()).value?.bundleId;
}
// Only before the file chooser. No permission, transfer, import or retry clicks.
async function confirmImportError({read,active,tap,signal,sleep=wait,clock=Date.now}){
  const message='小程序意外退出，请稍候重试';
  function empty(rows){
    const has=(label,lo,hi)=>rows.filter(r=>clean(r.text)===label && r.y>lo && r.y<hi).length===1;
    return has('导入微信文件',.04,.13) && has('导入模型',.55,.7) &&
      has('暂无内容，点击按钮上传吧',.6,.75) && has('选择文件',.82,.98) &&
      !rows.some(r=>/授权|允许|发送|取消|确认导入|支付|删除|重试按钮|文件传输助手|打印任务/.test(r.text));
  }
  function dialog(rows){
    const label=t=>rows.filter(r=>clean(r.text)===t);
    const ok=label('确定'),title=label('提示'),error=label(message);
    if(!empty(rows)||ok.length!==1||title.length!==1||error.length!==1)return null;
    if(rows.filter(r=>r.y>.38 && r.y<.6).length!==3)return null;
    if([ok[0],title[0],error[0]].some(r=>Math.abs(r.x-.5)>.05))return null;
    return Math.abs(ok[0].y-.573)<.025 && Math.abs(title[0].y-.445)<.025 &&
      Math.abs(error[0].y-.492)<.025 ? ok[0]:null;
  }
  const rows=await read();
  if(!rows.some(r=>clean(r.text)===message))return 'absent';
  const first=dialog(rows);
  if(!first || await active()!=='com.tencent.xin')return 'blocked';
  const start=clock(),second=dialog(await read());
  if(!second || Math.hypot(first.x-second.x,first.y-second.y)>.008 ||
     await active()!=='com.tencent.xin' || clock()-start>3600)return 'blocked';
  signal?.throwIfAborted();
  await tap(second);
  await sleep(800,undefined,{signal});
  const after=await read();
  return await active()==='com.tencent.xin' && empty(after) && !after.some(r=>/退出|提示|确定/.test(r.text))
    ?'acknowledged':'blocked';
}
// Before file selection only. Never reopen a picker, resend a file or handle system permissions.
async function waitForImport({active,check,read,launch,tap,record,signal,sleep=wait,clock=Date.now}){
  const app='com.kfb.3d', springboard='com.apple.springboard';
  const blocked=rows=>rows.some(r=>/授权|允许|取消|打开|确定|选择文件|文件传输助手|确认导入|删除|发送|支付|通知|密码|解锁/.test(clean(r.text)));
  function desktop(rows){
    return !blocked(rows) && rows.some(r=>/^[QO〇]?搜索$/.test(clean(r.text)) && r.y>.8 && r.y<.87 && Math.abs(r.x-.5)<.04)
      && new Set(rows.filter(r=>r.y>.26 && r.y<.32).map(r=>Math.floor(r.x*4))).size===4;
  }
  function entry(rows){
    const lines=t=>rows.filter(r=>clean(r.text)===t);
    const wx=lines('微信导入'), local=lines('本地导入');
    if(blocked(rows) || wx.length!==1 || local.length!==1 ||
       !lines('模型导入').some(r=>r.y<.45 && Math.abs(r.x-.5)<.06))return;
    if(wx[0].x>.15 && wx[0].x<.5 && local[0].x>.55 &&
       wx[0].y>.5 && wx[0].y<.8 && Math.abs(wx[0].y-local[0].y)<.02)return wx[0];
  }
  signal?.throwIfAborted();
  // A failed foreground probe must not prevent a normal first attempt.
  const from=await active().catch(()=>null);
  signal?.throwIfAborted();
  try{return await check();}
  catch(err){
    signal?.throwIfAborted();
    if(from!=='com.tencent.xin' || !/^waitFor timeout:/.test(err.message))throw err;
    if(await active()!==springboard || !desktop(await read()))throw err;
    await sleep(450,undefined,{signal});
    if(!desktop(await read()) || await active()!==springboard)throw err;
    signal?.throwIfAborted();
    await launch(app);
    await sleep(850,undefined,{signal});
    if(await active()!==app)throw err;
    const first=entry(await read());
    if(!first)throw err;
    await sleep(250,undefined,{signal});
    const start=clock(), second=entry(await read());
    if(!second || Math.hypot(first.x-second.x,first.y-second.y)>.008)throw err;
    if(await active()!==app || clock()-start>3000)throw err;
    signal?.throwIfAborted();
    await tap(second);
    await record();
    return check();
  }
}
function install(agent,sharp,platform){
  require(process.env.ZXB_ENTRY_BASE).install(agent,sharp,platform);
  const phone=platform==='ios'?(agent.interface??agent.page):agent.page;
  const {readText}=require('./frame_ocr.cjs');
  const refresh=process.env.ZXB_SAMPLE_GUARD==='1';
  const reader=(read,signal)=>refresh?freshRead(read,signal):read;
  const daily=process.env.ZXB_DAILY_GUARD==='1';
  if(daily && platform==='android' && ['D46','D47','D58','D62'].includes(process.env.ZXB_ENTRY_CASE)){
    const assertion=agent.aiAssert.bind(agent);
    agent.aiAssert=async function(prompt,...args){
      if(prompt==='当前设备卡片完整编号为 EP3-9888E0094F2A，不能以型号、部分编号或其他行代替')
        return verifyCurrent(agent,phone,args[0]?.abortSignal??args[0]?.signal);
      return assertion(prompt,...args);
    };
  }
  let checked=daily, historyChecked=false, importChecked=false, handoffChecked=false;
  const originalWait=agent.aiWaitFor.bind(agent);
  agent.aiWaitFor=async function(prompt,...args){
    if(daily && !handoffChecked && !importChecked && platform==='ios' && process.env.ZXB_ENTRY_CASE==='D14' &&
       prompt==='已进入智小白微信小程序导入页，或出现打开微信的 iOS 授权框'){
      handoffChecked=true;
      const signal=args[0]?.abortSignal??args[0]?.signal;
      let size;
      return waitForImport({signal,active:()=>activeIosBundle(phone),check:()=>originalWait(prompt,...args),
        read:async()=>{size??=await phone.size();return readText(await phone.screenshotBase64(),4200);},
        launch:id=>phone.launch(id),
        record:()=>agent.recordToReport('微信启动后回到桌面',{content:'尚未选择文件。已重新核对智小白导入面板，最多重试一次微信入口。'}),
        tap:point=>phone.tap(Math.round(point.x*size.width),Math.round(point.y*size.height))});
    }
    if(daily && !importChecked && platform==='ios' && process.env.ZXB_ENTRY_CASE==='D14' &&
       prompt==='微信小程序的导入页底部可见「选择文件」，页面不含智小白 App 的「本地导入」选项或系统确认弹窗'){
      importChecked=true;
      const signal=args[0]?.abortSignal??args[0]?.signal;
      const size=await phone.size();
      const frames=[];
      const state=await confirmImportError({signal,active:()=>activeIosBundle(phone),
        read:async()=>{const shot=await phone.screenshotBase64();frames.push(shot);return readText(shot,4200);},
        tap:point=>phone.tap(Math.round(point.x*size.width),Math.round(point.y*size.height))});
      if(state!=='absent'){
        await agent.recordToReport('微信导入出现小程序意外退出提示',{content:state==='blocked'?
          '未能确认可恢复，停止导入':'已关闭唯一提示，后续须验证选择文件可用及导入结果',
          screenshots:frames.map(base64=>({base64,description:'文件选择前的核对'}))});
        process.stdout.write('ZXB_WECHAT_ALERT '+state+'\n');
        if(state==='blocked')throw Error('ZXB_WECHAT_ALERT blocked');
        prompt+='。弹窗已经消失，页面无错误。后续须进入文件选择列表才能确认按钮可用。';
      }
    }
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
    const scoped=scopeSearchWait(prompt,platform,process.env.ZXB_ENTRY_CASE);
    if(daily && scoped!==prompt){
      const signal=args[0]?.abortSignal??args[0]?.signal;
      let frame;
      const read=historyReader(async()=>frame=await phone.screenshotBase64(),image=>readText(image,6500),signal);
      // Dismiss a confirmed keyboard once. Never repeat deletion or trust a previous list.
      const before=await read();
      if(hiddenByIme(before) && !searchRestored(before) && hiddenByIme(await read())){
        await androidKey('keyboard',signal);
        await wait(450,undefined,{signal});
        process.stdout.write('ZXB_KEYBOARD_DISMISSED D42\n');
      }
      let confirmed=false;
      try{confirmed=await verifySearchClear(read,signal);}catch{signal?.throwIfAborted();}
      if(confirmed){
        await agent.recordToReport('创作记录清空后复核',{content:'连续两帧搜索框显示占位文字，列表恢复 UI自动化硬币',
          screenshots:[{base64:frame,description:'清空后回读'}]});
        return;
      }
    }
    return originalWait(scoped,...args);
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
  if(daily && platform==='ios' && settings.has(process.env.ZXB_ENTRY_CASE)){
    const {covered}=require('./ios_notification.cjs');
    guardSettingsTap(phone,async shot=>{
      const data=/^data:image\/(?:png|jpe?g);base64,(.+)$/s.exec(shot);
      if(!data)throw Error('invalid screenshot');
      const {width,height}=await sharp(Buffer.from(data[1],'base64')).metadata();
      if(width!==1170||height!==2532)throw Error('unknown notification layout');
      return covered(sharp,shot);
    },()=>activeIosBundle(phone));
  }
  if(daily)protectDaily(agent,phone,platform,readText,sharp);
}
module.exports={waitForImport,confirmImportError,hiddenByIme,selectedPrinter,verifiedCard,guardSettingsTap,searchRestored,verifySearchClear,entryRead,bindDaily,dailyPrompt,pageState,versionRow,historyReader,freshRead,historySample,install,detect,recover,selectHistory,stableWorks,scopeSearchWait};
