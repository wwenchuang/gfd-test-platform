'use strict';
// Local, interactive PC acceptance only. The caller owns the QA login and the
// read-only request guard. Never export DOM text, row data, queries or errors.
const {topFeatures,trend}=require('./nps-dashboard.cjs');
const overview = 'https://qa-system3d.wisebeginner3d.com/#/npsOverview';
const feedback = 'https://qa-system3d.wisebeginner3d.com/#/npsFeedback';
const compact = s => String(s).replace(/[\s,，]/g, '').replace(/[–—~～至]/g, '-');
const requireState = condition => { if (!condition) throw Error('page_state'); };
const round1 = n => Math.sign(n) * Math.round(Math.abs(n) * 10) / 10;
const percent = (a, b) => b ? round1(100 * a / b) : 0;
function numbers(text, pattern) {
  const hit = text.match(pattern);
  requireState(hit);
  return hit.slice(1).map(x => x === '-' ? null : Number(x));
}
function overviewStats(raw) {
  const text = compact(raw);
  const [shown, appShown, featureShown] = numbers(text, /曝光量(\d+)推荐(\d+)[·•]功能(\d+)/);
  const [sent, closed] = numbers(text, /提交量(\d+)其中关闭(\d+)/);
  const [valid, appValid, featureValid] = numbers(text, /正常评价(\d+)推荐(\d+)[·•]功能(\d+)/);
  const [rate] = numbers(text, /提交率(\d+(?:\.\d+)?|-)%?/);
  const [nps] = numbers(text, /APP推荐NPS(-?\d+(?:\.\d+)?|-)/i);
  return {shown, appShown, featureShown, sent, closed, valid, appValid, featureValid, rate, nps};
}
function checkDistribution(out,raw,overview) {
  const text=compact(raw).split('APP推荐评分分布')[1]?.split('功能反馈Top5')[0];
  requireState(text);
  const [good,positive]=numbers(text,/好评9-10分(\d+)份[·•](\d+(?:\.\d+)?)%/);
  const [neutral,middle]=numbers(text,/中评6-8分(\d+)份[·•](\d+(?:\.\d+)?)%/);
  const [bad,negative]=numbers(text,/差评1-5分(\d+)份[·•](\d+(?:\.\d+)?)%/);
  const total=good+neutral+bad;
  out.compare('distribution_valid',[total],[overview.appValid]);
  if (!total) return out.note('distribution_rates','skipped','no_recommendations');
  out.compare('distribution_rates',[positive,middle,negative],
    [percent(good,total),percent(neutral,total),percent(bad,total)]);
  out.compare('distribution_nps',[overview.nps],[percent(good-bad,total)]);
}
// The dashboard groups by exposure day, while feedback groups by submission day.
// Without correlated timestamps, a difference between these populations needs review.
function comparePeriods(out,key,left,right) {
  if (left.length!==right.length || left.some((v,i)=>!Number.isFinite(v) || v!==right[i]))
    return out.note(key,'blocked','exposure_vs_submission_dates');
  out.compare(key,left,right);
}
function feedbackStats(raw) {
  const text = compact(raw);
  const [valid] = numbers(text, /有效反馈(\d+)/);
  const [goodPct, good] = numbers(text, /好评9-10分(\d+(?:\.\d+)?|-)%?(\d+)份/);
  const [neutralPct, neutral] = numbers(text, /中评6-8分(\d+(?:\.\d+)?|-)%?(\d+)份/);
  const [badPct, bad] = numbers(text, /差评1-5分(\d+(?:\.\d+)?|-)%?(\d+)份/);
  const [nps] = numbers(text, /NPS(-?\d+(?:\.\d+)?|-)/i);
  return {valid, good, neutral, bad, goodPct, neutralPct, badPct, nps};
}
function scoreStats(rows) {
  const scores = rows.map(r => r.score);
  requireState(scores.every(n => Number.isInteger(n) && n >= 0 && n <= 10));
  const good = scores.filter(n => n >= 9).length;
  const neutral = scores.filter(n => n >= 6 && n <= 8).length;
  const bad = scores.filter(n => n >= 1 && n <= 5).length;
  const valid = good + neutral + bad;
  return {valid, good, neutral, bad, goodPct:percent(good,valid), neutralPct:percent(neutral,valid),
    badPct:percent(bad,valid), nps:percent(good-bad,valid)};
}
function receipt() {
  const checks = [];
  const note = (key,status,reason) => checks.push({key,status,reason});
  function compare(key, actual, expected) {
    if (!actual.length || actual.length !== expected.length ||
        ![...actual,...expected].every(Number.isFinite)) return note(key,'blocked','metric_unavailable');
    const ok = actual.every((x,i) => Math.abs(x-expected[i]) < 1e-6);
    checks.push({key,status:ok?'passed':'failed',actual,expected});
  }
  function finish() {
    const counts = {passed:0,failed:0,blocked:0,skipped:0};
    checks.forEach(c => counts[c.status]++);
    const status = counts.failed ? 'failed' : counts.blocked ? 'blocked' : counts.skipped ? 'partial' : 'passed';
    return {status,counts,checks};
  }
  return {compare,note,finish};
}
function checkOverview(out,prefix,s) {
  out.compare(prefix+'_totals',[s.shown,s.sent,s.valid],[s.appShown+s.featureShown,s.valid+s.closed,s.appValid+s.featureValid]);
  if (s.sent) out.compare(prefix+'_submit_rate',[s.rate],[percent(s.valid,s.sent)]);
  else out.note(prefix+'_submit_rate','skipped','no_submissions');
}
function checkScores(out,prefix,s,rows) {
  const computed = scoreStats(rows);
  const compareKeys = (suffix,keys) => out.compare(prefix+suffix,keys.map(k=>s[k]),keys.map(k=>computed[k]));
  compareKeys('_scores',['valid','good','neutral','bad']);
  if (computed.valid) compareKeys('_percent_nps',['goodPct','neutralPct','badPct','nps']);
  else out.note(prefix+'_percent_nps','skipped','no_ratings');
}

