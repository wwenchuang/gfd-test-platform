"""End-to-end offline exercise with the real private UI execution schema and signed-in actor."""
import base64
from contextlib import closing
import hashlib
from io import BytesIO
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image, ImageDraw
import pytest

from task_server import identity, visual_regression_http as http
from task_server.services import operation_attribution as actors, ui_batch_report_service as reports
from task_server.services import visual_regression as service, visual_regression_worker as worker


def picture(box=None, size=(100, 160)):
    image = Image.new('RGB', size, 'white')
    if box:
        ImageDraw.Draw(image).rectangle(box, fill='black')
    buf = BytesIO()
    image.save(buf, 'PNG')
    return buf.getvalue()


def replay(blob):
    frame = {'screenshot': {'id': 'screen'}}
    task = {'subType': 'Tap', 'param': {'locate': {'description': '开始切片'}},
            'uiContext': frame, 'recorder': []}
    dump = json.dumps({'executions': [{'tasks': [task]}]})
    return (f'<script type="midscene_web_dump">{dump}</script>'
            '<script type="midscene-image" data-id="screen">data:image/png;base64,'
            + base64.b64encode(blob).decode() + '</script>').encode()


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv('TASK_UI_EXECUTION_DB', str(tmp_path / 'ui.sqlite3'))
    profile = dict(user_id='u', username='tester', display_name='tester', status='active',
                   permissions=['ui.view', 'ui.edit'], scope={'ui_apps': ['app', 'app2']})
    monkeypatch.setattr(identity, 'get_access_profile', lambda name: profile if name == 'tester' else None)
    get, post = {}, {}
    http.register_routes(lambda path: lambda fn: get.setdefault(path, fn),
                         lambda path: lambda fn: post.setdefault(path, fn))

    def call(action='', data=None, code=200, **qs):
        handler = Mock(wfile=BytesIO())
        handler.headers = {}
        handler._body.return_value = data
        path = '/api/visual-regression' + action
        (post if data is not None else get)[path](handler, qs)
        if handler.wfile.getvalue():
            assert code == 200
            return handler.wfile.getvalue()
        args = handler._json.call_args.args
        assert (args[1] if len(args) > 1 else 200) == code, args
        assert args[0]['ok'] == (code == 200)
        return args[0]

    def add(n, blob=None, *, app='app', owner='u', platform='android', case='preview',
            label='切片预览', status='passed', archived='ready', business=True, kind='png', active=False):
        bid = 'uib_' + format(n, '032x')
        attempt = f'a{n}'
        timestamp = time.time_ns() - 100_000_000 + n
        with closing(reports._connect()) as db, db:
            db.execute('''INSERT INTO batches(ui_batch_id,owner_user_id,owner_username,owner_display_name,
                app_id,idempotency_key,request_hash,selection_json,status,report_status,created_ns,execution_settled)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                (bid, owner, 'tester', 'tester', app, attempt, 'hash', '{}', status, archived, timestamp, int(not active)))
            db.execute("INSERT INTO snapshots VALUES (?,?,?,?,?,?,?)",
                       (attempt, bid, case, 'r1', 'hash', '', json.dumps(dict(task_name='模型切片'))))
            db.execute('''INSERT INTO case_attempts(attempt_id,ui_batch_id,snapshot_id,case_id,case_revision,
                  runner_id,device_id,platform,attempt_no,dispatch_key,target_resolution_json,compiled_case_json,
                  status,job_id,finished_ns,result_json)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (attempt, bid, attempt, case, 'r1', 'runner', 'phone', platform, 1, attempt, '{}', '{}', status,
                   'job' + attempt, timestamp, json.dumps(dict(business_executed=business))))
            if blob is not None:
                aid = hashlib.sha256(kind.encode()+b'\0'+blob).hexdigest()
                db.execute("INSERT INTO ui_report_artifacts VALUES (?,?,?,?)", (bid, aid, kind, blob))
                db.execute("INSERT INTO ui_report_evidence VALUES (?,?,?,?)", (bid, attempt, aid, timestamp))
                if label and kind != 'html':
                    db.execute("INSERT INTO ui_screenshot_names VALUES (?,?,?,?)", (attempt, aid, label, ''))
        return bid

    def candidate(n, blob=None, **kwargs):
        bid = add(n, picture() if blob is None else blob, **kwargs)
        return call(batch_id=bid)['candidates'][0]

    def approve(shot, code=200, **kwargs):
        payload = dict(candidate_id=shot['id'], name='切片预览页', threshold_pct=0.5, masks=[], confirm=True)
        return call('/approve', {**payload, **kwargs}, code=code).get('baseline')

    with actors.actor_context(actors.actor_from_trusted_username('tester')):
        yield SimpleNamespace(call=call, add=add, shot=candidate, approve=approve, profile=profile)


