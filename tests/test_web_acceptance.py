"""Local-only PC QA queue, permission, evidence and runner contracts."""
import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from task_server import identity, web_acceptance_http as routes
from task_server.services import web_acceptance as web, web_acceptance_worker as worker
from task_server.services.operation_attribution import actor_context, actor_from_trusted_username

ORIGIN = 'https://demo-qa.example.invalid'
APP = 'qa-app'


def site(origin=ORIGIN):
    return dict(id='models', app_id=APP, title='模型查询', project='qa-team', requirement_id='101',
                version_id='205', build_id='web-87', origin=origin, paths=['/', '/ui.js'], cases=[
        dict(id='home', title='列表入口', phase='smoke', path='/',
             steps=[dict(action='assert_text', target='title', value='模型库')]),
        dict(id='filter', title='筛选模型', phase='regression', path='/', steps=[
            dict(action='fill', target='search', value='样例'),
            dict(action='click', target='go'),
            dict(action='assert_text', target='result', value='找到样例模型')]),
    ])


@pytest.fixture
def env(tmp_path, monkeypatch):
    config = tmp_path / 'sites.json'
    monkeypatch.setenv('MIDSCENE_WEB_ACCEPTANCE_CONFIG', str(config))
    monkeypatch.setattr(identity, 'default_db_path', lambda: tmp_path / 'identity.sqlite')
    users = {name:dict(username=name, display_name=name, user_id='id-' + name, status='active',
                       permissions=['ui.view', 'ui.execute'], scope={'ui_apps':[APP]})
             for name in ['qa', 'other']}
    monkeypatch.setattr(identity, 'get_access_profile', users.get)

    def save(current, origins=None):
        config.write_text(json.dumps(dict(origins=origins or [current['origin']], sites=[current])))

    save(site())
    with as_user('qa'):
        yield save, users


def as_user(name):
    return actor_context(actor_from_trusted_username(name))


def request():
    selected = web.catalog()['sites'][0]
    return dict(site_id=selected['id'], revision=selected['revision'], request_id=str(uuid.uuid4()))


def test_visibility_no_worker_and_restricted_request(env, monkeypatch):
    _, users = env
    assert not web.catalog()['worker_online']
    assert ORIGIN not in json.dumps(web.catalog())
    body = request()
    with pytest.raises(web.Offline):
        web.submit(body)
    assert worker.tick() is False
    for extra in [dict(origin='http://127.0.0.1'), dict(steps=[]), dict(path='/'), dict(user_id='other'),
                  dict(app_id='other'), dict(request_id='x')]:
        with pytest.raises(ValueError):
            web.submit(dict(body, **extra))
    users['qa']['permissions'] = ['ui.view']
    assert not web.catalog()['can_execute']
    with pytest.raises(PermissionError):
        web.submit(body)
    users['qa']['scope'] = {'ui_apps':[]}
    assert not web.catalog()['sites']
    monkeypatch.delenv('MIDSCENE_WEB_ACCEPTANCE_CONFIG')
    assert web.catalog()['configured'] is False


@pytest.mark.parametrize('problem', ['origin', 'url', 'traversal', 'script', 'missing_assert', 'no_regression',
                                     'duplicate', 'smoke_limit', 'extra', 'bad_version', 'wrong_path'])
def test_rejects_invalid_admin_configuration(env, problem):
    save, _ = env
    current = site()
    smoke = current['cases'][0]
    if problem == 'origin':
        current['origin'] = 'https://unapproved.invalid'
    if problem == 'url':
        current['paths'].append('//other.invalid')
    if problem == 'traversal':
        current['paths'].append('/a/%2e%2e/secret')
    if problem == 'script':
        smoke['steps'][0]['action'] = 'evaluate'
    if problem == 'missing_assert':
        smoke['steps'] = [dict(action='click', target='title')]
    if problem == 'no_regression':
        current['cases'].pop()
    if problem == 'duplicate':
        current['cases'].append(smoke)
    if problem == 'smoke_limit':
        current['cases'].extend(dict(smoke, id=str(i)) for i in range(3))
    if problem == 'extra':
        current['script'] = 'arbitrary code'
    if problem == 'bad_version':
        current['version_id'] = 'V2.0.6'
    if problem == 'wrong_path':
        smoke['path'] = '/not-in-list'
    save(current, [ORIGIN])
    with pytest.raises(web.ConfigurationError):
        web.catalog()


