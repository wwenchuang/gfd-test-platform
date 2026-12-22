"""Reviewed filter interactions for the mobile multicolor model release."""
import hashlib
from . import requirement_scripts as scripts


def case_script(case_id, platform):
    titles = {'C1':'推荐列表按打印时间和模型类型筛选', 'C2':'玩具分类支持按模型类型筛选',
              'C3':'选择多色模型后核对结果卡片的多色标记', 'C8':'模型类型从多色恢复为全部'}
    title = titles[case_id]
    flow = [{'launch':'com.kfb.model'}]
    roles = ['launch']

    def step(action, value, role, **kwargs):
        flow.append({action:value, **kwargs})
        roles.append(role)

    def wait(text):
        step('aiWaitFor', text, 'guard', timeout=12000)

    def tap(text):
        wait(text+'可见且可以点击')
        step('aiTap', text, 'business')

    wait('智小白首页有推荐、热门和最新模型分类')
    step('aiScroll', '首页下半屏的模型卡片列表，向下浏览，让推荐分类栏吸顶', 'business',
         direction='down', scrollType='singleAction', distance=680)
    tab = '玩具' if case_id == 'C2' else '推荐'
    if platform == 'ios' and case_id == 'C1':
        wait('智小白首页模型列表的“推荐”分类已选中，其下方同一行可见“时间”和“模型类型”两个筛选按钮')
    else:
        tap('首页横向模型分类栏中的“'+tab+'”文字')
    model = '分类栏下一行写有“模型类型”的下拉按钮'
    if case_id == 'C1':
        tap('分类栏下一行写有“时间”的下拉按钮')
        wait('时间下拉选项同时列出全部、1小时内、1-4小时、4小时+')
        tap('时间下拉选项中的“全部”')
    if case_id == 'C2':
        wait('玩具分类被选中，分类栏下方最右侧可见带漏斗图标的“筛选”文字')
        tap('玩具分类下方工具栏最右侧的“筛选”文字和漏斗图标')
        options = '玩具分类的筛选面板内，模型类型同时列出全部、单色模型、多色模型'
    else:
        tap(model)
        options = '模型类型下拉选项同时列出全部、单色模型、多色模型'
    wait(options)
    if case_id in ('C3','C8'):
        tap('模型类型下拉选项中的“多色模型”')
        expected = '模型类型筛选显示已选“多色模型”，下方模型结果卡片的缩略图带有文字“多色”的角标'
        if case_id == 'C8':
            wait('筛选栏显示已选“多色模型”')
            tap('分类栏下一行已选“多色模型”的下拉按钮')
            tap('模型类型下拉选项中的“全部”')
            expected = '模型类型下拉列表已收起，筛选栏恢复默认“模型类型”且下方可见模型卡片'
        wait(expected)
    else:
        expected = options
    step('aiAssert', expected, 'business')
    source = scripts.yaml.safe_dump({'android':{},'tasks':[{'name':title,'flow':flow}]},
                                    allow_unicode=True,sort_keys=False,width=65535)
    static = scripts.validate_yaml_static_executable(source, strict=True)
    score = scripts.score_midscene_yaml_executable(source, generated=True, compiler_roles=[roles])
    dry = scripts.dry_run_midscene_yaml(source, app_package='com.kfb.model')
    if not static['ok'] or static['warnings'] or not score['ok'] or not dry['ok']:
        raise ValueError(('filter_script_invalid',static['warnings'],static['errors'],score['errors'],dry['errors']))
    script = dict(ready=True,revision=hashlib.sha256(source.encode()).hexdigest(),yaml_content=source,
                  score=score['score'],dry_run=dry['mode'])
    return dict(id=case_id,title=title,expected=expected,scripts={platform:script})


def corrected_cases(cases, platform):
    return [dict(case, **case_script(case['id'],platform)) if case['id'] in ('C1','C2','C3','C8')
            else case for case in cases]


def reviewed_linebox_plan(cases, platform, printer):
    from . import mobile_linebox_cases as linebox
    linebox.attach(cases, platform, printer)
    scenarios = {}
    for case in cases:
        asset = case.get('scripts', {}).get(platform, {})
        marker = linebox.scope_case({'metadata': {'source_id': linebox.SOURCE},
                                     'source_yaml': asset.get('yaml_content', '')})
        if marker in linebox.TITLES and asset.get('ready'):
            if marker in scenarios:
                raise ValueError('线盒专项生成重复：' + linebox.TITLES[marker])
            scenarios[marker] = case
    missing = [title for kind, title in linebox.TITLES.items() if kind not in scenarios]
    smoke = next((c for c in cases if c['id'] == 'C1'), None)
    if missing or not smoke or smoke in scenarios.values():
        raise ValueError('线盒专项缺少已审冒烟或业务场景：' + '、'.join(missing))
    return [dict(smoke, **case_script('C1', platform)), *(scenarios[k] for k in linebox.TITLES)]


def submit_reviewed(db,cfg,scope,run_id,event,design,original):
    from . import feishu_build_plan as bp, mobile_release_replay as replay, requirement_intake as intake
    from .mobile_notice_acceptance import phase_result
    p=scope['platform']
    receipt=replay._receipt(original) or {}
    if (receipt.get('verified') is not True or receipt.get('mode')!='upgrade'
            or any(receipt.get(k)!=scope[k] for k in ('package','build','message_id','version','code','device'))
            or receipt.get('job_id') not in {a['job_id'] for a in original['case_attempts']}):
        raise ValueError('multicolor_parent_install_unverified')
    cases = [dict(c, scripts=dict(c.get('scripts', {}))) for c in design['cases']]
    from . import mobile_linebox_cases as linebox
    if (scope['source_id'] == linebox.SOURCE and
            (p,scope['build'],scope['device']) in linebox.AUTHORIZED_RELEASES):
        cases = reviewed_linebox_plan(cases, p, linebox.RELEASE_PRINTER)
    else:
        cases = corrected_cases(cases, p)
        if scope['source_id'] == linebox.SOURCE:
            linebox.attach(cases, p)
    revision_list=[c['scripts'][p]['revision'] for c in cases if c.get('scripts',{}).get(p,{}).get('ready')]
    identity=dict(scope['identity'],parent_smoke=original['ui_batch_id'],reviewed_scripts=revision_list)
    revision=hashlib.sha256(intake._json(identity).encode()).hexdigest()
    settings=dict(cfg,generated_targets={p:dict(device_id=scope['device'],runner_id=scope['runner'])})
    build={k:identity[k] for k in ('package','version_name','version_code','environment','build_id')}
    def create(_):
        plan=scripts.build_plan(settings,{'cases':cases},scope['source_id'],p,revision)
        return dict(plan,build=build)
    key=run_id+'/review/'+revision
    replay.freeze(db,key,cfg['user_id'],lambda:dict(scope,revision=revision,identity=identity))
    bp.freeze_script_plan(cfg['user_id'],cfg['app_id'],revision,create)
    result=bp.submit_design(settings,event,scope['source_id'],p,identity,{'cases':cases},origin='integration')
    phase,bid,state=phase_result(result)
    column='remaining' if phase=='remaining' else 'smoke'
    with db:
        db.execute(f'UPDATE mobile_release_runs SET status=?,{column}=COALESCE({column},?),installation=? WHERE message_id=?',
                   (state,bid,intake._json(receipt),key))
    return p,phase,bid,state
