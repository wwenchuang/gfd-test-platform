"""A sparse Feishu workflow detail must never substitute for an active node."""
import json

import pytest

from task_server.services import feishu_project_client as client
from task_server.services import feishu_requirement_sync as poll


def cfg(**overrides):
    return dict(dict(project_key='P', work_item_type_key='story', username='alice', user_id='owner',
                     app_id='app', acceptance_field='ac', search_group={'search_params':[{'param_key':'id'}]},
                     current_node_ids=['active']), **overrides)


def detail(item_id, **overrides):
    return dict(dict(id=item_id, project_key='P', work_item_type_key='story', name='导出图片',
                     current_nodes=[{'id':'active'}], fields=[{'field_key':'ac','field_value':'导出图片'}]), **overrides)


@pytest.fixture
def observed(monkeypatch):
    posted, submitted, revoked = [], [], []
    monkeypatch.setattr(poll, 'actor_from_trusted_username', lambda _: dict(kind='user', user_id='owner', username='alice'))
    monkeypatch.setattr(poll, 'require_ui_actor', lambda *a, **kw: None)
    monkeypatch.setattr(poll.requirement_intake.requirement_design, 'authorized', lambda *a: True)
    monkeypatch.setattr(poll.requirement_intake, 'submit',
                        lambda event, **kw: submitted.append(event) or {'status':'submitted'})
    monkeypatch.setattr(poll.requirement_intake, 'invalidate_design', lambda *args: revoked.append(args))
    monkeypatch.setattr(poll.requirement_intake, 'record_stage', lambda *args: pytest.fail('unexpected stage'))
    return posted, submitted, revoked


def api(observed, initial, retry):
    def post(path, body):
        if path.endswith('/search/params'):
            # Search data may be stale even when it has a usable active node.
            return {'data':[detail(item['id']) for item in initial]}
        assert path == '/open_api/P/work_item/story/query'
        queries = observed[0]
        queries.append(body)
        if len(queries) == 1:
            return {'data':initial}
        assert len(queries) == 2
        if isinstance(retry, Exception):
            raise retry
        return {'data':retry}
    return post


def test_only_affected_ids_requeried_once_using_all_fresh_fields(observed):
    bad1, bad2 = detail(19), detail(21, current_nodes=[{'id':'active'}, {}])
    del bad1['current_nodes']
    reply = [detail(21, current_nodes=[{'id':'ended'}]), detail(19, name='导出相册',
             fields=[{'field_key':'ac', 'field_value':'保存至相册成功'}])]
    outcome = poll.sync(cfg(), post=api(observed, [bad1, detail(20), bad2], reply))
    queries, sent, revoked = observed
    assert outcome['errors'] == []
    assert outcome['counts'] == {'submitted':2, 'outside_current_node':1}
    assert queries[1] == dict(queries[0], work_item_ids=[19,21])
    assert queries[1]['expand']['need_workflow'] is True
    assert [(row['requirement_id'], row['title']) for row in sent] == [('19','导出相册'), ('20','导出图片')]
    assert sent[0]['acceptance_criteria'] == ['保存至相册成功']
    assert not revoked
    assert [(r['item_id'], r['status']) for r in outcome['node_rechecks']] == [
        ('19', 'nodes_recovered'), ('21', 'nodes_recovered')]


@pytest.mark.parametrize('retry, code', [
    ([detail(19, current_nodes=None)], 'project_current_nodes_unavailable'),
    ([detail(19, current_nodes=[{'id':'active'}, {'id':'  '}])], 'project_current_nodes_unavailable'),
    ([detail(19, current_nodes=[{'id':'active'}, {'id':'qa'}])], 'project_lifecycle_nodes_ambiguous'),
    ([detail(19, project_key='wrong')], 'item_scope_mismatch'),
    ([detail(19, work_item_type_key='issue')], 'item_scope_mismatch'),
    ([detail(29)], 'project_detail_missing_or_ambiguous'),
    ([detail(19), detail(19)], 'project_detail_missing_or_ambiguous'),
    ([detail(19, fields=[])], 'acceptance_text_required'),
    (client.ProjectUnavailable('sensitive detail'), 'project_current_nodes_readback_failed'),
    (client.ProjectRejected('sensitive detail'), 'project_current_nodes_readback_rejected'),
    (TimeoutError('sensitive detail'), 'project_current_nodes_readback_failed'),
    (None, 'project_current_nodes_readback_failed'),
])
def test_recheck_failures_are_isolated_and_not_silenced(observed, retry, code):
    outcome = poll.sync(cfg(), post=api(observed, [detail(19, current_nodes=None), detail(20)], retry),
                        excluded_nodes=['qa'])
    assert [e['requirement_id'] for e in observed[1]] == ['20']
    assert len(observed[0]) == 2
    assert outcome['errors'] == [{'item_id':'19', 'code':code}]
    assert outcome['counts'] == {'submitted':1}
    assert 'sensitive detail' not in json.dumps(outcome)


