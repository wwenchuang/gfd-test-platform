from task_server.services import feishu_requirement_sync as source, feishu_wiki_acceptance
from task_server.services.requirement_coverage import review_gaps


def test_description_and_prd_are_distinct_snapshotted_inputs(monkeypatch):
    cfg = dict(project_key='project', app_id='app', acceptance_field='prd')
    row = {'name': '多色线盒', 'fields': [
        {'field_key': 'description', 'field_value': '型号选择可清除'},
        {'field_key': 'prd', 'field_value': {'link': 'https://team.feishu.cn/wiki/doc'}},
    ]}
    monkeypatch.setattr(feishu_wiki_acceptance, 'read_wiki_clauses', lambda _: ['无匹配结果时显示空态'])
    event, _ = source._item(cfg, row, '7')
    assert event['acceptance_criteria'] == ['【飞书需求描述】型号选择可清除', '【飞书需求文档】无匹配结果时显示空态']
    row['fields'][0]['field_value'] = '型号选择支持多选'
    updated, _ = source._item(cfg, row, '7')
    assert updated['revision'] != event['revision']


def test_review_checks_coverage_and_executable_platform_instead_of_case_count():
    design = dict(checks=dict(draft_complete=True, unreferenced_source_ids=[], uncovered_point_ids=[]),
                  coverage=dict(requirements=[dict(source='P1', subject='筛选', case_ids=['C1'])]),
                  questions=[], cases=[dict(id='C1', plan=dict(kind='ui', platforms=['android', 'ios']),
                                            scripts=dict(android=dict(ready=True), ios=dict(ready=True)))])
    assert review_gaps(design) == []
    design['cases'][0]['scripts']['ios']['ready'] = False
    design['coverage']['requirements'].append(dict(source='P2', subject='清空', case_ids=[]))
    gaps = review_gaps(design)
    assert {g['code'] for g in gaps} == {'scope_uncovered', 'script_not_ready'}
    assert any(g.get('platform') == 'ios' for g in gaps)