def test_only_owned_settled_mobile_evidence_can_be_selected(env):
    env.add(1, picture(), owner='other')
    env.add(2, picture(), app='secret')
    env.add(3, picture(), archived='pending')
    env.add(4, picture(), active=True)
    env.add(5, picture(), platform='web')
    env.add(6, picture(), business=False)
    visible = env.shot(7)
    assert [row['attempt_id'] for row in env.call()['candidates']] == ['a7']
    assert visible['case_name'] == '模型切片' and visible['step'] == '切片预览'
    assert (visible['width'], visible['height']) == (100, 160)
    preview = env.call('/image', kind='candidate', id=visible['id'])
    assert Image.open(BytesIO(preview)).size == (100, 160)
    env.profile['scope']['ui_apps'] = ['app2']
    assert not env.call()['candidates']
    env.call('/image', kind='candidate', id=visible['id'], code=403)


def test_private_replay_step_is_a_real_candidate(env):
    shot = env.shot(7, replay(picture()), kind='html')
    assert '开始切片' in shot['step']
    assert env.approve(shot)['shot']['id'] == shot['id']
    env.add(8, b'<script src="https://example.invalid"></script>', kind='html')
    assert env.call()['warnings']


def test_preview_is_bound_to_evidence_not_a_supplied_location(env):
    env.call('/image', id='../../secret', kind='candidate', code=400)
    env.call('/image', id='a'*64, kind='other', code=400)
    env.call('/image', id='a'*64, kind='candidate', url='https://example.invalid', code=400)
    env.call('/approve', dict(file='/tmp/out', confirm=True), code=400)
    env.add(6, b'not an image')
    assert not env.call()['candidates'] and env.call()['warnings']


@pytest.mark.parametrize('bad', [
    {'confirm': False}, {'threshold_pct': -1}, {'threshold_pct': 5.01}, {'threshold_pct': True},
    {'threshold_pct': float('nan')}, {'threshold_pct': float('inf')}, {'name': ''}, {'masks': 'bad'},
    {'masks': [dict(x=0, y=0, width=80, height=120)]},
    {'masks': [dict(x=99, y=0, width=2, height=2)]},
    {'masks': [dict(x=-1, y=0, width=1, height=1)]},
    {'masks': [dict(x=0, y=1, width=1, height=1)]*9},
    {'masks': [dict(x=0, y=1, width=1.1, height=1)]},
])
def test_strict_approval_and_limits(env, bad):
    env.approve(env.shot(1), code=400, **bad)
    assert env.call()['baselines'] == []


def test_approval_idempotence_revoke_history_and_no_status_writeback(env):
    shot = env.shot(1)
    base = env.approve(shot)
    assert env.approve(shot)['id'] == base['id']
    env.approve(shot, code=409, name='其他基线')
    data = dict(baseline_id=base['id'], candidate_id=shot['id'])
    env.call('/check', data, code=400)
    actual = env.shot(2, picture((0, 0, 19, 19)), status='failed')
    assert not actual['can_approve']
    env.approve(actual, code=400)
    data.update(candidate_id=actual['id'])
    result = env.call('/check', data)['result']
    assert result['status'] == 'changed' and result['changed_pct'] == 2.5
    assert env.call('/check', data)['result']['id'] == result['id']
    assert len(env.call()['results']) == 1
    env.call('/revoke', dict(baseline_id=base['id'], confirm=True))
    env.call('/check', data, code=409)
    assert env.call()['baselines'][0]['revoked_ms']
    for kind, key in (('baseline', base['id']), ('actual', result['id']), ('diff', result['id'])):
        assert Image.open(BytesIO(env.call('/image', id=key, kind=kind))).size == (100, 160)
    with closing(reports._connect()) as db:
        assert db.execute("SELECT status FROM batches WHERE ui_batch_id=?", (actual['batch_id'],)).fetchone()[0] == 'failed'


@pytest.mark.parametrize('other', [dict(app='app2'), dict(platform='ios'), dict(case='other'), dict(label='首页')])
def test_no_cross_app_platform_case_or_step(env, other):
    base = env.approve(env.shot(1))
    actual = env.shot(2, **other)
    assert actual['match_key'] != base['shot']['match_key']
    env.call('/check', dict(baseline_id=base['id'], candidate_id=actual['id']), code=400)


