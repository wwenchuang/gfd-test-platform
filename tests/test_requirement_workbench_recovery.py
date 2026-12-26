"""From an owned task to the real version worker, without manual policy changes."""
import json
from types import SimpleNamespace

import pytest
from test_requirement_version_scope_resume import recovery
from test_review_design_materials import version
from task_server import requirement_design_http as http
from task_server.services import requirement_command_jobs as jobs
from task_server.services import requirement_version_case_design as flow

NOTES = ['同款成功打印五次达标', '其他机型也推送']
REV = 'c'*64
SECTION = 'd'*64


@pytest.fixture
def failed(recovery, monkeypatch):
    recovery.item['fields'].append(dict(field_key='wiki', field_value='https://tenant.feishu.cn/wiki/abc'))
    data = SimpleNamespace(clauses=['活动规则'], images=())
    monkeypatch.setattr(flow.materials, 'document_material', lambda *_: data)
    recovery.persist(status='design_failed')
    recovery.check = lambda: flow.read_feishu_status('u','qa',recovery.key)['recovery']
    recovery.data = data
    return recovery


def test_save_scoped_notes_recheck_and_preserve_original(failed):
    scope = failed.check()
    rev = scope['prd_revision']
    assert scope['confirmed_notes'] == [] and scope['prd_clause_count'] == 1
    assert failed.post()[0] == 400
    assert failed.post(prd_revision=rev, confirmed_notes=NOTES)[0] == 200
    record = json.loads(failed.rows()[0]['result'])
    assert record['confirmed_criteria'] == dict(story='71', version='52', revision=rev, notes=NOTES)
    assert record['confirmed_prd_revision'] == rev
    assert 'review_requested' not in record and 'full_lifecycle' not in record
    assert not failed.check()['available']
    failed.persist(**dict(record, status='design_failed'))
    assert failed.check()['confirmed_notes'] == NOTES
    assert failed.post(prd_revision=rev, confirmed_notes=[])[0] == 400
    failed.data.clauses.append('新增条款')
    assert failed.check()['confirmed_notes'] == []
    assert failed.post(prd_revision=rev, confirmed_notes=NOTES)[0] == 400
    assert failed.post(prd_revision=failed.check()['prd_revision'], confirmed_notes=NOTES)[0] == 200


@pytest.mark.parametrize('notes',[None, 'ok', [''], [False], ['1',' 1'], ['a\nb'], ['a\x00b'],
                                  ['x'*881], list(map(str,range(100)))])
def test_invalid_notes_not_saved(failed, notes):
    assert failed.post(prd_revision=failed.check()['prd_revision'],confirmed_notes=notes)[0] == 400
    assert failed.rows()[0]['due'] == jobs.TERMINAL_DUE


def test_scheduled_retry_allowed_but_active_lease_not(failed):
    failed.persist(status='design_failed', updated_at=42, due=642)
    assert not failed.check()['available']
    failed.persist(status='design_failed', updated_at=42, due=102)
    assert failed.post(prd_revision=failed.check()['prd_revision'], confirmed_notes=[])[0] == 200


@pytest.fixture
def section(recovery):
    recovery.persist(status='awaiting_design_confirmation', full_lifecycle=False, review_requested=False, joint_required=False,
                     confirmation_revision=REV, prd_only_revision=None, prd_sync_approved_revision=None,
                     section_design_pin=['71','52','design',['52','53']],
                     figma_candidates=[dict(revision=SECTION, members=['2:1','2:2'])])
    posts = {}
    http.register_routes(lambda _: lambda fn: fn, lambda path: lambda fn: posts.setdefault(path, fn))

    def choose(**updates):
        body = dict(id=recovery.key, revision=REV, section_revision=SECTION, frames=['2:1'])
        body.update(updates)
        results = []
        handler = SimpleNamespace(_body=lambda:body, _json=lambda d,c:results.append((c,d)))
        posts[http.BASE+'/command/confirm-figma-section'](handler, {})
        return results[0]
    recovery.choose = choose
    return recovery


