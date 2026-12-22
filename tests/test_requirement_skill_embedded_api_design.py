"""Offline contracts for the actual embedded draft, merge and review path."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_api_design, requirement_coverage, requirement_design_model as model


QUERY = '按用户统计自然周内成功提交的数量'
RESULT = '甲本周成功 2 次，乙本周成功 1 次，甲上周的记录不计入本周'
GUI = '列表标题左对齐'


def scene(ref='P1'):
    return dict(source_ref=ref, kind='consistency', title='用户统计口径', precondition='两个测试账号均有跨周数据',
                steps=['按账号查询本周成功记录', '分别与各自的本周原始记录核对'], expected=RESULT)


def answer(ref='P1'):
    return dict(points=[dict(id='T1', title='列表', refs=[ref], expected='显示列表')],
                cases=[dict(id='C1', title='列表数据', point_ids=['T1'], steps=['打开列表'],
                            precondition='已有测试数据', expected='显示列表',
                            plan=dict(kind='ui', platforms=['android'],
                                      prerequisites=[], evidence='查询明细'))], questions=[])


def compact():
    return dict(checks=[dict(rule_ids=['P1-1', 'P2-1'], title='对照合成台账', precondition='使用合成样本',
                             steps=['比对账号统计值及台账'], expected=RESULT, evidence='明细凭证')], questions=[])


def scoped(monkeypatch, rows, replies, *, originals=None):
    clauses = dict(originals or [(ref, text) for ref, text, _ in rows if ref.startswith('P')])
    source = dict(title='数据列表', app='example', version='1',
                  clauses=[dict(id=key, text=value) for key, value in clauses.items()])
    rules = []
    for ref, text, domain in rows:
        index = 1 + sum(row['source'] == ref for row in rules)
        rules.append(dict(id=f'{ref}-{index}', source=ref, text=text, domain=domain))
    calls = []

    def call(name, content, *, system_prompt):
        calls.append((json.loads(content[-1]['text']), system_prompt))
        return deepcopy(replies[len(calls)-1]), {}, 'response'

    monkeypatch.setattr(model, '_call', call)
    review = {}
    draft, _, _ = model._generate_embedded_prd('offline', [dict(type='text', text=json.dumps(source))],
                                               model.SYSTEM_PROMPT, rules, mobile_examples=[], api_review=review)
    result = model._validated_draft(draft, {row[0]: {} for row in rows})
    result['coverage'] = dict(requirements=[])
    model._record_api_gaps(result, review)
    assert len(calls) == len(replies)
    return result, calls


@pytest.mark.parametrize('domain,other,target', [('app', False, 'cases'), ('operations', False, 'cases'),
                                                  ('operations', True, 'checks')])
def test_contract_carries_read_only_queries_even_in_manual_batches(monkeypatch, domain, other, target):
    rows = [('P1', QUERY, domain)]
    if other:
        rows.append(('P2', '人工对照台账列名', domain))
    reply = compact() if other else answer()
    reply[target][0]['api_scenarios'] = [scene('P1-1')]
    result, [(brief, prompt)] = scoped(monkeypatch, rows, [reply])
    assert result['cases'][0]['api_scenarios'] == [scene()]
    assert result['cases'][0]['plan']['kind'] == ('manual' if other else 'ui')
    assert brief['api_read_reviews'] == ['P1-1']
    assert target+'[].api_scenarios' in prompt and '只读' in prompt and 'source_ref' in prompt
    assert '路由' in prompt and '写入' in prompt and 'questions' in prompt


def test_api_scenario_survives_app_and_manual_merge_into_the_actual_audit(monkeypatch, tmp_path):
    source = dict(title='数据列表', app='example', version='1', prototypes=[], material_scope='refreshed',
                  clauses=[dict(id='P1', text=QUERY), dict(id='P2', text='人工对照台账列名'), dict(id='P3', text=GUI)])
    prompts = []

    def call(name, content, *, system_prompt):
        prompts.append(system_prompt)
        if len(prompts) == 1:
            out = dict(sources=[dict(id='P1', kind='text', operations_rules=[QUERY]),
                                dict(id='P2', kind='text', operations_rules=['人工对照台账列名']),
                                dict(id='P3', kind='text', rules=[GUI])])
        elif len(prompts) == 2:
            out = answer('P3')
        elif len(prompts) == 3:
            out = compact()
            out['checks'][0]['api_scenarios'] = [scene('P1-1')]
        else:
            payload = json.loads(content[-1]['text'])
            assert payload['cases'][1]['api_scenarios'] == [scene()]
            out = dict(coverage={'P1-1': ['Batch2C1'], 'P2-1': ['Batch2C1'], 'P3-1': ['C1']}, unsupported={})
        return out, {}, 'r'+str(len(prompts))

    monkeypatch.setattr(model, '_call', call)
    result = model.generate(source, tmp_path)
    assert len(prompts) == 4 and requirement_coverage.audit_complete(result)
    assert not result['questions']
    assert result['cases'][1]['point_ids'] == ['Batch2T1']
    assert result['cases'][1]['plan']['kind'] == 'manual'
    assert result['cases'][1]['api_scenarios'] == [scene()]
    view = requirement_api_design.review(source, result, {})
    assert len(view['items']) == 1 and view['items'][0]['status'] == 'unmapped'


@pytest.mark.parametrize('text', [QUERY, '查询当前账号的积分余额', '用户每月成功的订单总数按账号汇总',
                                  '自然周内成功打印模型数量情况（区分用户）'])
def test_missing_business_read_is_visible_without_inventing_an_api(monkeypatch, text):
    result, _ = scoped(monkeypatch, [('P1', text, 'app')], [answer()])
    assert 'api_scenarios' not in result['cases'][0]
    assert any('P1' in q and '接口' in q for q in result['questions'])


@pytest.mark.parametrize('ref,text', [('P1', GUI), ('P1', '人工统计本周各账号活动次数'),
                                      ('P1', '本地统计当前用户的浏览次数'), ('P1', '不支持按用户查询订单总数'),
                                      ('P1', '提交后发放奖励'), ('V1', QUERY)])
def test_no_assumed_reads_or_writes(monkeypatch, ref, text):
    result, [(brief, _)] = scoped(monkeypatch, [(ref, text, 'app')], [answer(ref)])
    assert not result['questions'] and not brief.get('api_read_reviews')
    assert not result['cases'][0].get('api_scenarios')


def test_an_invented_inventory_claim_cannot_force_an_api(monkeypatch):
    result, [(brief, _)] = scoped(monkeypatch, [('P1', QUERY, 'app')], [answer()], originals={'P1': GUI})
    assert not brief.get('api_read_reviews') and not result['questions']


@pytest.mark.parametrize('discarded', ['root', 'other_shape'])
def test_unattached_checks_are_not_silently_lost_or_attached_to_an_arbitrary_parent(monkeypatch, discarded):
    reply = compact()
    if discarded == 'root':
        reply['api_scenarios'] = [scene()]
    else:
        reply['cases'] = [dict(api_scenarios=[scene()])]
    result, _ = scoped(monkeypatch, [('P1', '记录卡片内容', 'operations'), ('P2', GUI, 'operations')], [reply])
    assert any('接口' in q for q in result['questions'])
    assert not result['cases'][0].get('api_scenarios')


def test_different_sources_cannot_satisfy_an_explicit_query(monkeypatch):
    reply = answer()
    reply['points'][0]['refs'].append('P2')
    reply['cases'][0]['api_scenarios'] = [scene()]
    result, _ = scoped(monkeypatch, [('P1', QUERY, 'app'), ('P2', '查询用户积分明细', 'app')], [reply])
    assert result['cases'][0]['api_scenarios'] == [scene()]
    assert any('P2' in q and 'P1' not in q for q in result['questions'])


def test_missing_query_stays_pending_despite_complete_case_associations(monkeypatch, tmp_path):
    source = dict(title='数据列表', app='example', version='1', prototypes=[], material_scope='refreshed',
                  clauses=[dict(id='P1', text=QUERY)])
    replies = iter([dict(sources=[dict(id='P1', kind='text', rules=[QUERY])]), answer(),
                    dict(coverage={'P1-1': ['C1']}, unsupported={})])
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (next(replies), {}, 'reply'))
    result = model.generate(source, tmp_path)
    assert requirement_coverage.audit_complete(result)
    assert any(gap['code'] == 'expectations_unresolved' for gap in requirement_coverage.review_gaps(result))
    assert not requirement_api_design.review(source, result, {})['items']


@pytest.mark.parametrize('text', ['查询订单按钮换成蓝色', '每个设备卡片显示数量标签', '订单列表查询入口的图标左对齐',
                                  '不需要查询当前账号的余额', '页面不显示查询记录按钮'])
def test_ui_only_or_disallowed_activities_do_not_require_reads(monkeypatch, text):
    result, [(brief, _)] = scoped(monkeypatch, [('P1', text, 'app')], [answer()])
    assert not brief.get('api_read_reviews') and not result['questions']


def test_orphan_point_api_does_not_grant_a_case_link(monkeypatch):
    reply = answer()
    reply['points'][0]['api_scenarios'] = [scene()]
    result, _ = scoped(monkeypatch, [('P1', GUI, 'app')], [reply])
    assert any('接口' in q for q in result['questions'])
    assert not result['cases'][0].get('api_scenarios')


def test_both_partitions_can_satisfy_the_same_material_without_duplicate_questions(monkeypatch):
    ops = answer('P1-2')
    ops['cases'][0]['api_scenarios'] = [scene('P1-2')]
    ops['cases'][0]['plan']['kind'] = 'manual'
    result, _ = scoped(monkeypatch, [('P1', QUERY, 'app'), ('P1', QUERY, 'operations')], [answer(), ops])
    assert not result['questions'] and len(result['cases']) == 2
    assert result['cases'][1]['api_scenarios'] == [scene()]


def test_no_extra_api_conversion_for_standalone_or_ambiguous_plans(monkeypatch):
    reply = answer()
    reply['cases'][0]['plan']['kind'] = 'api'
    result, _ = scoped(monkeypatch, [('P1', QUERY, 'app')], [reply])
    assert not result['cases'][0].get('api_scenarios')
    assert any('P1' in q for q in result['questions'])


def generated(monkeypatch, tmp_path, text, draft):
    source = dict(title='数据列表', app='example', version='1', prototypes=[], material_scope='refreshed',
                  clauses=[dict(id='P1', text=text)])
    replies = iter([dict(sources=[dict(id='P1', kind='text', rules=[text])]), draft,
                    dict(coverage={'P1-1': ['C1']}, unsupported={})])
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (next(replies), {}, 'reply'))
    return model.generate(source, tmp_path)


@pytest.mark.parametrize('gap', ['missing', 'orphan', 'point', 'unknown_ref'])
def test_real_api_omissions_hold_design_and_review_even_when_all_model_links_pass(monkeypatch, tmp_path, gap):
    from task_server.services import feishu_prd_first as pipeline
    row = answer()
    if gap == 'orphan':
        row['api_scenarios'] = [scene()]
    elif gap == 'point':
        row['points'][0]['api_scenarios'] = [scene('P1-1')]
    elif gap == 'unknown_ref':
        row['api_scenarios'] = [scene('P999')]
    result = generated(monkeypatch, tmp_path, QUERY if gap == 'missing' else GUI, row)
    assert requirement_coverage.audit_complete(result)
    assert result['checks']['partial'] and result['questions']
    gaps = requirement_coverage.review_gaps(result)
    assert any(item['code'] in pipeline.QUALITY_GAPS for item in gaps)
    if gap != 'unknown_ref':
        assert any(item['code'] == 'scope_uncovered' and item['source'] == 'P1' and '接口' in item['subject']
                   for item in gaps)
    assert 'P999' not in json.dumps(result)
    assert not requirement_api_design.review({}, result, {})['items']


def test_free_text_question_cannot_create_a_structural_api_gap(monkeypatch, tmp_path):
    from task_server.services import feishu_prd_first as pipeline
    reply = answer()
    reply['questions'] = ['P1 涉及查询或统计，缺少对应的只读接口场景，请核对数据范围和业务预期。']
    result = generated(monkeypatch, tmp_path, GUI, reply)
    gaps = requirement_coverage.review_gaps(result)
    assert not any(item['code'] in pipeline.QUALITY_GAPS for item in gaps)
    assert any(item['code'] == 'expectations_unresolved' for item in gaps)


@pytest.mark.parametrize('resume', [False, True])
def test_platform_rechecks_api_before_sync_and_before_resuming_feishu_nodes(monkeypatch, tmp_path, resume):
    from task_server.services import feishu_prd_first as pilot
    from task_server.services.feishu_wiki_acceptance import DocumentMaterial

    result = generated(monkeypatch, tmp_path, QUERY, answer())
    receipt = dict(status='design_completed', source_id='snapshot', design_id='run')
    prior = dict(design=receipt, agiletc_url='https://example.invalid', design_node_requested=True,
                 review_gaps=[]) if resume else {}
    row = dict(owner='tester', story='1234', result=json.dumps(prior))
    policy = dict(aliases=['数据列表'], case_link_fields=['test_cases'], required_platforms=[],
                  prd_first=dict(figma_field='design', planning_version_id='v1', allowed_nodes=['ready'],
                                 focus='数据', finish_design_node=True, finish_review_node='review'))
    source = dict(figma_refs=[dict(file_key='test', node_id='1:1')], prototypes=[])
    item = dict(name='数据列表', fields=[], current_nodes=[dict(id='ready')])
    monkeypatch.setattr(pilot.project, 'project_headers', lambda: {})
    monkeypatch.setattr(pilot, 'planning_version', lambda _: 'v1')
    monkeypatch.setattr(pilot, '_item', lambda *a, **kw: (dict(acceptance_criteria=[QUERY]), None))
    monkeypatch.setattr(pilot.requirement_intake, '_event', lambda event: event)
    monkeypatch.setattr(pilot.design_materials, 'document_field', lambda *a: 'wiki')
    monkeypatch.setattr(pilot.design_materials, 'document_material', lambda *a: DocumentMaterial((QUERY,), ()))
    monkeypatch.setattr(pilot.design_materials, 'approval_revision', lambda *a, **kw: 'r1')
    monkeypatch.setattr(pilot.design_materials, 'discover_figma',
                        lambda *a: pilot.design_materials.FigmaDesign(('design',), 'feishu', ''))
    monkeypatch.setattr(pilot.design_materials, 'generation_scope', lambda cfg, _: cfg)
    monkeypatch.setattr(pilot.knowledge_service, 'parse_figma_url', lambda _: ('test', '1:1'))
    monkeypatch.setattr(pilot.generation, 'create_design', lambda *a: receipt)
    monkeypatch.setattr(pilot.requirement_design, 'completed_design', lambda *a: (source, dict(result=result)))

    def no_writes(*args, **kwargs):
        pytest.fail('missing API checks must block before sync or Feishu writes')

    for name in ('sync_bound_case', '_finish_synced_design', 'review_coupon_matrix'):
        monkeypatch.setattr(pilot, name, no_writes)
    monkeypatch.setattr(pilot.project, 'project_put_item', no_writes)
    verdict = pilot.advance(row, dict(work_item_type_key='story', acceptance_field='wiki'),
                            policy, story_reader=lambda *a: item)
    assert verdict['status'] == 'prd_design_coverage_pending'
    assert any(gap['code'] == 'scope_uncovered' and '接口' in gap['subject'] for gap in verdict['review_gaps'])


@pytest.mark.parametrize('prose,extra', [
    ('进入页面后读取当前状态并等待加载', {}),
    ('点击查询列表，选中条目后返回', {}),
    (GUI, {'api_scenarios': [{'note': '接口范围建议下次讨论'}]}),
])
def test_ambiguous_hint_cannot_block_design_sync(monkeypatch, tmp_path, prose, extra):
    from task_server.services import feishu_prd_first as pipeline
    result = generated(monkeypatch, tmp_path, prose, dict(answer(), **extra))
    assert not any(gap['code'] in pipeline.QUALITY_GAPS for gap in requirement_coverage.review_gaps(result))


def test_complete_bound_api_remains_eligible_without_auto_approval(monkeypatch, tmp_path):
    from task_server.services import feishu_prd_first as pipeline
    reply = answer()
    reply['cases'][0]['api_scenarios'] = [scene()]
    result = generated(monkeypatch, tmp_path, QUERY, reply)
    assert not any(gap['code'] in pipeline.QUALITY_GAPS for gap in requirement_coverage.review_gaps(result))
    assert requirement_api_design.review({}, result, {})['items'][0]['status'] == 'unmapped'
