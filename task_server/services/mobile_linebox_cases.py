"""Reviewed QA fixtures and executable acceptance checks for Feishu story 7164507881."""
import hashlib
import time
from urllib.parse import urlencode

from . import requirement_scripts as scripts

STORY = '7164507881'
SOURCE = 'b278321b23ea08ceb7a6f1788e2bb309e06629e2f364cd00a8bd659ac1c90ccb'
PRINTER = '9888E0094F2A'
RELEASE_PRINTER = '681268D090B7'
AUTHORIZED_RELEASES = {
    ('android','524','UQG0220513008845'),
    ('ios','235','00008110-000150CC21C2801E'),
}
# Frozen QA model IDs. Names alone are insufficient: v1/detail must agree before dispatch.
MODELS = {
    'one': ('1539278080505671680', 'ai 建模打印测试', 2, 1),
    'split': ('1529549655169781760', '多色模型测试', 2, 1),
    'multi': ('1527635759680081920', '机械哥斯拉', 2, 5),
    'color_dialog': ('1494011745485819904', '北极星钥匙链', 0, 1),
    'mono': ('1390028894043815936', '模型测试', 0, 5),
}
TITLES = {
    'C4': 'EP7无多色线盒单盘多色模型首次进入提示验证',
    'C5': 'EP7无多色线盒单盘多色模型二次进入不弹提示验证',
    'C6': '多盘模型手动换色提示文案验证',
}
SAMPLES = {'C4': ('one',), 'C5': ('one',), 'C6': ('multi', 'mono'), 'C7': ('color_dialog',)}


RETIRED_TITLE = '颜色设置确认弹窗排版视觉核对'
SCOPE_NOTE = '2026-12-01 需求范围确认：颜色确认弹窗排版已移出验收范围。'


def reviewed_source(source):
    if source.get('id') != SOURCE or (source.get('requirement_ref') or {}).get('requirement_id') != STORY:
        return source
    return dict(source, clauses=[c for c in source['clauses'] if c['id'] != 'P7'],
                scope_note=SCOPE_NOTE)


def layout_case(row):
    name = row.get('title', '')
    return ('颜色' in name and ('弹窗' in name or '弹框' in name)
            and any(word in name for word in ('排版', '布局', '视觉')))


def apply_reviewed_design(result):
    # Project the old signed material into today's plan. The archived JSON stays intact.
    points = result.get('points', [])
    retired = {p['id'] for p in points if layout_case(p) or set(p.get('refs', [])) == {'P7'}}
    cases = [c for c in result.get('cases', []) if not layout_case(c) and
             not (c.get('point_ids') and set(c['point_ids']) <= retired)]
    result['points'] = [dict(p, refs=[ref for ref in p.get('refs', []) if ref != 'P7'])
                        for p in points if p['id'] not in retired]
    result['cases'] = [dict(c, point_ids=[pid for pid in c.get('point_ids', []) if pid not in retired])
                       for c in cases]
    ids = {c['id'] for c in cases}
    coverage = result.get('coverage', {})
    if 'requirements' in coverage:
        coverage['requirements'] = [dict(r, case_ids=[cid for cid in r['case_ids'] if cid in ids])
                                    for r in coverage['requirements'] if r['source'] != 'P7']
    checks = result.get('checks', {})
    for key, excluded in [('uncovered_point_ids', retired), ('unreferenced_source_ids', {'P7'})]:
        if key in checks:
            checks[key] = [value for value in checks[key] if value not in excluded]
    if 'cases_without_plan' in checks:
        checks['cases_without_plan'] = [cid for cid in checks['cases_without_plan'] if cid in ids]
    result['scope_note'] = SCOPE_NOTE


class FixtureReadError(ValueError):
    pass


