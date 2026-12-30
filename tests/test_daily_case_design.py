import json
from types import SimpleNamespace

import pytest

from task_server.services import daily_case_design as daily
from task_server.services import requirement_command_jobs as jobs

CFG = dict(project_key='p', app_id='mobile', user_id='u', work_item_type_key='story',
           mode='development_design', prd_field='doc', figma_field='ui', username='test')
POLICY = {'p': {'42': {'case_link_fields': ['cases']}}}
HEADERS = {'X-USER-KEY': 'owner'}


@pytest.fixture
def story(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    node = dict(name='测试用例设计', id='node', owners=['owner'])
    row = dict(id=42, name='示例需求', project_key='p', work_item_type_key='story', current_nodes=[node],
               workflow_infos={'workflow_nodes': [node]},
               fields=[dict(field_key='planning_version', field_value=[88]),
                       dict(field_key='doc', field_value='https://example.invalid/wiki/demo'),
                       dict(field_key='cases', field_value='')])
    monkeypatch.setattr(daily.versions, '_search', lambda *a, **kw: [row, row])
    monkeypatch.setattr(jobs, '_story', lambda *a: row)
    monkeypatch.setattr(daily.materials, 'document_material', lambda *a: SimpleNamespace(clauses=['正文']))
    monkeypatch.setattr(daily.materials, 'discover_figma', lambda *a, **kw: SimpleNamespace(links=['frame'], unavailable=[]))
    return row


def check(commit=False):
    return [r['reason'] for r in daily.scan(CFG, POLICY, HEADERS, commit=commit)['items']]


def test_daily_draft_only_once_and_recheck(story, monkeypatch, tmp_path):
    assert check() == ['ready']
    assert not list(tmp_path.iterdir())
    assert check(True) == ['queued']
    assert check(True) == ['existing']
    with jobs.designs._db() as db:
        row, = db.execute('select * from requirement_commands')
        draft = json.loads(row['result'])
        assert draft['manual_design_approval'] and draft['review_requested'] is False
        assert not draft.get('joint_required') and not draft.get('full_lifecycle')
        assert draft['selection'] == dict(planning_version_id='88', version_case_design=True)
        monkeypatch.setattr(jobs.project, 'project_headers', lambda: HEADERS)
        story['current_nodes'] = []
        assert daily.design.advance(row, CFG, POLICY['p']['42'])['status'] == 'version_design_scope_changed'


@pytest.mark.parametrize('issue', ['unassigned', 'inactive', 'changed', 'historical', 'version', 'prd', 'figma', 'ambiguous', 'prd_access'])
def test_do_not_enqueue(story, issue, monkeypatch, tmp_path):
    if issue == 'unassigned':
        story['current_nodes'][0]['owners'] = ['another']
    if issue == 'inactive':
        story['current_nodes'] = []
    if issue == 'changed':
        story['current_nodes'][0]['actual_finish_time'] = '2026-12-22T14:04:06Z'
    if issue == 'version':
        story['fields'][0]['field_value'].append(89)
    if issue == 'historical':
        story['fields'][-1]['field_value'] = 'https://example.invalid/linked'
    if issue == 'prd':
        story['fields'].pop(1)
    if issue == 'prd_access':
        def denied(*args):
            raise ValueError('prd_document_out_of_scope')
        monkeypatch.setattr(daily.materials, 'document_material', denied)
    if issue in ('figma', 'ambiguous'):
        monkeypatch.setattr(daily.materials, 'discover_figma',
            lambda *a, **k: SimpleNamespace(links=[], candidates=issue == 'ambiguous'))
    assert check(True) == ([] if issue in ('inactive','unassigned') else [issue])
    assert not list(tmp_path.iterdir())


def test_personal_receipt(story):
    result = daily.scan(CFG, POLICY, HEADERS)
    daily.store(CFG, result)
    with jobs.designs._db() as db:
        scope = {'p':['mobile']}
        assert daily.notices(db, 'u', scope)[0]['items'] == result['items']
        assert daily.notices(db, 'other', scope) == []
        assert daily.notices(db, 'u', {'p':['other']}) == []


def test_no_duplicate_with_manual_command(story):
    jobs.enqueue('u', dict(project='p', app_id='mobile', requirement_id=42, intent='design_cases',
                           title=story['name'],status='prepare_cases'))
    assert check(True) == ['existing']


def test_daily_review_pinned_without_execution(story):
    story['workflow_infos']['workflow_nodes'].append(dict(name='测试用例评审', id='review', owners=['owner']))
    assert check(True) == ['queued']
    with jobs.designs._db() as db:
        row, = db.execute('select * from requirement_commands')
        draft = json.loads(row['result'])
        assert draft['daily_audited_delivery'] and draft['review_requested']
        assert draft['review_node_id'] == 'review'
        assert not draft.get('full_lifecycle') and not draft.get('joint_required')


def test_assigned_prd_only_valid_for_current_story_during_read(story, monkeypatch):
    docs = daily.docs
    monkeypatch.setenv('MIDSCENE_DAILY_ASSIGNED_PRD', '1')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_IDENTITY', 'user')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_HOST', 'org.feishu.cn')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS', '')
    link = 'https://org.feishu.cn/wiki/exact123'
    story['fields'][1]['field_value'] = link

    def read(cfg, item, policy):
        assert docs.wiki_reference(link) == ('user','wiki','exact123')
        with pytest.raises(ValueError, match='out_of_scope'):
            docs.wiki_reference(link + 'extra')
        with pytest.raises(ValueError, match='host_mismatch'):
            docs.wiki_reference(link.replace('org.', 'bad.'))
        return docs.DocumentMaterial(['已读'])

    monkeypatch.setattr(daily.materials, 'document_material', read)
    assert check(True) == ['queued']
    with pytest.raises(ValueError, match='out_of_scope'):
        docs.wiki_reference(link)
    with jobs.designs._db() as db:
        row, = db.execute('select * from requirement_commands')
        assert link not in row['result']
        assert json.loads(row['result'])['daily_prd'] == docs.document_digest(link)
    story['fields'][1]['field_value'] = link + 'other'
    monkeypatch.setattr(jobs.project,'project_headers', lambda: HEADERS)
    assert daily.design.advance(row, CFG, POLICY['p']['42'])['status'] == 'design_inputs_changed'


