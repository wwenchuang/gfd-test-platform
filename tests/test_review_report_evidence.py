"""Release reports must use evidence from the right build, phase and review revision."""
import pytest

from task_server.services import requirement_qa_report as qa
from task_server.services import requirement_version_execution as execution
from task_server.services import requirement_version_report as version


CFG = dict(project_key='space', app_id='app')
SCOPE = dict(requirement_id='7', proof=dict(project_key='space', planning_version_ids=['102']),
             platform='android', package='app', version='2.0.5', code='59', build='524', message_id='notice')
SMOKE, REGRESSION, NEW = ('uib_' + k*32 for k in '123')


def batch(bid, rank=1):
    return dict(ui_batch_id=bid, owner_user_id='owner', app_id='app', status='passed', execution_settled=True,
                report_status='ready', report_revision='a'*64, created_ns=rank, finished_ns=10_000_000,
                selection=dict(expected_build=dict(environment='qa', build_id='notice', version_name='2.0.5',
                                                   version_code='59', package='app')),
                case_attempts=[dict(status='passed', platform='android', job_id='job', case_id='case')])


def requirement(batches, regression=REGRESSION):
    releases = [(SCOPE, 'passed', SMOKE, regression, True)]
    return qa.summarize(CFG,'owner','7','102',['android'], releases, {}, batches.get)


def summarize(rows, batches):
    return execution.summarize('owner','space','102','2.0.5',['7'],{'app':dict(android='app')},
                               rows,[],batches.get)


def test_duplicate_smoke_never_fulfils_regression():
    # submit_design can return the original smoke when the plan has no remaining cases.
    batches = {SMOKE:batch(SMOKE)}
    report = requirement(batches, SMOKE)
    assert not report['accepted']
    assert report['platforms'][0]['smoke']['status']=='passed'
    assert report['platforms'][0]['regression']['status']=='unverified'
    result = summarize([(SCOPE,'passed',SMOKE,SMOKE,True)], batches)
    assert result['summary']['android']['smoke']['verified']==1
    assert result['summary']['android']['regression']['unverified']==1
    assert result['summary']['android']['regression']['case_counts']['passed']==0


@pytest.mark.parametrize('bad', ['id', 'version_code','missing_code','preflight','no_business'])
def test_contradictory_evidence_cannot_complete_qa(bad):
    row=batch(REGRESSION)
    if bad=='id':
        row['ui_batch_id']=NEW
    elif bad=='version_code':
        row['selection']['expected_build']['version_code']='60'
    elif bad=='missing_code':
        row['selection']['expected_build'].pop('version_code')
    elif bad=='preflight':
        row['case_attempts'][0]['block_code']='fixture_preflight'
    else:
        row['case_attempts'][0]['result']={'business_executed':False}
    report=requirement({SMOKE:batch(SMOKE),REGRESSION:row})
    assert not report['accepted']
    result=report['platforms'][0]['regression']
    if bad in ('preflight','no_business'):
        assert result['case_counts']['blocked']==1 and result['passed']==0
    else:
        assert result=={'status':'unverified'}


def test_new_review_cannot_borrow_older_regression_of_the_same_build():
    rows=[(dict(SCOPE,revision='new'),'smoke_running',NEW,None,True),
          (dict(SCOPE,revision='old'),'passed',SMOKE,REGRESSION,True)]
    result=summarize(rows,{SMOKE:batch(SMOKE), REGRESSION:batch(REGRESSION,2), NEW:batch(NEW,3)})
    android=result['coverage']['7']['android']
    assert android['phases']['smoke']['id']==NEW
    assert android['phases']['regression']=={'status':'missing'}
    assert android['references'][0]['phases']['regression']['id']==REGRESSION


def conclusion(metric=None, requested='通过'):
    requirements=[dict(title='模型', acceptance=dict(stage='验收完成',testing_complete=True),
                       cases=dict(status='ready',count=1))]
    cell=dict(verified=1,missing=0,unverified=0,incomplete=0,failed_batches=0,
              case_counts=dict(passed=1,failed=0,blocked=0,not_run=0,incomplete=0))
    if metric:
        (cell if metric in cell else cell['case_counts'])[metric]=1
    data=dict(summary={p:{k:cell for k in execution.PHASES} for p in execution.PLATFORMS},issues=[])
    return version._conclusion(requirements,dict(status='ready',count=0),requested=requested,execution=data)


@pytest.mark.parametrize('metric',['failed_batches','missing','unverified','failed','not_run','blocked','incomplete'])
def test_manual_pass_does_not_disguise_execution_risk(metric):
    result=conclusion(metric)
    assert result['verdict']=='待确认'
    assert result['pending']
    assert '测试完成，验收已完成' != result['title']


