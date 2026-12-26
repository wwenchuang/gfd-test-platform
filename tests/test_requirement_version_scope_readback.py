"""Real HTTP handlers and a command archive. Stub only the Feishu transport."""
import json
import time
from types import SimpleNamespace

import pytest

from task_server import requirement_design_http as http
from task_server.services import requirement_command_jobs as jobs


@pytest.fixture
def check(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    key = 'a' * 64
    profile = dict(user_id='u', status='active', is_superuser=True)
    actor = dict(kind='user', user_id='u', username='qa')
    monkeypatch.setattr(http, 'current_actor', lambda: actor)
    monkeypatch.setattr(jobs.designs.identity, 'get_access_profile', lambda _: profile)
    original = dict(selection=dict(planning_version_id='52', version_case_design=True),
                    status='version_design_scope_changed', title='Private history')
    config = dict(project_key='project', user_id='u', username='qa', work_item_type_key='story',
                  mode='development_design', app_id='app', acceptance_field='wiki', search_group={'search_params':[{}]})
    configs = [config]
    path = tmp_path / 'config.json'
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', str(path))

    def save(intent='design_cases'):
        with jobs.designs._db() as db:
            jobs._schema(db)
            db.execute('INSERT OR REPLACE INTO requirement_commands VALUES(?,?,?,?,?,?,?)',
                       (key, 'u', json.dumps(['project', 'app']), '71', intent, json.dumps(original), 4321))
    save()
    design = dict(name='测试用例设计', id='design', actual_finish_time=10, owners=['user-secret'])
    review = dict(name='测试用例评审', id='review', owners=['user-secret'])
    item = dict(id=71, name='Private title', project_key='project', work_item_type_key='story',
                current_nodes=[dict(id='review', owners=['other-secret'])],
                fields=[dict(field_key='planning_version', field_value=[52])],
                workflow_infos=dict(workflow_nodes=[design, review]))
    queries = []

    def read(endpoint, params, *, headers):
        queries.append(endpoint)
        assert endpoint == '/open_api/project/work_item/story/query'
        assert params['work_item_ids'] == [71] and 'work_item_status' in params['fields'] and set(params['fields']) - {'work_item_status'} in ({'planning_version', 'current_nodes'}, {'planning_version', 'current_nodes', 'links'})
        assert params['expand']['need_workflow'] is True
        return {'data': [item]}

    def forbidden(*args, **kwargs):
        pytest.fail('no queue, material generation, sync or writeback permitted')
    monkeypatch.setattr(jobs.project, 'project_headers', lambda: {'X-USER-KEY':'user-secret'})
    monkeypatch.setattr(jobs.project, 'project_post', read)
    for name in ['project_put_item', 'project_put_node']:
        monkeypatch.setattr(jobs.project, name, forbidden)
    for name in ['enqueue', '_sync_and_writeback', '_finish_node', 'queue_material_refresh']:
        monkeypatch.setattr(jobs, name, forbidden)
    routes = {}
    http.register_routes(lambda path: lambda fn: routes.setdefault(path, fn), lambda _: lambda fn: fn)

    def call(**query):
        path.write_text(json.dumps(configs))
        result = []
        handler = SimpleNamespace(_json=lambda data, code: result.append((code, data)))
        route = http.BASE + '/command/feishu-status'
        assert route in routes
        routes[route](handler, {'id':key, **query})
        code, payload = result[0]
        assert 'secret' not in json.dumps(payload) and 'Private' not in json.dumps(payload)
        return code, payload
    return SimpleNamespace(call=call, key=key, tmp_path=tmp_path, queries=queries, item=item, review=review,
                           actor=actor, profile=profile, save=save, config=config, configs=configs, original=original)


def test_readback_keeps_original_receipt_and_compares_current_assignments(check):
    database = check.tmp_path / 'requirement-design.sqlite3'
    before = database.read_bytes()
    code, result = check.call()
    assert code == 200
    assert result.pop('sync_receipt') == dict(checked_at=pytest.approx(time.time(), abs=3),
                                               finished=10, active=['测试用例评审'], link='unverified')
    assert result.pop('story_link') is None
    assert result.pop('smoke') == result.pop('qa') == dict(status='not_configured')
    assert result == dict(ok=True, id=check.key, status='checked', expected_version='52', current_version='52',
                          story='71', current_versions=['52'], recovery=dict(available=False),
                          version_issue=None, design=dict(status='completed', owner='assigned'),
                          review=dict(status='active', owner='other'))
    check.item['current_nodes'][0].pop('owners')
    check.item['fields'][0]['field_value'] = [53]
    data = check.call()[1]
    assert data['version_issue'] == 'planning_version_mismatch' and data['current_version'] == '53'
    assert data['review'] == dict(status='active', owner='unverified')
    assert len(check.queries) == 2 and database.read_bytes() == before


@pytest.mark.parametrize('problem,expected', [('missing', 'not_configured'), ('duplicate', 'unverified'),
    ('missing_id', 'unverified'), ('missing_workflow', 'unverified'), ('empty_workflow', 'unverified'),
    ('inactive', 'waiting'), ('completed', 'completed'), ('malformed', 'unverified')])
def test_readback_distinguishes_unknown_review_from_absent(check, problem, expected):
    check.item['current_nodes'] = []
    nodes = check.item['workflow_infos']['workflow_nodes']
    if problem == 'missing':
        nodes.pop()
    if problem == 'duplicate':
        nodes.append(dict(check.review, id='other'))
    if problem == 'missing_id':
        check.review.pop('id')
    if problem == 'missing_workflow':
        check.item.pop('workflow_infos')
    if problem == 'empty_workflow':
        nodes.clear()
    if problem == 'completed':
        check.review['actual_finish_time'] = 123
    if problem == 'malformed':
        check.review['actual_finish_time'] = 'bad'
    assert check.call()[1]['review']['status'] == expected


@pytest.mark.parametrize('problem,code', [('actor',403), ('access',403), ('owner',404), ('intent',404),
    ('extra',400), ('bad_id',400), ('app',200), ('project',200), ('user',200), ('username',200),
    ('duplicate',200)])
def test_readback_joins_only_one_owned_design_task_and_its_config(check, problem, code):
    params = {}
    if problem == 'actor':
        check.actor['kind'] = 'runner'
    if problem == 'access':
        check.profile['is_superuser'] = False
    if problem == 'owner':
        check.actor['user_id'] = check.profile['user_id'] = 'other'
    if problem == 'intent':
        check.save('run_tests')
    if problem == 'extra':
        params['story'] = 42
    if problem == 'bad_id':
        params['id'] = 'g' * 64
    if problem in ['app', 'user', 'project', 'username']:
        check.config[dict(app='app_id',user='user_id',project='project_key',username='username')[problem]] = 'other'
    if problem == 'duplicate':
        check.configs.append(check.config)
    status, data = check.call(**params)
    assert status == code and not check.queries
    if code == 200:
        assert data['reason'] == 'design_scope_unverified'


def test_unreadable_story_never_falls_back_to_historical_success(check, monkeypatch):
    check.item['id'] = 78
    assert check.call()[1]['reason'] == 'design_story_unverified'
    def rejected():
        raise jobs.project.ProjectRejected('secret')
    monkeypatch.setattr(jobs.project, 'project_headers', rejected)
    assert check.call()[1]['reason'] == 'design_story_unverified'


def test_missing_or_ambiguous_version_never_borrows_live_or_historic_version(check):
    check.original.pop('selection')
    check.save()
    assert check.call()[1]['version_issue'] == 'planning_version_unverified'
    check.item['fields'][0]['field_value'] = [52, 53]
    assert check.call()[1]['version_issue'] == 'planning_version_ambiguous'


@pytest.mark.parametrize('mode', ['replaced', 'duplicate', 'unreadable', 'removed'])
def test_ever_bound_review_must_not_be_labelled_as_new_same_name_or_absent(check, monkeypatch, mode):
    from task_server.services import requirement_version_case_design as flow

    check.item['current_nodes'] = []
    check.original['review_node_id'] = 'review'
    check.save()
    nodes = check.item['workflow_infos']['workflow_nodes']
    if mode == 'replaced':
        check.review['id'] = 'new-review'
    elif mode == 'duplicate':
        nodes.append(dict(check.review, id='another'))
    elif mode == 'unreadable':
        check.review.pop('id')
    else:
        nodes.pop()
    live = check.call()[1]
    assert live['review']['status'] == 'unverified'
    assert live['design']['status'] == 'completed'
    # An ordinary material refresh also describes the node. Don't convert a
    # duplicate/removed/replaced review to an exemption when no draft is made.
    def blocked_document(*args):
        raise ValueError('prd_document_out_of_scope')
    monkeypatch.setattr(flow.materials, 'document_material', blocked_document)
    monkeypatch.setattr(jobs, '_story', lambda *args: check.item)
    row = dict(story='71', result=json.dumps(check.original))
    outcome = flow.refresh_materials(row, check.config, {}, 'draft')
    assert outcome['status'] == 'blocked' and outcome['review_node'] == 'unverified'


def test_readback_uses_only_exact_user_project_and_app_among_mixed_configurations(check):
    check.configs[:0] = [dict(check.config, user_id='another', username='someone'),
                         dict(check.config, app_id='unrelated'), dict(check.config, project_key='unrelated')]
    assert check.call()[1]['status'] == 'checked'
    assert len(check.queries) == 1


@pytest.mark.parametrize('change', ['none','foreign','version','duplicate','linked','reviewed','no_policy'])
def test_design_recovery_requires_exact_live_assignment_and_no_sync(check, monkeypatch, change):
    policy=check.tmp_path/'policy.json'
    policy.write_text(json.dumps({'project':{'71':{'case_link_fields':['links']}}}))
    monkeypatch.setenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY',str(policy))
    if change=='no_policy':
        policy.unlink()
    check.original.update(full_lifecycle=True,review_requested=True)
    if change=='reviewed':
        check.original['review_node']='completed'
    check.save()
    with jobs.designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=? WHERE id=?',(jobs.TERMINAL_DUE,check.key))
    node=check.item['workflow_infos']['workflow_nodes'][0]
    node.pop('actual_finish_time')
    if change=='foreign':
        node['owners']=['someone-else']
    check.item['current_nodes']=[node]
    check.item['fields'][0]['field_value']={'duplicate':[52,52],'version':[53]}.get(change,[53,52])
    if change=='linked':
        check.item['fields'].append(dict(field_key='links',field_value='https://unverified'))
    data=check.call()[1]
    assert data['story']=='71'
    assert data['recovery']['available']==(change=='none')
    if change=='none':
        assert data['recovery']==dict(available=True,planning_version_ids=['52','53'],
                                     design_node_id='design',prior_full_lifecycle=True)


def test_card_reports_design_only_without_exposing_internal_pin():
    from task_server.services.my_test_versions import summarize_command
    assert summarize_command(dict(design_only_recovery=True,design_pin=['secret'])) == {'design_only_recovery':True}


@pytest.mark.parametrize('kind', ['match', 'different', 'empty', 'inconsistent', 'unverified'])
def test_live_design_receipt_compares_real_link_and_shows_parallel_nodes(check, monkeypatch, kind):
    policy = check.tmp_path / 'rules.json'
    policy.write_text(json.dumps({'project': {'71': {'case_link_fields': ['links']}}}))
    monkeypatch.setenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY', str(policy))
    url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
    check.original.update(status='completed', design_node='completed', agiletc_url=url)
    check.save()
    check.item.update(simple_name='demo', work_item_status={'updated_at':1796607499131, 'history':['private']})
    nodes = check.item['workflow_infos']['workflow_nodes']
    nodes[0].update(actual_finish_time='2026-12-26T09:15:31.373Z', schedules=[
        dict(owners=['private'], points=0.5, estimate_start_date=1798214400000, estimate_end_date=1798300799999)])
    nodes.append(dict(id='dev',name='开发'))
    check.item['current_nodes'].append(dict(id='dev'))
    if kind != 'unverified':
        value = '' if kind == 'empty' else url.replace('/51/','/52/') if kind == 'different' else url
        check.item['fields'].append(dict(field_key='links',field_value=value))
    if kind == 'inconsistent':
        nodes[0]['fields'] = [dict(field_key='links', field_type_key='link', field_value='')]
    data = check.call()[1]
    live = data['sync_receipt']
    assert live['link'] == kind and live['points'] == 0.5
    assert live['active'] == ['测试用例评审','开发'] and 'private' not in json.dumps(data)
    assert live['state_updated'] == 1796607499131 and live['finished'].endswith('Z')
    nodes[0]['owners'] = ['different']
    assert 'sync_receipt' not in check.call()[1]


def test_command_projection_binds_story_from_row_not_client_or_stored_payload(check):
    from task_server.services.requirement_api_workbench import command_view
    check.original.update(design_story_id='999')
    check.save()
    assert command_view('u', 'qa', check.key)['design_story_id'] == '71'
    assert jobs.read('u', check.key) == dict(check.original, id=check.key)
    with pytest.raises(jobs.designs.Missing):
        command_view('other', 'qa', check.key)
