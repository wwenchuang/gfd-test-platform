"""Run a workbench loading check on the claimed phone and attach per-page evidence."""
from collections import Counter
from datetime import datetime
import base64
import html
import json
import math
import plistlib
import subprocess
from pathlib import Path
import time

PAGES = ('首页','成长','创作','广场','我的','印章','掐丝珐琅','印章生成3D预览图','打印记录','我的设备',
         '设备列表','我的成长','成长报告','我的勋章','主题专区','Steam课程')


def bounds(row):
    pair = row.get('duration_range_ms')
    if pair is None:
        pair = [row.get('duration_ms')] * 2
    if (not isinstance(pair,(tuple,list)) or len(pair) != 2
            or not all(type(v) in (float,int) and math.isfinite(v) and v >= 0 for v in pair)
            or pair[0] > pair[1]):
        return None
    return pair


def onset_bounds(row):
    if row.get('animation') != 'seen' or 'animation_first_range_ms' not in row:
        return None
    return bounds({'duration_range_ms':row['animation_first_range_ms']})


def onset_note(row):
    if row.get('animation') != 'seen':
        return ''
    pair = onset_bounds(row)
    if pair is None:
        return '已见加载画面，首次出现时间未定位。'
    position = ('提前出现' if pair[1] <= 500 else
                '超过阈值后出现' if pair[0] > 500 else '采样区间跨过阈值')
    return f'加载动画首次出现于 {pair[0]:g}–{pair[1]:g} ms，{position}。'


def assessment(row):
    interval = bounds(row)
    if row.get('status') == 'blocked' or interval is None:
        return '未取得耗时'
    if row.get('timing_scope') == 'generation_and_navigation':
        return '含模型生成耗时，页面阈值待定'
    onset = onset_bounds(row)
    if onset and onset[1] <= 500:
        return '阈值前已见动画'
    if interval[0] <= 500 < interval[1]:
        return '阈值待定'
    if interval[1] <= 500:
        return '本次未超过阈值'
    if row.get('status') != 'observed':
        return '动画证据不足'
    return {'seen':'慢加载已见动画','not_seen':'慢加载未见动画'}.get(row.get('animation'),'动画证据不足')


def run_pages(pages, device, root, collect, progress):
    results = []
    for index,page in enumerate(pages):
        if not progress(index,page):
            break
        directory = root / f'page-{index+1:02}'
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            row = collect(device,page,directory)
            if row['page'] != page or row['status'] not in ('observed','inconclusive','blocked'):
                raise ValueError('采集回执与本页不匹配')
        except Exception as exc:
            row = dict(page=page,status='blocked',animation='unknown',detail='采集未完成 · '+type(exc).__name__,evidence=[])
        row = dict(row,directory=directory.name)
        row.setdefault('evidence',[])
        results.append(row)
        (directory/'result.json').write_text(json.dumps(row,ensure_ascii=False,indent=2))
    return results


def evidence_html(directory, files):
    parts = []
    for filename in files:
        if not isinstance(filename,str) or Path(filename).name != filename:
            continue
        file = directory / filename
        if file.is_symlink() or not file.is_file():
            continue
        label = html.escape(filename)
        # A self-contained report stays available through the authorized batch report endpoint.
        extension = file.suffix.lower()
        if extension in ('.jpg','.jpeg','.png','.webp') and file.stat().st_size < 1800000:
            mime = 'jpeg' if extension in ('.jpg','.jpeg') else extension[1:]
            data = base64.b64encode(file.read_bytes()).decode()
            parts.append(f'<figure><img loading="lazy" alt="{label}" src="data:image/{mime};base64,{data}"><figcaption>{label}</figcaption></figure>')
        elif extension == '.mp4' and file.stat().st_size < 3500000:
            data = base64.b64encode(file.read_bytes()).decode()
            parts.append(f'<video controls preload="none" src="data:video/mp4;base64,{data}"></video>')
        elif extension == '.json' and file.stat().st_size <= 512000:
            data = html.escape(file.read_text())
            parts.append(f'<details><summary>{label}</summary><pre>{data}</pre></details>')
        else:
            parts.append(f'<p>{label} 已保存在 Runner，本页附件超过内嵌上限或格式不支持。</p>')
    return ''.join(parts)