def test_title_scope_checked_again_before_dispatch(observed):
    cfg_dev = cfg(mode='development_design', title_contains='导出')
    outcome = poll.sync(cfg_dev, post=api(observed, [detail(19, current_nodes=None)], [detail(19, name='分享')]))
    assert not outcome['errors'] and outcome['counts'] == {'outside_title_scope':1}
    assert observed[2] == [('P','app','19')]


def test_bad_node_does_not_keep_a_stale_design_or_resume_qa(observed, monkeypatch):
    qa = cfg(mode='qa_build_smoke', build_source='packaging_hook', qa_packages={'android':'app.qa'})
    monkeypatch.setattr(poll, '_resume_qa', lambda *a: pytest.fail('unsafe resume'))
    data = [detail(19, current_nodes=None)]
    outcome = poll.sync(qa, post=api(observed, data, data))
    assert observed[2] == [('P','app','19')]
    assert outcome['errors'] == [{'item_id':'19','code':'project_current_nodes_unavailable'}]
    assert not outcome['counts'] and not observed[1]
    assert outcome['node_rechecks'] == [
        {'mode':'qa_build_smoke','item_id':'19','status':'project_current_nodes_unavailable'}]


def test_no_retry_for_out_of_scope_title_scope_id_or_finished_item(observed):
    data = [detail(19, name='分享', current_nodes=None), detail(20, current_nodes=[]),
            detail(21, project_key='other', current_nodes=None)]
    outcome = poll.sync(cfg(title_contains='导出'), post=api(observed, data, None))
    assert len(observed[0]) == 1 and not observed[1]
    assert outcome == {'counts':{'outside_title_scope':1,'outside_current_node':1},
                       'errors':[{'item_id':'21','code':'item_scope_mismatch'}]}


def test_lifecycle_poller_exits_nonzero_with_partial_results_and_rechecks(tmp_path, monkeypatch, capsys):
    dev = cfg(mode='development_design')
    qa = cfg(mode='qa_build_smoke', current_node_ids=['qa'], build_source='packaging_hook', qa_packages={})
    path = tmp_path / 'config.json'
    path.write_text(json.dumps([dev,qa]))
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', str(path))
    def sync(config, *, excluded_nodes):
        if config['mode'] == 'development_design':
            return {'counts':{'design_completed':1}, 'errors':[]}
        return {'counts':{}, 'errors':[{'item_id':'19','code':'project_current_nodes_unavailable'}],
                'node_rechecks':[{'mode':config['mode'],'item_id':'19','status':'project_current_nodes_unavailable'}]}
    monkeypatch.setattr(poll, 'sync', sync)
    assert poll.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report['counts']['development_design']['design_completed'] == 1
    assert report['errors'][0]['code'] == 'project_current_nodes_unavailable'
    assert report['node_rechecks'][0]['mode'] == 'qa_build_smoke'


def test_healthy_pages_continue_when_first_page_recheck_times_out(observed):
    pages = [19, 20]
    def post(path, body):
        if path.endswith('/search/params'):
            return {'data':[{'id':pages[body['page_num'] - 1]}], 'pagination':{'total':len(pages)}}
        assert path.endswith('/query')
        observed[0].append(body['work_item_ids'])
        if len(observed[0]) == 2:
            raise TimeoutError('private')
        key = body['work_item_ids'][0]
        return {'data':[detail(key, current_nodes=None) if key == 19 else detail(key)]}
    outcome = poll.sync(cfg(), post=post, page_size=1)
    assert observed[0] == [[19], [19], [20]]
    assert [item['requirement_id'] for item in observed[1]] == ['20']
    assert outcome['errors'] == [{'item_id':'19','code':'project_current_nodes_readback_failed'}]


