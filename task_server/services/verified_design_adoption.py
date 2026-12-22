"""Server-only reuse of a completed, isolated workbench design run.

The trusted operator supplies the approved driver hash and the separate precheck
and verify receipts. Never expose this as an upload or accept hashes from HTTP.
The caller first refreshes the live work item, binding, authorized node and
materials, then uses development.store_source in its normal (not refresh) mode.
This module never generates, enqueues, approves, or delivers a design.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
import uuid

from . import ai_skill_service, feishu_development_design as development
from . import requirement_coverage as coverage, requirement_design as design
from . import requirement_design_model as model, requirement_version_case_design as flow
from . import workbench_design_materials as materials
from .operation_attribution import current_actor

_OPERATOR_UID = 0
_MAX_CALLS = 180


def _require(condition, code):
    if not condition:
        raise ValueError(code)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _hash(data):
    return _sha(_encode(data))


def _identity(owner, username):
    actor = current_actor()
    if not (owner and username and actor['kind'] == 'user' and actor['user_id'] == owner
            and actor['username'] == username and design.authorized(owner, username)):
        raise PermissionError('unauthorized_design_adoption')


def _config(owner, username, source, target):
    ref = source['requirement_ref']
    project = ref['source'].removeprefix('feishu-project:')
    _require(design._material_bucket(ref) and ref['source'] == 'feishu-project:' + project
             and ref['requirement_id'] == target['story'] and ref['app_id'] == source['app']
             and ref['revision'] == source['version'] and source['title'] == target['title']
             and source['source_type'] == 'excerpt', 'requirement_mismatch')
    raw = model._response_json(Path(os.environ['MIDSCENE_FEISHU_REQUIREMENT_CONFIG']).read_bytes())
    configs = [c for c in (raw if isinstance(raw, list) else [raw])
               if c.get('mode') == 'development_design' and c.get('work_item_type_key') == 'story'
               and c.get('project_key') == project and c.get('app_id') == source['app']]
    if len(configs) != 1 or configs[0]['user_id'] != owner or configs[0]['username'] != username:
        raise PermissionError('project_owner_mismatch')
    cfg = configs[0]
    policies = model._response_json(Path(os.environ['MIDSCENE_REQUIREMENT_COMMAND_POLICY']).read_bytes())
    pp = flow.version_case_policy(policies.get(project, {}), source['app'], target['story'], target['version'])
    _require(materials.document_field(cfg, pp) == target['prd_field']
             and materials.design_field(cfg, pp) and cfg.get('figma_files')
             and all(ref['file_key'] in cfg['figma_files'] for ref in source.get('figma_refs', ())),
             'material_config_changed')
    return cfg


def _owned(path, uid, *, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    _require(kind and path.resolve(strict=True) == path and st.st_uid == uid
             and not st.st_mode & 0o022, 'untrusted_evidence')
    return st


def _read(path, uid=None):
    st = _owned(path, os.geteuid() if uid is None else uid)
    _require(0 < st.st_size <= 32 * 1024 * 1024, 'invalid_evidence_size')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        _require(os.path.samestat(st, os.fstat(f.fileno())), 'evidence_changed')
        data = f.read(st.st_size + 1)
        _require(len(data) == st.st_size, 'evidence_changed')
        return data


def _read_json(path, uid=None):
    return model._response_json(_read(path, uid))


def _bundle(root, story, version, plan_hash, result_hash, driver_hash):
    _require(root.is_absolute() and root.name == story, 'invalid_evidence_path')
    _owned(root, _OPERATOR_UID, directory=True)
    work = root / 'work'
    _owned(work, os.geteuid(), directory=True)
    target = _read_json(root / 'target.json', _OPERATOR_UID)
    plan = _read_json(work / 'plan.json')
    info = _read_json(work / 'materials.json')
    state = _read_json(work / 'state.json')
    driver = _read(root / 'driver.py', _OPERATOR_UID)
    _require(_hash(plan) == plan_hash == state['plan']
             and plan['driver'] == driver_hash == _sha(driver)
             and _hash(target) == plan['target'] and _hash(info) == plan['materials'], 'plan_mismatch')
    _require(all(obj['story'] == story and obj['version'] == version for obj in (target, plan, state, info))
             and all(info[k] == target[k] for k in ('title', 'prd_sha256', 'prd_field'))
             and re.fullmatch('[0-9a-f]{64}', target['prd_sha256']), 'target_mismatch')
    _require(info['stage'] == 'ready' and info['hashes'] == info['recheck'] == 'ok'
             and info['preview_match'] is True and info['refreshed'] is True and info['designs'] == 0
             and info['delivery'] is False and info['source_id'] == plan['source']
             and info['inputs'] == plan['input'] and info['figma'] == plan['figma']
             and info['images'] == plan['prd_images'] and info['reason'] == plan['figma_reason']
             and info['visual_pending'] is plan['visual_pending'] is info['prd_only']
             and (info['prd_only'] is (not info['figma']))
             and (info['figma'] or target['prd_only'] is True), 'materials_unverified')
    _require(plan['candidate'] == _sha(Path(model.__file__).read_bytes())
             and plan['policy'] == _sha(Path(coverage.__file__).read_bytes())
             and plan['prompts'] == {k: _sha(ai_skill_service.load_ai_skill_prompt(k).encode())
                                     for k in ('workbench_case_design', 'workbench_api_design')},
             'engine_changed')
    claim = _read_json(work / 'claimed')
    _require(state['status'] == 'finished' and claim['plan'] == plan_hash
             and 0 < claim['started'] <= state['start'] <= state['updated'] <= time.time()
             and state['result_sha256'] == result_hash, 'run_not_verified')
    data = _read(work / 'result.json')
    _require(_sha(data) == result_hash, 'result_mismatch')
    result = model._response_json(data)
    _require(data == _encode(result), 'noncanonical_result')
    # Read the literal ceiling from the pinned driver, never import/execute it.
    ceilings = re.findall(rb'(?m)^MAX_CALLS\s*=\s*([1-9][0-9]{0,2})[ \t]*$', driver)
    _require(len(ceilings) == 1 and int(ceilings[0]) <= _MAX_CALLS, 'invalid_driver_budget')
    limit = int(ceilings[0])
    diary = _read_json(work / 'receipts.json')
    n = len(diary)
    _require(_hash(diary) == state['receipts_sha256'] and 0 < n == state['calls'] <= limit
             and all(r['seq'] == i for i, r in enumerate(diary, 1))
             and sum(r.get('tokens', 0) for r in diary) == state['tokens']
             and dict(Counter(r['phase'] for r in diary)) == state['by_stage']
             and dict(Counter(r['error'] for r in diary if 'error' in r)) == state['errors']
             and result['evidence']['model_calls'] == dict(limit=limit, used=n, remaining=limit - n),
             'model_receipt_mismatch')
    return work, target, plan, info, state, result


def _snapshot(work, owner, source, info, plan, evidence):
    path = work / 'requirement-design.sqlite3'
    _owned(path, os.geteuid())
    _require(not any(os.path.lexists(str(path) + suffix) for suffix in ('-wal', '-journal')),
             'unfinished_snapshot')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        rows = db.execute('SELECT owner,id,meta FROM sources LIMIT 2').fetchall()
        _require(len(rows) == 1 and rows[0][:2] == (owner, plan['source'])
                 and not db.execute('SELECT 1 FROM designs LIMIT 1').fetchone(), 'wrong_snapshot')
        frozen = model._response_json(rows[0][2])
        formal = {k: v for k, v in source.items() if k != 'id'}
        _require(design._source_id(formal) == source['id'] and design._source_id(frozen) == plan['source']
                 and formal.get('material_scope') == ('prd_only' if info['prd_only'] else None)
                 and frozen == dict(formal, material_scope='refreshed')
                 and formal['version'] == info['source_revision']
                 and formal['prd_file_sha256'] == _sha('\n'.join(c['text'] for c in formal['clauses']).encode())
                 and len(formal['clauses']) == info['clauses_frozen'], 'source_changed')
        _require(len(frozen['prototypes']) == info['all_images'] == info['images'] + info['figma']
                 and len(frozen.get('figma_refs', [])) == info['figma']
                 and db.execute('SELECT count(*) FROM images').fetchone()[0] == info['all_images'],
                 'image_count_mismatch')
        with tempfile.TemporaryDirectory(prefix='check-design-') as name:
            for i, picture in enumerate(frozen['prototypes'], 1):
                _require(picture['id'] == f'V{i}' and picture['file'] == f'prototype-{i}.png'
                         and picture.get('kind') == ('prd_image' if i > info['figma'] else None),
                         'invalid_picture')
                blob = db.execute('SELECT image FROM images WHERE owner=? AND source=? AND id=? AND length(image)<=?',
                                  (owner, plan['source'], picture['id'], model.MAX_IMAGE_BYTES)).fetchone()
                _require(blob and _sha(blob[0]) == picture['sha256'], 'picture_changed')
                (Path(name) / picture['file']).write_bytes(blob[0])
            _, manifest, fingerprint = model._input(source, Path(name))
    _require(len(manifest) == info['manifest'] and fingerprint == plan['input'] == evidence['input_sha256']
             and _hash(manifest) == plan['manifest'] and evidence['source_manifest'] == manifest
             and evidence['prototype_sha256'] == {p['id']: p['sha256'] for p in frozen['prototypes']},
             'input_changed')
    _require(info['images'] or formal.get('figma_section')
             or any(coverage.table_row(c['text']) for c in formal['clauses']), 'not_embedded_design')


def _audit(work, result, state, plan, source):
    ev = result['evidence']
    audit = ev['embedded_prd_audit']
    _require(ev['requested_model'] == plan['model'] and ev['prompt_version'] == model.PROMPT_VERSION
             and audit['skill_revision'] == model.EMBEDDED_PRD_SKILL_REVISION == coverage.AUDIT_REVISION
             and not any(ev.get(k) for k in ('revision', 'pending_revision', 'delivery_references'))
             and not audit.get('method') and coverage.audit_complete(result)
             and ev['audit_sha256'] == coverage.audit_fingerprint(result), 'incomplete_audit')
    rules, review = _read_json(work / 'extraction.json')
    original = dict(audit['source_review'])
    original.pop('document_lines', None)
    rows = [r for r in result['coverage']['requirements'] if r.get('audit_rule')]
    _require(review == original and len(rows) == len(rules) == audit['rule_count']
             and all(r['source'] in ev['source_manifest'] for r in rules)
             and {(r['audit_rule'], r['source'], r['text']) for r in rows}
             == {(r['id'], r['source'], r['text']) for r in rules}, 'inventory_mismatch')
    gaps = coverage.review_gaps(result)
    policy = coverage.design_sync_coverage(result, {'design_sync_policy': coverage.DESIGN_SYNC_POLICY}, gaps)
    _require(policy.get('eligible') is True and policy['met'] is True and policy['origin'] == 'platform'
             and policy['total'] > 0 and policy['covered'] * 100 >= policy['total'] * 95,
             'design_gate_blocked')
    outcome = state['outcome']
    _require(outcome['admissible'] is True and outcome['met'] is True and outcome['audit_complete'] is True
             and outcome['score'] == [policy['covered'], policy['total']] and outcome['audit_hash'] == ev['audit_sha256']
             and outcome['cases'] == len(result['cases']) and outcome['rules'] == len(rules)
             and outcome['gap_types'] == dict(Counter(g['code'] for g in gaps)), 'summary_mismatch')
    # Keep the accepted draft only. A rejected repair can have the last pass number.
    _require(1 <= len(state['passes']) <= 3, 'missing_audit_pass')
    receipt = {k: v for k, v in audit.items() if k not in ('source_review', 'skill_revision', 'rule_count')}
    selected = None
    for i, summary in enumerate(state['passes'], 1):
        entry = _read_json(work / f'audit-{i}.json')
        reply = entry['receipt']
        draft = entry['design']
        reviewed = bool(reply.get('completed'))
        missing = len(reply['uncovered_rule_ids']) if reviewed else None
        _require(summary == dict(cases=len(draft['cases']), rules=len(rules), reviewed=reviewed,
                                 linked=len(rules) - missing if reviewed else None, missing=missing,
                                 objections=len(reply['unsupported_cases']), reason=reply.get('reason')),
                 'audit_pass_mismatch')
        if reply == receipt:
            coverage.flag_open_expectations(draft, source)
            if draft == {k: v for k, v in result.items() if k != 'evidence'}:
                selected = i
    _require(selected, 'missing_audited_candidate')
    return policy, selected


def _check_source(db, owner, sid, source):
    _require(design._source(db, owner, sid) == (owner, source), 'source_changed')
    rows = db.execute('SELECT id,image FROM images WHERE owner=? AND source=?', (owner, sid))
    _require({vid: _sha(blob) for vid, blob in rows}
             == {p['id']: p['sha256'] for p in source['prototypes']}, 'official_images_changed')


def _store(db, owner, sid, cfg, source, state, result, record, dry_run):
    _check_source(db, owner, sid, source)
    request = development.design_request(sid, embedded_review=True)
    prior = db.execute('SELECT * FROM designs WHERE owner=? AND (source=? OR request=?) LIMIT 2',
                       (owner, sid, request)).fetchall()
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='verified_design_adoptions'").fetchone()
    proof = _encode(record).decode()
    existing = None
    if exists:
        existing = db.execute('SELECT design_id, proof FROM verified_design_adoptions WHERE owner=? AND source=?',
                              (owner, sid)).fetchone()
    if prior or existing:
        _require(len(prior) == 1 and existing and existing['proof'] == proof
                 and prior[0]['id'] == existing['design_id'] and prior[0]['request'] == request
                 and prior[0]['source'] == sid and prior[0]['status'] == 'completed'
                 and prior[0]['result'] == _encode(result).decode() and not prior[0]['error'],
                 'existing_design_conflict')
        rid = existing['design_id']
        status = 'reused'
    else:
        _require(development._next_design_request(db, cfg, sid, True) == request, 'request_changed')
        if dry_run:
            return 'ready', None
        rid = uuid.uuid4().hex
        db.execute('''CREATE TABLE IF NOT EXISTS verified_design_adoptions(
            owner TEXT NOT NULL, source TEXT NOT NULL, design_id TEXT NOT NULL UNIQUE,
            proof TEXT NOT NULL, adopted REAL NOT NULL, PRIMARY KEY(owner,source))''')
        db.execute('''INSERT INTO designs(id,owner,source,request,status,created,finished,result)
                      VALUES(?,?,?,?,'completed',?,?,?)''',
                   (rid, owner, sid, request, state['start'], state['updated'], _encode(result).decode()))
        db.execute('INSERT INTO verified_design_adoptions(owner,source,design_id,proof,adopted) VALUES(?,?,?,?,?)',
                   (owner, sid, rid, proof, time.time()))
        status = 'adopted'
    row = development.last_design(db, owner, sid, embedded_review=True, allow_legacy=False)
    _require(row and row['id'] == rid and design._run(row, source)['result'] == result
             and development._next_design_request(db, cfg, sid, True) == request, 'workbench_readback_failed')
    return status, rid


def adopt(owner, username, source_id, *, story, version, evidence_dir, plan_sha256,
          result_sha256, driver_sha256, dry_run=True):
    """Recheck server-owned records and, with dry_run=False, persist the exact audited result once.

    A successful return authorizes no external actions. The workbench still
    resolves the current item, design node, version and sync gates at delivery.
    """
    _identity(owner, username)
    _require(type(dry_run) is bool and all(re.fullmatch(r'[1-9]\d{0,19}', x) for x in (story, version))
             and all(re.fullmatch('[0-9a-f]{64}', x) for x in (source_id, plan_sha256, result_sha256, driver_sha256)),
             'invalid_binding')
    work, target, plan, info, state, result = _bundle(Path(evidence_dir), story, version, plan_sha256,
                                                    result_sha256, driver_sha256)
    with design._db() as db:
        source_owner, source = design._source(db, owner, source_id)
    _require(source_owner == owner, 'wrong_source_owner')
    cfg = _config(owner, username, source, target)
    _snapshot(work, owner, source, info, plan, result['evidence'])
    policy, selected = _audit(work, result, state, plan, source)
    proof = dict(username=username, story=story, version=version, isolated_source=plan['source'],
                 plan_sha256=plan_sha256, result_sha256=result_sha256, driver_sha256=driver_sha256,
                 state_sha256=_hash(state), selected_pass=selected, audit_sha256=result['evidence']['audit_sha256'],
                 visual_pending=info['visual_pending'], coverage=policy)
    # Revalidate after expensive file checks, hold the platform lock only for
    # the final source check and one short transaction, just like design.start.
    _identity(owner, username)
    _require(_config(owner, username, source, target) == cfg, 'config_changed')
    with design._db() as db:
        if not dry_run:
            db.execute('BEGIN IMMEDIATE')
        else:
            db.execute('BEGIN')
        lock = None if dry_run else design._lock()
        if not dry_run and lock is None:
            raise design.Busy()
        try:
            status, rid = _store(db, owner, source_id, cfg, source, state, result, proof, dry_run)
            db.commit()
        finally:
            if lock is not None:
                os.close(lock)
    if rid:
        saved, run = design.completed_design(owner, source_id, rid)
        _require(source == saved and _hash(run['result']) == result_sha256, 'workbench_readback_failed')
    return dict(status=status, source_id=source_id, design_id=rid, cases=len(result['cases']),
                story=story, version=version, coverage=policy, selected_pass=selected,
                visual_pending=info['visual_pending'], result_sha256=result_sha256, delivery=False)