def test_clean_execution_allows_requested_pass_and_conservative_verdicts_still_win():
    assert conclusion()['verdict']=='通过'
    assert conclusion('failed','不通过')['verdict']=='不通过'
    assert conclusion('blocked','待确认')['verdict']=='待确认'
    assert conclusion('not_run',None)['verdict']=='待确认'


@pytest.mark.parametrize('bad', ['phase', 'build_id', 'platform'])
def test_command_receipt_cannot_relabel_smoke_or_other_build_as_regression(bad):
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}
    build = dict(rows[SMOKE]['selection']['expected_build'], platform='android')
    context = dict(build, phase='remaining')
    context[bad] = {'phase': 'smoke', 'build_id': 'other', 'platform': 'ios'}[bad]
    command = dict(app_id='app', planning_version_ids=['102'], builds=[build],
                   smoke=[dict(batches=[dict(ui_batch_id=SMOKE, platform='android')])],
                   remaining=[dict(build_context=context, batches=[dict(ui_batch_id=REGRESSION, platform='android')])])
    report = qa.summarize(CFG,'owner','7','102',['android'],[],command,rows.get)
    assert report['accepted'] is False
    assert report['platforms'][0]['regression']['status'] != 'passed'
    result = execution.summarize('owner','space','102','2.0.5',['7'],{'app':dict(android='app')},
                                 [],[('7','app',command)],rows.get)
    assert result['summary']['android']['regression']['verified'] == 0


def test_version_uses_nested_lifecycle_receipt_only_for_same_project_version_and_app(tmp_path, monkeypatch):
    import json
    import sqlite3
    monkeypatch.setattr(execution.requirement_design, '_root', lambda: tmp_path)
    nested=dict(planning_version_ids=['102'], app_id='app', smoke=[dict(batches=[dict(platform='android',ui_batch_id=SMOKE)])])
    parent=dict(selection=dict(planning_version_id='102'), lifecycle_execution=nested, full_lifecycle=True)
    with sqlite3.connect(tmp_path / 'requirement-design.sqlite3') as db:
        db.execute('CREATE TABLE requirement_commands(owner,config_key,story,result)')
        for item in (parent,dict(parent,planning_version_ids=['101']),
                     dict(parent,lifecycle_execution=dict(nested,app_id='else')),
                     dict(parent,lifecycle_execution=dict(nested,planning_version_ids=['101'])),
                     dict(parent,lifecycle_execution=dict(nested,planning_version_ids=['101','102']))):
            db.execute('INSERT INTO requirement_commands VALUES (?,?,?,?)',
                       ('owner',json.dumps(['space','app']),'7',json.dumps(item)))
    assert execution._command_receipts('owner','space',{'app'},['7'],'102') == [('7','app',nested)]


def test_same_platform_conflicting_commands_are_not_merged():
    command = {'smoke':[{'batches':[dict(platform='android',ui_batch_id=SMOKE),
                                    dict(platform='android',ui_batch_id=NEW)]}],
               'remaining':[{'batches':[dict(platform='android',ui_batch_id=REGRESSION)]}]}
    phases = qa.command_batches(command, dict(platform='android'))
    assert phases['smoke'] == []


def test_finished_batch_with_unverified_status_keeps_execution_pending():
    smoke = batch(SMOKE)
    smoke.pop('finished_ns')
    result = summarize([(SCOPE,'passed',SMOKE,REGRESSION,True)], {SMOKE:smoke,REGRESSION:batch(REGRESSION)})
    assert result['summary']['android']['smoke']['incomplete'] == 1


@pytest.mark.parametrize('source', ['release', 'command'])
def test_ios_package_cannot_pass_android_qa_even_with_matching_batch(source):
    cfg = dict(CFG, qa_packages={'android': 'app', 'ios': 'ios-only'})
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}
    for row in rows.values():
        row['selection']['expected_build']['package'] = 'ios-only'
    releases = [(dict(SCOPE, package='ios-only'), 'passed', SMOKE, REGRESSION, True)]
    command = dict(app_id='app', planning_version_ids=['102'],
                   builds=[dict(rows[SMOKE]['selection']['expected_build'], platform='android')],
                   smoke=[dict(batches=[dict(ui_batch_id=SMOKE, platform='android')])],
                   remaining=[dict(batches=[dict(ui_batch_id=REGRESSION, platform='android')])])
    evidence = qa.summarize(cfg, 'owner', '7', '102', ['android'], releases if source == 'release' else [],
                            command if source == 'command' else {}, rows.get)
    assert not evidence['accepted']
    assert not evidence['platforms'][0]['smoke'].get('id')


