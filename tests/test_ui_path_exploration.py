import copy
import hashlib
import json
import sqlite3

import pytest

from task_server.services import ui_path_exploration as replay

RUN = 'uib_' + '1' * 32
ATTEMPT = '2' * 32


def archived():
    return dict(ui_batch_id=RUN, app_id='app', owner_user_id='owner', attempts=[
        dict(case_id='example', attempt_id=ATTEMPT, platform='android', case_revision='v1',
             execution_progress=dict(version=1, tasks=[{'status': 'failed'}]),
             steps=[dict(label='检查 · EPONE 欢迎页可见', status='passed'),
                    dict(label='点击 · 跳过教程', status='passed'), dict(label='点击 · 返回', status='failed')])
    ], artifacts=[dict(artifact_id='a' * 64, kind='png', attempt_id='other'),
                  dict(artifact_id='b' * 64, kind='png', url='https://bad', attempt_id=ATTEMPT)])


def test_sample_stops_before_binding_and_separates_candidate():
    result = replay.explore(None)
    assert result['read_only'] and result['sample']
    assert result['counts'] == dict(scripts=1, candidates=1, visited=1, blocked=1)
    visited, candidate, blocked = result['paths']
    assert candidate['path'] == ['跳过教程', '返回']
    assert candidate['expected'] and candidate['screenshot'] and candidate['start']
    assert blocked['reason'] == result['stop_reason'] and result['steps'] == 2


def test_loop_and_dynamic_metadata():
    frames = [dict(next(replay._sample()), clock=i, animation=i, dynamic_id=i) for i in range(10)]
    paths, steps, stop = replay._replay(frames)
    assert len(paths) == 1 and steps == 4 and '连续 3 步' in stop
    frames[1]['state'] = '新状态'
    assert len(replay._replay(frames)[0]) == 2


def test_bounds():
    frames = [dict(next(replay._sample()), state=str(i)) for i in range(40)]
    assert replay._replay(frames)[1:] == (20, '达到 20 步上限')
    frames[2]['elapsed_seconds'] = 300
    assert replay._replay(frames)[1:] == (2, '达到 5 分钟上限')


@pytest.mark.parametrize('change', [dict(action='未知按钮'), dict(action='删除'), dict(controls=[]),
                                    *(dict(event=e) for e in replay._STOP)])
def test_zero_actions_on_risk(change):
    paths, steps, stop = replay._replay([dict(next(replay._sample()), **change), next(replay._sample())])
    assert steps == 0 and len(paths) == 1 and paths[0]['status'] == 'blocked' and stop


def test_historical_no_invented_steps_no_cross_attempt():
    raw = archived()
    retry = dict(copy.deepcopy(raw['attempts'][0]), attempt_id='3' * 32, platform='ios')
    raw['attempts'].append(retry)
    before = copy.deepcopy(raw)
    result = replay.explore(raw)
    assert result['counts'] == dict(scripts=1, candidates=0, visited=2, blocked=0)
    assert result['paths'][0]['screenshot'].endswith('b' * 64)
    assert not result['paths'][1]['screenshot']
    assert all(p['path'] == ['跳过教程'] for p in result['paths'])
    assert raw == before
    for attempt in raw['attempts']:
        attempt['execution_progress']['truncated'] = True
    assert replay.explore(raw)['paths'] == []


def test_unknown_prompts_never_returned():
    raw = archived()
    raw['attempts'][0]['steps'][1]['label'] = '点击 · token=private'
    result = replay.explore(raw)
    assert 'private' not in str(result) and result['counts']['blocked'] == 1


def test_pinned_archive_permissions_and_integrity(tmp_path, monkeypatch):
    path = tmp_path / 'archive.db'
    monkeypatch.setenv('TASK_UI_EXECUTION_DB', str(path))
    monkeypatch.setattr(replay, 'require_ui_actor', lambda actor, **kw: dict(user_id=actor))
    raw = json.dumps(archived())
    revision = hashlib.sha256(raw.encode()).hexdigest()
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE batches(ui_batch_id,app_id,owner_user_id)')
        db.execute('INSERT INTO batches VALUES(?,?,?)', (RUN, 'app', 'owner'))
        db.execute('CREATE TABLE ui_report_snapshots(ui_batch_id,report_revision,snapshot_json,status,error)')
        db.execute("INSERT INTO ui_report_snapshots VALUES(?,?,?,'ready','')", (RUN, revision, raw))
    before = path.read_bytes()
    result = replay.from_archive('owner', RUN, revision)
    assert result['revision'] == revision and result['counts']['visited'] == 1
    with pytest.raises(LookupError):
        replay.from_archive('other', RUN, revision)
    with pytest.raises(LookupError):
        replay.from_archive('owner', RUN, '0' * 64)
    with pytest.raises(ValueError):
        replay.from_archive('owner', RUN, '')
    assert path.read_bytes() == before
    with db:
        db.execute("UPDATE ui_report_snapshots SET snapshot_json='{}'")
    with pytest.raises(LookupError):
        replay.from_archive('owner', RUN, revision)
    db.close()


def test_return_requires_observed_control_and_pinned_evidence():
    snapshot = archived()
    steps = snapshot['attempts'][0]['steps']
    steps.insert(2, dict(label='检查 · EPONE 设备页显示返回按钮', status='passed'))
    result = replay.explore(snapshot)
    candidate = result['paths'][1]
    assert candidate['status'] == 'candidate' and candidate['path'] == ['跳过教程', '返回']
    assert candidate['screenshot'].endswith('b' * 64)
    snapshot['artifacts'].pop()
    assert replay.explore(snapshot)['counts']['candidates'] == 0


def test_observed_navigation_supersedes_candidate_without_double_counting():
    snapshot = archived()
    steps = snapshot['attempts'][0]['steps']
    steps.insert(2, dict(label='检查 · EPONE 设备页显示返回按钮', status='passed'))
    steps[-1]['status'] = 'passed'
    result = replay.explore(snapshot)
    assert result['counts'] == dict(scripts=1, candidates=0, blocked=0, visited=2)
    assert result['paths'][-1]['path'] == ['跳过教程', '返回']


def test_stop_on_popup_before_exposing_another_step():
    raw = archived()
    raw['attempts'][0]['steps'][0]['label'] = '检查 · 未知弹窗'
    result = replay.explore(raw)
    assert result['stop_reason'] == '未知弹窗' and result['steps'] == 0


def test_retry_prefix_is_preserved_when_first_edge_is_deduplicated():
    raw = archived()
    retry = dict(copy.deepcopy(raw['attempts'][0]), attempt_id='3' * 32)
    retry['steps'][-1]['status'] = 'passed'
    raw['attempts'].append(retry)
    paths = replay.explore(raw)['paths']
    assert paths[-1]['path'] == ['跳过教程', '返回'] and paths[-1]['attempt_id'] == '3' * 32
