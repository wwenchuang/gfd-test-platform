"""Offline adoption checks. Use real source storage, gate and workbench lookup."""
from collections import Counter
import json
import os
from pathlib import Path
import socket
import sqlite3
from types import SimpleNamespace

import pytest

from task_server.services import verified_design_adoption as adoption
from task_server.services import operation_attribution, requirement_coverage as cv
from task_server.services import requirement_design as d, feishu_development_design as dev
from task_server.services import requirement_design_model as model

OWNER = 'user1'
USER = 'operator'
STORY = '10001'
VERSION = '20002'
PNG = b'\x89PNG\r\n\x1a\nexample'


def _save(path, value):
    path.write_bytes(adoption._encode(value))
    path.chmod(0o600)


def _read(path):
    return json.loads(path.read_bytes())


def _forbid(*args, **kwargs):
    pytest.fail('Network, models and worker launches are forbidden in these tests')


@pytest.fixture
def bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(socket.socket, 'connect', _forbid)
    monkeypatch.setattr(model, 'generate', _forbid)
    monkeypatch.setattr(model, '_call', _forbid)
    monkeypatch.setattr(adoption, '_OPERATOR_UID', os.geteuid())
    monkeypatch.setattr(adoption.ai_skill_service, 'load_ai_skill_prompt', lambda name: name)
    monkeypatch.setattr(d.identity, 'get_access_profile', lambda user: dict(
        username=user, user_id=OWNER, status='active', is_superuser=True, display_name='Tester'))
    root = tmp_path.resolve() / STORY
    work = root / 'work'
    work.mkdir(parents=True, mode=0o700)
    root.chmod(0o700)
    cfg = dict(user_id=OWNER, username=USER, mode='development_design', work_item_type_key='story',
               app_id='com.example', project_key='proj', figma_files=['demo'], figma_field='design', prd_field='wiki')
    for var, data in [('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', [cfg]), ('MIDSCENE_REQUIREMENT_COMMAND_POLICY', {})]:
        _save(tmp_path / var, data)
        monkeypatch.setenv(var, str(tmp_path / var))
    target = dict(story=STORY, version=VERSION, title='分组筛选', prd_sha256='1' * 64,
                  prd_field='wiki', prd_only=True)
    _save(root / 'target.json', target)
    (root / 'driver.py').write_bytes(b'MAX_CALLS=180\nraise AssertionError()')
    (root / 'driver.py').chmod(0o600)
    driver = adoption._sha((root / 'driver.py').read_bytes())
    event = dict(source='feishu-project:proj', app_id=cfg['app_id'], revision='a' * 64,
                 requirement_id=STORY, title=target['title'], acceptance_criteria=['选择蓝色后只显示蓝色组'])
    image = SimpleNamespace(sha256=adoption._sha(PNG), png=PNG, caption='筛选')
    src = dict(adoption.materials.generation_scope(cfg, adoption.materials.FigmaDesign(reason="figma_not_found")), prd_images=[image])
    monkeypatch.setattr(d, '_root', lambda: work)
    isolated = dev.store_source(src, event, None, refreshed=True)
    with d._db() as db:
        _, source = d._source(db, OWNER, isolated)
    (tmp_path / 'prototype-1.png').write_bytes(PNG)
    _, manifest, fingerprint = model._input(source, tmp_path)
    monkeypatch.setattr(d, '_root', lambda: tmp_path / 'official')
    sid = dev.store_source(src, event, None)
    assert isolated != sid
    info = dict(target, stage='ready', hashes='ok', recheck='ok', preview_match=True, refreshed=True,
                designs=0, delivery=False, source_id=isolated, inputs=fingerprint, manifest=len(manifest),
                figma=0, images=1, all_images=1, reason='figma_not_found', visual_pending=True,
                clauses_frozen=1, source_revision=event['revision'])
    _save(work / 'materials.json', info)
    plan = dict(driver=driver, target=adoption._hash(target), materials=adoption._hash(info), source=isolated,
                story=STORY, version=VERSION, input=fingerprint, manifest=adoption._hash(manifest),
                figma=0, prd_images=1, visual_pending=True, figma_reason=info['reason'], model='qwen3.7-plus',
                candidate=adoption._sha(Path(model.__file__).read_bytes()),
                policy=adoption._sha(Path(cv.__file__).read_bytes()),
                prompts={name: adoption._sha(name.encode()) for name in ('workbench_case_design','workbench_api_design')})
    _save(work / 'plan.json', plan)
    _save(work / 'claimed', dict(plan=adoption._hash(plan), started=1))
    diary = [dict(seq=1, tokens=20, phase='generate'), dict(seq=2, tokens=25, phase='audit')]
    _save(work / 'receipts.json', diary)
    rules = [dict(id=f'P1-{i}', source='P1', text=f'分组条件{i}') for i in range(1, 21)]
    review = dict(completed=True, checked=1, pending=[], added=[], links={'P1.1': ['P1-1']})
    _save(work / 'extraction.json', [rules, review])
    reply = dict(completed=True, missing_rule_count=0, unsupported_cases={}, uncovered_rule_ids=['P1-20'])
    audit = dict(reply, skill_revision=cv.AUDIT_REVISION, rule_count=20, source_review=review)
    rows = [dict(audit_rule=r['id'], source='P1', text=r['text'], subject=r['text'],
                 case_ids=['C1'] if r['id'] != 'P1-20' else []) for r in rules]
    draft = dict(cases=[dict(id='C1', title='分组', steps=['选择蓝色组'], expected='仅显示蓝色组',
                             source_refs=['P1', 'V1'], plan=dict(kind='manual'))],
                 points=[dict(id='T1')], questions=[], checks=dict(draft_complete=True, partial=True),
                 coverage=dict(requirements=rows))
    _save(work / 'audit-1.json', dict(design=draft, receipt=reply))
    ev = dict(requested_model=plan['model'], prompt_version=model.PROMPT_VERSION,
              source_manifest=manifest, input_sha256=fingerprint, prototype_sha256={'V1': image.sha256},
              embedded_prd_audit=audit, model_calls=dict(limit=180, used=2, remaining=178))
    result = dict(draft, evidence=ev)
    ev['audit_sha256'] = cv.audit_fingerprint(result)
    _save(work / 'result.json', result)
    outcome = dict(admissible=True, met=True, audit_complete=True, score=[19,20], cases=1, rules=20,
                   audit_hash=ev['audit_sha256'], gap_types=dict(Counter(g['code'] for g in cv.review_gaps(result))))
    state = dict(status='finished', start=1, updated=5, plan=adoption._hash(plan), story=STORY, version=VERSION,
                 result_sha256=adoption._hash(result), receipts_sha256=adoption._hash(diary), calls=2, tokens=45,
                 by_stage=dict(generate=1, audit=1), errors={}, outcome=outcome,
                 passes=[dict(cases=1, rules=20, reviewed=True, linked=19, missing=1, objections=0, reason=None)])
    _save(work / 'state.json', state)
    params = dict(owner=OWNER, username=USER, source_id=sid, story=STORY, version=VERSION,
                  evidence_dir=root, driver_sha256=driver, result_sha256=state['result_sha256'],
                  plan_sha256=state['plan'])
    with operation_attribution.actor_context(dict(kind='user', user_id=OWNER, username=USER)):
        yield SimpleNamespace(work=work, params=params, src=src, event=event, sid=sid, result=result)