def test_one_active_run_idempotency_and_work_claim(env, monkeypatch):
    worker.tick()
    body = request()

    def enqueue(_):
        with as_user('qa'):
            return web.submit(body)['id']

    with ThreadPoolExecutor(max_workers=5) as pool:
        ids = list(pool.map(enqueue, range(10)))
    assert len(set(ids)) == 1
    with pytest.raises(web.Conflict):
        web.submit(request())
    with pytest.raises(web.Conflict):
        web.submit(dict(body, revision='a' * 64))
    calls = []

    def run(selected, case):
        calls.append(case['id'])
        assert worker.tick() is False
        return {'status':'passed', 'failed_step':None, 'reason':'', 'verified_steps':len(case['steps'])}

    monkeypatch.setattr(worker, 'execute_case', run)
    assert worker.tick()
    result = web.read(ids[0])
    assert result['status'] == 'passed' and calls == ['home', 'filter']
    assert result['counts']['smoke']['passed'] == result['counts']['regression']['passed'] == 1
    assert web.submit(body)['id'] == ids[0]
    assert 'cases' not in web.catalog()['runs'][0]
    with as_user('other'):
        assert web.catalog()['runs'] == []
        with pytest.raises(LookupError):
            web.read(ids[0])
        with pytest.raises(LookupError):
            web.submit(dict(request(), retry_of=ids[0]))


def test_dispatch_rechecks_permission_and_revision(env, monkeypatch):
    save, users = env
    monkeypatch.setattr(worker, 'execute_case', lambda *_: pytest.fail('blocked work dispatched'))
    worker.tick()
    first = web.submit(request())
    users['qa']['permissions'] = ['ui.view']
    assert worker.tick()
    assert web.read(first['id'])['status'] == 'blocked'
    users['qa']['permissions'].append('ui.execute')
    body = request()
    second = web.submit(body)
    save(dict(site(), build_id='web-88'))
    assert worker.tick()
    assert web.read(second['id'])['status'] == 'blocked'
    with pytest.raises(web.Conflict):
        web.submit(dict(request(), retry_of=second['id']))
    users['qa']['scope']['ui_apps'].clear()
    with pytest.raises(PermissionError):
        web.read(first['id'])


@pytest.mark.parametrize('smoke,expected', [(['failed'], ['home']), (['blocked'], ['home']),
    (['passed', 'failed'], ['home', 'extra', 'filter']), (['passed', 'blocked'], ['home', 'extra'])])
def test_only_business_attempts_can_open_regression(env, monkeypatch, smoke, expected):
    save, _ = env
    current = site()
    if len(smoke) > 1:
        current['cases'].append(dict(current['cases'][0], id='extra'))
    save(current)
    calls = []

    def run(selected, case):
        calls.append(case['id'])
        status = smoke[len(calls)-1] if case['phase'] == 'smoke' else 'passed'
        return dict(status=status, verified_steps=len(case['steps']), reason={'failed':'assertion','blocked':'policy','passed':''}[status],
                    failed_step=1 if status != 'passed' else None)

    monkeypatch.setattr(worker, 'execute_case', run)
    worker.tick()
    result = web.submit(request())
    assert worker.tick()
    report = web.read(result['id'])
    assert calls == expected
    assert report['status'] == ('blocked' if 'blocked' in smoke else 'failed')
    if 'filter' not in calls:
        assert report['counts']['regression']['not_run'] == 1
    retry = web.submit(dict(request(), retry_of=result['id']))
    assert retry['id'] != result['id'] and retry['retry_of'] == result['id']


def test_lease_expiry_never_replays_existing_tasks(env, monkeypatch):
    now = 1700000000000
    monkeypatch.setattr(web, 'now_ms', lambda: now)
    worker.tick()
    run = web.submit(request())
    assert web.claim()['id'] == run['id']
    now += 360000
    assert worker.tick() is False
    assert web.read(run['id'])['status'] == 'interrupted'
    assert web.submit(request())['id'] != run['id']