def test_recovered_nodes_cannot_supply_missing_prd(observed, monkeypatch):
    from task_server.services import feishu_development_design as generation
    monkeypatch.setattr(generation, 'create_design', lambda *a: pytest.fail('missing PRD'))
    initial = [detail(19, current_nodes=None, fields=[{'field_key':'ac','field_value':'earlier'}])]
    outcome = poll.sync(cfg(mode='development_design'), post=api(observed, initial, [detail(19, fields=[])]))
    assert outcome['errors'] == [{'item_id':'19','code':'prd_document_required'}]
    assert not outcome['counts'] and observed[2] == [('P','app','19')]


def finished():
    row = detail(19, work_item_status={'state_key':'end', 'is_archived_state':False},
                 workflow_infos={'workflow_nodes':[dict(id='state_'+str(i),status=3,actual_finish_time=123456789)
                                                   for i in range(19)]})
    del row['current_nodes']
    return row


def test_finished_requires_fresh_complete_workflow(observed):
    outcome = poll.sync(cfg(), post=api(observed, [finished(),detail(20)], [finished()]))
    assert outcome['counts'] == {'finished_confirmed':1, 'submitted':1}
    assert outcome['node_rechecks'][0]['status'] == 'finished_confirmed'
    assert not outcome['errors'] and [e['requirement_id'] for e in observed[1]] == ['20']


@pytest.mark.parametrize('field', ['active', 'unfinished', 'duplicate', 'null', 'time', 'empty'])
def test_no_inferred_finish_on_conflicting_fields(observed,field):
    row = finished()
    nodes = row['workflow_infos']['workflow_nodes']
    if field == 'active': row['work_item_status']['state_key']='doing'
    if field == 'unfinished': nodes[0]['status']=2
    if field == 'duplicate': nodes[0]['id']=nodes[-1]['id']
    if field == 'null': row['current_nodes']=None
    if field == 'time': nodes[-1]['actual_finish_time']=False
    if field == 'empty': nodes.clear()
    outcome = poll.sync(cfg(), post=api(observed, [finished()], [row]))
    assert outcome['errors'] and not observed[1]


def test_only_single_sparse_item_with_healthy_neighbors_is_degraded():
    error = dict(item_id='19',code='project_current_nodes_unavailable')
    assert poll._poll_state(dict(errors=[error,error],counts={'submitted':1})) == 'partial'
    for errors,counts in [([error],{}),([error,dict(error,item_id='22')],{'submitted':1}),
                          ([dict(error,code='project_current_nodes_readback_failed')],{'submitted':1})]:
        assert poll._poll_state(dict(errors=errors,counts=counts)) == 'failed'


def test_actual_feishu_timestamp_format_and_monitor_redaction(tmp_path,monkeypatch):
    from task_server.services import server_log_monitor_status as monitor
    row = finished()
    for node in row['workflow_infos']['workflow_nodes']:
        node['actual_finish_time']='2026-08-24T06:31:19.716Z'
    assert poll._confirmed_end(row)
    node['actual_finish_time']='2026-99-00T06:31:19.716Z'
    assert not poll._confirmed_end(row)
    monkeypatch.setattr(poll.requirement_intake.requirement_design,'_root',lambda:tmp_path)
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG','/etc/mobile-lifecycle.json')
    result = dict(errors=[],node_rechecks=[dict(item_id='11111111',status='finished_confirmed')]*2)
    poll._publish(result,'ok')
    rows = list(monitor._polls(int(poll.time.time())+901))
    assert rows[0]['stale'] and rows[0]['finished']==1 and '11111111' not in json.dumps(rows)
    poll._publish(dict(errors=[dict(item_id='123')]),'partial')
    assert list(monitor._polls(int(poll.time.time())))[0]['unresolved']==1


@pytest.mark.parametrize("timestamp,valid", [
    ("2026-09-23T06:48:27.42Z", True), ("2026-11-20T06:10:18.52Z", True),
    ("2026-11-24T13:06:54.15Z", True), ("2026-11-24T13:06:54.1Z", True),
    ("2026-11-24T13:06:54Z", True), ("2026-11-24T13:06:54.123456Z", True),
    ("2026-11-24Z", False), ("2026-11-24T13:06:54.Z", False),
    ("2026-11-24T13:06:54.1234567Z", False), ("2026-11-24T13:06:54.15", False),
])
def test_complete_utc_only_across_python_versions(timestamp, valid):
    row = finished()
    row["workflow_infos"]["workflow_nodes"][3]["actual_finish_time"] = timestamp
    assert poll._confirmed_end(row) is valid
