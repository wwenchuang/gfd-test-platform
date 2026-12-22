'use strict';
const {after, before, test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
require('../js/workbench-companion.js');
const wb = globalThis.WorkbenchCompanion;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'qa-review-'));
const scripts = path.join(dir, 'feishu-qa-companion', 'scripts');
const cli = path.join(scripts, 'progress.cjs');
before(() => {
  const zip = path.join(dir, 'skill.zip');
  execFileSync('python3', [path.resolve(__dirname, '../scripts/package_feishu_qa_companion.py'), zip]);
  execFileSync('python3', ['-m', 'zipfile', '-e', zip, dir]);
  assert.deepEqual(fs.readFileSync(path.join(scripts, 'workbench-companion.js')),
    fs.readFileSync(path.join(__dirname, '../js/workbench-companion.js')));
});
after(() => fs.rmSync(dir, {recursive:true, force:true}));

const item = {id:'101', title:'分享图片', status:'todo', link:'https://project.feishu.cn/space/story/detail/101',
  steps:[{label:'测试冒烟', phase:'smoke', status:'todo', mine:true}], required_platforms:['android', 'ios'],
  commands:{run_api_tests:{status:'api_failed', api_execution_id:'不可披露的执行记录'}}, runs:[]};
const version = {id:'205', project:'qa_key', title:'家庭 V2.0.6', requirements:[item], readAt:'伪造时间'};
const other = {...version, id:'202', project:'other', requirements:[{...item, title:'无关需求'}]};
const snapshot = {ok:true, status:'ready', checked_at:Date.parse('2024-05-08T23:15:00Z'),
  versions:[other, version], trace:'内部日志'};
const query = {mode:'release_review', version_id:version.id, snapshot};
const invoke = (input = query) => JSON.parse(execFileSync(process.execPath, [cli], {
  input:JSON.stringify(input), encoding:'utf8', cwd:dir,
}));
function refused(input, expected) {
  const result = invoke(input);
  if (expected) assert.equal(result.status, expected);
  assert.notEqual(result.status, 'ready');
  assert.deepEqual(Object.keys(result).sort(), ['message', 'status']);
  assert.doesNotMatch(JSON.stringify(result), /分享图片|无关需求|内部日志|不可披露|家庭 V2/);
}

test('packaged version review agrees with the workbench and keeps the original Shanghai read time', () => {
  const result = invoke();
  assert.equal(result.status, 'ready');
  const readAt = new Date(snapshot.checked_at).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai', hour12:false});
  assert.deepEqual(result, {status:'ready', summary:wb.releaseReview({...version, readAt}, true).summary});
  assert.ok(result.summary.includes(readAt));
  assert.match(result.summary, /仅含我负责的/);
  assert.match(result.summary, /分享图片/);
  assert.match(result.summary, /接口 失败/);
  assert.doesNotMatch(result.summary, /无关需求|内部日志|不可披露|伪造时间|可以发布|允许上线/);
});

test('a filtered connector response cannot be expanded through caller flags', () => {
  const filtered = {...version, requirements:[{...item, commands:{}}]};
  const result = invoke({...query, includeApi:true, snapshot:{...snapshot, versions:[filtered, other]}});
  assert.equal(result.status, 'ready');
  assert.doesNotMatch(result.summary, /接口|无关需求|不可披露/);
});

test('requires an explicit planning ID and a precise project when needed', () => {
  for (const version_id of [undefined, 205, '0205', ' 205', '2.0.6', version.title, ['205']]) {
    refused({...query, version_id}, 'invalid');
  }
  for (const project of [null, '', 'qa_key ', ['qa_key']]) refused({...query, project}, 'invalid');
  refused({...query, project:'QA_key'}, 'unmatched');
  refused({...query, version_id:'999'}, 'unmatched');
  const collision = {...query, snapshot:{...snapshot, versions:[version, {...other, id:version.id}]}};
  refused(collision, 'ambiguous');
  assert.deepEqual(invoke({...collision, project:'qa_key'}), invoke());
  refused({...query, project:'qa_key', snapshot:{...snapshot, versions:[version, version]}}, 'ambiguous');
});

test('does not infer results from denied, partial, unbound or undated connector responses', () => {
  for (const patch of [{ok:false}, {ok:1}, {status:'partial'}, {status:'not_connected'}, {status:'forbidden'},
    {incomplete:true}, {versions:null}, {checked_at:null}, {checked_at:'123'}, {checked_at:-1},
    {checked_at:Number.MAX_SAFE_INTEGER}]) {
    refused({...query, snapshot:{...snapshot, ...patch}});
  }
});

test('no output for unassigned, empty or malformed review scope', () => {
  for (const requirements of [[], undefined, [null], [{...item, steps:[]}], [{...item, steps:[{mine:false}]}],
    [item, {...item, id:'102', steps:[{mine:'true'}]}], [item, item], [{...item, id:101}],
    [{...item, id:['101']}], [{...item, title:''}], [{...item, title:'   '}], [{...item, title:{}}]]) {
    refused({...query, snapshot:{...snapshot, versions:[{...version, requirements}]}});
  }
  const progress = require(cli);
  const embedded = globalThis.WorkbenchCompanion;
  const review = embedded.releaseReview;
  try {
    for (const empty of [null, undefined, {}, {summary:' '}]) {
      embedded.releaseReview = () => empty;
      assert.equal(progress(query).status, 'unavailable');
    }
  } finally {
    embedded.releaseReview = review;
  }
});

test('packaged single-story query remains available with no mode set', () => {
  const result = invoke({snapshot, story:item.link, version_id:version.id});
  assert.equal(result.status, 'ready');
  assert.equal(result.link, wb.storyLink(item, version));
  assert.doesNotMatch(result.summary, /无关需求/);
});