def test_http_contract_and_information_boundaries(env):
    get, post = {}, {}
    routes.register_routes(lambda name: lambda f: get.setdefault(name,f), lambda name: lambda f: post.setdefault(name,f))
    base = '/api/platform/web-acceptance'
    class Handler:
        headers = {'Content-Length':'160'}
        def _json(self, obj, code=200):
            self.result = obj, code
        def _body(self):
            return self.body
    h = Handler()
    worker.tick()
    get[base](h, {})
    assert h.result[0]['ok'] and h.result[0]['sites']
    h.body = request()
    post[base+'/runs'](h, {})
    run = h.result[0]['run']
    assert h.result[1] == 202
    with as_user('other'):
        get[base+'/runs'](h, {'id':run['id']})
        assert h.result[1] == 404
        get[base+'/screenshot'](h, {'id':run['id'], 'case_id':'home'})
        assert h.result[1] == 404
    h.body['url'] = 'https://sensitive.invalid/'
    post[base+'/runs'](h, {})
    assert h.result[1] == 400 and 'sensitive' not in json.dumps(h.result[0])
    with actor_context({'kind':'anonymous'}):
        get[base](h, {})
        assert h.result[1] == 401


@contextmanager
def lab():
    """A local QA website with read-only filtering, build proof and a forbidden sibling origin."""
    requests = []
    fixture = {'build':'web-87', 'state':'good'}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append((self.server.server_port, self.path, 'GET'))
            kind = fixture['state']
            body = ("""<!doctype html><meta charset=utf-8>
                <h1 data-testid="title">模型库</h1>
                <input data-testid="search"><button data-testid="go">查询</button>
                <output data-testid="result">等待查询</output>
                <select data-testid="sort"><option value="default">默认</option><option value="new">新发布</option></select>
                <label><input type="checkbox" data-testid="public">只看公开</label>
                <script src="/ui.js"></script>""")
            if self.path == '/ui.js':
                snippet = {
                    'good':"result.textContent='找到'+search.value+'模型'",
                    'failure':"result.textContent='没有结果'",
                    'external':"location.href='" + fixture['external'] + "/forbidden'",
                    'write':"fetch('/',{method:'POST',body:'must-not-arrive'})",
                    'forbidden':"fetch('/outside')",
                    'redirect':"location.href='/jump'",
                }[kind]
                body = """const [search, button, result] = document.querySelectorAll('input,button,output');
                          button.onclick=()=>{""" + snippet + "}"
            if self.path == '/jump':
                self.send_response(302)
                self.send_header('Location', fixture['external'] + '/forbidden')
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', ('application/javascript' if self.path.endswith('.js') else 'text/html')
                             + '; charset=utf-8')
            if 'environment' in fixture:
                self.send_header('X-QA-Environment', fixture['environment'])
            self.send_header('X-QA-Build', fixture['build'])
            self.end_headers()
            self.wfile.write(body.encode())

        def do_POST(self):
            requests.append((self.server.server_port, self.path, 'POST'))
            self.send_response(405)
            self.end_headers()

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, ThreadingHTTPServer(('127.0.0.1', 0), Handler) as other:
        for instance in (server, other):
            threading.Thread(target=instance.serve_forever, daemon=True).start()
        try:
            fixture['external'] = 'http://127.0.0.1:' + str(other.server_port)
            yield 'http://127.0.0.1:' + str(server.server_port), fixture, requests, server.server_port
        finally:
            server.shutdown()
            other.shutdown()


@pytest.mark.skipif(os.getenv('WEB_ACCEPTANCE_BROWSER_TEST') != '1',
                    reason='Requires local Playwright Chromium and local HTTP sockets')
