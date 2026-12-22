"""Offline checks for targeted desktop repairs. No model or network calls."""
from collections import Counter
from copy import deepcopy
import json
import pytest

from task_server.services import requirement_design_model as m


def sample():
    draft = dict(cases=[], points=[], questions=['旧问题'])
    refs = [f'P{i}' for i in range(1, 9)] + [f'V{i}' for i in range(1, 19)]
    rules = [dict(id=f'{ref}-{n}', source=ref, text=f'{ref} 的断言 {n}')
             for ref in refs for n in range(1, 6)]
    refused = {}
    for k, links in enumerate([['V1', 'V2'], ['V2', 'V3'], ['P1'], ['P1'], ['P2'], ['P7']], 1):
        draft['points'].append(dict(id=f'T{k}', refs=links, title='原始检查', expected='结果'))
        case = dict(id=f'C{k}', point_ids=[f'T{k}'], title=f'用例{k}', steps=['操作'],
                    precondition='PC 桌面客户端', expected='结果')
        if k == 6:
            case['api_scenarios'] = [dict(source_ref='P7')]
        draft['cases'].append(case)
        refused[case['id']] = ['断言未确认']
    missing = [r['id'] for r in rules if not r['id'].endswith('-5')]
    audit = dict(unsupported_cases=refused, uncovered_rule_ids=missing,
                 boundary_gaps={rid:'边界未覆盖' for rid in missing[::4]})
    content = [dict(type='text', text=json.dumps(dict(design_target='desktop_client',
               clauses=[dict(id=ref,text='文档') for ref in refs if ref.startswith('P')])))]
    for ref in refs:
        if ref.startswith('V'):
            content.extend([dict(type='text', text=json.dumps(dict(id=ref))), dict(type='image_url', image_url=ref)])
    return draft, rules, audit, content


def answer(rid, replaces=None):
    row = dict(title='单项'+rid, steps=['核验'], expected='样本一致', precondition='PC 客户端',
               evidence='结果截图', rule_ids=[rid])
    if replaces is not None:
        row['replaces'] = replaces
    return row


def test_desktop_partitions_balance_without_extra_calls_or_dropping_sources(monkeypatch):
    draft, rules, audit, content = sample()
    frozen = deepcopy((draft, rules, audit, content))
    pages = []
    def call(name, blocks, *, system_prompt):
        page = json.loads(blocks[-1]['text'])
        pages.append(page)
        assert {b['image_url'] for b in blocks if b['type']=='image_url'} == {
            x for x in page['allowed_source_ids'] if x.startswith('V')}
        assert len(blocks[:-1]) <= 2*m.MAX_PROTOTYPES
        assert set(page['boundary_gaps']) == {r['id'] for r in page['required_rules']} & audit['boundary_gaps'].keys()
        assert 'C6' not in page['unsupported_cases']
        return dict(checks=[answer(r['id'], []) for r in page['required_rules']], questions=['新问题']), {}, ''
    monkeypatch.setattr(m, '_call', call)
    updated = m._repair_embedded_prd(draft, rules, audit, 'offline', source_content=content)
    assert (draft, rules, audit, content) == frozen
    assert len(pages) == 2
    sizes = [len(page['required_rules']) + len(page['rejected_cases']) for page in pages]
    assert max(sizes)-min(sizes) <= 14
    assert not (set(pages[0]['allowed_source_ids']) & set(pages[1]['allowed_source_ids']))
    assert Counter(r['id'] for p in pages for r in p['required_rules']) == Counter(audit['uncovered_rule_ids'])
    assert Counter(k for p in pages for k in p['unsupported_cases']) == Counter(f'C{i}' for i in range(1,6))
    assert updated['cases'][:6] == draft['cases']
    assert updated['questions'] == ['旧问题','新问题']
    assert len({c['id'] for c in updated['cases']}) == len(audit['uncovered_rule_ids']) + 6


@pytest.mark.parametrize('bad', ['rule', 'case', 'timeout'])
def test_repair_bad_second_page_cannot_swallow_original_or_keep_prefix(monkeypatch, bad):
    draft, rules, audit, content = sample()
    original = deepcopy(draft)
    pages = []
    def call(name, blocks, *, system_prompt):
        page = json.loads(blocks[-1]['text'])
        pages.append(page)
        row = answer(page['required_rules'][0]['id'], [])
        if len(pages) == 2:
            if bad == 'timeout':
                raise TimeoutError('timeout')
            if bad == 'rule':
                row['rule_ids'] = [pages[0]['required_rules'][0]['id']]
            else:
                row['replaces'] = [next(iter(pages[0]['unsupported_cases']))]
        return dict(checks=[row], questions=[]), {}, ''
    monkeypatch.setattr(m, '_call', call)
    with pytest.raises(TimeoutError if bad == 'timeout' else ValueError,
                       match={'timeout':'timeout', 'rule':'invalid_rule_ids', 'case':'invalid_replaces'}[bad]):
        m._repair_embedded_prd(draft, rules, audit, 'offline', source_content=content)
    assert draft == original and len(pages) == 2

@pytest.mark.parametrize('explicit', [False, True])
def test_unavoidably_split_shared_source_needs_named_replacement(monkeypatch, explicit):
    draft, rules, audit, content = sample()
    # A P1 citation shared across a total of 13 pictures cannot be held on one page.
    draft.update(cases=draft['cases'][:2], points=draft['points'][:2])
    draft['points'][0]['refs'] = ['P1'] + [f'V{i}' for i in range(1, 13)]
    draft['points'][1]['refs'] = ['P1', 'V13']
    audit.update(unsupported_cases={'C1':['a'],'C2':['b']}, uncovered_rule_ids=[], boundary_gaps={})
    pages = []
    def call(name, blocks, *, system_prompt):
        page = json.loads(blocks[-1]['text'])
        pages.append(page)
        row = answer('P1-1')
        row['rule_ids'].extend(f'{ref}-1' for ref in page['allowed_source_ids'] if ref.startswith('V'))
        if explicit:
            row['replaces'] = list(page['unsupported_cases'])
        return dict(checks=[row], questions=[]), {}, ''
    monkeypatch.setattr(m, '_call', call)
    updated = m._repair_embedded_prd(draft, rules, audit, 'offline', source_content=content)
    assert len(pages) == 2
    assert [c['id'] for c in updated['cases'] if c['id'].startswith('C')] == ([] if explicit else ['C1','C2'])
