'use strict';
// Keep the full text and server response in memory. Output only numeric comparisons.
function topFeatures(out,items,visible) {
  if (!Array.isArray(items) || !items.length) return out.note('top_features','skipped','no_feature_samples');
  out.compare('top_features_count',[visible.length,Number(items.length<=5)],[items.length,1]);
  const compact=s=>String(s).replace(/\s/g,'').toLowerCase();
  const equal=items.filter((r,i)=>{
    if (!Array.isArray(r.topTags) || !visible[i] || !['app','pad'].includes(r.platform)) return false;
    const [topic,platform,exposed,count,rate,avg,tags]=visible[i];
    return compact(topic)===compact(r.featureName) && compact(platform)===r.platform &&
      Number(exposed)===r.exposureCount && Number(count)===r.validSubmitCount &&
      Number.parseFloat(rate)===r.submitRate && Number(avg)===r.averageScore &&
      compact(tags)===compact(r.topTags.join('、')) && !r.topTags.includes('其他');
  });
  out.compare('top_features_fields',[equal.length],[items.length]);
  out.compare('top_features_order',[Number(items.every((r,i)=>!i || r.validSubmitCount<=items[i-1].validSubmitCount)),
    new Set(items.map(r=>[r.platform,r.featureCode].join('/'))).size],[1,items.length]);
}
function trend(out,days,rows) {
  const counts=new Map();
  for (const row of rows) {
    if (!row.score) continue;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(row.day) || row.recommend===row.feature)
      return out.note('trend','blocked','unknown_date_or_type');
    const pair=counts.get(row.day)||[0,0];
    pair[row.recommend?0:1]++;
    counts.set(row.day,pair);
  }
  if(!Array.isArray(days) || !counts.size) return out.note('trend','blocked','no_comparable_dates');
  const dates=new Set(days.map(r=>r.day));
  const match=days.filter(r=>{
    const pair=counts.get(r.day)||[0,0];
    return r.recommend===pair[0] && r.feature===pair[1];
  });
  out.compare('trend_daily_submissions',[dates.size,match.length,[...counts.keys()].filter(k=>dates.has(k)).length],
    [days.length,days.length,counts.size]);
}
module.exports={topFeatures,trend};
