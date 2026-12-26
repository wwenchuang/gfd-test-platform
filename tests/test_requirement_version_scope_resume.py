"""A stale full-flow command may only be resumed explicitly as a new design on the same row."""
import json
from types import SimpleNamespace

import pytest

from task_server import requirement_design_http as http
from task_server.services import requirement_command_jobs as jobs
from task_server.services import requirement_version_case_design as flow


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    profile = dict(user_id='u', username='qa', display_name='tester', status='active', is_superuser=True)
    actor = dict(kind='user', user_id='u', username='qa')
    monkeypatch.setattr(http, 'current_actor', lambda: actor)
    monkeypatch.setattr(jobs.designs.identity, 'get_access_profile', lambda _: profile)
    cfg = dict(project_key='project', user_id='u', username='qa', work_item_type_key='story',
               mode='development_design', app_id='app', acceptance_field='wiki', search_group={'search_params':[{}]})
    policy = {'project': {'_version_case_sync': {'52': dict(app_id='app', case_link_fields=['case_link'],
                                                           agiletc=dict(product_line_id=1))}}}
    for name, data in [('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', cfg), ('MIDSCENE_REQUIREMENT_COMMAND_POLICY', policy)]:
        path = tmp_path / name
        path.write_text(json.dumps(data))
        monkeypatch.setenv(name, str(path))
    plan = dict(project='project', app_id='app', requirement_id='71', intent='design_cases',
                status='prepare_cases', title='Original', selection=dict(planning_version_id='52', version_case_design=True))
    original = jobs.enqueue('u', plan, full_lifecycle=True)
    key = original.pop('id')
    original.update(status='version_design_scope_changed', reason='planning_version_ambiguous',
                    prd_only_revision='old', prd_sync_approved_revision='stale', review_node_id='review',
                    design=dict(source_id='old'), case_count=4, coverage_review={'old':'accepted'})

    def persist(due=jobs.TERMINAL_DUE, **updates):
        with jobs.designs._db() as db:
            db.execute('UPDATE requirement_commands SET result=?,due=? WHERE id=?',
                       (json.dumps(dict(original, **updates)), due, key))

    def rows():
        with jobs.designs._db() as db:
            return [dict(row) for row in db.execute('SELECT * FROM requirement_commands')]

    persist()
    design = dict(name='测试用例设计', id='design', owners=['tester'])
    review = dict(name='测试用例评审', id='review', owners=['tester'])
    item = dict(id=71, name='Current', project_key='project', work_item_type_key='story',
                current_nodes=[design.copy()], fields=[dict(field_key='planning_version', field_value=[53, 52]),
                                                      dict(field_key='case_link', field_value=None)],
                workflow_infos=dict(workflow_nodes=[design, review]))

    def read(endpoint, params, *, headers):
        assert endpoint == '/open_api/project/work_item/story/query' and params['work_item_ids'] == [71]
        return {'data': [item]}

    def forbid(*args, **kwargs):
        pytest.fail('unexpected writeback, review or execution')

    monkeypatch.setattr(jobs.project, 'project_headers', lambda: {'X-USER-KEY': 'tester'})
    monkeypatch.setattr(jobs.project, 'project_post', read)
    for name in ('_finish_node', '_sync_and_writeback', '_advance_lifecycle'):
        monkeypatch.setattr(jobs, name, forbid)
    posts = {}
    http.register_routes(lambda _: lambda fn: fn, lambda path: lambda fn: posts.setdefault(path, fn))

    def post(**params):
        body = dict(id=key, version='52', versions=['53','52'], node='design')
        body.update(params)
        result = []
        handler = SimpleNamespace(_body=lambda: body, _json=lambda data, code: result.append((code, data)))
        url = http.BASE + '/command/resume-design-only'
        assert url in posts
        posts[url](handler, {})
        return result[0]

    return SimpleNamespace(post=post, persist=persist, rows=rows, plan=plan, item=item, profile=profile,
                           actor=actor, key=key, original=original)


def test_explicit_recovery_archives_exact_original_and_queues_only_design_once(recovery):
    code, result = recovery.post()
    assert code == 200 and result['status'] == 'queued' and result['design_only_recovery'] is True
    assert result['id'] == recovery.key
    row, = recovery.rows()
    assert row['due'] == 0 and row['id'] == recovery.key
    active = json.loads(row['result'])
    assert active['selection'] == recovery.plan['selection']
    from task_server.services.requirement_coverage import DESIGN_SYNC_POLICY
    assert active['design_sync_policy'] == recovery.original['design_sync_policy'] == DESIGN_SYNC_POLICY
    allowed = {'status', 'title', 'selection', 'updated_at', 'design_sync_policy'}
    assert not (set(recovery.original) - allowed) & active.keys()
    assert recovery.post()[0] == 400
    assert recovery.rows() == [row]
    with jobs.designs._db() as db:
        backup, = db.execute('SELECT * FROM requirement_design_recoveries WHERE command_id=?', (recovery.key,))
        assert json.loads(backup['result']) == recovery.original and backup['owner'] == 'u'
    with pytest.raises(ValueError):
        jobs.enqueue('u', recovery.plan, full_lifecycle=True)
    assert jobs.enqueue('u', recovery.plan)['design_only_recovery']
    assert recovery.rows() == [row]


