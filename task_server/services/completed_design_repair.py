"""Reconcile explicit, terminal workbench jobs. No operation here moves a workflow node."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from . import completed_design_delivery as delivery, completed_design_source as source
from . import feishu_project_client as project, requirement_command_jobs as jobs
from . import requirement_design as designs, requirement_coverage as coverage
from . import requirement_version_case_design as flow
from .feishu_prd_first import QUALITY_GAPS
from .ui_execution_contract import require_ui_actor

HEX = re.compile('[0-9a-f]{64}')
REPORT_BASE = 'https://qa-workbench.gongfudou.com/task-manager.html?workbench_view=home&qa_evidence_report='


def _check(condition, reason='design_scope_unverified'):
    if not condition:
        raise ValueError(reason)


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _config(row, username, version):
    project_key, app = json.loads(row['config_key'])
    require_ui_actor(permission='ui.execute', app_id=app)
    raw = json.loads(Path(os.environ['MIDSCENE_FEISHU_REQUIREMENT_CONFIG']).read_text())
    rows = raw if isinstance(raw, list) else [raw]
    cfg, = [c for c in rows if c.get('user_id') == row['owner'] and c.get('project_key') == project_key
            and c.get('app_id') == app and c.get('mode') == 'development_design'
            and c.get('work_item_type_key') == 'story']
    jobs._config(cfg)
    _check(cfg['username'] == username and designs.authorized(row['owner'], username))
    policies = json.loads(Path(os.environ['MIDSCENE_REQUIREMENT_COMMAND_POLICY']).read_text())
    return cfg, flow.version_case_policy(policies[project_key], app, row['story'], version)


def _read(owner, identifier):
    with designs._db() as db:
        row = db.execute("""SELECT * FROM requirement_commands WHERE owner=? AND id=?
                            AND intent='design_cases'""", (owner, identifier)).fetchone()
        if not row:
            raise designs.Missing()
        _check(row['due'] == jobs.TERMINAL_DUE and not db.execute("""SELECT 1 FROM requirement_commands
            WHERE story=? AND config_key=? AND intent='design_cases' AND due<>?""",
            (row['story'], row['config_key'], jobs.TERMINAL_DUE)).fetchone(), 'design_busy')
        return dict(row)


@contextmanager
def _locked(row, writing):
    if not writing:
        yield
        return
    lock = jobs._try_version_design_lock(row)
    _check(lock is not None, 'design_busy')
    try:
        _check(_read(row['owner'], row['id']) == row, 'design_candidate_changed')
        yield
    finally:
        os.close(lock)


def _candidate(row, cfg, prior):
    # Unconfirmed refresh focus never substitutes for decisions bound to the original PRD.
    notes = (prior.get('confirmed_criteria') or {}).get('notes', [])
    with designs._db() as db:
        records = db.execute("""SELECT d.id,d.source,d.status,d.created,d.finished,d.error,s.meta
            FROM designs d JOIN sources s ON s.owner=d.owner AND s.id=d.source
            WHERE d.owner=? AND json_extract(s.meta,'$.requirement_ref.requirement_id')=?
            AND json_extract(s.meta,'$.requirement_ref.app_id')=?
            AND json_extract(s.meta,'$.requirement_ref.source')=?
            ORDER BY d.created DESC LIMIT 128""",
            (row['owner'], row['story'], cfg['app_id'], 'feishu-project:' + cfg['project_key']))
        choices = []
        for r in records:
            meta = json.loads(r['meta'])
            if meta.get('material_scope') not in (None, 'refreshed'):
                continue
            if notes and not meta.get('confirmed_source_ids'):
                continue
            choices.append(r)
            if len(choices) == 2:
                break
        _check(choices, 'design_not_ready')
        first = choices[0]
        _check(len(choices) == 1 or first['created'] > choices[1]['created'], 'design_candidate_changed')
        _check(first['status'] != 'running', 'design_busy')
        _check(first['status'] == 'completed' and first['finished'] and not first['error'], 'design_not_ready')
    return first['source'], first['id']


def _save(row, prior, receipt, revision):
    now = int(time.time())
    changed = dict(prior, **receipt, completed_design_delivery=True, updated_at=now,
                   material_revision=revision, design_node='completed', status='completed')
    for k in ('reason', 'review_gaps', 'coverage_review', 'coverage_review_findings', 'material_references'):
        changed.pop(k, None)
    with designs._db() as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""CREATE TABLE IF NOT EXISTS completed_design_history(
            command_id TEXT PRIMARY KEY, owner TEXT NOT NULL, previous TEXT NOT NULL,
            receipt TEXT NOT NULL, delivered_at INTEGER NOT NULL)""")
        n = db.execute("""UPDATE requirement_commands SET result=? WHERE id=? AND owner=? AND intent='design_cases'
            AND due=? AND result=? AND config_key=? AND story=?""",
            (json.dumps(changed, ensure_ascii=False), row['id'], row['owner'], jobs.TERMINAL_DUE,
             row['result'], row['config_key'], row['story'])).rowcount
        _check(n == 1, 'design_candidate_changed')
        db.execute('INSERT INTO completed_design_history VALUES(?,?,?,?,?)',
                   (row['id'], row['owner'], row['result'], json.dumps(receipt), now))


