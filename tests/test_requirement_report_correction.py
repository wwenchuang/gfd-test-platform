"""Offline Feishu report correction. The only permitted network write is the report field."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from task_server.services import requirement_report_correction as repair


CFG = dict(project_key='space', work_item_type_key='story', app_id='app', expected_title='需求甲')
HEADERS = {'X-USER-KEY': 'owner'}
NEW = 'https://qa-workbench.gongfudou.com/task-manager.html?workbench_view=home&qa_evidence_report=' + 'a' * 64
OLD = 'https://reports.example.cn/secret?token=private'
CASE = 'https://qa-agiletc.gongfudou.com/caseManager/1/3/undefined/0'


@pytest.fixture
def stub(monkeypatch):
    schema = [dict(field_key='report', field_name='QA测试报告', field_type_key='url'),
              dict(field_key='cases', field_name='测试用例链接', field_type_key='url'),
              dict(field_key='other', field_name='冒烟报告', field_type_key='text')]
    node = dict(id='qa', name='QA 测试环境验证', actual_finish_time='2026-12-16T08:20:00+08:00', owners=['owner'])
    linked = dict(field_key='report', field_value={'link': OLD, 'text': '旧报告'})
    item = dict(project_key='space', work_item_type_key='story', id=8, name='需求甲',
                current_nodes=[], workflow_infos=dict(workflow_nodes=[node]),
                fields=[linked, dict(field_key='planning_version', field_value=[123]),
                        dict(field_key='cases', field_value=CASE)])
    state = SimpleNamespace(schema=schema, item=item, node=node, link=linked, puts=[], reads=[], saved=True)

    def post(path, payload, *, headers):
        assert headers == HEADERS
        state.reads.append(path)
        if path == '/open_api/space/field/all':
            assert payload == {'work_item_type_key': 'story'}
            return dict(data=deepcopy(schema))
        assert path == '/open_api/space/work_item/story/query'
        assert payload['work_item_ids'] == [8] and payload['expand']['need_workflow']
        assert 'report' in payload['fields']
        return dict(data=[deepcopy(item)])

    def write(path, payload, *, headers):
        assert headers == HEADERS and path == '/open_api/space/work_item/story/8'
        assert payload == {'update_fields': [dict(field_key='report', field_value=NEW)]}
        state.puts.append(payload)
        if state.saved:
            linked['field_value'] = {'link': NEW, 'text': NEW}
        if hasattr(state, 'after'):
            state.after()

    monkeypatch.setattr(repair.project, 'project_post', post)
    monkeypatch.setattr(repair.project, 'project_put_item', write)
    monkeypatch.setattr(repair.project, 'project_put_node', lambda *a, **kw: pytest.fail('must not touch workflow'))
    return state


def preview(**kw):
    return repair.inspect_report(dict(CFG, **kw), '8', '123', HEADERS)


def correct(digest, url=NEW, verify=lambda: True):
    return repair.correct_report(CFG, '8', '123', HEADERS, digest, url, verify)


@pytest.mark.parametrize('name', ['QA测试报告', 'QA 测试报告', '测试报告'])
def test_correct_only_the_confirmed_field_and_read_back(stub, name):
    stub.schema[0]['field_name'] = name
    before = deepcopy(stub.node)
    plan = preview()
    assert plan['status'] == 'ready' and plan['title'] == '需求甲' and plan['field_key'] == 'report'
    assert plan['field_name'] == name and len(plan['fields_digest']) == 64
    assert 'secret' not in str(plan) and 'private' not in str(plan)
    assert not stub.puts
    result = correct(plan['fields_digest'])
    assert result['status'] == 'corrected' and result['changed'] and result['report_url'] == NEW
    assert stub.node == before and stub.item['fields'][2]['field_value'] == CASE
    assert stub.reads[-1].endswith('/query') and len(stub.puts) == 1
    assert correct(preview()['fields_digest'])['changed'] is False
    assert len(stub.puts) == 1


@pytest.mark.parametrize('change', [
    lambda s: s.schema[0].update(field_name='回归测试报告'),
    lambda s: s.schema[0].update(field_name='QA测试报告链接'),
    lambda s: s.schema[0].update(field_type_key='text'),
    lambda s: s.schema[0].update(field_type_key='link'),
    lambda s: s.link.update(field_type_key='text'),
    lambda s: s.link.update(field_name='测试用例链接'),
    lambda s: s.schema[0].update(is_obsoleted=True),
    lambda s: s.schema[0].update(project_key='other'),
    lambda s: s.schema.append(dict(s.schema[0], field_key='second', field_name='测试报告')),
    lambda s: s.schema.append(dict(s.schema[0])),
    lambda s: s.item.update(name='需求乙'),
    lambda s: s.item.update(id=9),
    lambda s: s.item.update(project_key='other'),
    lambda s: s.item['fields'][1].update(field_value=[123,124]),
    lambda s: s.item['fields'][1].update(field_value=[124]),
    lambda s: s.item['fields'].append(dict(s.link)),
    lambda s: s.node.update(owners=['someone']),
    lambda s: s.node.update(owners='owner'),
    lambda s: s.node.update(name='生产验收'),
    lambda s: s.node.update(actual_finish_time='yesterday'),
    lambda s: s.node.update(actual_finish_time=0),
    lambda s: s.item['workflow_infos']['workflow_nodes'].append(dict(s.node, id='other')),
    lambda s: s.item['current_nodes'].append(dict(id='qa')),
])
def test_scope_metadata_and_workflow_must_be_unique(stub, change):
    change(stub)
    plan = preview()
    assert plan['status'] == 'blocked' and plan['reason']
    assert all(set(x) == {'key','name','type'} and '报告' in x['name'] for x in plan['available_fields'])
    assert 'secret' not in str(plan) and 'private' not in str(plan)
    assert not stub.puts


@pytest.mark.parametrize('value', [None,'',[],{},'javascript:private','未填写',CASE,{'link':CASE + '?share=1'},
                                   'https://other.example.cn/caseManager/1/4/undefined/0'])
def test_empty_and_case_links_never_replaced(stub, value):
    stub.link['field_value'] = value
    assert preview()['status'] == 'blocked' and not stub.puts


def test_credentials_are_redacted_and_never_followed(stub):
    stub.link['field_value'] = 'https://private:secret@docs.example.cn/api?x=private'
    text = json.dumps(preview())
    assert 'private' not in text and 'secret' not in text
    assert all(x.startswith('/open_api/space/') for x in stub.reads)


@pytest.mark.parametrize('url', [NEW + '#x', NEW + '&a=1', NEW + '\n', NEW[:-1], NEW.replace('https:', 'http:'),
                                NEW.replace('.com/', '.com.evil/'),NEW.replace('workbench_view=home&',''), CASE])
def test_only_exact_local_evidence_link(stub, url):
    assert correct(preview()['fields_digest'], url)['status'] == 'blocked'
    assert not stub.puts


@pytest.mark.parametrize('mutate', [lambda s:s.link.update(field_value='https://example.net/another'),
                                    lambda s:s.link['field_value'].update(text='changed'),
                                    lambda s:s.node.update(actual_finish_time=1451),
                                    lambda s:s.node.update(owners=['other']),
                                    lambda s:s.item.update(name='需求乙'),
                                    lambda s:s.schema[0].update(field_name='测试报告')])
def test_confirm_must_match_original_preview(stub, mutate):
    digest = preview()['fields_digest']
    mutate(stub)
    assert correct(digest)['status'] == 'blocked' and not stub.puts


def test_verify_cannot_change_scope_or_approve_missing_evidence(stub):
    digest = preview()['fields_digest']
    def fail():
        raise ValueError('private')
    def missing():
        from task_server.services.requirement_design import Missing
        raise Missing()
    for verify in [fail, missing, lambda:False, lambda:stub.node.update(owners=['other'])]:
        result = correct(digest, verify=verify)
        assert result['status'] == 'blocked' and 'private' not in str(result) and not stub.puts


def test_failed_readback_does_not_retry_or_claim_success(stub):
    stub.saved = False
    assert correct(preview()['fields_digest'])['status'] == 'blocked'
    assert len(stub.puts) == 1


def test_changed_node_after_write_is_not_success(stub):
    stub.after = lambda: stub.node.update(actual_finish_time=999)
    assert correct(preview()['fields_digest'])['status'] == 'blocked'
    assert len(stub.puts) == 1


def test_ambiguous_response_is_not_replayed_or_reported_as_success(stub):
    def timeout():
        raise repair.project.ProjectUnavailable('private')
    stub.after = timeout
    result = correct(preview()['fields_digest'])
    assert result == {'status':'blocked', 'reason':'qa_report_readback_unverified'}
    assert len(stub.puts) == 1


def test_concurrent_correction_does_not_reenter(stub):
    digest = preview()['fields_digest']
    def another():
        assert correct(digest)['status'] == 'blocked'
    assert correct(digest, verify=another)['status'] == 'corrected' and len(stub.puts) == 1