def test_approve_only_offered_frames_and_no_second_submission(section):
    code, response = section.choose()
    assert code == 200 and response['design_only_recovery'] is True
    record = json.loads(section.rows()[0]['result'])
    assert record['figma_section_selection'] == dict(revision=SECTION, frames=['2:1'])
    assert record['confirmed_prd_revision'] == REV and record['design_pin'][3] == ['52','53']
    assert 'confirmation_revision' not in record and 'figma_candidates' not in record
    assert section.rows()[0]['due'] == 0 and section.choose()[0] == 400


@pytest.mark.parametrize('change',[dict(frames=['3:2']),dict(frames=[]),dict(frames=['2:1','2:1']),
                                    dict(frames=['url']),dict(section_revision=REV),dict(revision=SECTION),
                                    dict(finish_review=True),dict(file_key='another')])
def test_invalid_selection_does_not_queue(section, change):
    assert section.choose(**change)[0] == 400
    assert section.rows()[0]['due'] == jobs.TERMINAL_DUE


def test_version_worker_loads_confirmation_and_locks_prd_and_selection(version, monkeypatch):
    _,saved,item,inputs,calls,links,doc = version
    cfg = dict(project_key='project', mode='development_design', app_id='app', user_id='owner',
               work_item_type_key='story', acceptance_field='wiki', figma_field='design', figma_files=['Mobile'])
    policy = dict(case_link_fields=['cases'], agiletc=dict(product_line_id=1,create_for_version='52',
                  version_label='V2.0.8',username='qa',biz_id='dept'))
    saved.update(review_requested=False,design_only_recovery=True,design_pin=['123','52','design',['52']])
    saved['selection']['version_case_design'] = True
    candidate = dict(revision=SECTION, members=['2:1','2:2'])
    offered = flow.materials.FigmaDesign(reason='figma_binding_changed', candidates=[candidate])
    monkeypatch.setattr(flow.materials,'discover_figma',lambda *a,**k:offered)
    def run():
        return flow.advance(dict(story='123',owner='owner',result=json.dumps(saved)),cfg,policy,
                            design_pin=('123','52','design',('52',)))
    prompt = run()
    assert prompt['section_design_pin'] == saved['design_pin']
    rev = prompt['confirmation_revision']
    saved.update(confirmed_prd_revision=rev, confirmed_criteria=dict(story='123',version='52',revision=rev,notes=NOTES),
                 figma_section_selection=dict(revision=SECTION, frames=['2:1']))
    monkeypatch.setattr(flow.materials, 'selected_section',lambda *a:flow.materials.FigmaDesign())
    assert run()['status'] == 'design_inputs_changed'
    monkeypatch.setattr(flow.materials,'selected_section',lambda *a:flow.materials.FigmaDesign(links=links[:1]))
    def generate(config,event,selected):
        assert config['design_clarifications'] == NOTES and selected == links[:1]
        inputs['ok'] = True
        return dict(status='design_busy')
    monkeypatch.setattr(flow.generation,'create_design',generate)
    assert run()['status'] == 'design_busy' and inputs.pop('ok')
    doc.clauses.append('changed')
    assert run()['status'] == 'design_inputs_changed' and not inputs and not calls


def test_never_recover_unscoped_input_change_or_active_selection(section):
    section.persist(status='design_inputs_changed')
    assert not jobs.can_resume_design_only(json.loads(section.rows()[0]['result']), jobs.TERMINAL_DUE)


