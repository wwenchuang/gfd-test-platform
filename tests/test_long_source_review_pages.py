"""Verified long PRD sections retain original source positions and a single audit across pages."""
import json

import pytest

from task_server.services import requirement_coverage as coverage, requirement_design_model as model


def sample(size, ref='P7'):
    lines = [f'核对状态{i}' for i in range(1, size+1)]
    return ([dict(id=ref, text='\n'.join(lines))],
            [dict(id=f'{ref}-1', source=ref, domain='app', kind='text', text='核对状态')])


def simulate(monkeypatch, edit=None):
    calls = []

    def answer(_model, content, **options):
        body = json.loads(content[0]['text'])
        batch = body['excerpts']
        assert 0 < len(batch) <= 80
        assert set(body['reply_template']['links']) == set(batch)
        calls.append(body)
        links = {k:[k.partition('.')[0]+'-1'] for k in batch}
        if edit:
            edit(len(calls), links)
        return {'links': links}, {}, 'read-'+str(len(calls))
    monkeypatch.setattr(model, '_call', answer)
    return calls


def verify(clauses, rules):
    return model._reconcile_prd_sources_chunked('offline', clauses, rules, verify_sources=True)


def eligible(rules, review):
    audit = dict(completed=True, rule_count=len(rules), skill_revision=coverage.AUDIT_REVISION,
                 source_review=review)
    result = dict(evidence=dict(embedded_prd_audit=audit), cases=[],
                  coverage=dict(requirements=[dict(audit_rule=row['id'],source=row['source']) for row in rules]))
    result['evidence']['audit_sha256'] = coverage.audit_fingerprint(result)
    return coverage.audit_complete(result)


@pytest.mark.parametrize('size', [79, 80, 81, 160, 161])
def test_same_source_keeps_global_unit_numbers_and_original_context(monkeypatch, size):
    docs, rules = sample(size)
    calls = simulate(monkeypatch)
    output, review = verify(docs, rules)
    assert output == rules and eligible(output, review)
    assert len(calls) == (size+79)//80
    for index, body in enumerate(calls):
        assert body['originals']=={'P7':docs[0]['text']} and body['rules']==rules
        assert set(body['excerpts']) == {f'P7.{i}' for i in range(index*80+1,min(size,(index+1)*80)+1)}
    if size > 80:
        assert review['request_ids']==[f'read-{i+1}' for i in range(len(calls))]


def test_569_units_332_rules_with_a_long_literal_clause_require_no_billed_calls(monkeypatch):
    docs, rules = [], []
    for i,(size,count) in enumerate(zip([81,70,70,70,70,70,70,68],[42,42,42,42,41,41,41,41]),1):
        labels = [f'条件{j}' for j in range(1,count+1)]
        docs.append(dict(id=f'P{i}',text='\n'.join((labels*2)[:size])))
        rules.extend(dict(id=f'P{i}-{n}',source=f'P{i}',domain='app',kind='text',text=value)
                     for n,value in enumerate(labels,1))
    calls = simulate(monkeypatch)
    output, review = verify(docs, rules)
    assert not calls and len(output)==332 and output==rules
    assert eligible(output, review) and review['checked']==len(review['links'])==569
    assert review['links']['P1.81']==['P1-39']


def test_new_rule_numbers_span_pages_and_do_not_collide_with_original_rules(monkeypatch):
    docs, rules = sample(82)
    def edit(n, links):
        links['P7.80' if n == 1 else 'P7.81'] = 'app' if n == 1 else 'operations'
    calls = simulate(monkeypatch,edit)
    output, review = verify(docs,rules)
    assert len(calls)==2 and eligible(output, review)
    assert review['links']['P7.80']==['P7-2'] and review['links']['P7.81']==['P7-3']
    assert [(r['text'], r['domain']) for r in output[1:]]==[('核对状态80','app'),('核对状态81','operations')]
    assert calls[1]['rules']==rules


@pytest.mark.parametrize('fault', ['timeout','other_page','wrong_source','missing'])
def test_failed_page_keeps_sibling_receipts_but_blocks_approval(monkeypatch,fault):
    docs,rules = sample(161)
    def edit(n,links):
        if n==2 or n>3:
            if fault=='timeout':
                raise TimeoutError('private')
            if fault=='other_page':
                links['P7.1']=['P7-1']
            if fault=='wrong_source':
                links['P7.81']=['P8-1']
            if fault=='missing':
                links.pop('P7.81',None)
    calls=simulate(monkeypatch,edit)
    output, r=verify(docs,rules)
    assert 3<=len(calls)<=4 and output==rules and not eligible(output,r)
    assert r['links']['P7.1']==r['links']['P7.161']==['P7-1']
    assert 'P7.81' in r['pending'] and 'P7.81' not in r['links']
    assert len(r['links'])+len(r['pending'])==r['checked']==161 and 'private' not in str(r)


def test_repeated_rule_check_applies_across_pages_not_just_within_one_page(monkeypatch):
    docs,rules=sample(81)
    docs[0]['text']='\n'.join(['异常恢复','状态正常']+['核对状态']*78+['校验退单'])
    # No literal match. Only two distant statements claim the same unrelated rule.
    rules[0]['text']='如何退款'
    def edit(n,links):
        for key in links:
            if key not in ('P7.1','P7.81'):
                links[key]='app'
    calls=simulate(monkeypatch, edit)
    output,r=verify(docs,rules)
    assert len(calls)==3 and set(calls[-1]['excerpts'])=={'P7.1','P7.81'}
    assert not eligible(output,r) and set(r['pending'])=={'P7.1','P7.81'}
    assert set(r['issues'].values())=={'insufficient_evidence'}


def test_retry_is_only_for_unresolved_original_keys_and_never_restarts_a_page(monkeypatch):
    docs,rules=sample(81)
    def edit(n,links):
        if n==1:
            links['P7.80']='uncertain'
        if n==3:
            links['P7.80']='operations'
    calls=simulate(monkeypatch,edit)
    output,r=verify(docs,rules)
    assert len(calls)==3 and set(calls[-1]['excerpts'])=={'P7.80'}
    assert r['request_ids']==['read-1','read-2'] and r['recheck_request_ids']==['read-3']
    assert eligible(output,r) and r['links']['P7.80']==['P7-2']


def test_many_uncertain_rows_cannot_start_unbounded_calls(monkeypatch):
    def edit(n,links):
        links.update(dict.fromkeys(links,'uncertain'))
    calls=simulate(monkeypatch,edit)
    output,r=verify(*sample(161))
    assert 3<=len(calls)<=4 and not eligible(output,r)
    assert len(r['pending'])==161


def test_charge_or_permission_failure_stops_subsequent_pages(monkeypatch):
    def edit(n,links):
        if n==2:
            raise ValueError('model_http_429')
    calls=simulate(monkeypatch,edit)
    output,r=verify(*sample(161))
    assert len(calls)==2 and not eligible(output,r)
    assert len(r['links'])==80 and len(r['pending'])==81
