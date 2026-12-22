"""Numeric clarification receipts identify the failed check without recording model output."""
import json

import pytest

from test_requirement_clarification_proof import image, materials, run


@pytest.mark.parametrize('conflict', [False, True])
def test_confirmed_scope_has_a_distinct_origin_and_conflicts_stay_open(monkeypatch, conflict):
    scene = doc, rules, draft = materials()
    answer = '浏览历史最多展示 8 行，包含首行固定内容。'
    doc['operator_decisions'] = [answer]
    if conflict:
        doc['operator_decisions'].append(answer.replace('8 行', '9 行'))
    text = '浏览历史最多展示 8 行。'
    doc['clauses'][3]['text'] = rules[3]['text'] = text
    draft['questions'][4] = 'P4-1 浏览历史最多展示 8 行是否包含首行固定内容？'
    draft['cases'][4].update(steps=['打开浏览历史并检查首行固定内容和总行数'], expected=answer)
    def edit(_, rows):
        rows['Q5'][2], rows['Q5'][6] = ['D1'], answer
    _, log, requests = run(monkeypatch, scene=scene, edit=edit)
    for _, body, _ in requests:
        assert body['operator_decision_ids'] == (['D1', 'D2'] if conflict else ['D1'])
        assert body['originals']['D1'] == answer
    assert ('Q5' in log['pending']) == conflict
    if conflict:
        assert log['attempts'][0]['decisions']['Q5']['reason'] == 'conflicting_sources'


@pytest.mark.parametrize(('key', 'index', 'bad', 'reason'), [
    ('Q1', 6, 'private-model-output', 'preparation_not_supported'),
    ('Q2', 1, ['P2-400'], 'invalid_reference'),
    ('Q4', 1, ['V2-2'], 'case_source_mismatch'),
    ('Q4', 2, ['P4.1'], 'original_source_mismatch'),
    ('Q4', 6, 'private-model-output', 'excerpt_not_supported'),
    ('Q5', 2, [], 'missing_original_or_excerpt'),
    ('Q5', 4, 0, 'invalid_case_step'),
    ('Q5', 5, 'private-model-output', 'invalid_expected_id'),
])
def test_non_visual_rejections_identify_the_failed_check_without_leaking_text(
        monkeypatch, key, index, bad, reason):
    def edit(_, rows):
        rows[key][index] = bad
    _, log, _ = run(monkeypatch, edit=edit)
    assert key in log['pending']
    for attempt in log['attempts']:
        row = attempt['decisions'][key]
        assert row['status'] == 'rejected' and row['reason'] == reason
    assert 'private-model-output' not in json.dumps(log)


def test_transcription_format_has_no_template_answer(monkeypatch):
    scene = doc, _, draft = materials()
    draft['cases'][2].update(steps=['查看步长(mm)区域下的三个按钮'], expected='按钮依次显示 1、0.5、0.2')
    _, log, requests = run(monkeypatch, scene=scene)
    assert log['resolved'].count('Q3') == 1
    for index, (_, body, prompt) in enumerate(requests):
        assert ('从右向左' if index else '从左向右') in prompt
        assert '去掉括号和单位' in prompt
        assert '单位单独填写' in prompt
        assert '0.5' not in prompt and '步长' not in prompt
        assert 'checked_display' not in json.dumps(body)
        finding = log['attempts'][index]['decisions']['Q3']
        assert finding['status'] == 'validated' and 'reason' not in finding


@pytest.mark.parametrize(('failure', 'code'), [
    ('field', 'field_mismatch'), ('unit', 'unit_mismatch'), ('order', 'option_order_mismatch'),
    ('digit', 'option_values_mismatch'), ('type', 'invalid_numeric_reading'),
    ('image', 'no_verified_display'), ('step', 'case_step_mismatch'),
    ('unit_missing', 'case_unit_missing'), ('expected', 'case_values_mismatch'),
    ('text', 'source_conflict'), ('behavior', 'not_transcription'),
    ('evidence', 'unexpected_original_ids'), ('other', 'unrelated_display_rule'),
    ('case', 'case_source_mismatch'), ('index', 'invalid_case_step'),
    ('id', 'invalid_expected_id'), ('unknown', 'invalid_reference'),
    ('shape', 'invalid_claim_shape'),
])
def test_rejection_is_local_specific_and_private(monkeypatch, failure, code):
    scene = doc, rules, draft = materials()
    case = draft['cases'][2]
    private = 'DO_NOT_LOG_THE_MODEL_REPLY'
    if failure == 'unit_missing':
        case['expected'] = '步长选项依次为 1、0.5、0.2'
    if failure == 'step':
        case['steps'] = ['打开网络详情页']
    if failure == 'expected':
        case['expected'] = '步长选项依次为 1、0.5、0.02 mm'
    if failure == 'text':
        doc['clauses'].append(dict(id='P5', text='步长｜1、0.5、0.02 mm'))
    if failure == 'behavior':
        draft['questions'][2] = 'V2-1 选择步长后是否自动重连？'
    if failure == 'case':
        draft['points'][2]['refs'] = ['P4']
    if failure == 'other':
        rules.append(dict(id='V1-9', source='V1', text='无关速度选项'))

    def change(_, rows):
        item = rows['Q3']
        if failure == 'field':
            item[6][0] = '步长(mm)'
        if failure == 'unit':
            item[6][1] = private
        if failure == 'order':
            item[6][2:] = item[6][2:][::-1]
        if failure == 'digit':
            item[6][3] = '0.50'
        if failure == 'type':
            item[6][3] = 0.5
        if failure == 'evidence':
            item[2] = ['P1.1']
        if failure == 'other':
            item[1].append('V1-9')
        if failure == 'id':
            item[5] = private
        if failure == 'index':
            item[4] = True
        if failure == 'unknown':
            item[1].append(private)
        if failure == 'shape':
            item.append(private)
    _, log, _ = run(monkeypatch, scene=scene, edit=change,
                    image2=image('black') if failure == 'image' else None)
    assert 'Q3' in log['pending'] and 'Q3' not in log['resolved']
    assert 'Q5' in log['resolved']
    assert private not in json.dumps(log)
    for attempt in log['attempts']:
        finding = attempt['decisions']['Q3']
        assert finding['status'] == 'rejected' and finding['reason'] == code
        assert 'reason' not in attempt['decisions']['Q5']
        assert '步长' not in json.dumps(finding, ensure_ascii=False)


def test_diagnosis_cannot_settle_disagreement_or_replay(monkeypatch):
    def change(k, rows):
        if k == 2:
            rows['Q3'][6][0] = '步长（mm）'
    result, log, _ = run(monkeypatch, edit=change)
    assert log['attempts'][0]['decisions']['Q3']['status'] == 'validated'
    assert log['attempts'][1]['decisions']['Q3']['reason'] == 'field_mismatch'
    assert materials()[2]['questions'][2] in result['questions']
    _, replay, _ = run(monkeypatch, replay=True)
    assert 'Q3' in replay['pending']


@pytest.mark.parametrize('broken', [
    {'field': '步长', 'unit': 'mm'}, {'field': '步长', 'unit': 'mm', 'values': ['0.5', 1]}, 'unexpected'
])
def test_malformed_display_receipt_stays_pending_and_does_not_abort_other_reviews(monkeypatch, broken):
    scene = doc, _, _ = materials()
    doc['visual_consistency']['groups'][0]['checked_display'] = broken
    _, log, _ = run(monkeypatch, scene=scene)
    assert 'Q3' in log['pending'] and 'Q5' in log['resolved']
    assert all(a['decisions']['Q3']['reason'] == 'invalid_display_receipt' for a in log['attempts'])
