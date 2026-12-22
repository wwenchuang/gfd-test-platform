// Shared shell for permission-aware tools in the existing workbench.
window.WorkbenchDelivery = (() => {
  const tools = new Map();
  let mounted;
  function add(parent, tag, text, cls) {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    if (cls) el.className = cls;
    parent.append(el);
    return el;
  }
  function button(parent, label, click, cls) {
    const el = add(parent,'button',label,cls);
    el.type='button';
    el.onclick=click;
    return el;
  }
  function field(parent, label, value, options) {
    const box = add(parent,'label');
    add(box,'span',label);
    const control = add(box,options ? 'select' : 'input');
    for (const [id,title] of options || []) control.add(new Option(title,id));
    control.value = value ?? '';
    return control;
  }
  function when(ms) {
    return ms ? new Date(ms).toLocaleString('zh-CN', {hour12:false}) : '时间待核对';
  }
  function management() {
    return currentAccessProfile?.is_superuser ||
      (hasPermission('platform.configure') && currentAccessProfile?.scope?.ui_apps === '*');
  }
  function open(key, context={}) { mounted?.open(key,context); }
  function dispose() { mounted?.close(); mounted=null; }

  function attach(page) {
    dispose();
    if (!currentAccessProfile?.user_id || !hasPermission('ui.view')) return;
    const profile = currentAccessProfile;
    const section = document.createElement('section');
    section.dataset.delivery='';
    section.dataset.workbenchAreas='requirements daily reports tools';
    section.setAttribute('aria-label','专项验证');
    const first = [...page.children].find(n=>n.matches('[data-workbench-areas~="requirements"], .workbench-versions, [data-requirement-design]'));
    page.insertBefore(section, first || page.querySelector('.ui-simple-heading')?.nextSibling || null);
    const bar=add(section,'div',null,'dl-bar');
    add(bar,'strong','专项验证');
    const content=add(section,'div',null,'dl-content');
    const choices=new Map();
    let session;
    const valid=key=>profile===currentAccessProfile && page.isConnected && hasPermission('ui.view')
      && choices.has(key) && (!tools.get(key).manager || management());
    function clear() {
      session?.stop();
      session=null;
      content.replaceChildren();
      for (const el of choices.values()) el.setAttribute('aria-expanded','false');
    }
    function show(key,context={}) {
      if (!valid(key)) return;
      if (page.dataset.reportView==='open') page.querySelector('.wb-report-toggle')?.click();
      if (section.hidden || !section.dataset.workbenchAreas.split(' ').includes(page.dataset.workbenchView)) {
        page.dispatchEvent(new CustomEvent('workbench:section',{detail:'requirements'}));
      }
      clear();
      choices.get(key).setAttribute('aria-expanded','true');
      const title=add(content,'div',null,'dl-heading');
      const h=add(title,'h3',tools.get(key).title);
      h.tabIndex=-1;
      button(title,'收起',()=>{clear();choices.get(key).focus();});
      const note=add(content,'p',tools.get(key).hint,'dl-muted');
      const message=add(content,'p',null,'dl-note');
      message.setAttribute('role','status');
      const panel=add(content,'div',null,'dl-panel');
      const controllers=new Set(), urls=new Set(), cleanup=new Set();
      let busy=false;
      const current=()=>session?.key===key && session.panel===panel && valid(key);
      const release=()=>{
        for(const ctrl of controllers) ctrl.abort();
        controllers.clear();
        for(const url of urls) URL.revokeObjectURL(url);
        urls.clear();
        for(const fn of cleanup) fn();
        cleanup.clear();
      };
      session={key,panel,stop:release};
      function reset() {
        release();
        panel.replaceChildren();
      }
      async function request(path,body,blob=false) {
        if (!current()) throw new Error('请重新打开本页');
        if (!/^\/api\/(?:visual-regression|platform\/(?:web-acceptance|requirement-design\/knowledge\/deliveries))(?:[/?]|$)/.test(path)) {
          throw new Error('无法确认资料地址');
        }
        const ctrl=new AbortController();
        controllers.add(ctrl);
        const timer=setTimeout(()=>ctrl.abort(),30000);
        try {
          const options={cache:'no-store',redirect:'error',signal:ctrl.signal,headers:authHeaders(body?{'Content-Type':'application/json'}:{})};
          if(body) Object.assign(options,{method:'POST',body:JSON.stringify(body)});
          const response=await nativeFetch(path,options);
          if ([401,403].includes(response.status)) {
            if(current()){
              reset();
              message.textContent='登录状态或应用权限有变化，请重新打开。';
            }
            throw new Error('登录状态或应用权限有变化，请重新打开。');
          }
          if(blob && response.ok && /^image\/(png|jpeg|webp)(;|$)/.test(response.headers.get('content-type')||'')) {
            const data=await response.blob();
            if(!current() || ctrl.signal.aborted) throw new Error('预览已关闭');
            const src=URL.createObjectURL(data);
            urls.add(src);
            return src;
          }
          const result=await response.json().catch(()=>null);
          if(!current() || ctrl.signal.aborted) throw new Error('请求已结束');
          if(blob || !response.ok || result?.ok!==true) throw new Error(result?.error || '服务没有返回可核验的结果，请刷新。');
          return result;
        } catch(error) {
          if(error.name==='AbortError'||error instanceof TypeError) throw new Error(body?'提交结果还未确认，请先刷新核对。':'读取超时或连接中断，请刷新。');
          throw error;
        } finally {
          clearTimeout(timer);
          controllers.delete(ctrl);
        }
      }
      async function run(fn) {
        if(busy || !current()) return;
        busy=true;
        panel.inert=true;
        message.textContent='正在处理…';
        try {
          const result=await fn();
          if(current()) message.textContent=result||'';
        } catch(err) {
          if(current()) message.textContent=err.message;
        } finally {
          panel.inert=false;
          busy=false;
        }
      }
      async function image(parent,src,title) {
        if(!/^\/api\/(?:visual-regression\/image|platform\/web-acceptance\/screenshot)\?/.test(src)) return;
        const box=add(parent,'figure');
        const cap=add(box,'figcaption',title+' · 加载中');
        try {
          const url=await request(src,null,true);
          if(!current() || !box.isConnected) return;
          const link=add(box,'a');
          link.href=url; link.target='_blank'; link.rel='noopener';
          const img=add(link,'img');
          img.alt=title;
          img.src=url;
          await img.decode();
          cap.textContent=title+' · 查看原图';
          return img;
        } catch {
          cap.textContent=title+' · 无法读取，请刷新或检查原始证据';
        }
      }
      const toolsUI={panel,context,request,add,button,field,when,run,reset,current,image,cleanup,hint:note};
      const refresh=()=>tools.get(key).render(toolsUI);
      button(title,'刷新',()=>show(key,context));
      h.focus({preventScroll:true});
      section.scrollIntoView({block:'nearest'});
      void run(refresh);
    }
    for(const [key,tool] of tools) {
      if(tool.manager && !management()) continue;
      const el=button(bar,tool.label,()=>session?.key===key?clear():show(key));
      el.dataset.deliveryKey=key;
      el.setAttribute('aria-expanded','false');
      choices.set(key,el);
    }
    const onSelect=()=>{if(session) clear();};
    page.addEventListener('workbench:section-selected',onSelect);
    mounted={open:show,close(){
      clear();
      page.removeEventListener('workbench:section-selected',onSelect);
      section.remove();
    }};
  }
  return {register:(key,tool)=>tools.set(key,tool),attach,dispose,open,add,when,management};
})();
