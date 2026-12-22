"""Repeated source citations need business text from the row, not layout markers."""
import json

import pytest

from task_server.services import requirement_coverage as coverage, requirement_design_model as model


def row(n, content, *, kind='文档表格'):
    return f'【PRD {kind} · 故障处理 第 {n} 行】{content}'


def review(monkeypatch, lines, evidence, decisions=None):
    clauses = [{'id': 'P5', 'text': '\n'.join(lines)}]
    rules = [dict(id=f'P5-{i}', source='P5', text=text, kind='text', domain='app')
             for i, text in enumerate(evidence, 1)]

    def reply(_model, blocks, **kwargs):
        keys = json.loads(blocks[0]['text'])['excerpts']
        links = {key: (decisions or {}).get(key, ['P5-1']) for key in keys}
        return {'links': links}, {}, 'offline'
    monkeypatch.setattr(model, '_call', reply)
    return model._reconcile_prd_sources_chunked('offline', clauses, rules)[1]


@pytest.mark.parametrize('kind', ['文档表格', '内嵌电子表格'])
@pytest.mark.parametrize('first,second,evidence', [
    ('断网 ｜ 错误 ｜ 重试', '过热 ｜ 熔断 ｜ 关闭', row(1, '断网 ｜ 错误 ｜ 重试')),
    ('断网 ｜ 错误 ｜ 重试', '过热 ｜ 熔断 ｜ 关闭', '断网 ｜ 错误 ｜ 重试'),
    ('原因：断网 ｜ 结果：重试', '原因：过热 ｜ 结果：关机', '原因：断网 ｜ 结果：重试'),
    ('设备状态 ｜ 断网 ｜ 重试', '设备状态 ｜ 过热 ｜ 关机', '设备状态断网后重试'),
    ('断网 ｜  ｜ 重试', '过热 ｜  ｜ 关机', '断网 ｜  ｜ 重试'),
    ('故障类型 ｜ 断网 ｜ 重试', '故障类型 ｜ 过热 ｜ 关机', '故障类型为断网，需重试'),
    ('机型 A ｜ 条件：断网 ｜ 处理：重试', '机型 A ｜ 条件：过热 ｜ 处理：关机', '机型 A，条件：断网，处理：重试'),
])
def test_shared_headers_and_cell_separators_cannot_carry_an_unrelated_row(
        monkeypatch, kind, first, second, evidence):
    lines = [row(1, first, kind=kind), row(2, second, kind=kind)]
    result = review(monkeypatch, lines, [evidence])
    assert not result['completed'] and result['pending'] == ['P5.2']
    assert result['issues'] == {'P5.2': 'insufficient_evidence'}
    assert result['links'] == {'P5.1': ['P5-1']}


def test_one_to_one_paraphrases_need_no_literal_overlap(monkeypatch):
    lines = [row(1, '断网 ｜ 提醒 ｜ 重试'), row(2, '过热 ｜ 熔断 ｜ 关机')]
    report = review(monkeypatch, lines, ['无法连接时再次发起请求', '温度过高时关闭设备'],
                    {'P5.2': ['P5-2']})
    assert report['completed'] and len(report['links']) == 2


def test_one_rule_may_still_cover_multiple_observable_outcomes(monkeypatch):
    lines = [row(1, '条件：断网 ｜ 操作：重试'), row(2, '条件：过热 ｜ 操作：关机')]
    report = review(monkeypatch, lines, ['网络中断时重试；温度过高时关机'])
    assert report['completed'] and len(report['links']) == 2


def test_identical_meaningful_row_bodies_do_not_need_duplicate_rules(monkeypatch):
    body = '断网 ｜ 提醒 ｜ 点击重试'
    report = review(monkeypatch, [row(1, body), row(2, body)], ['断网后提示重试'])
    assert report['completed'] and len(report['links']) == 2


def test_only_one_leading_document_label_is_ignored_for_duplicate_detection():
    data = [[f'异常{n}', f'当设备{n}持续离线时，提示“连接已断开”。',
             '', f'等待{n}秒，再次连接，不得直接跳转。'] for n in range(6)]
    original = '\n'.join(cell for record in data for cell in record if cell)
    table = '\n'.join(row(n, ' ｜ '.join(record)) for n, record in enumerate(data, 1))
    marker = '【飞书需求文档】'
    clauses = [dict(id=f'P{i}', text=text) for i, text in enumerate(
        [marker + original, marker + table] + ['其他说明'] * 20, 1)]
    assert 'P2' in coverage.prd_duplicate_plain_refs(clauses)['P1']
    for changed in [marker + original.replace('不得', '可以'), '【飞书需求描述】' + original,
                    marker + marker + original, original.replace('秒', marker + '秒')]:
        assert coverage.prd_duplicate_plain_refs([dict(id='P1', text=changed), *clauses[1:]]) == {}


@pytest.mark.parametrize('left,right', [('E01', 'E02'), ('E01', 'E010'), ('1022', '1023'), ('OFFLINE', 'OFFLOAD')])
def test_different_codes_must_not_match_by_prefix(monkeypatch, left, right):
    lines = [row(1, f'设备 ｜ {left} ｜ 暂停'), row(2, f'设备 ｜ {right} ｜ 暂停')]
    incomplete = review(monkeypatch, lines, [lines[0]])
    assert incomplete['pending'] == ['P5.2'] and not incomplete['completed']
    combined = review(monkeypatch, lines, [f'{left}、{right} 出现时均暂停'])
    assert combined['completed']