def test_mask_threshold_and_mismatched_dimensions(env):
    base = env.approve(env.shot(1), masks=[dict(x=0, y=0, width=100, height=10)])
    for n, blob, expected in [(2, picture((0, 0, 99, 9)), 'matched'),
                              (3, picture((0, 0, 99, 10)), 'changed'),
                              (4, picture(size=(160, 100)), 'incomparable')]:
        shot = env.shot(n, blob)
        result = env.call('/check', dict(baseline_id=base['id'], candidate_id=shot['id']))['result']
        assert result['status'] == expected
        if expected == 'incomparable':
            assert result['changed_pct'] is None and result['diff_url'] is None


def test_user_privilege_change_blocks_saved_shots_and_mutations(env):
    base = env.approve(env.shot(1))
    env.profile['permissions'] = ['ui.view']
    assert not env.call()['can_edit']
    env.call('/revoke', dict(baseline_id=base['id'], confirm=True), code=403)
    env.profile['scope']['ui_apps'] = ['app2']
    assert not env.call()['baselines']
    env.call('/image', id=base['id'], kind='baseline', code=403)


def test_worker_is_independent_bounded_idempotent_visible_and_skips_busy(env):
    base = env.approve(env.shot(1))
    env.add(2, picture((1, 1, 40, 40)))
    env.add(3, picture(), platform='ios')
    env.add(4, None)
    env.add(5, picture(), status='running', active=True)
    assert worker.run_once()['status'] == 'deferred'
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE batches SET execution_settled=1 WHERE status='running'")
    worker.run_once()
    worker.run_once()
    view = env.call()
    assert view['last_scan_ms']
    assert {r['status'] for r in view['results']} == {'changed', 'error'}
    assert len(view['results']) == 2
    env.call('/revoke', dict(baseline_id=base['id'], confirm=True))
    env.add(7, picture())
    worker.run_once()
    assert len(env.call()['results']) == 2


def test_changed_revision_and_missing_evidence_are_not_treated_as_matching(env):
    base = env.approve(env.shot(1))
    env.add(2, picture())
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE case_attempts SET case_revision='r2' WHERE attempt_id='a2'")
        db.execute("UPDATE snapshots SET case_revision='r2' WHERE snapshot_id='a2'")
    worker.run_once()
    outcome, = env.call()['results']
    assert outcome['status'] == 'error' and '版本' in outcome['message']
    assert not outcome['actual_url'] and not outcome['diff_url']
    env.call('/check', {'baseline_id': base['id'], 'candidate_id': env.call()['candidates'][0]['id']}, code=400)


def test_impossible_identity_or_removed_evidence_never_becomes_a_baseline(env):
    shot = env.shot(1)
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE ui_report_artifacts SET content=?", (picture((1, 2, 5, 7)),))
    assert env.call()['candidates'] == []
    env.approve(shot, code=404)
    with closing(reports._connect()) as db, db:
        db.execute("DELETE FROM ui_report_evidence")
    env.call('/image', id=shot['id'], kind='candidate', code=404)


def test_automatic_checks_never_inherit_a_reused_username_or_revoked_permissions(env):
    env.approve(env.shot(1))
    env.add(2, picture())
    env.profile['user_id'] = 'somebody_else'
    env.call(code=403)
    assert worker.run_once()['errors'] == 1
    env.profile.update(user_id='u', permissions=['ui.view'])
    assert worker.run_once()['errors'] == 1
    assert not env.call()['results'] and env.call()['warnings']
    env.profile['permissions'].append('ui.edit')
    assert worker.run_once()['reviewed'] == 1
    assert not env.call()['warnings']


def test_identical_visual_with_failure_keeps_the_failure_on_record(env):
    base = env.approve(env.shot(1))
    actual = env.shot(2, status='failed')
    worker.run_once()
    result, = env.call()['results']
    assert result['status'] == 'matched' and result['shot']['status'] == 'failed'
    assert env.call('/check', dict(baseline_id=base['id'], candidate_id=actual['id']))['result'] == result


def test_masks_are_counted_as_union_and_not_against_whole_image(env):
    mask = dict(x=0, y=0, width=100, height=48)
    base = env.approve(env.shot(1), masks=[mask, mask], threshold_pct=1)
    candidate = env.shot(2, picture((0, 48, 79, 49)))
    result = env.call('/check', dict(baseline_id=base['id'], candidate_id=candidate['id']))['result']
    assert result['status'] == 'changed'
    assert result['changed_pct'] == pytest.approx(160 / 11200 * 100)