def test_assigned_scope_does_not_leak_after_exception(story, monkeypatch):
    docs = daily.docs
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_IDENTITY', 'user')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_HOST', 'org.feishu.cn')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS', '')
    link = 'https://org.feishu.cn/docx/test'
    with pytest.raises(RuntimeError):
        with docs.assigned_document(docs.document_digest(link)):
            assert docs.wiki_reference(link)
            raise RuntimeError()
    with pytest.raises(ValueError, match='out_of_scope'):
        docs.wiki_reference(link)


def test_waiting_tasks_local_even_without_feishu(story):
    assert check(True) == ['queued']
    task, = jobs.waiting_commands('u')['tasks']
    assert task['story'] == '42'
    assert jobs.waiting_commands('other')['tasks'] == []
    key = task['id']
    jobs.set_paused('u',key,True,jobs.read('u',key,include_story=True)['pause_control']['revision'])
    assert jobs.waiting_commands('u')['tasks'][0]['status'] == 'command_paused'
    assert check(True) == ['existing']


def test_manual_check_merges_timer_and_http_and_recovers_on_exit(story, monkeypatch):
    import sys
    import threading
    from task_server.services.ui_execution_contract import AccessDenied
    monkeypatch.setattr(daily, '_settings', lambda: ([CFG], POLICY))
    monkeypatch.setattr(jobs.designs, 'authorized', lambda *args: True)
    monkeypatch.setattr(sys, 'argv', ['daily_case_design', '--enqueue'])
    with pytest.raises(AccessDenied):
        daily.manual_check('another', 'test', start=True)
    assert daily.manual_check('u', 'test')['status'] == 'idle'
    started, proceed = threading.Event(), threading.Event()
    calls = []

    def run(scopes, policies, **kw):
        calls.append(kw['manual'])
        kw['progress']('42')
        started.set()
        assert proceed.wait(5)
        daily.store(CFG, daily.scan(CFG, POLICY, HEADERS, commit=kw['commit']))
        return 0

    monkeypatch.setattr(daily, '_execute', run)
    assert not daily.manual_check('u', 'test', start=True)['joined']
    assert started.wait(3)
    worker = next(t for t in threading.enumerate() if t.name == 'manual-design-check')
    try:
        status = daily.manual_check('u', 'test')
        assert status['status'] == 'running' and status['story'] == '42'
        assert daily.manual_check('u', 'test', start=True)['joined']
        assert daily.main() == 0
    finally:
        proceed.set()
        worker.join(4)
    assert calls == [True]
    status = daily.manual_check('u', 'test')
    assert status['status'] == 'completed'
    assert status['daily_design'][0]['items'][0]['reason'] == 'queued'
    assert daily.main() == 0
    assert calls == [True, False]
    assert daily.manual_check('u', 'test')['daily_design'][0]['items'][0]['reason'] == 'existing'
    daily._save(daily._path('u'), dict(status='running'))
    assert daily.manual_check('u', 'test')['status'] == 'interrupted'


def test_manual_trigger_forbids_supplied_scope(monkeypatch):
    from task_server import requirement_design_http as http
    calls, routes = [], {}
    def register(path):
        return lambda fn: routes.setdefault(path, fn)
    http.register_routes(lambda path: lambda fn: fn, register)
    monkeypatch.setattr(http, '_actor', lambda handler: ('u', 'test'))
    monkeypatch.setattr(daily, 'manual_check', lambda *a, **kw: calls.append((a, kw)) or {'status':'running'})
    output = []
    for payload in ({'owner':'someone'}, {'url':'https://example.invalid'}, {'force':True}, {}):
        handler = SimpleNamespace(_body=lambda: payload, _json=lambda obj, code: output.append(code))
        routes[http.BASE+'/daily-check'](handler, {})
    assert output == [400,400,400,202]
    assert calls == [(('u','test'), {'start':True})]