// Each selector is checked against the *unfiltered* pages collected above.
// Score and text filters affect detail rows only, not the top-level cards.
const filters = [
  ['platform_app','全部平台','APP',r=>r.app],
  ['platform_pad','全部平台','Pad',r=>r.pad],
  ['type_recommend','全部类型','APP 推荐',r=>r.recommend],
  ['type_feature','全部类型','功能 NPS',r=>r.feature],
  ['feature_stamp','全部功能','印章',r=>r.feature && r.survey==='印章'],
  ['feature_doodle','全部功能','涂鸦',r=>r.feature && r.survey==='涂鸦'],
  ['score_good','全部评分','好评',r=>r.score>=9 && r.score<=10],
  ['score_neutral','全部评分','中评',r=>r.score>=6 && r.score<=8],
  ['score_bad','全部评分','差评',r=>r.score>=1 && r.score<=5],
  ['score_closed','全部评分','关闭',r=>r.score===0 && r.closed],
];
const topics = Object.freeze({
  stamp:'印章',graffiti:'涂鸦',recommend:'APP推荐',ai_model:'AI建模',cloisonne:'掐丝珐琅',
  puzzle:'益智拼图',sign:'标牌',import:'导入打印',cad_work:'积木',pixel_model:'叠叠乐',sculptgl:'捏捏乐'
});
const surveyNames = Object.values(topics);
function checkFilter(out,key,all,part,cards,base,pageSize) {
  const [,label,,matches]=filters.find(([k])=>k===key);
  const expected=all?.filter(matches);
  if (expected) {
    out.compare(key+'_total',[part.total],[expected.length]);
    if (label==='全部评分' && base) {
      const keys=['valid','good','neutral','bad','goodPct','neutralPct','badPct','nps'];
      out.compare(key+'_summary_unchanged',keys.map(k=>cards[k]),keys.map(k=>base[k]));
    } else if (expected.length && label!=='全部评分') checkScores(out,key,cards,expected);
  }
  if (part.rows.length) out.compare(key+'_rows',
    [part.rows.filter(matches).length,part.rows.length],[part.rows.length,Math.min(pageSize,part.total)]);
  else out.note(key+'_rows','skipped','no_rows');
}

// Never send arbitrary comments or identifiers back to the operator.
function matchedRows(samples,rows) {
  const seen = new Map();
  for (const r of rows) seen.set(r.sample, seen.has(r.sample) ? null : r);
  return samples.filter(s=>{
    const row=seen.get(s.sample);
    const level=s.score<6?'差评':s.score<9?'中评':'好评';
    return row?.validRow && row.match && row.score===s.score && row.level===level &&
      Object.hasOwn(topics,s.feature) && row.survey===topics[s.feature] && row.tag===s.tag &&
      row.app===(s.client==='phone') && row.pad===(s.client==='tablet') &&
      row.recommend===(s.feature==='recommend') && row.feature===(s.feature!=='recommend');
  }).length;
}