def _design(row, username, cfg, policy, prior, version, headers, confirmation):
    story, owner = row['story'], row['owner']
    _check(prior.get('design_only_recovery') is True and not prior.get('agiletc_url')
           and prior.get('status') in ('completed','design_inputs_changed','design_failed')
           and not any(prior.get(k) for k in ('full_lifecycle','review_requested','joint_required',
                                              'completed_design_delivery','lifecycle_execution','builds')))
    pin = prior['design_pin']
    _check(len(pin) == 4 and pin[:2] == [story,version] and version in pin[3])
    fields = ['name','description','planning_version','current_nodes',flow.materials.document_field(cfg,policy),
              *policy['case_link_fields']]
    fields.extend(filter(None, [flow.materials.design_field(cfg,policy),cfg.get('scenario_field'),cfg.get('revision_field')]))

    def fetch():
        item = jobs._story(cfg, story, fields, headers)
        node, active, issue = flow._node_scope(item, headers.get('X-USER-KEY'))
        _check(not issue and not active and node and node['actual_finish_time'] and str(node['id']) == pin[2]
               and flow._design_versions(item) == pin[3] and flow._same_design_title(item, prior))
        return item

    initial = fetch()
    old = delivery.inspect_links(cfg, story, policy, initial)
    digest = old.pop('fields_digest')
    sid, rid = _candidate(row, cfg, prior)
    refresh = prior.get('material_refresh') or {}
    if refresh.get('repair_draft'):
        latest = refresh.get('design') or {}
        _check(refresh.get('status') == 'draft_ready' and
               (latest.get('source_id'), latest.get('design_id')) == (sid, rid), 'design_candidate_changed')
    frozen, saved = designs.completed_design(owner, sid, rid)
    result = saved['result']
    cases = result['cases']
    view = dict(old, source_id=sid, design_id=rid, case_count=len(cases))
    from . import confirmed_design_rules
    registered = confirmed_design_rules.match(story, version, prior.get('prd_review_revision'))
    conflicts = coverage.confirmed_rule_gaps(registered, result)
    if conflicts:
        return dict(view, status='blocked', reason='prd_design_coverage_pending', review_gaps=conflicts)
    gaps = [g for g in coverage.review_gaps(result) if g['code'] in QUALITY_GAPS]
    audit = (result.get('evidence') or {}).get('embedded_prd_audit') or {}
    if (gaps or not cases or not coverage.audit_complete(result)
            or audit.get('skill_revision') != coverage.AUDIT_REVISION):
        return dict(view, status='blocked', reason='prd_design_coverage_pending', review_gaps=gaps[:16])

    def scope(item):
        return _digest([item.get('simple_name'), delivery.workflow_scope(item, policy),
                        item.get('current_nodes'), flow._design_fields_revision(cfg, policy, item)])

    stamp = scope(initial)
    token = _digest([row['id'], row['result'], cfg, policy, sid, rid, result, digest, stamp])
    _check(confirmation is None or hmac.compare_digest(token, confirmation), 'design_candidate_changed')
    source.check_source(cfg, policy, initial, prior, frozen, story, version)
    if confirmation is None:
        return dict(view, status='ready', confirmation=token)

    def verify():
        _check(_read(owner, row['id']) == row and _config(row, username, version) == (cfg, policy)
               and _candidate(row, cfg, prior) == (sid,rid), 'design_candidate_changed')
        item = fetch()
        _check(scope(item) == stamp, 'design_inputs_changed')
        return item

    reply = delivery.deliver(cfg, story, policy, headers, cases, verify, digest)
    _check(reply.get('case_count') == len(cases) and flow.CASE_LINK.fullmatch(reply['agiletc_url']),
           'delivery_unverified')
    _save(row, prior, dict(reply, design=dict(status='design_completed', design_id=rid, source_id=sid)),
          frozen['requirement_ref']['revision'])
    return dict(reply, status='delivered')


