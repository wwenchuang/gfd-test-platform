"""Synthetic source recovery. Keep the same model calls and guard against false context."""
import json
import pytest
from task_server.services import requirement_design_model as model


def invoke(monkeypatch, docs, rules, replies, **kwargs):
    calls = []

    def respond(_, content, system_prompt):
        body = json.loads(content[0]['text'])
        calls.append(body)
        assert len(calls) <= len(replies)
        return {'links': replies[len(calls) - 1]}, {}, 'read-' + str(len(calls))

    monkeypatch.setattr(model, '_call', respond)
    result, receipt = model._reconcile_prd_sources_chunked('offline', docs, rules, verify_sources=True, **kwargs)
    return result, receipt, calls


def rule(ref, text):
    return dict(source=ref, id=ref+'-1', kind='text', domain='app', text=text)


def test_recheck_gets_exact_issue_scope_and_whitelist_without_raw_model_data(monkeypatch):
    docs = [dict(id='P1', text='成功发放；取消不扣积分；失败后重试；是否需要上传资料？'),
            dict(id='P2', text='余额不足禁止提交；兑换失败返还款项')]
    rules = [rule('P1', '发放成功'), rule('P2', '兑换失败返还款项')]
    replies = [{'P1.1':['P1-1'], 'P1.2':'app', 'P1.3':{'raw':'private'}, 'P1.4':'uncertain', 'P2.1':['P1-1']},
               {'P1.2':'app', 'P1.3':'app', 'P1.4':'operations', 'P2.1':'app'}]
    output, receipt, calls = invoke(monkeypatch, docs, rules, replies)
    assert len(calls) == 2 and receipt['completed'] and receipt['checked'] == 6
    assert calls[1]['recheck_reasons'] == {'P1.2':'deferred', 'P1.3':'invalid_decision',
                                           'P1.4':'uncertain', 'P2.1':'invalid_reference'}
    assert calls[1]['allowed_rule_ids'] == {'P1':['P1-1'], 'P2':['P2-1']}
    assert set(calls[1]['excerpts']) == set(calls[1]['recheck_reasons'])
    assert calls[1]['context_candidates'] == {}
    assert 'private' not in str(calls) + str(receipt)
    assert receipt['recheck_request_ids'] == ['read-2']
    assert output[3]['text'] == '是否需要上传资料？' and output[3]['domain'] == 'operations'


def test_keep_source_order_for_double_digit_units_and_only_current_page(monkeypatch):
    docs = [dict(id='P8', text='\n'.join('显示结果'+str(i) for i in range(81)))]
    rules = [rule('P8', '显示结果')]
    replies = [{f'P8.{n}':['P8-1'] for n in range(1,81)}, {'P8.81':['P8-1']}]
    _, receipt, calls = invoke(monkeypatch, docs, rules, replies)
    assert receipt['completed'] and len(calls) == 2
    for call, reply in zip(calls, replies):
        assert list(call['excerpts']) == list(call['reply_template']['links']) == list(reply)


def materials():
    docs = [dict(id='P1', text='3.1 账户\n功能模块\n说明\n图示\n余额\n扣款后更新账户余额\nimage.png'),
            dict(id='P2', text='【PRD 文档表格 · 3.1 账户 第 1 行】功能模块 ｜ 说明 ｜ 图示\n'
                               '【PRD 文档表格 · 3.1 账户 第 2 行】余额 ｜ 扣款后更新账户余额 ｜')]
    images = [dict(id='V2', kind='prd_image', sha256='e'*64, caption='PRD 内嵌图片 1 · 3.1 账户 · 文档表格第 2 行第 3 列')]
    rules = [rule('P1', '扣款后更新账户余额'), rule('P2', '余额变更后更新'), rule('V2', '新余额使用粗体显示')]
    return docs, images, rules