@pytest.mark.parametrize('change', [
    dict(status='completed'), dict(status='queued'), dict(due=0), dict(due=123),
    dict(agiletc_url='saved'), dict(design_node='completed'), dict(review_node='completed'),
    dict(prd_only_completed='old'), dict(lifecycle_execution={'status':'queued'}),
    dict(selection={'planning_version_id':'53','version_case_design':True}),
    dict(selection={'planning_version_id':'52','version_case_design':1}),
])
def test_recovery_requires_unused_terminal_version_command(recovery, change):
    recovery.persist(**change)
    before = recovery.rows()
    assert recovery.post()[0] == 400
    assert before == recovery.rows()


@pytest.mark.parametrize('body', [
    dict(version='53'), dict(version=52), dict(versions=['52']), dict(versions=[52,53]),
    dict(versions=['53','52','52']), dict(versions=['52','53','54']), dict(versions='52'),
    dict(node='review'), dict(node=None), dict(id=[]), dict(full_lifecycle=True), dict(review_requested=True),
])
def test_incomplete_or_tampered_confirmation_does_not_queue(recovery, body):
    before = recovery.rows()
    assert recovery.post(**body)[0] == 400
    assert before == recovery.rows()


@pytest.mark.parametrize('change', [
    'another_actor', 'permission', 'runner', 'different_project', 'different_story', 'moved',
    'renamed_node', 'other_owner', 'finished', 'inactive', 'case_link', 'extra_version',
])
def test_post_rechecks_feishu_and_actor_before_writing(recovery, change):
    item = recovery.item
    if change == 'another_actor':
        recovery.actor['user_id'] = recovery.profile['user_id'] = 'other'
    elif change == 'permission':
        recovery.profile['is_superuser'] = False
    elif change == 'runner':
        recovery.actor['kind'] = 'runner'
    elif change == 'different_project':
        item['project_key'] = 'other'
    elif change == 'different_story':
        item['id'] = 72
    elif change == 'moved':
        item['fields'][0]['field_value'] = [53]
    elif change == 'renamed_node':
        item['workflow_infos']['workflow_nodes'][0]['id'] = item['current_nodes'][0]['id'] = 'new'
    elif change == 'other_owner':
        item['current_nodes'][0]['owners'] = ['another']
    elif change == 'finished':
        item['workflow_infos']['workflow_nodes'][0]['actual_finish_time'] = 432
    elif change == 'inactive':
        item['current_nodes'] = []
    elif change == 'case_link':
        item['fields'][1]['field_value'] = {'link': 'http://qa-agiletc.gongfudou.com/caseManager/1/777/undefined/0'}
    elif change == 'extra_version':
        item['fields'][0]['field_value'].append(54)
    before = recovery.rows()
    assert recovery.post()[0] == {'another_actor':404, 'permission':403, 'runner':403}.get(change, 400)
    assert before == recovery.rows()


def test_concurrent_change_during_remote_read_is_preserved(recovery, monkeypatch):
    read = flow.read_feishu_status

    def changed(*args):
        checked = read(*args)
        recovery.persist(agiletc_url='synced')
        return checked

    monkeypatch.setattr(flow, 'read_feishu_status', changed)
    assert recovery.post()[0] == 400
    assert jobs.read('u', recovery.key)['agiletc_url'] == 'synced'


def test_worker_keeps_pin_through_later_prd_confirmation_and_cannot_review(recovery, monkeypatch):
    assert recovery.post()[0] == 200
    calls = []

    def advance(row, cfg, policy, *, design_pin):
        assert design_pin == ('71','52','design',('52','53'))
        receipt = json.loads(row['result'])
        assert not any(receipt.get(k) for k in ['review_requested','full_lifecycle','joint_required'])
        calls.append(row['id'])
        if len(calls) == 1:
            return dict(status='prd_only_design_ready', prd_sync_confirmation_revision='c'*64)
        return dict(status='completed', design_node='completed')

    monkeypatch.setattr(flow, 'advance', advance)
    jobs.tick()
    with pytest.raises(ValueError):
        jobs.confirm_prd_sync('u', recovery.key, 'c'*64, finish_review=True)
    jobs.confirm_prd_sync('u', recovery.key, 'c'*64)
    jobs.tick()
    jobs.tick()
    assert calls == [recovery.key, recovery.key]
    assert recovery.rows()[0]['due'] == jobs.TERMINAL_DUE