def read_fixtures(username, cases, printer=PRINTER, samples=None):
    samples = samples or SAMPLES
    from .puzzle_preset_api import _authorized_runtime
    from task_server.api_testing.executor import HttpExecutor, ExecutorLimits
    base = 'https://qa-print.wisebeginner3d.com/app'
    _, runtime = _authorized_runtime(username, '测试')
    if runtime.base_url_for('default').rstrip('/') != base:
        raise ValueError('QA 环境地址与工作台配置不符')
    executor = HttpExecutor(None, None, limits=ExecutorLimits(timeout_seconds=8, max_redirects=0))

    def read(endpoint, **params):
        url = base + '/print3d/api/v1/' + endpoint
        if params:
            url += '?' + urlencode(params)
        response = executor._request('GET', url, dict(runtime.headers), None,
                                     authorized_base=base, follow_redirects=False)
        body = response.json_body or {}
        if response.status_code != 200 or body.get('code') not in (0, '0'):
            raise FixtureReadError(f"{endpoint} 返回 HTTP {response.status_code}，业务码 {str(body.get('code'))[:16]}")
        return body.get('data')

    devices = read('devices/list')
    if not isinstance(devices, list):
        raise ValueError('QA 设备清单格式异常')
    selected = [d for d in devices if d.get('selected') is True or d.get('selected') == 1]
    def matches(device):
        return any(str(device.get(key) or '').upper().replace(':', '') == printer
                   for key in ('mac', 'deviceOriSn'))
    current = selected[0] if len(selected) == 1 else {}
    evidence = dict(printer=printer, bound=any(matches(d) for d in devices), selected=matches(current),
                    current_name=str(current.get('name') or '未确定'), device_type=current.get('deviceType'),
                    devices=len(devices), samples={})
    if matches(current) and current.get('deviceType') == 'EP7':
        detail = read('devices/info', deviceSn=current['sn'])
        if not isinstance(detail,dict) or not matches(detail) or detail.get('deviceType') != 'EP7':
            raise ValueError('设备详情与绑定记录不一致')
        evidence['station_status'] = ('未上报' if 'matlStationInfo' not in detail else
                                      '未返回线盒' if detail['matlStationInfo'] is None else '已返回线盒信息')
    for key in sorted({sample for case in cases for sample in samples[case]}):
        sn, name, color, count = MODELS[key]
        model = read('model/detail', modelSn=sn, deviceType='EP7') or {}
        parts = model.get('components')
        expected_mode = {'one':'ORIGINAL', 'split':'SPLIT'}.get(key)
        mode_ok = not expected_mode or (isinstance(parts, list) and len(parts) == 1
                  and parts[0].get('objLoadMode') == expected_mode)
        evidence['samples'][key] = dict(name=name, sn=sn, color=model.get('colorfulType'),
            components=len(parts) if isinstance(parts, list) else None,
            valid=(mode_ok and model.get('sn') == sn and model.get('modelName') == name
                   and model.get('colorfulType') == color and isinstance(parts,list) and len(parts) == count))
    return evidence


def scope_case(snapshot):
    meta = snapshot['metadata']
    if meta.get('source_id') == SOURCE:
        for case, title in {**TITLES, 'C7': RETIRED_TITLE}.items():
            if '线盒验收预检及验证 · '+title in snapshot['source_yaml']:
                return case
    return None


def assess(case, facts, keys=None):
    reasons = []
    for key in keys or SAMPLES[case]:
        sample = facts['samples'][key]
        if not sample['valid']:
            reasons.append(f"QA 模型 {sample['name']}（{sample['sn']}）与已核定的颜色类型或组件数不符")
    if case in ('C4','C5','C7') and not facts['selected']:
        reason = '已绑定但未选中' if facts['bound'] else '未在 QA 账号绑定清单中找到'
        reasons.append(f"指定打印机 {facts.get('printer',PRINTER)} {reason}；当前选中 {facts['current_name']}")
    if case in ('C4','C5') and facts['selected'] and facts['device_type'] != 'EP7':
        reasons.append('指定设备的实报机型不是 EP7')
    if case in ('C4','C5') and facts['selected'] and facts.get('station_status') != '未返回线盒':
        reasons.append('设备详情未能佐证无多色线盒：'+str(facts.get('station_status','未知')))
    return reasons