def test_layout_requires_explicit_model_verdict_and_independent_table_and_image_rules(monkeypatch):
    docs, images, rules = materials()
    layout = model._source_layout(docs, docs, images)
    reply = {key:'context' for key in ('P1.1','P1.2','P1.3','P1.4','P1.5','P1.7','P2.1')}
    reply['P2.2'] = ['P2-1']
    output, receipt, calls = invoke(monkeypatch, docs, rules, [reply], layout=layout)
    assert len(calls) == 1 and receipt['completed']
    assert receipt['checked'] == 9 and len(receipt['links']) == 9 and output == rules
    assert receipt['links']['P1.6'] == ['P1-1'] and receipt['links']['P2.2'] == ['P2-1']
    assert 'V2' in receipt['decisions']['P1.7']['sources']
    assert set(receipt['decisions']) == set(calls[0]['context_candidates'])
    assert 'P2.2' not in calls[0]['context_candidates']
    assert all(v['excerpt'] and v['reason'] for v in receipt['decisions'].values())


@pytest.mark.parametrize('replacement', ['uncertain', 'context', ['P2-1'], {'context':True}, []])
def test_ineligible_condition_stays_pending_after_recheck(monkeypatch, replacement):
    docs, images, rules = materials()
    rules[0]['text'] = '核对余额'
    layout = model._source_layout(docs, docs, images)
    reply = {key:'context' for key in ('P1.1','P1.2','P1.3','P1.4','P1.5','P1.6','P1.7','P2.1')}
    reply['P2.2'] = ['P2-1']
    output, receipt, calls = invoke(monkeypatch, docs, rules, [reply, {'P1.6':replacement}], layout=layout)
    assert output == rules and len(calls) == 2
    assert not receipt['completed'] and receipt['pending'] == ['P1.6']
    assert 'P1.6' not in receipt['links'] and calls[1]['context_candidates'] == {}


@pytest.mark.parametrize('change', ['missing', 'wrong_row', 'wrong_col', 'wrong_order', 'wrong_id',
                                    'wrong_title', 'unknown_name', 'business', 'duplicate', 'no_sha'])
def test_ambiguous_picture_is_never_context(change):
    docs, images, _ = materials()
    if change == 'missing':
        images.clear()
    elif change == 'wrong_row':
        images[0]['caption'] = images[0]['caption'].replace('第 2 行', '第 3 行')
    elif change == 'wrong_col':
        images[0]['caption'] = images[0]['caption'].replace('第 3 列', '第 2 列')
    elif change == 'wrong_order':
        images[0]['caption'] = images[0]['caption'].replace('图片 1', '图片 2')
    elif change == 'wrong_id':
        images[0]['id'] = 'P2'
    elif change == 'wrong_title':
        images[0]['caption'] = images[0]['caption'].replace('账户', '活动')
    elif change == 'unknown_name':
        docs[0]['text'] = docs[0]['text'].replace('image.png', 'must_upload.png')
    elif change == 'business':
        docs[0]['text'] = docs[0]['text'].replace('image.png', '禁止使用 image.png')
    elif change == 'duplicate':
        docs[0]['text'] += '\nimage.png'
    else:
        images[0]['sha256'] = 'bad'
    assert 'P1.7' not in model._source_layout(docs, docs, images)


@pytest.mark.parametrize('value', ['仅本人', '需登录', '最多3次', '离线时', '余额不足禁止支付', '是否可用？'])
def test_business_conditions_are_never_treated_as_field_names(value):
    docs, images, _ = materials()
    for row in docs:
        row['text'] = row['text'].replace('余额',value)
    layout = model._source_layout(docs, docs, images)
    assert 'P1.5' not in layout and 'P1.6' not in layout and 'P2.2' not in layout


