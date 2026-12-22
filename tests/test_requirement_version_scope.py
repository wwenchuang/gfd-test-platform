"""Read-only, current-version applicability and evidence across report and export."""
import base64
import io
import json
import sqlite3
import zipfile

import pytest

from task_server.services import requirement_version_execution as matrix, requirement_version_report as reports
from test_requirement_version_report import CONFIG, KIND, LINK, VERSION, field, item
from test_review_report_evidence import batch, REGRESSION, SCOPE, SMOKE, run_command

STORY = '7'
VERSION_ID = '102'
SCHEMA = {'surface': {'field_name': '平台'}}
NO_API = {'joint_api': {'planning_version_id': VERSION_ID, 'applicable': False, 'reason': '仅本地页面排版'}}
DEFECTS = dict(status='ready', count=0)


def resolve(labels, policy=None, versions=None, schema=None):
    from task_server.services import requirement_version_scope
    row = item(STORY, 'story', '标题中的 Android、接口都不能替代测试范围',
               [field('planning_version', versions or [102]), field('surface', labels)])
    return requirement_version_scope.resolve(row, schema or SCHEMA, policy or {}, VERSION_ID)


def story(scope):
    return dict(id=STORY, title='测试需求', scope=scope, cases=dict(status='ready', count=1),
                acceptance=dict(stage='验收完成', testing_complete=True))


def summarize(row, *, rows=None, commands=(), **kwargs):
    rows = rows or []
    return matrix.summarize('owner', 'space', VERSION_ID, '2.0.5', {STORY: row},
                            {'app': dict(android='app', ios='app')}, rows, commands,
                            {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}.get, **kwargs)


@pytest.mark.parametrize('platforms,android,ios', [
    (['android'], 'missing', 'not_applicable'), (['ios'], 'not_applicable', 'missing'),
    (['android','ios'], 'missing', 'missing'), ([], 'scope_unknown', 'scope_unknown'),
    (['android','pad'], 'scope_unknown', 'scope_unknown'),
])
def test_only_required_mobile_cells_count_as_gaps(platforms, android, ios):
    result = summarize(dict(required_platforms=platforms))
    for platform, status in [('android', android), ('ios', ios)]:
        for key in matrix.PHASES:
            assert result['coverage'][STORY][platform]['phases'][key]['status'] == status
            stats = result['summary'][platform][key]
            assert stats['missing'] == stats['required'] == int(status == 'missing')
            if status != 'missing':
                assert stats[status] == 1


@pytest.mark.parametrize('values,policy,versions,state', [
    ([{'label': 'Android'}], NO_API, [102], 'confirmed'),
    (['Android'], {'required_platforms':['ios']}, [102], 'conflict'),
    (None, {'required_platforms':['android']}, [102], 'unknown'),
    ([], {'required_platforms':['android'], 'planning_version_id':'99'}, [102], 'unknown'),
    (None, {'required_platforms':['ios'], 'planning_version_id':'102'}, [102], 'confirmed'),
    (['Android'], NO_API, [102, 103], 'unknown'),
    (['iOS','服务端'], NO_API, [102], 'unknown'),
    (['API'], NO_API, [102], 'conflict'),
    (['API'], {}, [102], 'confirmed'),
])
def test_current_story_and_sufficient_scope_are_mandatory(values, policy, versions, state):
    scope = resolve(values, policy, versions)
    assert scope['status'] == state
    if state != 'confirmed':
        result = summarize(story(scope))
        assert result['summary']['ios']['smoke']['scope_' + state] == 1
        assert reports._conclusion([story(scope)], DEFECTS, requested='通过', execution=result)['verdict'] != '通过'


def test_duplicate_platform_fields_disagree_and_opaque_option_keys_do_not_guess():
    schema = {'surface': {'field_name':'平台'}, 'other':{'field_name':'测试平台'}}
    assert resolve(['iOS'], schema=schema)['status'] != 'confirmed'
    assert resolve([{'value':'opaque'}])['status'] == 'unknown'