def compile_case(case_id, platform, printer=PRINTER):
    title = TITLES[case_id]
    flow = [{'launch':'com.kfb.model'}]
    roles = ['launch']
    tasks, task_roles = [], []

    def step(action, target, role='business', **options):
        flow.append({action:target, **options})
        roles.append(role)

    def wait(value, timeout=12000):
        step('aiWaitFor', value, 'guard', timeout=timeout)

    def tap(value):
        wait(value+'可见')
        step('aiTap',value)

    def open_model(key):
        name = MODELS[key][1]
        tap('首页顶部用于搜索模型的搜索框或放大镜')
        step('aiInput', '模型搜索输入框', value=name)
        tap('搜索页用于提交关键词的“搜索”按钮')
        if key == 'one':
            tap('搜索结果顶部“全部”右侧的“模型”分类标签')
            tap('模型搜索结果中名称完整为“'+name+'”的模型卡片')
            wait('模型详情右上有收藏、分享和更多，屏幕底部有固定的“去打印”按钮')
            step('aiScroll', '模型详情页的中间内容区，向下浏览到封面下方的标题和模型文件',
                 direction='down', scrollType='singleAction', distance=850)
            wait('封面下方的真实模型名称为“'+name+'”，有模型文件条目 model_color')
        else:
            tap('搜索结果卡片“'+name+'”')
            wait('模型详情页标题为“'+name+'”')

    # Read-only inspection stops at the component list or a dialog. No action can start a job.
    if case_id != 'C6':
        wait('首页当前打印机卡片的设备编号包含 '+printer)
    if case_id in ('C4', 'C5'):
        wait('首页设备卡显示当前 EP7 名称或编号，页面可进入模型搜索')
        open_model('one')
        tap('单文件模型详情页底部打开打印预览的蓝色“去打印”按钮')
        wait('单盘模型预览中可见构建板和模型，或覆盖在该画布上的多色线盒介绍提示', timeout=90000)
        if case_id == 'C4':
            expected = '首次提示中明确说明搭配多色线盒可一次性打印出多色效果，有“去看看”或“前往商城购买”的入口，还能看到单独的关闭控件'
            step('aiAssert',expected)
            tap('首次线盒介绍弹窗外的圆形关闭叉号，或弹窗内仅用于关闭介绍的“确认”按钮')
            expected = '首次线盒介绍已关闭，当前仍在原第1盘模型预览，画布中可见模型且底部下一步可用'
        else:
            expected = '已加载的第1盘模型预览画布和下一步按钮可见，页面上没有首次线盒购买提示弹窗'
    elif case_id == 'C6':
        for index, key in enumerate(SAMPLES[case_id]):
            if index:
                tasks.append({'name':'线盒验收预检 · 多盘多色模型','flow':flow})
                task_roles.append(roles)
                flow, roles = [{'launch':'com.kfb.model'}], ['launch']
                # The second model is accessed from the in-app model detail/search history.
                tap('组件选择页左上角返回按钮')
                tap('模型详情页左上角返回按钮')
                step('aiInput','模型搜索输入框',value=MODELS[key][1])
                tap('搜索页用于提交关键词的“搜索”按钮')
                tap('搜索结果卡片“'+MODELS[key][1]+'”')
            else:
                open_model(key)
            tap('模型详情页底部蓝色“下一步”按钮')
            wait('当前模型选择页列出五个可独立打印的组件或五个盘，并有分别勾选或计数的控件')
            expected = '组件选择页顶部说明打印单个组件后可手动更换不同颜色耗材、继续打印其余组件，最后拼装成多颜色模型'
            step('aiAssert',expected)
    if case_id != 'C6':
        step('aiAssert',expected)
    tasks.append({'name':'线盒验收预检及验证 · '+title,'flow':flow})
    task_roles.append(roles)
    source = scripts.yaml.safe_dump({'android':{},'tasks':tasks},
                                   allow_unicode=True,sort_keys=False,width=65535)
    static = scripts.validate_yaml_static_executable(source, strict=True)
    score = scripts.score_midscene_yaml_executable(source, generated=True, compiler_roles=task_roles)
    dry = scripts.dry_run_midscene_yaml(source, app_package='com.kfb.model')
    if static['warnings'] or not all(check['ok'] for check in (static,score,dry)):
        raise ValueError(('线盒脚本检查失败', static['warnings'], static['errors'], score['errors'], score['warnings'], dry['errors']))
    return dict(ready=True,revision=hashlib.sha256(source.encode()).hexdigest(),yaml_content=source,
                score=score['score'],dry_run=dry['mode'])


