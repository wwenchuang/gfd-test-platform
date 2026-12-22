'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {createRequire} = require('node:module');
const {JSDOM} = createRequire(path.resolve(__dirname,'../api-testing-ui/package.json'))('jsdom');
const script = require('node:fs').readFileSync(path.join(__dirname,'../js/workbench-project.js'),'utf8');

async function picker(t, sources) {
  const {window:w} = new JSDOM('<main></main>', {url:'https://local.invalid/',runScripts:'outside-only'});
  t.after(()=>w.close());
  const urls=[];
  w.hasPermission=key=>['platform.configure','ui.view'].includes(key);
  w.currentAccessProfile={is_superuser:true};
  w.apiRequest=async path=>{
    urls.push(path);
    if(path==='/platform/requirement-design')return {sources};
    if(path.includes('/visual/context?'))return {refs:[],jobs:[],history:[]};
    if(path.includes('/recent?'))return {receipts:[]};
    return {};
  };
  w.eval(script);
  const page=w.document.querySelector('main');
  w.WorkbenchProject.attach(page,()=>true);
  const open=Array.from(page.querySelectorAll('button')).find(b=>b.textContent==='设计稿与真机对照');
  assert.equal(urls.includes('/platform/requirement-design'),false);
  await open.onclick();
  const body=open.parentElement;
  const select=body.querySelector('select');
  return {body,select,urls};
}

test('同名同版本材料按北京时间和短编号区别，原始编号用于选取，摘要不冒充版本',async t=>{
  const base={title:'相同标题',version:'d'.repeat(64),created:Date.parse('2026-12-13T17:02:00Z')/1000,
              requirement_id:'123',frame_count:3};
  const ids=['a'.repeat(64),'a'.repeat(63)+'b'];
  const {body,select,urls}=await picker(t,ids.map(id=>({...base,id})));
  const [,first,second]=select.options;
  assert.notEqual(first.text,second.text);
  assert.match(first.text,/2026[-/]12[-/]14 01:02/);
  assert.doesNotMatch(first.text,/最新|[a-f0-9]{20,}/i);
  assert.equal(second.value,ids[1]);
  select.value=second.value;
  await select.onchange();
  assert.ok(urls.includes('/platform/requirement-design/visual/context?source='+ids[1]));
  assert.match(body.querySelector('[data-visual-material]').textContent,/需求 123.*3 个画板/);
  select.value='';
  await select.onchange();
  assert.doesNotMatch(body.querySelector('[data-visual-material]').textContent,/需求 123/);
});

test('保留业务版本和原始标题，旧材料无时间时不推测新旧', async t=>{
  const {select,body}=await picker(t,[{id:'b'.repeat(64),title:'<img src=x>',version:'V2.0.8'}]);
  assert.match(select.options[1].text,/V2\.0\.8/);
  assert.match(select.options[1].text,/时间未记录/);
  assert.doesNotMatch(select.options[1].text,/最新|1970|undefined|Invalid/);
  assert.equal(body.querySelector('img'),null);
});
