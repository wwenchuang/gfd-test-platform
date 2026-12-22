from task_server.services import requirement_coverage as coverage, requirement_scripts as scripts

def test_listing_is_a_scope_independent_of_model_proposals():
    source = {'clauses':[{'id':'P1','text':'涉及页面：首页、创作、印章、打印记录、我的、我的设备、成长、掐丝珐琅等'}],
              'prototypes':[{'id':'V1'}], 'figma_refs':[{'file_key':'Ab1','node_id':'42:7','version':'123'}]}
    rows = coverage.inventory(source)
    assert len(rows) == 8
    case = dict(id='C1',title='从首页进入我的设备',expected='我的设备显示已绑定设备',point_ids=['T1'])
    result = dict(cases=[case],points=[dict(id='T1',refs=['P1','V1'])],checks={'uncovered_point_ids':[]})
    coverage.attach(result,source,rows)
    assert [r['text'] for r in result['coverage']['requirements'] if r['case_ids']]==['我的设备']
    assert case['source_refs']==['P1','V1']
    assert result['coverage']['figma']['V1']['node_id']=='42:7'
    assert result['checks']['partial']

def test_transient_loading_cannot_pass_with_ordinary_snapshot():
    case=dict(title='慢加载时显示烧瓶',plan=dict(kind='ui',platforms=['android','ios']),
              navigation={p:[dict(label='掐丝珐琅',visible='显示加载动画')] for p in ('android','ios')},
              expected='内容渲染完成前显示烧瓶')
    for p in ('android','ios'):
        assert '逐帧' in scripts.prepare(case,'com.kfb.model',p)['reason']

def test_settled_result_after_transient_cannot_hide_missing_evidence():
    case = dict(title='首页兜底验证', plan=dict(kind='ui', platforms=['android']),
                navigation={'android':[dict(label='首页', visible='页面显示设备列表')]},
                expected='首页初始化加载时显示统一加载动画，随后正常展示首页内容')
    assert '逐帧' in scripts.prepare(case, 'com.kfb.model', 'android')['reason']


def test_shared_timing_rule_has_two_groups_and_one_independent_result_per_page():
    names = ['页面' + str(i) for i in range(16)]
    source = dict(clauses=[dict(id='P1',text='页面跳转时加载时间超过500毫秒，展示统一的加载动画，涉及页面'+ '、'.join(names)+'等')],prototypes=[])
    rows = coverage.inventory(source)
    design = dict(points=[],cases=[],checks={'uncovered_point_ids':[]})
    coverage.attach(design, source, rows)
    coverage.expand_loading_pages(design, source, rows)
    assert list(map(len,design['coverage']['page_batches'])) == [8,8]
    assert len({c['id'] for c in design['cases']}) == 16
    for row,case in zip(design['coverage']['requirements'],design['cases']):
        assert row['case_ids'] == [case['id']]
        assert '「'+row['subject']+'」' in case['expected']
        assert case['source_refs']==['P1'] and 'scripts' not in case
    source['clauses'][0]['text']='检查以下功能，涉及页面'+ '、'.join(names)
    untouched = dict(points=[],cases=[],coverage={'requirements':[]})
    coverage.expand_loading_pages(untouched, source, coverage.inventory(source))
    assert not untouched['cases']


def test_milliseconds_adjacent_to_chinese_are_not_snapshot_evidence():
    assert scripts._needs_timing_evidence({'expected':'加载超500ms时显示蓝色烧瓶动画，否则直出设备列表'})
    assert scripts._needs_timing_evidence({'precondition':'设置弱网', 'expected':'设备列表就绪'})
    assert not scripts._needs_timing_evidence({'expected':'页面顶部显示掐丝珐琅标题'})