def render(device, platform, version, records, root):
    esc = lambda value: html.escape(str(value),quote=True)
    rows=[]
    anim={'seen':'已观察到','not_seen':'采样中未见','unknown':'未能判定'}
    for row in records:
        pair=bounds(row)
        ms='未取得' if pair is None else (f'{pair[0]:g} ms' if pair[0]==pair[1] else f'{pair[0]:g}–{pair[1]:g} ms')
        files=list(row.get('evidence',[]))
        if 'result.json' not in files:
            files.append('result.json')
        photos=evidence_html(root/row['directory'],files)
        preview=bounds({'duration_range_ms':row.get('preview_content_range_ms')})
        explanation=row.get("detail","")
        if preview:
            explanation+=f' 预览标题出现至模型可见 {preview[0]:g}–{preview[1]:g} ms。'
        rows.append(f'<details><summary><strong>{esc(row["page"])}</strong> <span>{ms}</span>　动画{anim.get(row.get("animation"),"未能判定")}　{assessment(row)}</summary>'
                    f'<p>{esc(explanation)} {esc(onset_note(row))}</p>{photos}</details>')
    counts=Counter(assessment(row) for row in records)
    summary='　'.join(f'{label} {count} 页' for label,count in counts.items())
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>逐页加载测量</title><style>body{max-width:1050px;margin:32px auto;padding:0 18px;background:#101b23;color:#eaf4f2;font:16px/1.6 system-ui}h1{line-height:1.3}summary{cursor:pointer;padding:12px 4px}details{border-bottom:1px solid #48616b}span{color:#8ce5ce}figure{display:inline-block;margin:6px}img,video{max-width:100%;max-height:650px}pre{white-space:pre-wrap}figcaption{font-size:.85em}</style>'
            '<h1>全局加载优化 · 逐页测量</h1><p>'+esc(platform)+' · '+esc(device)+' · QA · '+esc(version)+'</p>'
            '<p>耗时从页面跳转到首屏业务内容出现。区间保留采样误差；跨过 500 ms 的区间无法判定阈值。展开页面可核对采集依据。</p>'
            +'<p>'+esc(summary)+'</p>'+''.join(rows)+'</html>')


def installed_version(runner, device, package):
    if runner.RUNNER_PLATFORM == 'android':
        adb, _ = runner.resolve_adb_with_devices(require_devices=True)
        info = runner.detect_package_info(adb, device, package)
        return info['version_name'], str(info['version_code'])
    raw = subprocess.check_output(['ideviceinstaller','-u',device,'list','-b',package,'--xml'],
                                  timeout=10,stderr=subprocess.DEVNULL)
    app = next((item for item in plistlib.loads(raw) if item.get('CFBundleIdentifier') == package), {})
    return app.get('CFBundleShortVersionString'), str(app.get('CFBundleVersion',''))


def execute(job, runner, collect):
    spec=job['page_loading_probe']
    if (job.get('ui_execution_contract') != 'ui-v1' or not job.get('ui_claim_token')
            or job.get('runtime_environment') != 'qa' or job.get('target_runner_id') != runner.RUNNER_ID
            or str(spec.get('requirement_id')) != '7169491764' or spec.get('threshold_ms') != 500
            or spec.get('pages') != list(PAGES)):
        raise ValueError('逐页测量批次的需求、页面、环境或设备校验失败')
    started=time.monotonic()
    job_id=job['job_id']
    device=job['device_id']
    installed = installed_version(runner, device, spec['package'])
    if installed != (spec['version_name'], str(spec['version_code'])):
        raise ValueError('实装版本与批次回执不符，逐页测量已停止')
    root=runner.WORKSPACE / job_id / 'loading'
    root.mkdir(mode=0o700, parents=True,exist_ok=True)
    interrupted = []
    def progress(index,page):
        reply=runner.post_job_progress(job_id,dict(device_id=device,progress=round(index*95/len(PAGES)),
               current_task_name=page,completed_task_count=index,total_task_count=len(PAGES),message='测量页面加载 · '+page))
        if not isinstance(reply,dict):
            interrupted.append('与工作台失去联系，未继续操作手机')
            return False
        return not (reply.get('ignored')=='terminal_job' or reply.get('cancel') or reply.get('cancel_requested') or reply.get('stop'))
    records=run_pages(PAGES,device,root,collect,progress)
    verdicts=[assessment(r) for r in records]
    complete=len(records)==len(PAGES)
    verified=complete and all(v in ('慢加载已见动画','本次未超过阈值') for v in verdicts)
    version=f"{spec['version_name']} ({spec['version_code']})" + (' · 旧版对照' if spec.get('comparison_only') else ' · 需求验收')
    report=root/'loading.html'
    target_names={'android':'OPPO Reno9','ios':'iPhone 13'}
    model=target_names.get(runner.RUNNER_PLATFORM,device)
    observed_at=datetime.now().astimezone().isoformat(timespec='seconds')
    report.write_text(render(model+' · '+device,runner.RUNNER_PLATFORM,version+' · '+observed_at,records,root))
    name='loading-'+job_id+'.html'
    url,error=runner.upload_report_before_result(job_id,report,name)
    status='failed' if interrupted else ('cancelled' if not complete else ('passed' if verified else 'failed'))
    note=f'已逐项检查 {len(records)}/{len(PAGES)} 页，取得耗时 {sum(bounds(r) is not None for r in records)} 页，超过 500 ms 且已见动画 {verdicts.count("慢加载已见动画")} 页'
    payload=dict(status=status,duration=round(time.monotonic()-started,2),device_id=device,
                 attempts=[],stdout=note,stderr=interrupted[0] if interrupted else ('' if verified else '详见逐页测量报告'),report_url=url,
                 local_report_path=str(report),report_upload_error=error,report_upload_pending=not bool(url),
                 _pending_report_path=str(report),_pending_report_name=name)
    (root.parent/'final_result.json').write_text(json.dumps({k:v for k,v in payload.items() if not k.startswith('_')},ensure_ascii=False))
    return payload