def _empty():
    with d._db() as db:
        assert not db.execute('SELECT * FROM designs').fetchall()
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='verified_design_adoptions'").fetchall()


def test_only_confirmed_server_artifact_is_adopted_and_workbench_reuses_it_without_worker(bundle, monkeypatch):
    check = adoption.adopt(**bundle.params)
    assert check['status'] == 'ready' and not check['delivery'] and check['visual_pending']
    assert check['coverage']['missing'] == ['P1-20']
    _empty()
    first = adoption.adopt(**bundle.params, dry_run=False)
    again = adoption.adopt(**bundle.params, dry_run=False)
    assert first['status'] == 'adopted' and again == dict(first, status='reused')
    with d._db() as db:
        assert db.execute('SELECT count(*) FROM designs').fetchone()[0] == 1
        row = db.execute('SELECT * FROM verified_design_adoptions').fetchone()
        assert json.loads(row['proof'])['result_sha256'] == bundle.params['result_sha256']
    monkeypatch.setattr(d.threading, 'Thread', _forbid)
    reply = dev.create_design(bundle.src, bundle.event, None)
    assert reply == dict(status='design_completed', source_id=bundle.sid, design_id=first['design_id'])
    _, run = d.completed_design(OWNER, bundle.sid, first['design_id'])
    assert run['result'] == bundle.result and run['review'] == 'pending'


@pytest.mark.parametrize('file', ['plan.json', 'result.json', 'materials.json', 'receipts.json',
                                  'extraction.json', 'audit-1.json', 'state.json', 'claimed'])
def test_modified_inputs_or_review_receipts_cannot_be_adopted(bundle, file):
    path = bundle.work / file
    value = _read(path)
    if file == 'extraction.json':
        value[0][0]['text'] = 'changed'
    elif file == 'audit-1.json':
        value['design']['cases'][0]['expected'] = 'changed'
    elif file == 'receipts.json':
        value[0]['tokens'] = 100
    elif file == 'state.json':
        value['outcome']['score'] = [20, 20]
    else:
        value['plan'] = '0' * 64
    _save(path, value)
    with pytest.raises(ValueError):
        adoption.adopt(**bundle.params, dry_run=False)
    _empty()


@pytest.mark.parametrize('field', ['owner', 'username', 'driver_sha256', 'plan_sha256', 'result_sha256',
                                   'story', 'version'])
