"""Repeat links must retain who acts, where the result appears, and explicit negation."""
import json
import pytest
from task_server.services import requirement_design_model as model


def review(monkeypatch, text, evidence, followup=None):
    calls = []
    docs = [{'id':'P8', 'text':text}]
    rules = [dict(id='P8-1', source='P8', text=evidence, kind='text', domain='app')]

    def reply(_, content, system_prompt):
        page = json.loads(content[0]['text'])
        calls.append(page)
        decisions = {key:['P8-1'] for key in page['excerpts']}
        if len(calls) == 2:
            decisions = followup
        return {'links': decisions}, {}, 'call-' + str(len(calls))

    monkeypatch.setattr(model, '_call', reply)
    output, receipt = model._reconcile_prd_sources('offline', docs, rules, recheck=followup is not None)
    return output, receipt, calls


@pytest.mark.parametrize('first,second', [
    ('PC 导入的模型仅 PC 可见', 'App、Pad 导入的模型三端可打开'),
    ('PC 导入的模型仅 PC 可见，App 和 Pad 均不展示', 'App、Pad 导入的模型三端可打开'),
    ('平板导入的文件可在手机打开', '手机导入的文件可在平板打开'),
    ('Web 端同步到 PC 端', 'PC 端同步到 Web 端'),
    ('Android 支持下载', 'iOS 支持下载'),
    ('PC 上传后手机可查看', 'PC 上传后平板可查看'),
    ('PC 端可见', 'PC 端不可见'),
    ('App 不展示下载按钮', 'App 展示下载按钮'),
    ('Android 禁止分享', '安卓允许分享'),
    ('关闭页面不扣积分', '确认提交后扣积分'),
    ('手机端上传后仅电脑可见', '手机端上传后三端可见'),
])
def test_other_branch_cannot_borrow_a_literal_link(monkeypatch, first, second):
    output, receipt, calls = review(monkeypatch, first + '；' + second, first)
    assert len(calls) == 1 and len(output) == 1
    assert receipt['completed'] is False and receipt['links'] == {'P8.1':['P8-1']}
    assert receipt['pending'] == ['P8.2'] and receipt['issues'] == {'P8.2':'insufficient_evidence'}


@pytest.mark.parametrize('text,evidence', [
    ('PC 导入的模型仅 PC 可见；App、Pad 导入的模型三端可打开',
     '电脑端导入的模型只有桌面端可见，手机和平板导入的模型在 PC、App、Pad 均可打开'),
    ('PC 收藏后展示列表；手机收藏后展示列表','电脑端与 App 收藏后均展示列表'),
    ('取消后不扣积分；确认后扣积分','取消后不扣积分，确认后扣积分'),
    ('Android 可转发；iOS 不可转发','安卓可转发，iOS 不支持转发'),
    ('PC 导入的文档可以从手机打开；手机导入的文档可以从 PC 打开',
     '桌面端导入的文档可在 App 打开，App 导入的文档可在桌面端打开'),
    ('平板可见；手机可见', 'iPad 和 App 均可见'),
])
def test_compound_and_equivalent_phrases_keep_valid_links(monkeypatch, text, evidence):
    output, receipt, calls = review(monkeypatch, text, evidence)
    assert receipt['completed'] and len(calls) == 1 and len(output) == 1
    assert receipt['links'] == {'P8.1':['P8-1'], 'P8.2':['P8-1']}


def test_only_revisit_unsupported_branch_within_existing_budget(monkeypatch):
    first = 'PC 导入的模型仅 PC 可见，App 和 Pad 均不展示'
    second = 'App、Pad 导入的模型三端可打开'
    output, receipt, calls = review(monkeypatch, first+'。'+second, first, {'P8.2':'app'})
    assert len(calls) == 2 and calls[1]['excerpts'] == {'P8.2':second}
    assert calls[1]['recheck_reasons'] == {'P8.2':'insufficient_evidence'}
    assert receipt['completed'] and receipt['links'] == {'P8.1':['P8-1'],'P8.2':['P8-2']}
    assert output[-1]['text'] == second


@pytest.mark.parametrize('text, evidence', [
    ('PC端展示记录；App端不展示记录', 'PC端不展示记录，App端展示记录'),
    ('从手机到平板传输文件；从平板到手机传输文件', '从手机到平板传输文件'),
    ('手机上传后仅电脑可预览；手机上传后电脑和平板可预览', '手机上传后电脑和平板可预览'),
    ('PC上传后可在手机查看；PC上传后不可在手机查看', 'PC上传后可在手机查看'),
    ('提交时扣积分；取消时不扣积分', '提交时扣积分，同时关闭窗口'),
])
def test_missing_direction_or_contrary_predicate_is_not_rescued_by_another_fragment(monkeypatch, text, evidence):
    _, receipt, _ = review(monkeypatch, text, evidence)
    assert not receipt['completed'] and receipt['pending']


def test_repeated_bad_answer_is_pending_even_after_one_recheck(monkeypatch):
    first = 'PC 导入的模型仅 PC 可见，App 和 Pad 均不展示'
    second = 'App、Pad 导入的模型三端可打开'
    _, receipt, calls = review(monkeypatch, first+'。'+second, first, {'P8.2':['P8-1']})
    assert len(calls) == 2 and not receipt['completed'] and receipt['pending'] == ['P8.2']
    assert receipt['links'] == {'P8.1':['P8-1']}