def attach(cases, platform, printer=PRINTER):
    for case in cases:
        # IDs and editorial suffixes change between design runs. Bind to the reviewed
        # business scenario, inside the caller's immutable source revision.
        def normalized(title):
            return title.removesuffix('验证').removesuffix('核对').strip()
        for kind, title in TITLES.items():
            if normalized(case['title']) == normalized(title):
                case.setdefault('scripts', {})[platform] = compile_case(kind, platform, printer)
                break


def preflight(batch):
    pending = {a['snapshot_id'] for a in batch['case_attempts']
               if a['status'] in ('queued','blocked') and not a.get('job_id')}
    cases = {case for snap in batch['snapshots'] if snap['snapshot_id'] in pending
             for case in [scope_case(snap)] if case}
    retired = {'C7': ([SCOPE_NOTE], {})} if 'C7' in cases else {}
    cases.discard('C7')
    if not cases:
        return retired
    if (batch['selection'].get('expected_build') or {}).get('environment') != 'qa':
        return retired | {case: (['此需求需要 QA 测试环境'], {}) for case in cases}
    try:
        printer = PRINTER
        scoped = [snap for snap in batch['snapshots'] if scope_case(snap) in ('C4','C5','C7')]
        if scoped and all(RELEASE_PRINTER in snap['source_yaml'] for snap in scoped):
            # The immutable normal release snapshot validates package/build/target. Only
            # the two operator-approved notice IDs can select this printer in QA.
            target, = batch['selection']['targets']
            build = batch['selection']['expected_build']
            notices = {
                'android': 'om_x100b7fd60e4da8b8cfdf0e971dd081c',
                'ios': 'om_x100b7fd6613ac084b4f7bc1544b4cbd',
            }
            if build.get('build_id') != notices.get(target['platform']) or not any(
                (target['platform'],target['device_id']) == (p,d) for p,_,d in AUTHORIZED_RELEASES):
                return retired | {case: (['本次构建或手机未获专项 EP7 授权'], {}) for case in cases}
            printer = RELEASE_PRINTER
        samples = dict(SAMPLES)
        for snap in batch['snapshots']:
            kind = scope_case(snap)
            if kind == 'C7' and MODELS['one'][1] in snap['source_yaml']:
                samples[kind] = ('one',)
            if kind in ('C4','C5','C7') and MODELS['split'][1] in snap['source_yaml']:
                samples[kind] = ('split',)
        for attempt_no in range(2):
            try:
                facts = read_fixtures(batch['owner_username'], cases, printer, samples)
                break
            except Exception:
                if attempt_no:
                    raise
                time.sleep(1)
    except Exception as error:
        reason = str(error) if isinstance(error, FixtureReadError) else type(error).__name__
        return retired | {case: ([f'QA 设备或模型预检无法完成（{reason}）'], {}) for case in cases}
    return retired | {case: (assess(case, facts, samples[case]), dict(facts, samples={key: facts['samples'][key] for key in samples[case]}))
            for case in cases}


def first_visit(batch, attempt):
    for snap in batch['snapshots']:
        if scope_case(snap) != 'C4':
            continue
        rows = [a for a in batch['case_attempts'] if a['snapshot_id'] == snap['snapshot_id']
                and a['device_id'] == attempt['device_id'] and a['runner_id'] == attempt['runner_id']]
        if rows:
            first = max(rows, key=lambda a:a['attempt_no'])
            if first['status'] == 'passed' and first['job_id']:
                return 'passed'
            if first['status'] in ('queued','running','blocked'):
                return 'waiting'
    return 'missing'