@pytest.mark.parametrize('changed', [
    'none','selection','role','audit','commit','link','receipt','stale','conflict',
    'frames','audit_batch','rejected','unknown','first_read'
])
def test_http_to_worker_same_command_until_design_receipt(failed, monkeypatch, changed):
    """Real db, queue, HTTP approval handlers and worker. Only external I/O is stubbed."""
    import os
    from pathlib import Path

    def config(name):
        return Path(os.environ[name])
    policy = config('MIDSCENE_REQUIREMENT_COMMAND_POLICY')
    obj = json.loads(policy.read_text())
    obj['project']['_version_case_sync']['52']['agiletc'].update(
        version_label='V2.0.8',username='qa',biz_id='dept')
    policy.write_text(json.dumps(obj))
    cfg = config('MIDSCENE_FEISHU_REQUIREMENT_CONFIG')
    cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()),figma_field='design',figma_files=['Mobile'])))
    failed.item.update(simple_name='project')
    failed.item['fields'].append(dict(field_key='design',field_value='https://www.figma.com/design/Mobile/test?node-id=1-2'))
    monkeypatch.setattr(jobs,'actor_from_trusted_username',lambda name:failed.actor)
    monkeypatch.setattr(flow.materials,'discover_figma',lambda *a,**kw:flow.materials.FigmaDesign(
        candidates=[dict(revision=SECTION,members=['2:1','2:2'])]))
    rev = failed.check()['prd_revision']
    assert failed.post(prd_revision=rev,confirmed_notes=NOTES)[0] == 200
    jobs.tick()
    def saved():
        return json.loads(failed.rows()[0]['result'])
    prompt = saved()
    assert prompt['status'] == 'awaiting_design_confirmation', prompt
    assert prompt['confirmation_revision'] == rev
    assert jobs.confirm_figma_section('u',failed.key,rev,SECTION,['2:1'])['status'] == 'queued'
    links = ['https://www.figma.com/design/Mobile/test?node-id=2-1']
    calls = []
    def selected(*args):
        assert args[-1] == dict(revision=SECTION,frames=['2:1'])
        if changed == 'frames' and not calls:
            calls.append('frames')
            raise TimeoutError()
        return flow.materials.FigmaDesign(links=[] if calls and changed == 'selection' else links)
    def generated(config,event,chosen):
        assert config['design_clarifications'] == NOTES and chosen == links
        if changed == 'audit_batch' and not calls:
            calls.append('audit_batch')
            raise TimeoutError()
        calls.append('generated')
        if changed == 'role':
            failed.profile['is_superuser'] = False
        return dict(status='design_completed',source_id='source',design_id='run')
    def sync(cfg, story, policy, fields, headers, design, fetch):
        fetch()
        if changed == 'first_read' and 'first_read' not in calls:
            calls.append('first_read')
            raise TimeoutError()
        policy['_before_case_save']()
        calls.append('sync')
        url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
        if changed == 'rejected':
            raise PermissionError('permission_forbidden')
        if changed in ('commit','unknown'):
            raise TimeoutError()
        failed.item['fields'][1]['field_value'] = url
        if changed in ('link','stale','conflict'):
            raise InterruptedError('write_lost')
        return url
    def finish(cfg, story, name, node, fetch, headers):
        fetch()
        calls.append(node)
        if changed == 'receipt':
            failed.item['workflow_infos']['workflow_nodes'][0]['actual_finish_time'] = 123
            failed.item['current_nodes'] = []
            raise SystemExit('worker_lost')
        return 'completed'
    cases = dict(cases=[dict(id='C1',title='成功推送')],checks=dict(draft_complete=True),
                 coverage=dict(requirements=[dict(source='P1',case_ids=['C1'])]))
    if changed == 'audit':
        cases['cases'] = []
    monkeypatch.setattr(flow.materials,'selected_section',selected)
    monkeypatch.setattr(flow.materials,'verify_bound_frames',lambda *a,**k:None)
    monkeypatch.setattr(flow.generation,'create_design',generated)
    monkeypatch.setattr(jobs.designs,'completed_design',lambda *a:({},dict(result=cases)))
    monkeypatch.setattr(flow,'resolve_case_set',lambda *a:51)
    monkeypatch.setattr(jobs,'_sync_and_writeback',sync)
    monkeypatch.setattr(jobs,'_finish_node',finish)
    def resume():
        assert jobs.read('u', failed.key)['id'] == failed.key
        with pytest.raises(ValueError):
            jobs.confirm_figma_section('u',failed.key,rev,SECTION,['2:1'])
        with jobs.designs._db() as db:
            db.execute('UPDATE requirement_commands SET due=0 WHERE id=?',(failed.key,))
        jobs.tick()
        jobs.tick()
        assert [r['id'] for r in failed.rows()] == [failed.key]
    if changed == 'first_read':
        jobs.tick()
        assert saved()['delivery_checkpoint']['phase'] == 'reading'
        resume()
        assert calls == ['generated','first_read','sync','design']
        assert saved()['status'] == 'completed'
        return
    if changed in ('frames','audit_batch'):
        jobs.tick()
        assert saved()['reason'] == 'TimeoutError'
        resume()
        assert calls == [changed, 'generated','sync','design']
        assert saved()['status'] == 'completed'
        return
    if changed in ('commit','link','receipt','stale','conflict','rejected','unknown'):
        if changed == 'receipt':
            with pytest.raises(SystemExit):
                jobs.tick()
        else:
            jobs.tick()
        assert saved()['delivery_checkpoint']['case_id'] == 51
        assert saved()['design']['design_id'] == 'run'
        if changed == 'rejected':
            assert failed.rows()[0]['due'] == jobs.TERMINAL_DUE
            assert saved()['reason'] == 'permission_forbidden'
            return
        if changed == 'stale':
            failed.data.clauses.append('新的规则')
        url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
        def readback(target, requirement, story_id, draft):
            assert target['case_id'] == 51 and story_id == '71' and draft == cases['cases']
            calls.append('readback')
            if changed == 'unknown':
                raise TimeoutError()
            return None if changed == 'conflict' else url
        monkeypatch.setattr(flow.agiletc, 'readback_bound_case', readback)
        def link(*args, **kwargs):
            assert kwargs.get('prior_url') == url and changed == 'commit'
            failed.item['fields'][1]['field_value'] = url
            calls.append('link')
            return url
        monkeypatch.setattr(jobs,'_sync_and_writeback',link)
        resume()
        if changed == 'unknown':
            assert calls == ['generated','sync','readback']
            assert saved()['status'] == 'command_blocked' and saved()['reason'] == 'TimeoutError'
            return
        assert calls.count('generated') == calls.count('sync') == 1
        if changed in ('stale','conflict'):
            assert saved()['status'] in ('design_inputs_changed','draft_writeback_conflict'), saved()
            assert 'design' not in calls
        else:
            assert saved()['status'] == 'completed' and saved()['agiletc_url'] == url, saved()
            assert calls.count('design') == calls.count('readback') == 1
            assert calls.count('link') == int(changed == 'commit')
        return
    jobs.tick()
    if changed == 'none':
        assert calls == ['generated','sync','design'], saved()
        assert saved()['design_node'] == 'completed' and not saved().get('review_node')
        jobs.tick()
        assert len(calls) == 3
    else:
        assert calls == ['generated'], saved()
        assert saved()['status'] in {'design_inputs_changed','prd_design_coverage_pending','command_blocked'}


