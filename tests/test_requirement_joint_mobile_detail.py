"""Expose only the attempts verified for the selected QA build and actor."""
import pytest

from task_server.services import my_test_versions as versions, ui_execution_service, feishu_project_defects

BATCH = 'uib_' + '5' * 32
BUILD = dict(id='build-a', code='526', version='2.0.6', package='app')


def get(monkeypatch, **change):
    attempts = [dict(case_id='case', attempt_id='try_' + str(n), attempt_no=n, platform='android',
                     status='failed', job_id='job' + str(n)) for n in (1, 2)]
    batch = dict(ui_batch_id=BATCH, owner_user_id='me', app_id='app', status='failed',
                 execution_settled=True, report_status='ready', report_revision='a'*64,
                 snapshots=[dict(case_id='case', case_name='重复领取', secret='must-not-leak')],
                 selection={'expected_build':dict(environment='qa', build_id='build-a', version_code='526',
                                                  package='app', version_name='2.0.6')}, case_attempts=attempts)
    batch.update(change)
    monkeypatch.setattr(ui_execution_service, 'get_ui_batch', lambda actor, name:batch)
    monkeypatch.setattr(feishu_project_defects, 'batch_review', lambda b:{})
    return versions._batch({'user_id':'me'}, {'app'}, BATCH, 'android', BUILD)


def test_story_uses_latest_attempt_and_the_exact_archive(monkeypatch):
    result = get(monkeypatch)
    assert result['case_counts']['failed'] == 1
    assert result['executed_titles'] == ['重复领取']
    assert result['report_revision'] == 'a'*64
    assert result['concerns'] == [dict(title='重复领取',status='failed',attempt_id='try_2')]
    assert 'must-not-leak' not in str(result)


@pytest.mark.parametrize('change', [dict(report_revision='invalid'), dict(report_status='failed'),
                                     dict(execution_settled=False)])
def test_story_does_not_link_unsettled_or_unarchived_failures(monkeypatch, change):
    result = get(monkeypatch, **change)
    assert result.get('report_revision') is None
    assert all('attempt_id' not in row for row in result.get('concerns', []))


def test_story_foreign_owner_never_supplies_attempts(monkeypatch):
    assert get(monkeypatch,owner_user_id='other') is None