def _archive(story):
    path = Path(__file__).resolve().parents[1] / ('qa_snapshot_' + story + '.html')
    _check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 512000, 'report_not_found')
    html = path.read_text(encoding='utf-8')
    _check('/story/detail/' + story in html and not re.search(r'<(?:script|form|iframe|object|embed|base)\b',html,re.I),
           'report_unverified')
    return hashlib.sha256(html.encode()).hexdigest(), html


def evidence_report(key):
    _check(isinstance(key, str) and HEX.fullmatch(key), 'report_not_found')
    root = Path(__file__).resolve().parents[1]
    for path in root.glob('qa_snapshot_*.html'):
        match = re.fullmatch(r'qa_snapshot_([1-9][0-9]{0,19})\.html',path.name)
        if match:
            digest, html = _archive(match[1])
            if digest == key:
                return dict(digest=digest, html=html)
    raise designs.Missing()


def _report(row, username, cfg, policy, prior, version, headers, confirmation):
    from . import requirement_report_correction as correction

    story = row['story']
    _check(cfg['app_id'] == 'com.kfb.model' and re.fullmatch('[1-9][0-9]{0,19}', story))
    key, html = _archive(story)
    _check('/detail/' + version in html and prior['title'] in html, 'report_unverified')
    target = REPORT_BASE + key
    args = (dict(cfg,expected_title=prior['title'],case_link_fields=policy.get('case_link_fields',[])), story, version, headers)
    data = correction.inspect_report(*args)
    if data['status'] != 'ready':
        return data
    _check(data['field_key'] not in (policy.get('case_link_fields') or []))
    token = _digest([row['id'], key, data, version, cfg['project_key']])
    if confirmation is None:
        return dict(data, confirmation=token, report_url=target)
    _check(hmac.compare_digest(confirmation,token), 'design_candidate_changed')

    def verify():
        _check(_read(row['owner'],row['id']) == row and _config(row,username,version) == (cfg,policy)
               and evidence_report(key)['html'] == html, 'report_unverified')

    return correction.correct_report(*args, data['fields_digest'], target, verify)


def handle(owner, username, identifier, *, report=False, confirmation=None):
    _check(isinstance(identifier,str) and HEX.fullmatch(identifier))
    _check(confirmation is None or isinstance(confirmation,str) and HEX.fullmatch(confirmation))
    try:
        row = _read(owner, identifier)
        with _locked(row, confirmation is not None):
            prior = json.loads(row['result'])
            sel = prior['selection']
            version = sel['planning_version_id']
            _check(sel.get('version_case_design') is True and re.fullmatch('[1-9][0-9]{0,19}',version))
            cfg, policy = _config(row, username, version)
            handler = _report if report else _design
            result = handler(row,username,cfg,policy,prior,version,project.project_headers(),confirmation)
            return dict(result, id=identifier)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
        reason = str(exc)
        if not isinstance(exc,ValueError) or not re.fullmatch('[a-z][a-z0-9_]{1,65}',reason):
            reason = 'delivery_unverified'
        return dict(id=identifier, status='blocked', reason=reason)
