from contextlib import nullcontext
import json

import pytest

from task_server.services import requirement_design, requirement_progress as progress, requirement_intake, business_line_service
from task_server.services import my_test_versions as versions


@pytest.mark.parametrize('newest', ['run_tests', 'design_cases', 'tie', 'debug', 'defect', 'old_only'])
def test_progress_and_cards_must_follow_current_full_run(monkeypatch, newest, tmp_path):
    item = dict(progress=dict(stage='qa', configured=True, version='52'), project='space',
                requirement_id='7', app_id='app')
    api = dict(status='api_passed', api_execution_id='old', api_cases=[{'name': 'old check'}],
               api_evidence_verified=True)
    build = dict(platform='android', package='app', version_name='2.0.6', version_code='61', build_id='b')
    old = dict(id='old-job', app_id='app', updated_at=101, full_lifecycle=True, status='qa_completed',
               qa_report={'planning_version_id': '52'}, lifecycle_execution=dict(
                   app_id='app', planning_version_ids=['52'], builds=[build], joint_api=api))
    new = dict(id='new-job', app_id='app', updated_at=105, planning_version_ids=['52'], status='smoke_pending',
               joint_required=True, builds=[build])
    commands = {'design_cases': old}
    if newest == 'design_cases':
        old_run = dict(old['lifecycle_execution'], id='old-run', updated_at=101)
        commands = {'run_tests': old_run, 'design_cases': dict(new, full_lifecycle=True, lifecycle_execution=new),
                    'qa_report': dict(old, id='old-report', full_lifecycle=False)}
    elif newest != 'old_only':
        intent = {'debug': 'run_api_tests', 'defect': 'regress_build'}.get(newest, 'run_tests')
        commands[intent] = dict(new, updated_at=101 if newest == 'tie' else 105)
    source = {('space', '7'): {'52': commands}}
    profile = {'user_id': 'me', 'permissions': ['ui.view', 'api.view']}
    monkeypatch.setattr(progress, 'require_ui_actor', lambda *_a, **_k: profile)
    monkeypatch.setattr(business_line_service, 'configured_test_application', lambda _: {})
    monkeypatch.setattr(requirement_intake, '_db', lambda: nullcontext(None))
    from task_server.services import daily_case_design
    monkeypatch.setattr(daily_case_design, 'notices', lambda *args: [])
    monkeypatch.setattr(versions, '_receipts', lambda *a, **kw: ({}, source))
    monkeypatch.setattr(versions, '_release_rows', lambda _: [])
    result = progress.read({}, item, [], dict(required_platforms=['android']), preview_materials=lambda *_: [])
    keep = newest in {'debug', 'defect', 'old_only'}
    assert ((result['joint_api'] or {}).get('api_execution_id') == 'old') is keep
    assert (result['next_steps'] == [{'kind': 'qa_finished'}]) is keep
    config = tmp_path / 'config.json'
    config.write_text(json.dumps(dict(user_id='me', project_key='space', app_id='app', work_item_type_key='story')))
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', str(config))
    monkeypatch.delenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY', raising=False)
    profile.update(scope=dict(ui_apps=['app']))
    monkeypatch.setattr(versions, 'require_ui_actor', lambda *_a, **_k: profile)
    monkeypatch.setattr(requirement_design, 'authorized', lambda *_: True)
    monkeypatch.setattr(versions, '_config', lambda *_: None)
    monkeypatch.setattr(versions.project, 'project_headers', lambda: {'X-USER-KEY': 'user'})
    monkeypatch.setattr(versions, 'collect', lambda *_: dict(incomplete=False, versions=[
        dict(project='space', id='52', updated_at=200, requirements=[dict(title='story', id='7', status='todo')])]))

    def cards():
        snapshot = versions.read(dict(username='user'))
        return snapshot['versions'][0]['requirements'][0]['commands']

    assert any('joint_api' in card for card in cards().values()) is keep
    if not keep:
        assert any(card.get('joint_required') for card in cards().values())
    profile['permissions'] = ['ui.view']
    assert all('joint_api' not in card for card in cards().values())
    hidden = progress.read({}, item, [], dict(required_platforms=['android']), preview_materials=lambda *_: [])
    assert hidden['joint_api'] is None and hidden['api_test'] is None