// Only the derived, non-identifying fields leave the browser context.
function tableSnapshot(root,{keyword,userId,surveyNames,knownTags}) {
  const norm = value => (value||'').trim().replace(/\s+/g,'').toLowerCase();
  const visible = node => !!node?.getClientRects().length && getComputedStyle(node).visibility!=='hidden';
  const table = root.querySelector('.el-table__body-wrapper') || root;
  const rows = Array.from(table.querySelectorAll('tbody tr')).filter(visible).map(row=>{
    const cells = [...row.cells].map(cell=>norm(cell.innerText));
    const [time,uid,platform,type,topic,score,tag,comment] = cells;
    const survey = surveyNames.find(name=>norm(name)===topic?.replace(/(?:功能)?nps$/,''));
    const rating = /^(10|[0-9])(?!\d)/.exec(score);
    return {
      sample:/^qa-nps-[a-f0-9]{8}$/.test(norm(keyword)) && comment?.startsWith(norm(keyword)+'-') &&
        /^qa-nps-[a-f0-9]{8}-[0-9]{2}$/.test(comment) ? keyword+'-'+comment.slice(-2) : undefined,
      tag:knownTags.find(t=>norm(t)===tag),level:score?.match(/(好评|中评|差评)$/)?.[1],
      day:time?.slice(0,10),validRow: cells.length===9 && !!time && !!uid && /^(app|pad)$/.test(platform),
      app:platform==='app',pad:platform==='pad',recommend:type==='app推荐',feature:type==='功能nps',survey,
      score:rating ? Number(rating[1]) : null,closed:score?.includes('关闭')===true,
      match:keyword ? (comment?.includes(norm(keyword)) || uid?.includes(norm(keyword)))===true : false,
      user:userId ? uid===norm(userId) : false
    };
  });
  const pager = root.querySelector('.el-pagination') || root;
  const total = /共\s*([\d,]+)\s*条/.exec(pager.innerText);
  const current = pager.querySelector('[aria-current="page"],.el-pager li.is-active,.el-pager li.active');
  return {rows, total:total?Number(total[1].replace(/,/g,'')):null,
    current:current ? Number(current.innerText) : null,
    empty:!rows.length && /暂无数据/.test(table.innerText)};
}
function sameRoute(url,target) {
  return url === target || url.startsWith(target+'?');
}
async function collect(page,{dashboard,samples=[],settled,overviewUrl=overview,keyword='',userId=''}={}) {
  const out = receipt();
  if (overviewUrl!==overview || !sameRoute(page.url(),overview)) {
    out.note('origin','blocked','unexpected_page');
    return out.finish();
  }
  const timeout = 4000;
  const main = page.locator('main:visible,[role="main"]:visible');
  const ensure = url => requireState(sameRoute(page.url(),url));
  const button = (name,root=main) => root.getByRole('button',{name,exact:true});
  const tap = async (name,url=feedback) => {
    ensure(url);
    requireState(['查看反馈记录','重置','查询','下一页'].includes(name));
    await button(name).click({timeout});
  };
  async function settle(url=feedback) {
    ensure(url);
    if (settled) await settled();
    await main.locator('.el-loading-mask:visible').first().waitFor({state:'hidden',timeout:8000});
    await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
    ensure(url);
  }
  async function attempt(key,fn,reason) {
    try {return await fn()}
    catch {out.note(key,'blocked',reason?.()||'page_or_data_unavailable');return null}
  }
  const search = main.getByRole('textbox',{name:'用户 ID 或反馈内容',exact:true})
    .or(main.getByPlaceholder('用户 ID 或反馈内容',{exact:true}));
  const table = async (needle=String(keyword||''),uid=String(userId||'')) => {
    await settle();
    const data = await main.evaluate(tableSnapshot,{keyword:needle,userId:uid,surveyNames,
      knownTags:needle ? samples.map(s=>s.tag) : []});
    requireState(Number.isSafeInteger(data.total) && data.total>=0);
    return data;
  };
  const headline = async () => {
    await settle();
    return feedbackStats(await main.evaluate(root=>root.innerText.split('提交时间')[0]));
  };
  const reset = async () => {
    await tap('重置');
    await settle();
    requireState((await search.inputValue({timeout}))==='');
    return table();
  };
  const overviewResult = await attempt('overview',async()=>{
    ensure(overview);
    await button('查看反馈记录').waitFor({timeout});
    await tap('查询',overview);
    await settle(overview);
    const raw = await main.innerText({timeout});
    const s = overviewStats(raw);
    checkOverview(out,'overview',s);
    if (dashboard) await attempt('top_features',async()=>{
      const visible=await main.locator('table tbody tr:visible').evaluateAll(rows=>
        rows.map(row=>Array.from(row.cells,cell=>cell.innerText.trim())));
      topFeatures(out,dashboard().features,visible);
    });
    await attempt('overview_distribution',()=>checkDistribution(out,raw,s));
    out.compare('overview_sections',['有效反馈趋势','APP推荐评分分布','功能反馈Top5']
      .map(name=>Number(compact(raw).includes(name))),[1,1,1]);
    return s;
  });
  const arrived = await attempt('feedback_navigation',async()=>{
    await tap('查看反馈记录',overview);
    await page.waitForURL(url=>sameRoute(url.href,feedback),{timeout:8000});
    await button('重置').waitFor({timeout});
    return reset();
  });
  if (!arrived) return out.finish();
  const base = await attempt('feedback_cards',headline);
  if (base && overviewResult) comparePeriods(out,'overview_feedback_totals',
    [overviewResult.sent,overviewResult.valid],[arrived.total,base.valid]);

  await attempt('detail',async()=>{
    if (!arrived.rows.length) return out.note('detail','skipped','no_rows');
    ensure(feedback);
    const i = Math.max(0,arrived.rows.findIndex(row=>row.score>0));
    const detail = button('详情').nth(i);
    await detail.click({timeout});
    const dialog = page.getByRole('dialog',{name:'反馈详情',exact:true});
    try {
      await dialog.waitFor({timeout});
      const matches = await dialog.evaluate((el,idx)=>{
        const text = el.innerText.replace(/\s+/g,'');
        const root = document.querySelector('main .el-table__body-wrapper') || document.querySelector('main');
        const cells = [...root.querySelectorAll('tbody tr')].filter(r=>r.getClientRects().length)[idx]?.cells;
        const labels = [1,2,4].map(j=>cells?.[j]?.innerText.replace(/\s+/g,''));
        return labels.map(s=>Number(!!s && text.includes(s)));
      },i);
      out.compare('detail_identity_platform_survey',matches,[1,1,1]);
    } finally {
      await button('关闭此对话框',dialog).click({timeout});
      await dialog.waitFor({state:'hidden',timeout});
    }
  });
  const all = await attempt('pagination',async()=>{
    const rows = [...arrived.rows];
    const size = rows.length;
    requireState(size || arrived.total===0);
    const pages = size ? Math.ceil(arrived.total/size) : 0;
    requireState(pages<=1 || arrived.current===1);
    let visited=pages ? 1 : 0;
    for(let i=2;i<=pages;i++){
      await tap('下一页');
      const next = await table();
      requireState(next.total===arrived.total && next.current===i);
      rows.push(...next.rows);
      visited++;
    }
    out.compare('feedback_row_count',[rows.length],[arrived.total]);
    if (pages>1) out.compare('pagination',[visited,rows.length],[pages,arrived.total]);
    else out.note('pagination','skipped','single_page');
    if (rows.length) out.compare('feedback_rows',[rows.filter(r=>r.validRow && r.closed===(r.score===0)).length],[rows.length]);
    if (base) checkScores(out,'feedback',base,rows);
    if (dashboard) trend(out,dashboard().days,rows);
    if (overviewResult) {
      const rec=rows.filter(r=>r.recommend);
      const stats=scoreStats(rec);
      comparePeriods(out,'overview_valid_and_closures',[stats.valid,rows.filter(r=>r.closed).length],
        [overviewResult.appValid,overviewResult.closed]);
      if (stats.valid) comparePeriods(out,'recommend_nps',[overviewResult.nps],[stats.nps]);
      else out.note('recommend_nps','skipped','no_recommendations');
    }
    return rows;
  });
  await attempt('reset',async()=>{
    const first=await reset();
    out.compare('reset_after_paging',[first.current??1,first.total,first.rows.length],[1,arrived.total,arrived.rows.length]);
  });
  const deadline=Date.now()+75000;
  const wrapper = label=>main.locator('.el-select__wrapper:visible').filter({hasText:label});
  const selectOption = async (label,name) => {
    ensure(feedback);
    await wrapper(label).click({timeout});
    const option=page.locator('.el-select-dropdown:visible .el-select-dropdown__item:visible,[role="listbox"]:visible [role="option"]:visible')
      .filter({hasText:new RegExp('^\\s*'+name.split(' ').join('\\s*')+'\\s*$','i')});
    await option.click({timeout});
    await settle();
  };
  for (const [key,label,name] of filters) {
    if (Date.now()>=deadline) {
      out.note(key,'blocked','filter_deadline');
      continue;
    }
    let phase='filter_control';
    await attempt(key,async()=>{
      if (label==='全部功能' && await wrapper(label).evaluate(el=>el.classList.contains('is-disabled'),null,{timeout}))
        await selectOption('全部类型','功能 NPS');
      phase='filter_option';
      await selectOption(label,name);
      phase='filter_query';
      await tap('查询');
      phase='filter_results';
      const part=await table();
      const cards=await headline();
      checkFilter(out,key,all,part,cards,base,arrived.rows.length);
    },()=>phase);
    await attempt(key+'_reset',async()=>{
      const first=await reset();
      const cleared=await wrapper(label).isVisible();
      out.compare(key+'_reset',[first.total,first.rows.length,Number(cleared),first.current??1],
        [arrived.total,arrived.rows.length,1,1]);
    });
  }
  // Confirm that both date bounds are inclusive. Restrict to the known QA batch,
  // and use only dates inside the initial unfiltered result set.
  async function checkSampleDates(rows) {
    const start=main.getByPlaceholder('提交开始日',{exact:true});
    const end=main.getByPlaceholder('提交结束日',{exact:true});
    const lo=await start.inputValue({timeout}), hi=await end.inputValue({timeout});
    const sampleDay=rows.find(r=>r.match)?.day;
    requireState(sampleDay && sampleDay>=lo && sampleDay<=hi && lo<hi);
    for (const [name,day] of [['included',sampleDay],['control',sampleDay===lo?hi:lo]]) {
      ensure(feedback);
      await start.click({timeout});
      await start.fill(day,{timeout});
      await start.press('Tab',{timeout});
      await end.fill(day,{timeout});
      await end.press('Enter',{timeout});
      await settle();
      requireState(await start.inputValue({timeout})===day && await end.inputValue({timeout})===day &&
        await search.inputValue({timeout})===keyword);
      await tap('查询');
      const filtered=await table();
      out.compare('date_'+name,[filtered.total,filtered.rows.filter(r=>r.match && r.day===day).length],
        [rows.filter(r=>r.match && r.day===day).length,Math.min(arrived.rows.length,filtered.total)]);
    }
  }
  const searchFor = async (key,needle,isUser=false) => {
    ensure(feedback);
    await search.fill(needle,{timeout});
    await tap('查询');
    const part=await table(isUser?'':needle,isUser?needle:'');
    if (key==='empty') out.compare('empty_result',[part.total,part.rows.length,Number(part.empty)],[0,0,1]);
    else {
      const matches = r=>isUser?r.user:r.match;
      if (all) out.compare(key+'_total',[part.total],[all.filter(matches).length]);
      if (key==='keyword' && samples.length) {
        const rows=[...part.rows], size=arrived.rows.length;
        requireState(size>0 && (part.total<=size || part.current===1));
        for (let i=2;i<=Math.ceil(Math.min(part.total,samples.length)/size);i++) {
          await tap('下一页');
          const more=await table(needle);
          requireState(more.current===i && more.total===part.total);
          rows.push(...more.rows);
        }
        out.compare('keyword_matches',[part.total===samples.length && rows.length===part.total ?
          matchedRows(samples,rows) : 0],[samples.length]);
      } else if (part.rows.length) out.compare(key+'_matches',[part.rows.filter(matches).length],[part.rows.length]);
      else out.note(key+'_matches','skipped','no_matching_sample');
    }
    if (base) {
      const filtered=await headline();
      const keys=['valid','good','neutral','bad','nps'];
      out.compare(key+'_summary_unchanged',keys.map(k=>filtered[k]),keys.map(k=>base[k]));
    }
    if (key==='keyword' && /^QA-NPS-[a-f0-9]{8}$/.test(needle) && part.total && all)
      await attempt('dates',()=>checkSampleDates(all));
  };
  const queries=[['empty','NPSQA_NO_MATCH_'+Date.now(),false]];
  if (keyword) queries.push(['keyword',String(keyword),false]);
  if (userId) queries.push(['user',String(userId),true]);
  for(const [key,needle,isUser] of queries) {
    await attempt(key,()=>searchFor(key,needle,isUser));
    await attempt(key+'_reset',async()=>{
      const first=await reset();
      out.compare(key+'_reset',[first.total,first.rows.length],[arrived.total,arrived.rows.length]);
    });
  }
  return out.finish();
}
module.exports={tableSnapshot,surveyNames,matchedRows,collect,overviewStats,feedbackStats,scoreStats,checkOverview,checkScores,checkFilter,receipt,checkDistribution,comparePeriods};