def test_historical_navigation_is_scoped_to_owner_source_and_passed_platform(tmp_path, monkeypatch):
    import hashlib
    import json
    import sqlite3
    from task_server.services import requirement_design, ui_execution_store
    dbpath = tmp_path / 'history.db'
    sid = 'a' * 64
    yaml = 'aiTap: 掐丝珐琅'
    revision = hashlib.sha256(yaml.encode()).hexdigest()
    history = sqlite3.connect(dbpath)
    history.executescript('CREATE TABLE batches(ui_batch_id,owner_user_id,app_id,status,created_ns);'
                          'CREATE TABLE case_attempts(ui_batch_id,case_id,platform,case_revision,status,attempt_no);')
    history.execute("INSERT INTO batches VALUES ('batch','alice','app','passed',1)")
    history.execute("INSERT INTO case_attempts VALUES ('batch',?,'android',?,'passed',1)",
                    ('req-'+sid[:24]+'-C1-android', revision))
    history.commit()
    history.close()
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE designs(owner, source, status, result, finished)')
    script = dict(ready=True, yaml_content=yaml, revision=revision)
    case = dict(id='C1',title='入口冒烟',expected='显示掐丝珐琅标题',point_ids=['T1'],source_refs=['P1'],
                scripts={'android':script,'ios':script})
    db.execute('INSERT INTO designs VALUES (?,?,?,?,?)',('alice',sid,'completed',json.dumps(dict(cases=[case])),2))
    db.commit()
    monkeypatch.setattr(requirement_design, '_db', lambda:db)
    monkeypatch.setattr(ui_execution_store,'default_db_path',lambda:dbpath)
    source=dict(id=sid,app='app',requirement_ref={'source':'workbench'},clauses=[dict(id='P1',text='核对页面')],prototypes=[])
    design=dict(cases=[dict(id='C9',title='入口冒烟',expected='标题',point_ids=['P'])],
                points=[dict(id='P',refs=['P1'])],checks={'uncovered_point_ids':[]},coverage={'requirements':[]})
    scripts.recover_passed_smoke('bob',source,design)
    assert 'scripts' not in design['cases'][0]
    scripts.recover_passed_smoke('alice',source,design)
    recovered=design['cases'][0]
    assert recovered['prior_navigation_batches']=={'android':'batch'}
    assert list(recovered['scripts'])==['android'] and recovered['id']=='C9'
    db.close()


def test_open_ended_page_list_and_undefined_boundary_require_confirmation():
    cases=[dict(title=t,expected='',scripts={'android':{'ready':True}}) for t in ('非列举页面不应用加载动画','加载时长≤500ms时无动画','超过500ms出现动画')]
    result=dict(coverage={'page_case_ids':['Page1']},cases=cases)
    coverage.flag_open_expectations(result,dict(clauses=[dict(text='超过500毫秒展示加载动画，涉及页面首页、我的等')]))
    assert [c['scripts']['android']['ready'] for c in cases] == [False,False,True]


def test_mobile_script_waits_for_final_stable_content_before_assertion():
    import yaml
    case=dict(title='入口冒烟',expected='掐丝珐琅内容卡片可见',plan=dict(kind='ui',platforms=['android','ios']),
              navigation={p:[dict(label='掐丝珐琅', visible='顶部标题为掐丝珐琅')] for p in ('android','ios')})
    for p in case['plan']['platforms']:
        script=scripts.prepare(case,'com.kfb.model',p)
        assert script['ready'],script
        flow=yaml.safe_load(script['yaml_content'])['tasks'][0]['flow']
        assert flow[-2]==dict(aiWaitFor=case['expected'],timeout=scripts.SHORT_TIMEOUT_MS)
        assert flow[-1]==dict(aiAssert=case['expected'])


def test_packed_prd_keeps_distinct_business_rules_under_the_same_source():
    raw = """一、背景说明
2026-11-20
二、UI
手机端 https://www.figma.com/design/Mobile/qa?node-id=1-2
四、需求详情
模块
打印时间：全部/1小时内/1-4小时/4小时+
模型类型：全部/单色/多色
仅支持单选
image.png
筛选新增模型类型
模型类型：全部/单色/多色
模型卡片筛选多色后显示角标
未配置线盒时提示购买，仅弹出一次
多盘模型提示用户手动更换耗材
"""
    source = dict(clauses=[dict(id='P1',text=raw)],prototypes=[dict(id='V1')])
    rows = coverage.inventory(source)
    assert rows == [dict(source='P1', subject='', text=raw.strip())]
    assert '仅弹出一次' in rows[0]['text'] and '多盘模型' in rows[0]['text']