@pytest.mark.parametrize('replacement', ['alternate', None])
def test_interrupted_delivery_pins_original_review(version, monkeypatch, replacement):
    run, saved, item, _, calls, _, _ = version
    saved.update(run())
    assert saved['review_node_id'] == 'review'
    saved.pop('review_node')
    saved.pop('design_node')
    saved['delivery_checkpoint'] = dict(phase='submitted', review_node_id='review', case_id=51)
    review = item['workflow_infos']['workflow_nodes'][1]
    if replacement:
        review['id'] = replacement
    else:
        item['workflow_infos']['workflow_nodes'].remove(review)
        item['current_nodes'] = []
    calls.clear()
    result = run()
    assert result['status'] == 'case_review_node_unverified' and not calls
    assert result.get('review_node_id', 'review') == 'review'


@pytest.mark.parametrize('position', ['editor_read', 'second_read', 'edit'])
def test_editor_records_attempt_only_before_sending(monkeypatch, position):
    from test_agiletc_requirement_sync import cases, sample
    connector = flow.agiletc
    events = []
    def emit(*args):
        events.append('emit')
        raise TimeoutError()
    def connect(self):
        if position == 'editor_read' or (events and position == 'second_read'):
            raise TimeoutError()
        events.append('connect')
        return SimpleNamespace(on=lambda *args:None, disconnect=lambda:None, emit=emit), sample()
    monkeypatch.setattr(connector.Editor, '_connect', connect)
    monkeypatch.setattr(connector, '_verified_bound_case', lambda *a: {'productLineId':1})
    with pytest.raises(TimeoutError):
        connector.sync_bound_case(dict(case_id=51, username='qa'), 'url', '71', cases(),
                                  before_save=lambda:events.append('attempt'))
    assert events == {'editor_read': [], 'second_read': ['connect'],
                      'edit': ['connect','connect','attempt','emit']}[position]
