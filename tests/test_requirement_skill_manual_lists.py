"""Synthetic lists only. A format error must never approve an incomplete draft."""
from copy import deepcopy
import pytest

from task_server.services import requirement_design_model as model
from test_requirement_skill_stability import reply, blockers


RULES = [dict(id='P1-1', source='P1'), dict(id='P2-1', source='P2')]


def record():
    return dict(rule_ids=['P1-1', 'P2-1'], title='核对奖励', expected='只有达标账户获得奖励',
                precondition='准备两个测试账户', steps=['对照账户记录'], evidence='合成凭证')


@pytest.mark.parametrize('field', ['steps', 'questions', 'rule_ids'])
@pytest.mark.parametrize('bad,code', [(None,'type'), ({'secret': 'hidden'},'type'),
                                     ('   ','blank'), ('x'*2001,'long')])
def test_generic_item_failure_gives_only_safe_position(field, bad, code):
    row = record()
    response = dict(checks=[row], questions=['待確認'])
    target = response if field == 'questions' else row
    target[field].insert(1, bad)
    with pytest.raises(ValueError) as error:
        model._manual_supplement(response, RULES)
    index = 0 if field == 'questions' else 1
    assert str(error.value) == f'invalid_manual_{field}_{index}_2_{code}'


@pytest.mark.parametrize('field', ['steps', 'questions', 'rule_ids'])
def test_partial_manual_batch_holds_both_sync_gates_even_with_perfect_model_coverage(monkeypatch,tmp_path,field):
    original = record()
    bad = dict(deepcopy(original), title='never expose omitted data')
    response = dict(checks=[original], questions=['有明确活动周期吗'])
    if field != 'questions':
        response['checks'].append(bad)
    (response if field=='questions' else bad)[field].append({'secret':'hidden'})
    source = dict(title='核对奖励', app='sample', version='1', material_scope='refreshed', prototypes=[],
                  clauses=[dict(id='P1', text='核对达标记录'), dict(id='P2', text='核对奖励凭证')])
    inventory = dict(sources=[dict(id=c['id'],kind='text',operations_rules=[c['text']])
                              for c in source['clauses']])
    audit = dict(coverage={'P1-1':['C1'], 'P2-1':['C1']}, unsupported={})
    calls = reply(monkeypatch, inventory, response, audit)
    result = model.generate(source, tmp_path)
    assert len(calls)==3 and [c['title'] for c in result['cases']]==['核对奖励']
    assert 'hidden' not in str(result) and 'never expose' not in str(result)
    assert result['checks']['partial'] and not result['checks']['draft_complete']
    assert blockers(result) and any('第' in q and '文本' in q for q in result['questions'])
    assert '有明确活动周期吗' in result['questions']


def test_no_usable_row_never_becomes_an_empty_valid_design():
    with pytest.raises(ValueError, match='invalid_manual_steps_1_1_type'):
        model._manual_supplement(dict(checks=[dict(record(),steps=[1])],questions=[]),
                                 RULES,format_gaps=[])