def test_real_chromium_business_gate_replay_and_no_foreign_requests(env):
    save, _ = env
    assert worker._invoke() == {'ready':True}
    with lab() as (origin, fixture, requests, port):
        current = site(origin)
        current['paths'].append('/jump')
        current['cases'].append(dict(id='options',title='展示范围与排序',phase='regression',path='/',steps=[
            dict(action='assert_visible', target='title'),
            dict(action='select', target='sort', value='new'),
            dict(action='assert_value', target='sort', value='new'),
            dict(action='click', target='public'),
            dict(action='assert_checked', target='public')]))
        save(current)
        worker.tick()

        def run(state, previous=None):
            fixture['state'] = state
            body = request()
            if previous:
                body['retry_of'] = previous['id']
            run_id = web.submit(body)['id']
            assert worker.tick()
            return web.read(run_id)

        failed = run('failure')
        assert failed['status'] == 'failed', failed
        assert failed['counts']['smoke']['passed'] == 1
        case = failed['cases'][1]
        assert case['failed_step'] == 3 and case['screenshot']
        assert [s['status'] for s in case['steps']] == ['passed', 'passed', 'failed']
        assert web.screenshot(failed['id'], 'filter').startswith(b'\x89PNG\r\n\x1a\n')
        with as_user('other'):
            with pytest.raises(LookupError):
                web.screenshot(failed['id'], 'filter')
        passed = run('good', failed)
        assert passed['status'] == 'passed' and passed['retry_of'] == failed['id']
        assert web.read(failed['id'])['status'] == 'failed'
        assert passed['counts']['regression']['passed'] == 2
        for state in ['external', 'write', 'forbidden', 'redirect']:
            denied = run(state)
            assert denied['status'] == 'blocked' and denied['reason'] == worker.REASONS['policy'], denied
        fixture['build'] = 'web-86'
        blocked = run('good')
        assert blocked['reason'] == worker.REASONS['build'] and blocked['counts']['regression']['not_run'] == 2
        assert requests and all(p == port and path in current['paths'] and verb == 'GET'
                                for p, path, verb in requests)


def test_terminated_worker_leaves_no_permanent_running_status(env, monkeypatch):
    now = 1700000000000
    monkeypatch.setattr(web, 'now_ms', lambda: now)
    worker.tick()
    run = web.submit(request())
    web.claim()
    now += 120000
    assert web.read(run['id'])['status'] == 'interrupted'
    assert web.catalog()['runs'][0]['status'] == 'interrupted'
    assert not web.catalog()['worker_online']


def test_storage_quota_keeps_step_evidence_and_cleanup_expires_only_old_runs(env, monkeypatch):
    import base64
    now = 1700000000000
    monkeypatch.setattr(web, 'now_ms', lambda: now)
    image = b'\x89PNG\r\n\x1a\n' + b'x'*36
    monkeypatch.setattr(web, 'IMAGE_QUOTA', len(image))
    monkeypatch.setattr(worker, 'execute_case', lambda *_: dict(
        status='failed', reason='assertion', failed_step=1, screenshot=base64.b64encode(image).decode()))
    worker.tick()
    original = web.submit(request())
    worker.tick()
    assert web.screenshot(original['id'], 'home') == image
    now += web.DAY * 29
    worker.tick()
    recent = web.submit(request())
    worker.tick()
    result = web.read(recent['id'])
    assert result['status'] == 'failed'
    case = result['cases'][0]
    assert case['failed_step'] == 1 and not case['screenshot'] and '容量' in case['reason']
    assert web.screenshot(original['id'], 'home') == image
    now += web.DAY * 2
    worker.tick()
    assert web.read(recent['id'])['status'] == 'failed'
    with pytest.raises(LookupError):
        web.read(original['id'])
    with web._db() as db:
        assert db.execute('SELECT count(*) FROM images').fetchone()[0] == 0


def test_worker_never_certifies_absent_step_proof_or_leaks_page_payload(env, monkeypatch):
    monkeypatch.setattr(worker, 'execute_case', lambda *_: dict(status='passed', reason='', failed_step=None,
                                                             secret='must not leak'))
    worker.tick()
    run = web.submit(request())
    worker.tick()
    result = web.read(run['id'])
    assert result['status'] == 'blocked' and result['counts']['regression']['not_run'] == 1
    assert 'must not leak' not in json.dumps(result)


def test_revoke_between_phases_stops_regression(env, monkeypatch):
    _, users = env
    def run(_site, case):
        assert case['phase'] == 'smoke'
        users['qa']['permissions'] = ['ui.view']
        return dict(status='passed', verified_steps=1, reason='', failed_step=None)
    monkeypatch.setattr(worker, 'execute_case', run)
    worker.tick()
    pending = web.submit(request())
    worker.tick()
    assert web.read(pending['id'])['status'] == 'blocked'