def test_history_for_excluded_platform_stays_visible_without_substituting_for_ios():
    req = story(resolve(['iOS'], NO_API))
    result = summarize(req, rows=[(SCOPE, 'passed', SMOKE, REGRESSION, True)])
    evidence = result['coverage'][STORY]['android']
    assert evidence['phases']['smoke']['status'] == 'not_applicable'
    assert evidence['references'][0]['phases']['smoke']['id'] == SMOKE
    assert result['summary']['android']['smoke']['verified'] == 0
    assert result['summary']['ios']['smoke']['missing'] == 1


def test_formal_mobile_results_and_explicit_api_exclusion_allow_manual_pass():
    req = story(resolve(['Android'], NO_API))
    result = summarize(req, rows=[(SCOPE, 'passed', SMOKE, REGRESSION, True)])
    assert result['api']['not_applicable'] == 1
    assert reports._conclusion([req], DEFECTS, requested='通过', execution=result)['verdict'] == '通过'


@pytest.mark.parametrize('labels,api_state', [(['API'], 'missing'), (['Android'], 'scope_unknown')])
def test_debug_command_cannot_close_api_gap_or_confirm_scope(labels, api_state):
    req = story(resolve(labels, {'api_test':{'paths':{'/test':'debug'}}}))
    debug = dict(run_command(), api_execution_type='debug', api_execution_source='online_debug',
                 api_evidence_verified=True, status='api_passed')
    result = summarize(req, commands=[(STORY, 'app', debug)], rows=[(SCOPE, 'passed', SMOKE, REGRESSION, True)])
    assert result['coverage'][STORY]['api']['status'] == api_state
    assert result['api']['accepted'] == 0
    assert reports._conclusion([req], DEFECTS, requested='通过', execution=result)['verdict'] == '待确认'


@pytest.mark.parametrize('issue', ['ok', 'wrong_batch', 'failed', 'no_access', 'wrong_revision'])
def test_formal_api_must_recheck_local_original_and_match_mobile_stage_ids(issue):
    req = story(resolve(['Android', 'API']))
    command = run_command()
    joint = dict(api_execution_id='api-run', api_evidence_verified=True, api_execution_type='baseline_regression',
                 api_cases=[dict(execution_case_id='case1', status='FAILED' if issue == 'failed' else 'PASSED')],
                 api_execution_source='baseline_regression', status='api_failed' if issue == 'failed' else 'api_passed')
    command['joint_api'] = joint
    if issue == 'wrong_batch':
        command['remaining'][0]['batches'][0]['ui_batch_id'] = 'uib_' + 'e'*32
    calls = []
    def check(receipt, **target):
        calls.append(target)
        assert receipt is joint
        assert target == dict(project='space', story='7', app_id='app', version_id=VERSION_ID, builds=command['builds'])
        return dict(joint, api_evidence_verified=issue != 'wrong_revision')
    result = summarize(req, commands=[(STORY, 'app', command)], verify_api=None if issue == 'no_access' else check,
                       rows=[(SCOPE, 'passed', SMOKE, REGRESSION, True)])
    status = {'ok':'accepted', 'failed':'failed'}.get(issue, 'unverified')
    assert result['api'][status] == 1
    assert result['coverage'][STORY]['api']['status'] == status
    assert len(calls) == int(issue not in ('wrong_batch', 'no_access'))
    verdict = reports._conclusion([req], DEFECTS, requested='通过', execution=result)['verdict']
    assert (verdict == '通过') is (issue == 'ok')


def test_feishu_report_query_selects_declared_field_and_docx_has_the_same_denominators():
    def post(path, payload):
        if path.endswith(f'/{KIND}/query'):
            return {'data': [item(VERSION, KIND, '智小白3D-V2.0.5')]}
        if path.endswith('/field/all'):
            return {'data': [dict(field_key='surface', field_name='平台')]}
        rows = []
        if '/story/' in path:
            assert 'surface' in payload['fields']
            rows = [item(STORY, 'story', '图片展示', [field('planning_version',[VERSION]),
                                                  field('surface',[dict(label='Android')])])]
        return {'data': rows, 'pagination': {'total': len(rows)}}
    result = reports.collect(reports.command_reference('生成版本测试报告 '+LINK), [CONFIG], post=post, headers={},
                             policies={}, defect_kind=lambda _: 'issue', read_cases=lambda _: None,
                             load_execution=lambda project, groups, stories, version, target:
                                 matrix.summarize('owner', project, version, target, stories, {}, [], [], lambda _: None))
    report = result['version_report']
    assert report['requirements'][0]['scope']['source'] == 'feishu'
    assert any('2 处' in note for note in report['conclusion']['pending'])
    data = reports.word_export(report)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(data['base64']))) as doc:
        body = doc.read('word/document.xml').decode()
    assert '不适用' in body and '范围待确认' in body and '接口' in body
    assert '4 处' not in body and '2 处' in body


