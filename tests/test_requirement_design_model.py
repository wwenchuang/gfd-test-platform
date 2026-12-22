import base64
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from task_server.services import requirement_design_model as design
from task_server.services.week1_probe import FIXTURE, NoRedirect


class RequirementDesignModelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.png = FIXTURE.read_bytes()
        (self.path / 'prototype.png').write_bytes(self.png)
        self.digest = hashlib.sha256(self.png).hexdigest()
        self.source = {'title': '首页', 'app': 'A', 'version': 'v1',
                       'clauses': [{'id': 'P1', 'text': '显示入口'}, {'id': 'P2', 'text': '待确认'}],
                       'prototypes': [{'id': 'V1', 'caption': '首页布局', 'file': 'prototype.png', 'sha256': self.digest}]}
        self.draft = {
            'points': [{'id': 'T1', 'title': '入口可见', 'expected': '入口显示', 'refs': ['P1', 'V1']},
                       {'id': 'T2', 'title': '核对布局', 'expected': '入口居左', 'refs': ['V1']}],
            'cases': [{'id': 'C1', 'title': '进入首页', 'precondition': '已登录', 'steps': ['打开首页'],
                       'expected': '可见入口', 'point_ids': ['T1']}], 'questions': ['入口权限需确认']}
        self.usage = {'prompt_tokens': 123, 'completion_tokens': 75, 'total_tokens': 198}
        self.response = {'id': 'chatcmpl-123', 'model': 'returned-model', 'usage': self.usage,
                         'choices': [{'finish_reason': 'stop', 'message': {}}]}
        self.build = self.enter_patch(design.urllib.request, 'build_opener')
        self.enter_patch(design, 'dashscope_api_key', return_value='sk-test')
        self.enter_patch(design, 'dashscope_base_url', return_value='https://dashscope.aliyuncs.com/compatible-mode/v1')
        self.enter_patch(design, 'dashscope_vl_model', return_value='qwen3.8-max')

    def enter_patch(self, obj, name, **kwargs):
        context = patch.object(obj, name, **kwargs)
        self.addCleanup(context.stop)
        return context.start()

    def generate(self):
        self.response['choices'][0]['message']['content'] = json.dumps(self.draft)
        stream = io.BytesIO(json.dumps(self.response).encode())
        stream.headers = {'x-request-id': 'req-xyz'}
        self.build.return_value.open.return_value = stream
        return design.generate(self.source, self.path)

    def test_evidence_matches_submitted_pixels_and_provider_receipt(self):
        result = self.generate()
        request = self.build.return_value.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertIsInstance(self.build.call_args.args[0], NoRedirect)
        self.assertEqual(request.full_url, 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions')
        self.assertEqual(payload['model'], 'qwen3.8-max')
        content = payload['messages'][-1]['content']
        url = next(block['image_url']['url'] for block in content if block['type'] == 'image_url')
        self.assertEqual(base64.b64decode(url.removeprefix('data:image/png;base64,')), self.png)
        self.assertIn('显示入口', json.dumps(content, ensure_ascii=False))
        evidence = result['evidence']
        self.assertEqual(evidence['requested_model'], payload['model'])
        self.assertEqual(evidence['model'], self.response['model'])
        self.assertEqual(evidence['request_id'], 'req-xyz')
        self.assertEqual(evidence['response_id'], 'chatcmpl-123')
        self.assertEqual(evidence['usage'], self.usage)
        self.assertEqual(evidence['prototype_sha256'], {'V1': self.digest})
        for field in ('started_at', 'completed_at', 'prompt_version'):
            self.assertTrue(evidence[field])
        self.assertGreaterEqual(evidence['elapsed_ms'], 0)
        self.assertRegex(evidence['input_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(result['checks']['unreferenced_source_ids'], ['P2'])
        self.assertEqual(result['checks']['uncovered_point_ids'], ['T2'])
        self.assertTrue(result['checks']['review_required'])
        self.assertEqual(result['cases'], [dict(self.draft['cases'][0], source_refs=['P1','V1'])])
        self.assertIs(result['checks']['draft_complete'], True)
        self.assertIs(result['checks']['partial'], True)

    def test_description_only_validates_point_links_without_mobile_repair(self):
        self.source.update(material_scope='description_only', prototypes=[],
                           requirement_ref={'requirement_id': 'shared-story'})
        self.draft['points'][0]['refs'] = ['P1', 'P2']
        self.draft['points'].pop()
        self.draft['cases'][0].update(point_ids=['T1', 'T1'],
                                     plan={'kind': 'ui', 'platforms': ['web'],
                                           'evidence': '字体状态', 'prerequisites': ['编辑器入口']})
        self.enter_patch(design, 'dashscope_text_model', return_value='qwen3.7-plus')
        result = self.generate()
        self.assertEqual(self.build.return_value.open.call_count, 1)
        self.assertEqual(result['cases'][0]['point_ids'], ['T1'])
        self.assertEqual(result['cases'][0]['source_refs'], ['P1','P2'])
        self.assertNotIn('scripts', result['cases'][0])
        self.assertIn('飞书原单描述', json.loads(self.build.return_value.open.call_args.args[0].data)
                      ['messages'][0]['content'])

    def test_provider_omissions_stay_explicit(self):
        del self.response['model'], self.response['usage']
        evidence = self.generate()['evidence']
        self.assertIsNone(evidence['model'])
        self.assertEqual(evidence['usage'], {})

    def test_changed_inputs_change_hash(self):
        first = self.generate()['evidence']['input_sha256']
        self.source['clauses'][0]['text'] += '按钮'
        self.assertNotEqual(self.generate()['evidence']['input_sha256'], first)

    def test_invalid_model_output_cannot_be_saved_as_a_draft(self):
        original = self.draft
        for mutate in (
            lambda d: d['points'][0].update(refs=['P7']),
            lambda d: d['points'][0].update(refs=[]),
            lambda d: d['cases'][0].update(point_ids=['T3']),
            lambda d: d['cases'][0].update(steps='点击入口'),
            lambda d: d['points'][1].update(id='T1'),
            lambda d: d['cases'].extend(dict(d['cases'][0], id=f'X{i}') for i in range(5)),
            lambda d: d.pop('questions'),
        ):
            self.draft = copy.deepcopy(original)
            mutate(self.draft)
            with self.subTest(draft=self.draft), self.assertRaises(ValueError):
                self.generate()

    def test_substituted_or_outside_images_fail_before_any_request(self):
        (self.path / 'link.png').symlink_to(FIXTURE)
        for change in ({'file': str(FIXTURE)}, {'file': '../bad.png'}, {'file': 'link.png'}, {'sha256': 'a' * 64}):
            with self.subTest(change=change):
                self.source['prototypes'][0].update(file='prototype.png', sha256=self.digest)
                self.source['prototypes'][0].update(change)
                with self.assertRaises(ValueError):
                    self.generate()
                self.build.assert_not_called()

    def test_questions_preserve_disagreement_without_inventing_cases(self):
        self.draft = {'points': [], 'cases': [], 'questions': ['P1 写“显示入口”，V1 未见入口，以哪项为准？']}
        result = self.generate()
        self.assertEqual(result['questions'], self.draft['questions'])
        self.assertEqual(result['cases'], [])
        self.assertIs(result['checks']['draft_complete'], False)
        self.assertIs(result['checks']['partial'], True)
        self.assertEqual(result['checks']['unreferenced_source_ids'], ['P1', 'P2', 'V1'])

    def test_untrusted_model_endpoint_cannot_receive_private_material(self):
        self.enter_patch(design, 'dashscope_base_url', return_value='https://bad.test/compatible-mode/v1')
        with self.assertRaisesRegex(ValueError, '^unsupported_endpoint$'):
            self.generate()
        self.build.assert_not_called()

    def test_upstream_errors_do_not_expose_private_details(self):
        self.build.return_value.open.side_effect = design.urllib.error.URLError('private token and PRD text')
        with self.assertRaisesRegex(ValueError, '^model_request_failed$'):
            self.generate()

    def test_mismatched_png_signature_cannot_leave_server(self):
        data = b'not an image'
        (self.path / 'prototype.png').write_bytes(data)
        self.source['prototypes'][0]['sha256'] = hashlib.sha256(data).hexdigest()
        with self.assertRaisesRegex(ValueError, '^invalid_prototype_format$'):
            self.generate()
        self.build.assert_not_called()

    def test_truncated_output_is_rejected_even_if_json_parses(self):
        self.response['choices'][0]['finish_reason'] = 'length'
        with self.assertRaises(ValueError):
            self.generate()


def test_planning_metadata_is_validated_and_source_linked():
    case={'id':'C1','title':'详情入口','expected':'显示详情','steps':['打开入口'],'precondition':'已登录',
          'point_ids':['T1'],'plan':{'kind':'ui','platforms':['android','ios'],'evidence':'详情截图','prerequisites':[]}}
    draft={'points':[dict(id='T1',title='入口',expected='显示详情',refs=['P1'])],'cases':[case],'questions':[]}
    assert design._validated_draft(draft,{'P1':{}})['cases'][0]['plan']==case['plan']
    case['plan']['platforms']=['unknown','ios']
    import pytest
    with pytest.raises(ValueError,match='invalid_case_plan'):
        design._validated_draft(draft,{'P1':{}})


def test_review_supplies_only_missing_named_pages_without_replacing_first_draft(tmp_path, monkeypatch):
    source = dict(title='收藏状态', app='app', version='1', prototypes=[],
                  clauses=[dict(id='P1', text='展示收藏状态，涉及页面：首页、作品、模型。')])
    def proposal(names):
        points, cases = [], []
        for n, name in enumerate(names, 1):
            expected = name+'显示收藏状态图标'
            points.append(dict(id='T'+str(n),title=name,expected=expected,refs=['P1']))
            cases.append(dict(id='C'+str(n),title=name+'收藏状态',precondition='已有收藏',
                              steps=['打开'+name],expected=expected,point_ids=['T'+str(n)]))
        return dict(points=points,cases=cases,questions=[])
    extra = proposal(['首页','作品'])
    # The title locates the page. A valid expected result may name only the control.
    extra['cases'][1]['expected'] = '收藏按钮显示实心星'
    replies = [proposal(['首页']), extra]
    calls = []
    def call(model, content, **kwargs):
        calls.append(content)
        return replies.pop(0), {}, 'receipt-'+str(len(calls))
    monkeypatch.setattr(design,'_call',call)
    result = design.generate(source,tmp_path)
    assert [c['title'] for c in result['cases']] == ['首页收藏状态','作品收藏状态']
    assert len(calls)==2
    followup = json.loads(calls[1][-1]["text"])
    assert [r["page"] for r in followup["missing_pages"]] == ["作品", "模型"]
    assert result['cases'][0]['id']=='C1'
    matrix = {r['subject']:r['case_ids'] for r in result['coverage']['requirements']}
    assert matrix['作品']==[result['cases'][1]['id']] and not matrix['模型']
    assert set(matrix['作品']).isdisjoint(matrix['首页'])
    assert result['checks']['partial'] and result['evidence']['repairs'][-1]['request_id']=='receipt-2'


def test_assets_cannot_set_a_design_quota():
    from task_server.services import requirement_coverage as coverage
    for image in ({'kind': 'prd_image'}, {'caption': 'Figma 画板'}):
        result = dict(points=[], cases=[], checks={'uncovered_point_ids': []})
        source = dict(clauses=[dict(id='P1', text='明确条款')], prototypes=[image] * 3)
        coverage.attach(result, source, coverage.inventory(source))
        assert result['coverage']['case_limit'] is None
        assert result['checks']['partial']


def test_inline_prd_review_has_its_own_request_for_the_same_source():
    from task_server.services import feishu_development_design as development
    source_id = 'd' * 64
    original = development.design_request(source_id)
    fixed = development.design_request(source_id, embedded_review=True)
    assert fixed != original
    assert fixed == development.design_request(source_id, embedded_review=True)


def test_embedded_prd_audit_requires_rule_level_assertions_and_supporting_refs(monkeypatch):
    manifest = {'P1': {'kind': 'clause'}, 'P2': {'kind': 'clause'}, 'V1': {'kind': 'prototype'}}
    inventory = {
        'sources': [
            {'id': 'P1', 'kind': 'text', 'rules': [], 'operations_rules': ['仅指定渠道核销', '运费单独计收']},
            {'id': 'P2', 'kind': 'text', 'rules': ['活动窗口生效']},
            {'id': 'V1', 'kind': 'operations', 'rules': ['人工台账记录审核状态']},
        ]
    }
    calls = []

    def model_call(model, content, **kwargs):
        calls.append(content)
        if len(calls) == 1:
            return inventory, {}, 'inventory-1'
        return {'coverage': {'P1-1': ['C1'], 'P2-1': ['C1'], 'V1-1': ['C1']},
                'unsupported': {}}, {}, 'audit-1'

    monkeypatch.setattr(design, '_call', model_call)
    rules, references = design._inventory_embedded_prd('model', [], manifest)
    assert references == []
    assert [r['id'] for r in rules] == ['P1-1', 'P1-2', 'P2-1', 'V1-1']
    assert [r['domain'] for r in rules] == ['operations', 'operations', 'app', 'operations']
    result = {'checks': {}, 'coverage': {'requirements': []}, 'questions': [],
              'cases': [{'id': 'C1', 'source_refs': ['P1', 'P2']}]}
    receipt = design._audit_embedded_prd(result, rules, 'model', [])
    assert receipt['completed'] is False and receipt['missing_rule_count'] == 1
    matrix = {row['subject']: row['case_ids'] for row in result['coverage']['requirements']}
    assert matrix == {'仅指定渠道核销': ['C1'], '运费单独计收': [],
                      '活动窗口生效': ['C1'], '人工台账记录审核状态': []}
    assert result['checks']['partial'] is True


def test_embedded_prd_audit_blocks_unsupported_assertions_and_malformed_review(monkeypatch):
    rules = [{'id': 'V2-1', 'source': 'V2', 'text': '人工核对审核结果', 'kind': 'operations'}]
    result = {'checks': {}, 'coverage': {'requirements': []}, 'questions': [],
              'cases': [{'id': 'C1', 'source_refs': ['V2']}]}
    replies = iter([
        {'coverage': {'V2-1': ['C1']}, 'unsupported': {'C1': ['图片未定义 App 核销入口', '未定义自动核销']}},
        {'coverage': {}, 'unsupported': {}},
    ])
    monkeypatch.setattr(design, '_call', lambda *a, **k: (next(replies), {}, 'audit-1'))
    receipt = design._audit_embedded_prd(result, rules, 'model', [])
    assert receipt['completed'] is True
    assert result['checks']['partial'] is True
    assert receipt['uncovered_rule_ids'] == ['V2-1']
    assert result['coverage']['requirements'][0]['case_ids'] == []
    assert result['coverage']['requirements'][1]['case_ids'] == []
    assert '图片未定义 App 核销入口' in result['coverage']['requirements'][1]['subject']
    assert '未定义自动核销' in result['coverage']['requirements'][2]['subject']
    result['coverage']['requirements'].clear()
    design._audit_embedded_prd(result, rules, 'model', [])
    assert result['coverage']['requirements'][0]['case_ids'] == []


def test_generate_embedded_prd_audit_is_read_by_existing_approval_gate(monkeypatch, tmp_path):
    from task_server.services import requirement_coverage

    png = FIXTURE.read_bytes()
    (tmp_path / 'photo.png').write_bytes(png)
    source = {
        'title': '触达', 'app': 'A', 'version': 'v1',
        'clauses': [{'id': 'P1', 'text': '每个自然周成功次数至少七次'}],
        'prototypes': [{'id': 'V1', 'kind': 'prd_image', 'file': 'photo.png',
                        'caption': '统计示例', 'sha256': hashlib.sha256(png).hexdigest()}],
    }
    draft = {
        'points': [{'id': 'T1', 'title': '阈值', 'expected': '七次达标', 'refs': ['P1', 'V1']}],
        'cases': [{'id': 'C1', 'title': '验证阈值', 'precondition': '同一自然周且已登录',
                   'steps': ['用虚拟账号设置六次和七次成功记录'],
                   'expected': '六次不达标，七次达标', 'point_ids': ['T1']}],
        'questions': [],
    }
    extraction = {'sources': [
        {'id': 'P1', 'kind': 'text', 'rules': ['验证成功次数阈值']},
        {'id': 'V1', 'kind': 'data', 'rules': ['验证日期字段和不同用户之间的隔离']},
    ]}
    audit = {'coverage': {'P1-1': ['C1']}, 'unsupported': {}}
    replies = iter([extraction, draft, audit])
    calls = []

    def call(model, content, **kwargs):
        calls.append(content)
        return next(replies), {}, 'test-receipt'

    monkeypatch.setattr(design, 'dashscope_vl_model', lambda: 'model')
    monkeypatch.setattr(design, '_call', call)
    result = design.generate(source, tmp_path)
    assert len(calls) == 3 and 'acceptance_inventory' in str(calls[1])
    assert 'case_limit' not in str(calls[1])
    assert all(any(block['type'] == 'image_url' for block in call) for call in calls)
    assert result['evidence']['embedded_prd_audit']['rule_count'] == 2
    assert {'code': 'scope_uncovered', 'source': 'V1', 'subject': '验证日期字段和不同用户之间的隔离'} in (
        requirement_coverage.review_gaps(result))
    assert result['coverage']['requirements'][-1]['text'] == '验证日期字段和不同用户之间的隔离'


def test_embedded_prd_separates_mobile_from_operational_generation(monkeypatch):
    rules = [
        {'id': 'P1-1', 'source': 'P1', 'kind': 'text', 'domain': 'app', 'text': '弹窗触达'},
        {'id': 'P1-2', 'source': 'P1', 'kind': 'text', 'domain': 'operations', 'text': '渠道核销'},
        {'id': 'V2-1', 'source': 'V2', 'kind': 'operations', 'domain': 'operations', 'text': '人工审核'},
    ]
    seen = []
    source_content = [
        {'type': 'text', 'text': json.dumps({'title': '活动', 'app': 'A', 'version': 'v1',
                                           'clauses': [{'id': 'P1', 'text': '原始正文混合了全部业务'}]})},
        {'type': 'text', 'text': json.dumps({'id': 'V2', 'kind': 'prd_image'})},
        {'type': 'image_url', 'image_url': {'url': 'ops-image'}},
    ]

    def call(model, content, **kwargs):
        brief = json.loads(content[-1]['text'])
        assert '原始正文混合了全部业务' not in str(content)
        assert ('ops-image' in str(content)) == ('V2' in brief['allowed_source_ids'])
        scene = brief['acceptance_inventory']
        assert 'case_limit' not in brief
        seen.append([r['id'] for r in scene])
        points = [{'id': 'T1', 'title': '依据', 'expected': '可观察结果',
                   'refs': sorted({r['source'] for r in scene})}]
        case = {'id': 'C1', 'title': '场景', 'precondition': '已登录', 'steps': ['检查结果'],
                'expected': '可观察结果', 'point_ids': ['T1']}
        return {'points': points, 'cases': [case], 'questions': []}, {}, 'test-receipt'

    monkeypatch.setattr(design, '_call', call)
    draft, _, _ = design._generate_embedded_prd('model', source_content, 'prompt', rules)
    assert seen == [['P1-1'], ['P1-2', 'V2-1']]
    assert [c['point_ids'] for c in draft['cases']] == [['T1'], ['OpsT1']]
    assert draft['points'][-1]['refs'] == ['P1', 'V2']


def test_embedded_prd_can_validate_more_than_eight_needed_cases():
    count = 12
    refs = {'P1': {'kind': 'clause'}}
    points = [{'id': f'T{i}', 'refs': ['P1'], 'title': f'规则 {i}', 'expected': f'按规则 {i} 生效'}
              for i in range(count)]
    cases = [{'id': f'C{i}', 'title': f'规则 {i}', 'point_ids': [f'T{i}'], 'precondition': '已准备数据',
              'steps': ['验证条件与结果'], 'expected': f'按规则 {i} 生效'} for i in range(count)]
    result = design._validated_draft({'points': points, 'cases': cases, 'questions': []}, refs, limit=None)
    assert len(result['cases']) == count
    assert not result['checks']['uncovered_point_ids']


def test_refresh_batches_keep_all_branches_from_a_material_row_together(monkeypatch):
    clauses = [{'id': f'P{i}', 'text': f'原文{i}'} for i in range(1, 4)]
    source_content = [{'type': 'text', 'text': json.dumps(dict(title='分享', app='app', version='v1', clauses=clauses))}]
    rules = [dict(id=f'P{i}-{j}', source=f'P{i}', domain='app', text=f'预期{j}')
             for i, count in enumerate((11, 9, 4), 1) for j in range(count)]
    seen = []

    def call(model, content, **kwargs):
        brief = json.loads(content[-1]['text'])
        refs = brief['allowed_source_ids']
        seen.append([item['id'] for item in brief['source_excerpts']])
        assert 'case_limit' not in brief
        assert [r for r in rules if r['source'] in refs] == brief['acceptance_inventory']
        return dict(points=[dict(id='T1', refs=refs)], cases=[dict(id='C1', point_ids=['T1'])],
                    questions=[]), {}, 'test-receipt'

    monkeypatch.setattr(design, '_call', call)
    result, _, _ = design._generate_embedded_prd('model', source_content, 'prompt', rules, refreshed=True)
    assert seen == [['P1'], ['P2', 'P3']]
    assert [case['id'] for case in result['cases']] == ['C1', 'Batch2C1']


def test_embedded_prd_repairs_only_uncovered_and_unsupported_cases(monkeypatch):
    draft = {
        'points': [{'id': 'T1', 'refs': ['P1']}, {'id': 'T2', 'refs': ['P2']}],
        'cases': [{'id': 'C1', 'title': '保留场景', 'point_ids': ['T1']},
                  {'id': 'C2', 'title': '替换场景', 'point_ids': ['T2']}],
        'questions': [],
    }
    rules = [{'id': 'P1-1', 'source': 'P1', 'text': '现有断言'},
             {'id': 'P2-1', 'source': 'P2', 'text': '缺少断言'}]
    audit = {'completed': True, 'uncovered_rule_ids': ['P2-1'],
             'unsupported_cases': {'C2': '无依据自动拦截'}}
    supplement = {'points': [{'id': 'T1', 'refs': ['P2']}],
                  'cases': [{'id': 'C1', 'point_ids': ['T1']}], 'questions': []}

    def call(model, content, **kwargs):
        payload = json.loads(content[0]['text'])
        assert payload['required_rules'] == [rules[1]]
        assert payload['unsupported_cases'] == audit['unsupported_cases']
        return supplement, {}, 'repair-call'

    monkeypatch.setattr(design, '_call', call)
    result = design._repair_embedded_prd(draft, rules, audit, 'model')
    assert result['cases'] == [draft['cases'][0], {'id': 'RepairC1', 'point_ids': ['RepairT1']}]
    assert [point['id'] for point in result['points']] == ['T1', 'RepairT1']
    assert draft['cases'][1]['id'] == 'C2'


def test_visual_reference_can_remain_when_only_business_rules_are_audited(monkeypatch):
    manifest = {'P1': {'kind': 'clause'}, 'V1': {'kind': 'prototype'}}
    extracted = {'sources': [
        {'id': 'P1', 'kind': 'text', 'rules': ['验证超时异常提示']},
        {'id': 'V1', 'kind': 'reference', 'rules': [], 'reference_note': '样图作视觉参考'},
    ]}
    monkeypatch.setattr(design, '_call', lambda *a, **kw: (extracted, {}, 'inventory'))
    rules, references = design._inventory_embedded_prd('model', [], manifest)
    assert [item['source'] for item in rules] == ['P1']
    result = {'coverage': {'requirements': [{'source':'P1','case_ids':['C1']}]},
              'checks': {'draft_complete': True, 'unreferenced_source_ids':['V1'],
                         'uncovered_point_ids': [], 'partial': True}}
    design._attach_prd_references(result, references)
    assert result['checks']['unreferenced_source_ids'] == []
    assert result['checks']['partial'] is False
    assert result['coverage']['references'] == references
    extracted['sources'][1].pop('reference_note')
    import pytest
    with pytest.raises(ValueError, match='incomplete_prd_inventory'):
        design._inventory_embedded_prd('model', [], manifest)