def test_identity_and_receipt_pins_are_required(bundle, field):
    changed = {field: '0' * 64 if field.endswith('sha256') else '1234'}
    with pytest.raises((PermissionError, ValueError)):
        adoption.adopt(**dict(bundle.params, **changed), dry_run=False)
    _empty()


@pytest.mark.parametrize('change', ['low', 'objection', 'question', 'api', 'revision', 'partial', 'manual'])
def test_gate_recomputes_instead_of_trusting_summary_or_new_hashes(bundle, change):
    result = bundle.result
    ev = result['evidence']
    audit = ev['embedded_prd_audit']
    if change == 'low':
        result['coverage']['requirements'][-2]['case_ids'] = []
        audit['uncovered_rule_ids'].append('P1-19')
    elif change == 'objection':
        audit['unsupported_cases'] = {'C1':'未经确认'}
    elif change == 'question':
        result['questions'].append('结论待补充')
    elif change == 'api':
        audit['pending_api_rules'] = ['P1-1']
    elif change == 'revision':
        ev['revision'] = 'changed'
    elif change == 'partial':
        audit['source_review']['completed'] = False
    else:
        audit['method'] = 'documented_steps'
    ev['audit_sha256'] = cv.audit_fingerprint(result)
    _save(bundle.work / 'result.json', result)
    state = _read(bundle.work / 'state.json')
    state['result_sha256'] = bundle.params['result_sha256'] = adoption._hash(result)
    state['outcome']['audit_hash'] = ev['audit_sha256']
    _save(bundle.work / 'state.json', state)
    with pytest.raises(ValueError, match='incomplete_audit|design_gate_blocked'):
        adoption.adopt(**bundle.params, dry_run=False)
    _empty()


def test_existing_request_is_not_overwritten(bundle):
    with d._db() as db:
        db.execute("INSERT INTO designs VALUES ('other',?,?,?,'running',1,NULL,NULL,NULL)",
                   (OWNER, bundle.sid, dev.design_request(bundle.sid, embedded_review=True)))
    with pytest.raises(ValueError, match='existing_design_conflict'):
        adoption.adopt(**bundle.params, dry_run=False)
    with d._db() as db:
        assert [tuple(r) for r in db.execute('SELECT id,status FROM designs')] == [('other', 'running')]


@pytest.mark.parametrize('where', ['image', 'isolated', 'symlink', 'config', 'locked', 'actor', 'source'])
def test_mixed_sources_or_changed_authorization_are_blocked(bundle, where, monkeypatch):
    if where == 'image':
        with d._db() as db:
            db.execute('UPDATE images SET image=?', (b'changed',))
    elif where == 'isolated':
        with sqlite3.connect(bundle.work / 'requirement-design.sqlite3') as db:
            db.execute('UPDATE images SET image=?', (b'changed',))
    elif where == 'symlink':
        path = bundle.work / 'result.json'
        original = path.rename(bundle.work / 'alias')
        path.symlink_to(original)
    elif where == 'config':
        _save(Path(os.environ['MIDSCENE_FEISHU_REQUIREMENT_CONFIG']), [])
    elif where == 'locked':
        monkeypatch.setattr(d, '_lock', lambda: None)
    elif where == 'actor':
        monkeypatch.setattr(adoption, 'current_actor', lambda: dict(kind='unknown'))
    else:
        bundle.params['source_id'] = dev.store_source(bundle.src, dict(bundle.event, revision='b' * 64), None)
    with pytest.raises((ValueError, PermissionError, d.Busy)):
        adoption.adopt(**bundle.params, dry_run=False)
    _empty()


@pytest.mark.parametrize('limit', [60, 80, 180, 181])
def test_budget_must_come_from_pinned_driver_and_match_total_ledger(bundle, limit):
    driver = bundle.work.parent / 'driver.py'
    driver.write_bytes(f'MAX_CALLS={limit}\nraise AssertionError()'.encode())
    plan = _read(bundle.work / 'plan.json')
    plan['driver'] = bundle.params['driver_sha256'] = adoption._sha(driver.read_bytes())
    _save(bundle.work / 'plan.json', plan)
    state = _read(bundle.work / 'state.json')
    state['plan'] = bundle.params['plan_sha256'] = adoption._hash(plan)
    _save(bundle.work / 'claimed', dict(plan=state['plan'], started=1))
    _save(bundle.work / 'state.json', state)
    if limit != 180:
        with pytest.raises(ValueError, match='model_receipt_mismatch|invalid_driver_budget'):
            adoption.adopt(**bundle.params, dry_run=False)
        _empty()
    if limit > 180:
        return
    bundle.result['evidence']['model_calls'] = dict(limit=limit, used=2, remaining=limit - 2)
    _save(bundle.work / 'result.json', bundle.result)
    state['result_sha256'] = bundle.params['result_sha256'] = adoption._hash(bundle.result)
    _save(bundle.work / 'state.json', state)
    assert adoption.adopt(**bundle.params)['status'] == 'ready'
    _empty()
