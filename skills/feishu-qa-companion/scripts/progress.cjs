'use strict';
// Consume only a permission-filtered response supplied by the user's read-only
// connector. No HTTP client, authentication material or mutation paths.
const fs = require('node:fs');
const path = require('node:path');
const embedded = path.join(__dirname,'workbench-companion.js');
require(fs.existsSync(embedded) ? embedded : '../../../js/workbench-companion.js');
const wb = globalThis.WorkbenchCompanion;

const validId = id => typeof id === 'string' && /^[1-9]\d{0,19}$/.test(id);
const unavailable = () => ({status:'unavailable',message:'未获取完整的授权记录，请在工作台核对。'});

function releaseReview(snapshot, id, project, readAt) {
  if (project !== undefined && (typeof project !== 'string' || !/^[A-Za-z0-9_-]{1,80}$/.test(project))) {
    return {status:'invalid',message:'请使用工作台中的项目标识。'};
  }
  if (snapshot.incomplete || snapshot.versions.some(version => !validId(version?.id))) return unavailable();
  const matches = snapshot.versions.filter(version =>
    version.id === id && (project === undefined || version.project === project));
  if (!matches.length) return {status:'unmatched',message:'未找到对应版本，请核对项目和版本编号。'};
  if (matches.length !== 1) return {status:'ambiguous',message:'版本编号对应多份记录，请在工作台核对项目和版本。'};
  try {
    // The connector has already filtered API commands by api.view for this account.
    const review = wb.releaseReview({...matches[0],readAt}, true);
    if (typeof review?.summary !== 'string' || !review.summary.trim()) return unavailable();
    return {status:'ready',summary:review.summary};
  } catch (_) {
    return unavailable();
  }
}

function progress(input) {
  const review = input?.mode === 'release_review';
  if ((review || input?.version_id !== undefined) && !validId(input.version_id)) {
    return {status:'invalid', message:'请核对规划版本的数字编号。'};
  }
  const source = review ? null : wb.parse(input?.story);
  if (!review && (!source || typeof input.story !== 'string' || !input.story.startsWith('https://project.feishu.cn/'))) {
    return {status:'invalid', message:'请提供原始飞书需求链接。'};
  }
  const snapshot = input.snapshot;
  if (snapshot?.ok !== true || snapshot.status !== 'ready' || !Array.isArray(snapshot.versions) ||
      !Number.isSafeInteger(snapshot.checked_at) || snapshot.checked_at <= 0) return unavailable();
  const date = new Date(snapshot.checked_at);
  if (!Number.isFinite(date.getTime())) return {status:'invalid',message:'缺少有效读取时间。'};
  const at = date.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
  if (review) return releaseReview(snapshot, input.version_id, input.project, at);
  if (input.version_id !== undefined) source.version = input.version_id;
  const matches = wb.resolve(snapshot.versions, source);
  if (!matches.length) return {status:'unmatched',message:'近 30 天负责的版本中未找到对应需求。'};
  if (matches.length !== 1) return {status:'ambiguous',message:'请选择规划版本。',
    choices:matches.map(({version,item})=>({title:version.title,link:wb.storyLink(item,version)}))};
  const [{item,version}] = matches;
  const assessment = wb.assessment(item,version,true);
  return {status:'ready',link:wb.storyLink(item,version),summary:wb.summary(item,version,assessment,at)};
}
if (require.main === module) {
  try {
    console.log(JSON.stringify(progress(JSON.parse(fs.readFileSync(0,'utf8')))));
  } catch (_) {
    console.log(JSON.stringify({status:'invalid',message:'无法核对输入，请打开工作台确认。'}));
    process.exitCode = 1;
  }
}
module.exports = progress;