@pytest.mark.parametrize('mode', ['versions','node','owner','inactive','case_link'])
def test_worker_rechecks_associations_before_generation(recovery, monkeypatch, mode):
    assert recovery.post()[0] == 200
    item = recovery.item
    if mode == 'versions':
        item['fields'][0]['field_value'] = [52]
    if mode == 'node':
        item['workflow_infos']['workflow_nodes'][0]['id'] = item['current_nodes'][0]['id'] = 'new'
    if mode == 'owner':
        item['current_nodes'][0]['owners'] = ['another']
    if mode == 'inactive':
        item['current_nodes'] = []
    if mode == 'case_link':
        item['fields'][1]['field_value'] = 'http://qa-agiletc.gongfudou.com/caseManager/1/777/undefined/0'
    monkeypatch.setattr(flow.materials, 'document_material', lambda *args: pytest.fail('outdated scope'))
    jobs.tick()
    receipt = jobs.read('u', recovery.key)
    assert receipt['status'] == ('draft_writeback_conflict' if mode == 'case_link' else 'version_design_scope_changed')
    assert recovery.rows()[0]['due'] == jobs.TERMINAL_DUE


def test_two_confirmations_during_live_query_cannot_duplicate_archive(recovery, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    barrier = Barrier(2)
    read = flow.read_feishu_status

    def parallel(*args):
        checked = read(*args)
        barrier.wait(timeout=5)
        return checked

    monkeypatch.setattr(flow, 'read_feishu_status', parallel)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: recovery.post()[0], range(2))) == [200, 400]
    assert len(recovery.rows()) == 1
    with jobs.designs._db() as db:
        assert db.execute('SELECT count(*) FROM requirement_design_recoveries').fetchone()[0] == 1


def test_other_active_version_task_for_the_same_story_prevents_recovery(recovery):
    jobs.enqueue('u', dict(recovery.plan, selection=dict(planning_version_id='53', version_case_design=True)))
    before = recovery.rows()
    assert recovery.post()[0] == 400
    assert recovery.rows() == before


def test_revoked_permissions_during_remote_check_disallow_recovery(recovery, monkeypatch):
    read = flow.read_feishu_status

    def revoked(*args):
        checked = read(*args)
        recovery.profile['is_superuser'] = False
        return checked

    monkeypatch.setattr(flow, 'read_feishu_status', revoked)
    before = recovery.rows()
    assert recovery.post()[0] == 403
    assert recovery.rows() == before


@pytest.mark.parametrize("saved", [None, "unrecognized", {"threshold": 0}])
def test_design_recovery_cannot_upgrade_unpinned_or_invalid_policy(recovery, saved):
    if saved is None:
        recovery.original.pop("design_sync_policy")
    else:
        recovery.original["design_sync_policy"] = saved
    recovery.persist()
    assert recovery.post()[0] == 200
    restored = json.loads(recovery.rows()[0]["result"])
    assert "design_sync_policy" not in restored
    assert "prd_sync_approved_revision" not in restored
    assert "review_requested" not in restored


def test_read_only_submitted_link_from_design_projection_no_other_nodes(recovery):
    recovery.persist(status='draft_writeback_conflict', delivery_checkpoint={'phase':'submitted','case_id':51},
                     full_lifecycle=False, review_requested=False)
    item = recovery.item
    item['fields'] = [dict(field_key='planning_version', field_value=[52])]
    node = item['workflow_infos']['workflow_nodes'][0]
    node['fields'] = [dict(field_key='case_link', field_type_key='link', field_value='')]
    item['workflow_infos']['workflow_nodes'] = [node, dict(name='QA测试环境验证', id='qa', owners=['tester'])]
    before = recovery.rows()
    status = flow.read_feishu_status('u','qa',recovery.key)
    assert status['link_state'] == 'empty' and not status['recovery']['available']
    assert status['smoke']['status'] == 'not_configured' and status['qa']['status'] == 'waiting'
    node['fields'][0]['field_value'] = 'private-existing-link'
    status = flow.read_feishu_status('u','qa',recovery.key)
    assert status['link_state'] == 'populated' and 'private-existing-link' not in str(status)
    node['fields'].clear()
    assert flow.read_feishu_status('u','qa',recovery.key)['link_state'] == 'unverified'
    assert before == recovery.rows()
