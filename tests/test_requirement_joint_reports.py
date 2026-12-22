"""Version reporting must read the same archived UI batches and original API cases."""
import base64
import io
import json
import sqlite3
import zipfile

import pytest

from task_server.services import requirement_version_execution as matrix, requirement_version_scope as scope
from task_server.services import requirement_version_report as reports, ui_execution_contract
from task_server.services.operation_attribution import current_actor
from test_requirement_api_joint import work, BUILD, RULE, CFG
from test_review_report_evidence import batch, SMOKE, REGRESSION


@pytest.mark.parametrize('mode,expected', [
    ('verified', 'accepted'), ('failed', 'failed'), ('failure_paused', 'failed'),
    ('failure_both', 'failed'), ('failure_invalid_smoke_status', 'unverified'),
    ('pass_without_regression', 'unverified'), ('failure_missing_smoke', 'unverified'),
    ('failure_missing_archive', 'unverified'), ('failed_bad_remaining', 'unverified'),
    ('policy_changed', 'unverified'), ('job_changed', 'unverified'),
    ('forbidden', 'unverified'), ('wrong_app', 'unverified'), ('case_changed', 'unverified'),
    ('changed_summary', 'unverified'), ('removed_summary', 'unverified'), ('failure_changed_summary', 'unverified'),
])
def test_authorized_nested_receipts(work, tmp_path, monkeypatch, mode, expected):
    original = work.call()
    failed = mode.startswith('fail')
    if failed:
        work.case['status'] = work.evidence['status'] = 'FAILED'
        work.evidence['assertions'][2]['passed'] = False
    work.done()
    receipt = work.call(original)
    assert receipt['status'] == ('api_failed' if failed else 'api_passed')
    previous_dispatch = list(work.dispatch)
    rule = dict(joint_api=dict(RULE, baseline_ids=['new']) if mode == 'policy_changed' else RULE)
    if mode == 'case_changed':
        work.evidence['assertions'][1]['passed'] = False
    if mode.endswith('changed_summary'):
        receipt['api_cases'][0]['assertions_checked'] += 1
    if mode == 'removed_summary':
        receipt.pop('api_cases')
    row = dict(fields=[dict(field_key='planning_version', field_value=[206]),
                       dict(field_key='pf', field_value=[dict(label='Android')])])
    story = dict(id='42', title='余额', scope=scope.resolve(row, {'pf': {'field_name': '平台'}}, rule, '206'),
                 cases=dict(status='ready', count=1), acceptance=dict(stage='验收完成', testing_complete=True))
    command = dict(builds=[BUILD], planning_version_ids=['206'], app_id='app', joint_api=receipt, build_sequence='54',
                   status='joint_api_failed' if failed else 'completed', joint_required=True,
                   smoke=[dict(batches=[dict(platform='android', ui_batch_id=SMOKE)])],
                   remaining=[dict(batches=[dict(platform='android', ui_batch_id=REGRESSION)])])
    if mode in {'failure_paused', 'failure_missing_smoke', 'failure_missing_archive', 'pass_without_regression'}:
        command.pop('remaining')
    if mode in {'failure_both', 'failure_invalid_smoke_status'}:
        command.pop('remaining')
        command['status'] = 'smoke_blocked'
    if mode == 'failed_bad_remaining':
        command['remaining'][0]['batches'][0]['ui_batch_id'] = SMOKE
    parent = dict(selection={'planning_version_id': '206'}, lifecycle_execution=command, full_lifecycle=True)
    batches = {bid: dict(batch(bid), owner_user_id='u', selection={'expected_build': BUILD})
               for bid in (SMOKE, REGRESSION)}
    if mode == 'failure_both':
        batches[SMOKE]['status'] = 'failed'
        batches[SMOKE]['case_attempts'][0]['status'] = 'failed'
    if mode == 'failure_missing_smoke':
        batches.pop(SMOKE)
    if mode == 'failure_missing_archive':
        batches[SMOKE].pop('report_revision')
    monkeypatch.setattr(matrix.requirement_design, '_root', lambda: tmp_path)
    with sqlite3.connect(tmp_path / 'requirement-design.sqlite3') as db:
        db.execute('CREATE TABLE requirement_commands(id,owner,config_key,story,result)')
        db.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?)',
                   ('different' if mode == 'job_changed' else 'job1', 'u', json.dumps(['group', 'app']),
                    '42', json.dumps(parent)))
    monkeypatch.setattr(matrix.my_test_versions, '_release_rows', lambda owner: [])
    monkeypatch.setattr(matrix, 'get_ui_batch', lambda actor, key: batches.get(key))
    profile = dict(work.profile, is_superuser=False, scope={'ui_apps': [] if mode == 'wrong_app' else ['app']},
                   permissions=['ui.view'] if mode == 'forbidden' else ['ui.view', 'api.view'])
    monkeypatch.setattr(ui_execution_contract.identity, 'get_access_profile', lambda username: profile)
    result = matrix.read(current_actor(), 'group', [CFG], {'42': story}, '206', '2.0.6',
                         policies={'group': {'42': rule}})
    assert result['api'][expected] == 1
    outcome = result['coverage']['42']['api']
    assert outcome['status'] == expected
    assert outcome.get('api_execution_id') == ('execution' if expected != 'unverified' else None)
    conclusion = reports._conclusion([story], dict(status='ready', count=0), requested='通过', execution=result)
    assert (conclusion['verdict'] == '通过') == (expected == 'accepted')
    if mode == 'failure_both':
        assert result['summary']['android']['smoke']['failed_batches'] == 1
        assert any('接口回归未通过' in note for note in conclusion['pending'])
        assert not any('因接口失败' in note for note in conclusion['pending'])
    if mode == 'failure_paused':
        assert result['summary']['android']['regression']['missing'] == 1
        assert any('接口回归未通过' in note for note in conclusion['pending'])
        assert any('未启动移动端回归' in note for note in conclusion['pending'])
        exported = reports.word_export(dict(id='206', title='V2.0.6', checked_at=1797120000000,
                                            requirements=[story], execution=result, conclusion=conclusion,
                                            defects=dict(status='ready', count=0), case_count=1))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(exported['base64']))) as document:
            body = document.read('word/document.xml').decode()
        assert '接口失败，未启动' in body and '正式接口回归未通过' in body
        assert '✓ 通过' not in body and '余额' in body
        assert result['coverage']['42']['android']['phases']['regression']['reason'] == 'joint_api_failed'
    else:
        assert 'reason' not in result['coverage']['42']['android']['phases']['regression']
    assert work.dispatch == previous_dispatch
    assert work.service.submit_active_baselines.call_count == 1