def test_http_screenshot_is_private_and_only_for_selected_case(env, monkeypatch):
    import base64
    import io
    image = b'\x89PNG\r\n\x1a\n' + b'x'*36
    monkeypatch.setattr(worker, 'execute_case', lambda *_: dict(
        status='failed', reason='assertion', failed_step=1, screenshot=base64.b64encode(image).decode()))
    worker.tick()
    run = web.submit(request())
    worker.tick()
    get = {}
    routes.register_routes(lambda name: lambda f: get.setdefault(name, f), lambda _: lambda f: f)

    class Handler:
        def __init__(self):
            self.wfile = io.BytesIO()
            self.headers = {}
        def send_response(self, code):
            self.status = code
        def send_header(self, key, value):
            self.headers[key] = value
        def end_headers(self):
            pass
        def _json(self, value, code):
            self.status = code

    handler = Handler()
    picture = get[routes.BASE+'/screenshot']
    picture(handler, {'id':run['id'], 'case_id':'home'})
    assert handler.status == 200 and handler.wfile.getvalue() == image
    assert handler.headers['Content-Type'] == 'image/png'
    assert handler.headers['Cache-Control'] == 'private, no-store'
    picture(handler, {'id':run['id'], 'case_id':'filter'})
    assert handler.status == 404


def test_story_catalog_filters_before_limit_and_keeps_original_revision(env):
    save, _ = env
    worker.tick()
    target = web.submit(request())
    scope = {key:target[key] for key in ('project','requirement_id','version_id')}
    with web._db() as db:
        db.execute("UPDATE runs SET status='failed' WHERE id=?", (target['id'],))
        for i in range(31):
            record = dict(target,id=str(uuid.uuid4()),status='passed',requirement_id=str(i+500))
            db.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)', (
                record['id'],'id-qa','qa',APP,record['site_id'],str(uuid.uuid4()),'passed',
                target['created_at']+i+1,None,json.dumps(record)))
    assert len(web.catalog()['runs']) == 30
    assert [r['id'] for r in web.catalog(scope)['runs']] == [target['id']]
    assert web.catalog(dict(scope,project='other'))['runs'] == []
    save(dict(site(),version_id='409'))
    assert web.catalog(scope)['sites'] == []
    assert web.catalog(scope)['runs'][0]['version_id']==scope['version_id']
    for bad in [dict(project='qa-team'),dict(scope,extra='x'),dict(scope,version_id='')]:
        with pytest.raises(ValueError):
            web.catalog(bad)


def local_sample():
    from task_server.services import pc_usage as u
    from datetime import datetime, timezone, timedelta
    now=web.now_ms()
    day=datetime.fromtimestamp(now/1000,timezone(timedelta(hours=8))).date().isoformat()
    numbers={k:['0']*n for k,(_,n) in u.SCHEMA.items()}
    numbers.update(home=['1','1','0','0'],week=['1','1','0','0'],pages=['1']*3,states=['1','0','0'],
                   balance=['1'],operations=['1','1'],hours=['24','1'],trend_calls=['0']*6+['1'])
    for k in (*u.GROUPS,'daily'):
        numbers[k][:2]=['1','1']
    return dict(version=1,build=u.BUILD,at=now,finished=now,end=day,checks={k:[v,v.copy()] for k,v in numbers.items()})


def test_local_pc_evidence_scoped_deduplicated_and_never_promoted(env):
    from task_server.services import pc_usage as u
    sample=local_sample()
    assert not web.catalog()['local_usage']
    with pytest.raises(PermissionError):
        u.save(sample)
    for user in env[1].values():
        user['scope']['ui_apps'].append(u.APP)
    first=u.save(sample)
    assert u.save(sample)==first
    c=web.catalog(u.SCOPE)
    assert not c['worker_online'] and not c['runs']
    history=c['local_usage']['history']
    assert len(history)==1 and history[0]['digest']==first['digest']
    assert all(row['match'] for row in history[0]['rows'])
    assert not web.catalog(dict(u.SCOPE,version_id='210'))['local_usage']
    with as_user('other'):
        assert not web.catalog()['local_usage']['history']
    env[1]['qa']['permissions']=['ui.view']
    with pytest.raises(PermissionError):
        u.save(sample)


@pytest.mark.parametrize('invalid',['field','missing','version','future','string','build','number','size','date','unknown'])
def test_reject_invalid_numeric_receipt(invalid):
    from task_server.services import pc_usage as u
    s=local_sample()
    if invalid=='field':s['private']='example'
    if invalid=='missing':del s['checks']['pages']
    if invalid=='version':s['version']=True
    if invalid=='future':s['finished']+=600000
    if invalid=='string':s['checks']['tokens'][0][0]='private'
    if invalid=='build':s['build']='a'*64
    if invalid=='number':s['checks']['home'][1][0]=1
    if invalid=='size':s['checks']['week'][0].append('1')
    if invalid=='date':s['end']='2001-01-01'
    if invalid=='unknown':s['checks']['injected']=[['1'],['1']]
    with pytest.raises(ValueError):
        u.compare(s,web.now_ms())