def test_scan_retention_keeps_active_baselines_only_after_expiry(env, monkeypatch):
    first = env.approve(env.shot(1))
    env.shot(2, picture())
    second = env.approve(env.shot(3, platform='ios'))
    env.call('/revoke', dict(baseline_id=second['id'], confirm=True))
    worker.run_once()
    assert env.call()['results']
    stamp = service.now() + service.DAY * 31
    monkeypatch.setattr(service, 'now', lambda: stamp)
    worker.run_once()
    view = env.call()
    assert [row['id'] for row in view['baselines']] == [first['id']]
    assert view['results'] == []


def test_non_comparable_dimensions_have_independent_approved_baselines(env):
    first = env.approve(env.shot(1))
    second = env.approve(env.shot(2, picture(size=(108, 180))))
    env.shot(3, picture())
    worker.run_once()
    view = env.call()
    assert {r['baseline_id'] for r in view['results']} == {first['id']}
    assert [r['status'] for r in view['results']] == ['matched']


def test_same_attempt_different_images_for_one_step_are_ambiguous(env):
    bid = env.add(1, picture())
    with closing(reports._connect()) as db, db:
        blob = picture((2, 2, 40, 40))
        key = hashlib.sha256(b'png\0' + blob).hexdigest()
        db.execute("INSERT INTO ui_report_artifacts VALUES (?,?,?,?)", (bid, key, 'png', blob))
        db.execute("INSERT INTO ui_report_evidence VALUES (?,?,?,?)", (bid, 'a1', key, time.time_ns()))
        db.execute("INSERT INTO ui_screenshot_names VALUES (?,?,?,?)", ('a1', key, '切片预览', ''))
    assert env.call()['candidates'] == [] and env.call()['warnings']


def test_reference_expiry_does_not_delete_saved_proof(env, monkeypatch):
    shot = env.shot(1)
    baseline = env.approve(shot)
    stamp = service.now() + 2 * service.DAY
    monkeypatch.setattr(service, 'now', lambda: stamp)
    env.call('/image', kind='candidate', id=shot['id'], code=404)
    assert env.call('/image', kind='baseline', id=baseline['id'])


def test_out_of_scope_mixed_attempt_and_snapshot_are_excluded(env):
    env.add(1, picture())
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE snapshots SET case_revision='changed'")
    assert env.call()['candidates'] == []


def test_invalid_legacy_result_json_does_not_hide_other_archived_attempts(env):
    env.add(1, picture())
    env.add(2, picture())
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE case_attempts SET result_json='broken' WHERE attempt_id='a2'")
    assert [row['attempt_id'] for row in env.call()['candidates']] == ['a1']


def test_missing_imaging_dependency_does_not_disable_the_workbench(env, monkeypatch):
    monkeypatch.setattr(service.evidence, 'Image', None)
    env.call(code=503)


def test_concurrent_dashboard_page_and_approved_source_are_independent(env):
    for n in range(1, 12):
        env.add(n, picture())
    first = env.call()
    following = env.call(cursor=first['next_cursor'])
    assert len(first['candidates']) + len(following['candidates']) == 11
    assert not following['next_cursor']
    shot = following['candidates'][-1]
    base = env.approve(shot)
    with closing(reports._connect()) as db, db:
        db.execute("DELETE FROM ui_report_evidence WHERE attempt_id=?", (shot['attempt_id'],))
    env.call('/image', id=shot['id'], kind='candidate', code=404)
    assert env.call('/image', id=base['id'], kind='baseline')


def test_saved_images_are_private_even_for_another_account_with_the_same_app(env):
    shot = env.shot(1)
    base = env.approve(shot)
    env.profile['user_id'] = 'different-owner'
    with actors.actor_context(actors.actor_from_trusted_username('tester')):
        assert env.call()['baselines'] == []
        env.call('/image', id=base['id'], kind='baseline', code=404)
        env.call('/image', id=shot['id'], kind='candidate', code=404)
        env.call('/revoke', dict(baseline_id=base['id'], confirm=True), code=404)


