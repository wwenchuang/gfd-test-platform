'use strict';
// Only the P40 tutorial transition. A remote visual query can outlast this 65 s video.
// Verify actual movement between live pictures before revealing the time and speed controls.
// player.cjs and nav.cjs are provided by the existing daily Runner.
const {setTimeout:sleep}=require('node:timers/promises');
const waitPrompt='独立播放器占满屏幕，教程实拍画面上方和下方均为大块黑色区域，进度条和倍速按钮均已自动隐藏。若仍有挂件、书签、吧唧入口、白色专区、封面或加载失败提示则未进入播放器。';
const W=390,H=858;
function active(data){
  if(data?.length!==W*H) return null;
  const point=require('./player.cjs').movie(data,H);
  if(!point || point.y<415 || point.y>470) return null;
  // Both bands must be clear. White workshop background, progress and menu all fail closed.
  if(data.subarray(0,85*W).some(v=>v>64) || data.subarray(812*W).some(v=>v>64)) return null;
  return point;
}
function moving(a,b){
  if(!active(a)||!active(b))return false;
  let difference=0;
  for(let y=140;y<740;y+=2)for(let x=20;x<370;x+=2){
    const i=y*W+x;
    if(Math.abs(a[i]-b[i])>=22)difference++;
  }
  return difference>550;
}
// A slow screenshot is safe to reacquire only before any physical touch.
// Never refresh the age of the pair that proved the video was moving.
async function freshMovieFrame(start,focus,grab,signal,clock=Date.now){
  for(let n=0;n<2 && clock()-start<=8000;n++){
    signal?.throwIfAborted();
    if(!/mCurrentFocus=.*? u0 com[.]kfb[.]model\//.test(await focus()))
      throw Error('播放器已离开前台');
    signal?.throwIfAborted();
    if(clock()-start>8000)break;
    const frame=await grab();
    signal?.throwIfAborted();
    const now=clock();
    if(!frame.point || now-start>8000)break;
    if(now-frame.start<=2200)return frame;
  }
  throw Error('实拍画面已变化或过期');
}
// Native screencap avoids waiting on the phone's PNG compressor. Accept
// exactly one complete RGBA8888 frame with the Android 12 or 16 byte header.
function screenPixels(raw){
  if(!Buffer.isBuffer(raw))return null;
  const header=raw.length-1200*2640*4;
  if((header!==12 && header!==16) || raw.readUInt32LE(0)!==1200 ||
    raw.readUInt32LE(4)!==2640 || raw.readUInt32LE(8)!==1)return null;
  return raw.subarray(header);
}
const exec=require('node:util').promisify(require('node:child_process').execFile);
async function lessonCapture(sharp,original,env=process.env,run=exec){
  if(env.ZXB_DAILY_GUARD!=='1' || env.ZXB_ENTRY_CASE!=='D29' ||
     env.ANDROID_SERIAL!=='UQG0220513008845')return original();
  try{
    const {stdout}=await run(env.ADB_BIN||'adb',['-s',env.ANDROID_SERIAL,'exec-out','screencap'],
      {timeout:1600,maxBuffer:13*1024*1024,encoding:'buffer'});
    const pixels=screenPixels(stdout);
    if(pixels){
      const shot=await sharp(pixels,{raw:{width:1200,height:2640,channels:4}})
        .png({compressionLevel:1}).toBuffer();
      return 'data:image/png;base64,'+shot.toString('base64');
    }
  }catch{/* Unsupported format or transport. Keep the original freshness cutoff. */}
  return original();
}
function attach(agent,sharp,platform){
  const tap=agent.aiTap.bind(agent),wait=agent.aiWaitFor.bind(agent),phone=agent.page;
  let pending;
  const grab=async()=>{
    const start=Date.now(),shot=await lessonCapture(sharp,()=>phone.screenshotBase64());
    const bytes=Buffer.from(shot.split(',')[1],'base64');
    const data=await sharp(bytes).removeAlpha().resize(W,H,{fit:'fill'}).greyscale().raw().toBuffer();
    return {shot,data,start,point:active(data)};
  };
  agent.aiWaitFor=async function(prompt,options,...args){
    if(prompt!==waitPrompt)return wait(prompt,options,...args);
    pending=null;
    if(platform!=='android'||process.env.ANDROID_SERIAL!=='UQG0220513008845')throw Error('教程设备不符');
    const signal=options?.abortSignal??options?.signal;
    const deadline=Date.now()+Math.min(30000,options?.timeoutMs||30000);
    const size=await phone.size(),scale=await phone.getAdjustScale();
    if(Math.round(size.width/scale.x)!==1200||Math.round(size.height/scale.y)!==2640)
      throw Error('教程需要 P40 竖屏');
    let a,last;
    while(Date.now()<deadline){
      signal?.throwIfAborted();
      const b=await grab();
      last=b.shot;
      if(a&&b.point&&b.start-a.start>=1100&&moving(a.data,b.data)&&Date.now()<deadline){
        const screenshots=[{base64:a.shot,description:'隐藏控件的首帧'},{base64:b.shot,description:'播放中的后续帧'}];
        await agent.recordToReport('教程实拍画面连续变化',{content:'两帧间隔 '+(b.start-a.start)+' ms',screenshots});
        pending={size,start:b.start,point:b.point};
        return;
      }
      a=b.point?b:null;
      await sleep(a?1150:380,undefined,{signal});
    }
    if(last)await agent.recordToReport('未确认教程播放',{screenshots:[{base64:last,description:'最后一帧'}]});
    throw Error('未观察到连续变化的独立视频，未点击封面或重试');
  };
  agent.aiTap=async function(prompt,...args){
    if(prompt!=='教程视频画面正中间')return tap(prompt,...args);
    const pair=pending;
    pending=null;
    if(!pair)throw Error('缺少教程连续帧');
    const adb=await phone.getAdb();
    const signal=args[0]?.abortSignal??args[0]?.signal;
    const b=await freshMovieFrame(pair.start,()=>adb.shell('dumpsys window'),grab,signal);
    signal?.throwIfAborted();
    await phone.tapPoint({x:Math.round(b.point.x*pair.size.width/W),y:Math.round(b.point.y*pair.size.height/H)});
    await sleep(245,undefined,{signal});
    await agent.recordToReport('单次唤出教程进度条',{screenshots:[{base64:b.shot,description:'实拍区域中心触摸前'}]});
  };
}
// D29 can spend all four reads locating a fresh, hidden player. A reveal
// consumes its own tap, not the opportunity to inspect the revealed controls.
async function tapLessonControl({capture,foreground,tap,onResult,signal,clock=Date.now,settle=sleep}){
  const timings=[];
  let revealed=null,readsLeft=4;
  while(readsLeft>0){
    readsLeft--;
    signal?.throwIfAborted();
    const start=clock();
    const {control,video,shot}=await capture();
    signal?.throwIfAborted();
    const target=control||(!revealed&&timings.length>0&&video);
    if(target&&clock()-start<=1850){
      if(!await foreground())throw Error('播放器已离开前台');
    }
    const age=clock()-start;
    timings.push(age+'ms/'+(control?'找到控件':video?'视频':'未匹配'));
    if(!target||age>1850)continue;
    signal?.throwIfAborted();
    await tap(target);
    if(control){
      await onResult(shot,revealed,timings);
      return;
    }
    revealed=shot;
    // At most two fresh captures after reveal. No second reveal or tap retry.
    readsLeft=2;
    await settle(190,undefined,{signal});
  }
  throw Error('未点击目标播放器控件，'+timings.join('，')+(revealed?'，已唤出一次':'，未触摸'));
}
function bindControls(agent,sharp,player){
  const original=agent.aiTap.bind(agent),phone=agent.page;
  agent.aiTap=async function(prompt,...args){
    const op=prompt==='掐丝珐琅教程视频播放进度条右下方的「倍速」椭圆按钮'?'speed':
      prompt==='教程视频页面左上角返回箭头'?'title':null;
    if(!op)return original(prompt,...args);
    const size=await phone.size(),scale=await phone.getAdjustScale();
    if(Math.round(size.width/scale.x)!==1200||Math.round(size.height/scale.y)!==2640)
      throw Error('教程需要 P40 竖屏');
    const adb=await phone.getAdb();
    return tapLessonControl({
      signal:args[0]?.abortSignal??args[0]?.signal,
      foreground:async()=>/mCurrentFocus=.*? u0 com[.]kfb[.]model\//.test(await adb.shell('dumpsys window')),
      capture:async()=>{
        const shot=await lessonCapture(sharp,()=>phone.screenshotBase64());
        const match=/^data:image\/(?:png|jpe?g);base64,(.+)$/.exec(shot);
        if(!match)throw Error('没有当前播放器画面');
        const data=await sharp(Buffer.from(match[1],'base64')).removeAlpha().resize(W,H,{fit:'fill'}).greyscale().raw().toBuffer();
        const control=player.locate(data,H,op);
        return {shot,control,video:control?null:active(data)};
      },
      tap:p=>phone.tapPoint({x:Math.round(p.x*size.width/W),y:Math.round(p.y*size.height/H)}),
      onResult:(shot,revealed,timings)=>{
        const screenshots=[{base64:shot,description:'播放器控件及标题'}];
        if(revealed)screenshots.unshift({base64:revealed,description:'自动隐藏后的视频区域'});
        return agent.recordToReport('实测播放器控件 · '+prompt,{content:timings.join('，'),screenshots});
      }
    });
  };
}
function install(agent,sharp,platform) {
  if(platform==='android' && process.env.ZXB_ENTRY_CASE==='D29' && process.env.ZXB_DAILY_GUARD==='1'
      && process.env.ANDROID_SERIAL==='UQG0220513008845'){
    require(process.env.QA_LOCAL_BASE_NAV).install(agent,sharp,platform);
    bindControls(agent,sharp,require(process.env.QA_LOCAL_PLAYER));
  }else require('./nav.cjs').install(agent,sharp,platform);
  attach(agent,sharp,platform);
}
module.exports={screenPixels,lessonCapture,freshMovieFrame,moving,active,waitPrompt,attach,tapLessonControl,install};