def test_nested_execution_keeps_its_own_api_receipt_and_owner(monkeypatch, tmp_path):
    monkeypatch.setattr(matrix.requirement_design, '_root', lambda: tmp_path)
    run = dict(run_command(), joint_api={'api_target': {'job_id':'this-command'}})
    parent = dict(selection={'planning_version_id': VERSION_ID}, full_lifecycle=True,
                  joint_api={'api_target': {'job_id':'stale'}}, lifecycle_execution=run)
    with sqlite3.connect(tmp_path/'requirement-design.sqlite3') as db:
        db.execute('CREATE TABLE requirement_commands(id,owner,config_key,story,result)')
        for owner, record in [('owner', parent), ('other',parent), ('owner',dict(parent, planning_version_ids=['99']))]:
            db.execute('INSERT INTO requirement_commands VALUES(?,?,?,?,?)',
                       ('this-command',owner,json.dumps(['space','app']),STORY,json.dumps(record)))
    [(story_id, app, command)] = matrix._command_receipts('owner','space',{'app'},[STORY],VERSION_ID)
    assert (story_id, app) == ('7','app')
    assert command['joint_api'] == run['joint_api']
    assert command['_job_id'] == 'this-command'


def test_even_a_valid_api_record_for_another_package_must_not_be_reused():
    req = story(resolve(['Android','API']))
    command = run_command()
    command['builds'][0]['package'] = 'different-app'
    command['joint_api'] = dict(api_execution_id='elsewhere', api_evidence_verified=True,
                                api_execution_type='baseline_regression', api_execution_source='baseline_regression',
                                status='api_passed')
    result = summarize(req, commands=[(STORY, 'app', command)], rows=[(SCOPE, 'passed', SMOKE, REGRESSION, True)],
                       verify_api=lambda *_args, **_kwargs: command['joint_api'])
    assert result['api']['unverified'] == 1


def test_missing_required_summary_does_not_permit_completion():
    req = story(resolve(['Android'], NO_API))
    result = summarize(req, rows=[(SCOPE, 'passed', SMOKE, REGRESSION, True)])
    result['summary']['android']['regression'].update(required=0, verified=0)
    assert reports._conclusion([req], DEFECTS, requested='通过', execution=result)['verdict'] != '通过'


def test_interface_scope_survives_unknown_mobile_scope():
    rule = dict(planning_version_id=VERSION_ID, project_id='api-project', source_revision_id='source-1',
                environment_revision_id='env-qa', base_url='https://api.qa.example.test', baseline_ids=['base1'])
    req = story(resolve(None, {'joint_api': rule}))
    result = summarize(req)
    assert result['summary']['ios']['smoke']['scope_unknown'] == 1
    assert result['api']['required'] == result['api']['missing'] == 1


def test_direct_frozen_platform_rows_must_not_hide_unknown_interface_scope():
    req = story({})
    req['required_platforms'] = ['android']
    result = summarize(req, rows=[(SCOPE, 'passed', SMOKE, REGRESSION, True)])
    assert result['api']['scope_unknown'] == 1
    assert reports._conclusion([req], DEFECTS, requested='通过', execution=result)['verdict'] != '通过'


def test_new_command_for_same_build_without_joint_receipt_cannot_borrow_older_approval():
    req = story(resolve(['Android', 'API']))
    old = dict(run_command(), joint_api=dict(api_execution_id='old', api_evidence_verified=True,
                                             api_execution_type='baseline_regression',
                                             api_execution_source='baseline_regression', status='api_passed'))
    # Commands are read in descending creation order. Newer command may reuse UI stages.
    result = summarize(req, commands=[(STORY, 'app', run_command()), (STORY, 'app', old)],
                       verify_api=lambda *_a, **_k: old['joint_api'])
    assert result['api']['accepted'] == 0
    assert reports._conclusion([req], DEFECTS, requested='通过', execution=result)['verdict'] != '通过'