def test_server_reconciles_totals_even_when_client_pairs_match():
    from task_server.services import pc_usage as u
    s=local_sample()
    s['checks']['trend_calls']=[['1']*7,['1']*7]
    assert not u.compare(s,web.now_ms())['rows'][-1]['match']
    s['checks']={k:[['0']*n,['1']*n] for k,(_,n) in list(u.SCHEMA.items())[:3]}
    result=u.compare(s,web.now_ms())
    assert len(result['rows'])==3 and len(result['missing'])==len(u.SCHEMA)-3


@pytest.mark.parametrize('origin', ['https://prod.example.invalid', 'https://qa-prod.example.invalid',
                                    'https://portal.example.invalid', 'https://qa.online.example.invalid'])
def test_requirement_pc_requires_positive_qa_before_queue_and_browser(env, monkeypatch, origin):
    save, _ = env
    current = site(origin)
    save(current)
    assert worker.tick() is False
    with pytest.raises(web.Conflict, match='测试环境'):
        web.submit(request())
    monkeypatch.setattr(worker, '_invoke', lambda *a: pytest.fail('must not open website'))
    assert worker.execute_case(current, current['cases'][0])['reason'] == 'environment'


@pytest.mark.skipif(os.getenv('WEB_ACCEPTANCE_BROWSER_TEST') != '1', reason='Requires local Chromium and loopback')
def test_wrong_runtime_environment_header_blocks_before_page_actions():
    with lab() as (origin, fixture, requests, port):
        fixture['environment'] = 'production'
        selected = site(origin)
        result = worker.execute_case(selected, selected['cases'][1])
        assert result['status'] == 'blocked' and result['reason'] == 'environment'
        assert requests == [(port, '/', 'GET')]


def test_independent_nps_worker_does_not_claim_generic_cases(env, monkeypatch):
    monkeypatch.delenv('MIDSCENE_WEB_ACCEPTANCE_CONFIG')
    monkeypatch.setattr(web,'claim',lambda:pytest.fail('must not claim a generic run'))
    calls=[]
    clock=[1000000000]
    monkeypatch.setattr(web, 'now_ms', lambda:clock[0])
    def probe():
        calls.append(True)
        return {'status':'reachable','build':'abc12345'}
    monkeypatch.setattr(worker,'probe_nps',probe)
    assert not worker.cycle(False,True)
    assert not worker.cycle(False,True)
    assert calls==[True]
    status=web.catalog()
    assert status['nps_browser']['online'] and status['nps_browser']['status']=='reachable'
    assert not status['worker_online']
    clock[0]+=web.LEASE_MS
    assert not web.catalog()['nps_browser']['online']
    clock[0]+=15*60_000
    monkeypatch.setattr(worker, 'probe_nps', lambda:{'status':'unknown','build':'private-value'})
    worker.cycle(False,True)
    status=web.catalog()['nps_browser']
    assert status['online'] and status['status']=='blocked' and 'private-value' not in str(status)


def test_nps_status_does_not_initialize_storage(env,tmp_path):
    path=tmp_path/'web-acceptance.sqlite3'
    assert web.nps_status()=={'online':False}
    assert not path.exists()


def test_nps_only_never_ignores_a_config_error(env,tmp_path,monkeypatch):
    monkeypatch.setenv('MIDSCENE_WEB_NPS','1')
    assert web.sites()
    (tmp_path/'sites.json').write_text('invalid')
    with pytest.raises(web.ConfigurationError):
        web.sites()
    monkeypatch.setenv('MIDSCENE_WEB_ACCEPTANCE_CONFIG',str(tmp_path/'wrong.json'))
    with pytest.raises(web.ConfigurationError):
        web.sites()
    monkeypatch.setenv('MIDSCENE_WEB_ACCEPTANCE_CONFIG','/etc/midscene/web-acceptance.json')
    original=web.Path.lstat
    def missing(path):
        if str(path)=='/etc/midscene/web-acceptance.json':
            raise FileNotFoundError()
        return original(path)
    monkeypatch.setattr(web.Path,'lstat',missing)
    assert web.sites()=={}