def test_scan_cannot_overwrite_a_revocation_between_read_and_compare(env, monkeypatch):
    baseline = env.approve(env.shot(1))
    actual = env.shot(2)
    compare = service.evidence.compare

    def revoke(*args):
        service.revoke(dict(baseline_id=baseline['id'], confirm=True))
        return compare(*args)
    monkeypatch.setattr(service.evidence, 'compare', revoke)
    env.call('/check', dict(baseline_id=baseline['id'], candidate_id=actual['id']), code=409)
    assert not env.call()['results']


def test_scan_uses_exact_attempt_finish_not_batch_creation_or_rounded_time(env):
    bid = env.add(1, picture())
    earlier = env.add(2, picture())
    later = env.add(3, picture())
    frozen = (time.time_ns() // 1_000_000 - 1000) * 1_000_000 + 500
    with closing(reports._connect()) as db, db:
        for key, start, finish in [(bid, frozen-50, frozen), (earlier, frozen-40, frozen-1),
                                   (later, frozen-10_000_000_000, frozen+1)]:
            db.execute('UPDATE batches SET created_ns=? WHERE ui_batch_id=?', (start, key))
            db.execute('UPDATE case_attempts SET finished_ns=? WHERE ui_batch_id=?', (finish, key))
    env.approve(env.call(batch_id=bid)['candidates'][0])
    assert worker.run_once()['reviewed'] == 1
    assert [r['shot']['batch_id'] for r in env.call()['results']] == [later]


def _append_shots(batch, quantity, label=None):
    with closing(reports._connect()) as db, db:
        for i in range(quantity):
            blob = picture((1, 1, i+2, 60))
            aid = hashlib.sha256(b'png\0' + blob).hexdigest()
            db.execute('INSERT INTO ui_report_artifacts VALUES (?,?,?,?)', (batch, aid, 'png', blob))
            db.execute('INSERT INTO ui_report_evidence VALUES (?,?,?,?)', (batch, 'a1', aid, time.time_ns()))
            if label:
                db.execute('INSERT INTO ui_screenshot_names VALUES (?,?,?,?)', ('a1', aid, label(i), ''))


def test_unlabelled_attachments_do_not_hide_a_unique_replay(env):
    batch = env.add(1, replay(picture()), kind='html')
    _append_shots(batch, 15)
    view = env.call(batch_id=batch)
    assert len(view['candidates']) == 1
    assert '开始切片' in view['candidates'][0]['step']


def test_older_duplicate_and_over_budget_attachments_cannot_authorize_partial_matching(env):
    batch = env.add(1, picture())
    _append_shots(batch, 11, lambda i: '切片预览' if i == 10 else '步骤' + str(i))
    view = env.call(batch_id=batch)
    assert view['warnings']
    assert '切片预览' not in {item['step'] for item in view['candidates']}
    row = service.evidence.attempts('u', batch=batch)[0]
    assert service.evidence.frames(row, set(), [1500]) == []


def test_more_than_one_review_window_is_explicitly_unverified(env):
    batch = env.add(1, picture())
    _append_shots(batch, 60, lambda i: '步骤' + str(i))
    view = env.call(batch_id=batch)
    assert not view['candidates'] and view['warnings']


def test_worker_rechecks_missing_screenshot_when_the_archived_report_changes(env):
    env.approve(env.shot(1))
    batch = env.add(2)
    with closing(reports._connect()) as db, db:
        db.execute('INSERT INTO ui_report_heads VALUES (?,?)', (batch, 'old'))
    assert worker.run_once()['errors'] == 1
    assert worker.run_once()['reviewed'] == 0
    with closing(reports._connect()) as db, db:
        blob = picture()
        key = hashlib.sha256(b'png\0' + blob).hexdigest()
        db.execute('INSERT INTO ui_report_artifacts VALUES (?,?,?,?)', (batch, key, 'png', blob))
        db.execute('INSERT INTO ui_report_evidence VALUES (?,?,?,?)', (batch, 'a2', key, time.time_ns()))
        db.execute('INSERT INTO ui_screenshot_names VALUES (?,?,?,?)', ('a2', key, '切片预览', ''))
        db.execute('UPDATE ui_report_heads SET report_revision=? WHERE ui_batch_id=?', ('new', batch))
    assert worker.run_once()['reviewed'] == 1
    assert [item['status'] for item in env.call()['results']] == ['matched']
    assert worker.run_once()['reviewed'] == 0


def test_worker_query_seeks_specific_owner_app_batch_and_case(env, monkeypatch):
    from contextlib import contextmanager
    env.add(1, picture())
    original = service.evidence.source
    captured = []

    @contextmanager
    def trace():
        with original() as db:
            db.set_trace_callback(captured.append)
            yield db

    monkeypatch.setattr(service.evidence, 'source', trace)
    assert service.evidence.attempts('u', app='app', case='preview', platform='android', since=1)
    query = next(sql for sql in captured if 'SELECT b.app_id' in sql)
    with original() as db:
        plan = [row['detail'] for row in db.execute('EXPLAIN QUERY PLAN ' + query)]
    assert any('SEARCH b USING INDEX batches_actor_app_time' in step for step in plan)
    assert any('SEARCH c USING INDEX attempts_batch_case_device' in step for step in plan)


def test_preexisting_millisecond_baseline_and_error_remain_usable_without_schema_changes(env):
    first = env.shot(1)
    baseline = env.approve(first)
    with service.database() as db:
        db.execute("UPDATE baselines SET meta=json_remove(meta,'$.shot.finished_ns')")
    assert env.approve(first)['id'] == baseline['id']
    batch = env.add(2)
    assert worker.run_once()['errors'] == 1
    with closing(reports._connect()) as db, db:
        db.execute('INSERT INTO ui_report_heads VALUES (?,?)', (batch, 'updated-without-image'))
    assert worker.run_once()['errors'] == 1
    assert worker.run_once()['reviewed'] == 0
    assert [r['status'] for r in env.call()['results']] == ['error']
    assert env.call('/image', kind='baseline', id=baseline['id'])


def _stored_html(raw):
    import zlib
    return b'\x00UIZLIB1' + len(raw).to_bytes(4, 'big') + zlib.compress(raw, 2)


def _replace_html(batch, stored):
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE ui_report_artifacts SET content=? WHERE ui_batch_id=? AND kind='html'",
                   (stored, batch))