@pytest.mark.parametrize('decision', ['uncertain', ['P2-1'], None])
def test_candidate_marker_does_not_override_an_unresolved_vote(monkeypatch, decision):
    docs, images, rules = materials()
    layout = model._source_layout(docs, docs, images)
    reply = {key:'context' for key in layout}
    reply['P2.2'] = ['P2-1']
    reply['P1.7'] = decision
    _, receipt, calls = invoke(monkeypatch, docs, rules, [reply, {'P1.7':decision}], layout=layout)
    assert len(calls) == 2 and not receipt['completed'] and receipt['pending'] == ['P1.7']
    assert 'P1.7' not in receipt['links'] and 'P1.7' not in receipt['decisions']


def test_chunked_context_receipt_and_masked_duplicates_keep_original_unit_numbers(monkeypatch):
    docs, images, rules = materials()
    masked = [dict(docs[0], text=docs[0]['text'].replace('余额\n扣款后更新账户余额', '\n')), docs[1]]
    layout = model._source_layout(docs, masked, images)
    monkeypatch.setattr(model, '_SOURCE_REVIEW_PAGE_SIZE', 5)
    first = {key:'context' for key in ('P1.1','P1.2','P1.3','P1.4','P1.5')}
    second = {'P2.1':'context','P2.2':['P2-1']}
    output, receipt, calls = invoke(monkeypatch, masked, rules, [first, second], layout=layout)
    assert output == rules and len(calls) == 2 and receipt['completed']
    assert receipt['checked'] == 7 and set(receipt['decisions']) == set(first) | {'P2.1'}
    assert receipt['decisions']['P1.5']['excerpt'] == 'image.png'
    assert receipt['decisions']['P1.5']['sources'] == ['P1','P2','V2']
    assert set(calls[0]['context_candidates']) == set(first)
    assert set(calls[1]['context_candidates']) == {'P2.1'}


@pytest.mark.parametrize('edit', ['mixed', 'conditional_header', 'multiple', 'changed', 'mismatched_source'])
def test_no_inference_for_changed_or_ambiguous_table_rows(edit):
    docs, images, _ = materials()
    if edit == 'mixed':
        docs[0]['text'] = docs[0]['text'].replace('说明\n图示', '说明\n待补图示')
    elif edit == 'conditional_header':
        for row in docs:
            row['text'] = row['text'].replace('3.1 账户', '3.1 仅本人可用')
    elif edit == 'multiple':
        docs[0]['text'] += '\n余额\n扣款后更新账户余额'
    elif edit == 'changed':
        docs[1]['text'] = docs[1]['text'].replace('扣款后','充值后')
    else:
        docs[0]['id'] = 'P9'
    layout = model._source_layout(docs, docs, images)
    assert all(k not in layout for k in ('P1.5','P1.6','P1.7','P2.2'))


def test_same_source_review_formats_do_not_require_another_model_call(monkeypatch):
    docs = [dict(id='P1', text='成功后发奖；取消则不扣积分；客服复核申请')]
    rules = [rule('P1','奖励发放成功')]
    output, receipt, calls = invoke(monkeypatch,docs,rules,[
        {' P1.1 ':{'rule_ids':['P1-1']}, 'P1.2':' app ', 'P1.3':['operations']}])
    assert len(calls) == 1 and receipt['completed']
    assert receipt['links'] == {'P1.1':['P1-1'],'P1.2':['P1-2'],'P1.3':['P1-3']}
    assert [row['domain'] for row in output] == ['app','app','operations']


@pytest.mark.parametrize('bad', [{'rule_ids':['P2-1']}, {'rule_ids':['app']}, ['app','uncertain'],
                                 {'rule_ids':['P1-1'],'comment':'private'}, ['context'], ' uncertain '])
def test_review_normalization_cannot_invent_a_rule_or_drop_a_condition(monkeypatch, bad):
    docs = [dict(id='P1',text='成功后发奖；取消则不扣积分')]
    rules = [rule('P1','成功后发奖')]
    reply = {'P1.2':bad}
    _, receipt, _ = invoke(monkeypatch,docs,rules,[reply,reply])
    assert not receipt['completed'] and receipt['pending'] == ['P1.2']
    assert 'private' not in str(receipt)