@pytest.mark.parametrize('order', ['newer', 'tie', 'restarted'])
def test_version_does_not_adopt_old_pass_while_waiting_for_a_new_build(monkeypatch, tmp_path, order):
    monkeypatch.setattr(matrix.requirement_design, '_root', lambda: tmp_path)
    old = dict(full_lifecycle=True, updated_at=70, lifecycle_execution=dict(
        planning_version_ids=['206'], builds=[BUILD], joint_api=dict(status='api_passed')))
    queued = dict(joint_required=True, status='queued', updated_at=70 if order == 'tie' else 71,
                  selection=dict(planning_version_id='206'))
    rows = [('f', 'design_cases', old), ('r', 'run_tests', queued)]
    with sqlite3.connect(tmp_path/'requirement-design.sqlite3') as db:
        db.execute('CREATE TABLE requirement_commands(id, owner, config_key, story, intent, result)')
        for job, intent, entry in (reversed(rows) if order == 'restarted' else rows):
            db.execute('INSERT INTO requirement_commands VALUES(?,?,?,?,?,?)',
                       (job, 'u', json.dumps(['group','app']), '42', intent, json.dumps(entry)))
    commands = matrix._command_receipts('u','group',{'app'},['42'],'206')
    state = matrix._joint_outcome('u','group','42','206',dict(api='required',required_platforms=['android']),
                                  {},commands,None,None)
    assert state['status'] == 'missing'