def test_old_and_compressed_replays_share_original_identity_and_work_in_automatic_scan(env):
    raw = replay(picture()) + b' ' * 70000
    first = env.shot(1, raw, kind='html')
    env.approve(first)
    _replace_html(first['batch_id'], _stored_html(raw))
    assert env.call(batch_id=first['batch_id'])['candidates'] == [first]
    second = env.add(2, raw, kind='html')
    _replace_html(second, _stored_html(raw))
    result = worker.run_once()
    assert (result['reviewed'], result['errors']) == (1, 0)
    verdict, = env.call()['results']
    assert verdict['status'] == 'matched' and verdict['shot']['batch_id'] == second
    assert env.call('/image', kind='actual', id=verdict['id']).startswith(b'\x89PNG')


@pytest.mark.parametrize('fault', ['truncated', 'trailing', 'wrong_length', 'wrong_digest', 'invalid', 'empty'])
def test_compressed_replay_refuses_mismatched_original_identity_and_incomplete_streams(env, fault):
    raw = replay(picture()) + b' ' * 70000
    stored = _stored_html(raw)
    batch = env.add(1, raw, kind='html')
    replacements = {
        'truncated': stored[:-2],
        'trailing': stored + b'garbage',
        'wrong_length': stored[:8] + (len(raw)-1).to_bytes(4, 'big') + stored[12:],
        'wrong_digest': _stored_html(replay(picture((5, 3, 10, 15))) + b' ' * 70000),
        'invalid': stored[:12] + b'not-zlib',
        'empty': stored[:8],
    }
    _replace_html(batch, replacements[fault])
    view = env.call(batch_id=batch)
    assert not view['candidates'] and view['warnings']


def test_replay_quota_counts_decoded_bytes_and_refuses_oversize_before_inflation(env, monkeypatch):
    import zlib
    raw = replay(picture()) + b' ' * 70000
    batch = env.add(1, raw, kind='html')
    _replace_html(batch, _stored_html(raw))
    evidence = service.evidence
    row = evidence.attempts('u', batch=batch)[0]
    budget = [len(raw)+17]
    assert evidence.frames(row, set(), budget) and budget == [17]
    monkeypatch.setattr(zlib, 'decompressobj', lambda: pytest.fail('oversize stream should not be opened'))
    warnings = set()
    assert not evidence.frames(row, warnings, [len(raw)-1]) and warnings
    monkeypatch.setattr(evidence, 'MAX_REPLAY', len(raw)-1)
    assert not evidence.frames(row, set(), [len(raw)+100])


def test_magic_prefix_of_raw_upload_is_not_interpreted_as_storage_envelope(env):
    original = b'\x00UIZLIB1' + replay(picture())
    shot = env.shot(1, original, kind='html')
    assert '开始切片' in shot['step']