@pytest.mark.parametrize(('ios_version', 'expected'), [('2.0.6', False), ('V2.0.5', True)])
def test_cross_platform_build_versions_must_agree_before_auto_acceptance(ios_version, expected):
    receipts = {}
    rows = []
    for platform, name, ids in [('android', '2.0.5', (SMOKE, REGRESSION)), ('ios', ios_version, (NEW, 'uib_' + '4'*32))]:
        scope = dict(SCOPE, platform=platform, version=name)
        rows.append((scope, 'passed', *ids, True))
        for key in ids:
            record = batch(key)
            record['selection']['expected_build']['version_name'] = name
            record['case_attempts'][0]['platform'] = platform
            receipts[key] = record
    report = qa.summarize(CFG, 'owner', '7', '102', ['android', 'ios'], rows, {}, receipts.get)
    assert all(p['regression']['status'] == 'passed' for p in report['platforms'])
    assert report['accepted'] is expected


def run_command(*, sequence='524'):
    build = dict(batch(SMOKE)['selection']['expected_build'], platform='android')
    return dict(app_id='app', planning_version_ids=['102'], build_sequence=sequence, builds=[build],
                smoke=[dict(batches=[dict(ui_batch_id=SMOKE, platform='android')])],
                remaining=[dict(batches=[dict(ui_batch_id=REGRESSION, platform='android')])])


@pytest.mark.parametrize('rank, conflict', [(1, False), (None, True), (3, True), (6, True)])
def test_bound_command_preserves_older_defects_but_never_accepts_unresolved_competing_batches(rank, conflict):
    rows = {SMOKE: batch(SMOKE, 3), REGRESSION: batch(REGRESSION, 4), NEW: batch(NEW, rank)}
    rows[NEW]['status'] = 'failed'
    rows[NEW]['case_attempts'][0]['status'] = 'failed'

    def review(record):
        return {'attempts': [{'status': 'submitted', 'issue_id': 39}] if record['ui_batch_id'] == NEW else []}

    report = qa.summarize(CFG, 'owner', '7', '102', ['android'], [(SCOPE, 'failed', NEW, None, True)],
                          run_command(), rows.get, review_batch=review)
    row, = report['platforms']
    assert row['smoke']['id'] == SMOKE and row['regression']['id'] == REGRESSION
    assert row['installed'] is None
    assert row['build'] == '524'
    assert report['issue_ids'] == ['39']
    assert report['execution_source_conflict'] is row['source_conflict'] is conflict
    assert report['accepted'] is not conflict


def test_absent_platform_in_explicit_command_does_not_inherit_history():
    ios = 'uib_' + '4' * 32
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION), NEW: batch(NEW), ios: batch(ios)}
    for key in (NEW, ios):
        rows[key]['case_attempts'][0]['platform'] = 'ios'
    releases = [(dict(SCOPE, platform='ios'), 'passed', NEW, ios, True)]
    report = qa.summarize(CFG, 'owner', '7', '102', ['android', 'ios'], releases, run_command(), rows.get)
    assert not report['accepted']
    android, ios = report['platforms']
    assert android['build'] == '524' and android['regression']['id'] == REGRESSION
    assert ios['smoke']['status'] == ios['regression']['status'] == 'not_run'
    assert ios['installed'] is None


@pytest.mark.parametrize('missing', [False, True])
def test_identical_smoke_keeps_installation_but_never_supplies_missing_command_regression(missing):
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}
    command = run_command(sequence=None)
    if missing:
        command.pop('remaining')
    report = qa.summarize(CFG, 'owner', '7', '102', ['android'], [(SCOPE, 'passed', SMOKE, REGRESSION, True)],
                          command, rows.get)
    row, = report['platforms']
    assert row['installed'] is True and row['build'] == '524'
    assert report['accepted'] is not missing
    assert row['regression']['status'] == ('not_run' if missing else 'passed')


def test_multiple_command_builds_on_one_platform_are_not_auto_selected():
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}
    receipt = run_command()
    receipt['builds'].append(dict(receipt['builds'][0], build_id='another'))
    report = qa.summarize(CFG, 'owner', '7', '102', ['android'], [], receipt, rows.get)
    assert not report['accepted']
    assert report['execution_source_conflict']


def test_unreadable_smoke_cannot_attest_to_installation():
    rows = {REGRESSION: batch(REGRESSION)}
    report = qa.summarize(CFG, 'owner', '7', '102', ['android'], [(SCOPE, 'passed', SMOKE, REGRESSION, True)],
                          run_command(), rows.get)
    assert not report['accepted']
    assert report['platforms'][0]['installed'] is None


def test_newer_qa_package_without_batches_does_not_inherit_green_status():
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}
    releases = [(dict(SCOPE, build='526', message_id='next'), 'queued', None, None, False)]
    report = qa.summarize(CFG, 'owner', '7', '102', ['android'], releases, run_command(), rows.get)
    assert report['execution_source_conflict']
    assert not report['accepted']
    assert report['platforms'][0]['build'] == '524'
