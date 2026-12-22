"""Offline workbench receipt and evidence boundary checks."""
import pytest

from task_server.services import my_test_versions as versions, requirement_progress as progress
from task_server.services import ui_execution_service as execution, feishu_project_defects as defects

A, B = ('uib_' + v*32 for v in 'ab')
BUILD = dict(build_id='notice', package='ios-app', version_name='2.0.8', version_code='84', environment='qa')


def command():
    return dict(app_id='app', planning_version_ids=['v'], builds=[dict(BUILD, platform='ios')],
                smoke=[dict(batches=[dict(platform='ios', ui_batch_id=A)])],
                remaining=[dict(batches=[dict(platform='ios', ui_batch_id=B)])])


@pytest.fixture
def batches(monkeypatch):
    data = {k: dict(ui_batch_id=k, app_id='app', owner_user_id='me', execution_settled=True,
                    status='passed', finished_ns=100, report_status='ready', report_revision='a'*64,
                    selection={'expected_build':dict(BUILD)},
                    case_attempts=[{'platform':'ios','case_id':k,'job_id':'job','status':'passed'}]) for k in (A,B)}
    monkeypatch.setattr(execution,'get_ui_batch',lambda actor, bid:data.get(bid))
    monkeypatch.setattr(defects,'batch_review',lambda batch:None)
    return data


def runs(commands, releases=()):
    return versions._runs({'user_id':'me'}, releases, 'p', {'app'}, {'app': {'ios': 'ios-app', 'android': 'app'}}, 'item', 'v', commands)


@pytest.mark.parametrize('intent', ['run_tests','regress_build','design_cases'])
def test_lifecycle_and_replay_batches_are_not_lost(batches, intent):
    receipt=command()
    if intent=='design_cases':
        receipt=dict(full_lifecycle=True,selection={'planning_version_id':'v'}, app_id='app',
                     lifecycle_execution=receipt)
    rows = runs({intent:receipt})
    assert len(rows)==1 and rows[0]['platform']=='ios'
    assert rows[0]['batches']['smoke']['id']==A
    assert rows[0]['batches']['regression']['id']==B
    assert rows[0]['batches']['regression']['archived'] is True


@pytest.mark.parametrize('key', ['environment','build_id','version_name','version_code','package',
                                'owner_user_id','app_id','ui_batch_id','platform'])
def test_mismatch_hides_batch_link_and_cannot_become_pass(batches,key):
    row = batches[B]
    if key in BUILD:
        row['selection']['expected_build'][key]='other'
    elif key=='platform':
        row['case_attempts'][0]['platform']='android'
    else:
        row[key]='other'
    run, = runs({'run_tests':command()})
    assert 'regression' not in run['batches']
    assert run['unverified']==['regression']
    assert progress.next_steps({'version':'v','configured':True,'stage':'qa'},[run],None)==[{'kind':'verify_build'}]


def test_duplicate_smoke_is_not_regression(batches):
    receipt=command()
    receipt['remaining']=receipt['smoke']
    run,=runs({'run_tests':receipt})
    assert list(run['batches'])==['smoke']
    assert run['unverified']==['regression']


def test_older_batch_from_other_version_does_not_hide_current_command(batches):
    release = dict(message_id='old',package='ios-app',platform='ios',version='2.0.7',
                   requirement_id='item',proof=dict(project_key='p',planning_version_ids=['v']))
    results=runs({'run_tests':command()},[(release,'failed',None,None,False)])
    assert {r['version'] for r in results}=={'2.0.7','2.0.8'}


def test_contradictory_nested_scope_and_unapproved_commands_do_not_bind(batches):
    outer = dict(selection={'planning_version_id':'other'},app_id='app',full_lifecycle=True,
                 lifecycle_execution=command())
    assert runs({'design_cases':outer})==[]
    assert runs({'design_cases':command()})==[]


def test_no_report_is_not_ready_or_qa_complete(batches):
    batches[B]['report_status']='failed'
    rows=runs({'run_tests':command()})
    assert rows and rows[0]['batches']['regression']['report_status']=='failed'
    assert progress.next_steps({'version':'v','configured':True,'stage':'qa'},rows,None)[0]['kind']=='check_execution'


def test_cancelled_is_not_a_report_ready_to_submit():
    row = dict(platform='ios',batches={'smoke':dict(id=A, status='cancelled', settled=True)})
    assert progress.next_steps({'version':'v','configured':True,'stage':'qa'},[row],None)[0]['kind']=='check_execution'
