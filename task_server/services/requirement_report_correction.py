"""Replace one existing report link on an owned, completed QA node. Never advance it."""
import hashlib
import json
import re
import sqlite3
import threading
from urllib.parse import unquote, urlsplit

from . import feishu_project_client as project
from .feishu_requirement_sync import KEY, _value
from .requirement_command_jobs import _story
from .requirement_design import Missing
from .requirement_qa_report import QA_NAMES, planning_version
from .requirement_version_case_design import _valid_finish_time
from .requirement_version_report import _field_metadata


_REPORT = re.compile(r'https://qa-workbench\.gongfudou\.com/task-manager\.html'
                     r'\?workbench_view=home&qa_evidence_report=[a-f0-9]{64}')
_ID = re.compile(r'[1-9][0-9]{0,19}')
_WRITE = threading.Lock()
_ERRORS = (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError, OverflowError)


class _Blocked(Exception):
    pass


def _check(ok, reason):
    if not ok:
        raise _Blocked(reason)


def _target(cfg, headers, available):
    key = cfg['project_key']
    duplicates = set()

    def post(path, payload):
        reply = project.project_post(path, payload, headers=headers)
        # _field_metadata normally indexes by key. Mutation must reject duplicate metadata.
        seen = set()
        for row in reply.get('data') or []:
            if not isinstance(row, dict) or row.get('is_obsoleted'):
                continue
            field = row.get('field_key')
            if field in seen:
                duplicates.add(field)
            seen.add(field)
        return reply

    schema = _field_metadata(post, key, 'story')
    targets, cases = [], set(cfg.get('case_link_fields') or ())
    for field, meta in schema.items():
        if meta.get('project_key', key) != key or meta.get('work_item_type_key', 'story') != 'story':
            continue
        name = meta.get('field_name')
        if not isinstance(name, str):
            continue
        if name in {'全量用例', '测试用例', '测试用例链接', '用例链接'}:
            cases.add(field)
        if '报告' not in name:
            continue
        kind = meta.get('field_type_key', meta.get('field_type'))
        display = dict(key=field, name=name, type=kind if isinstance(kind, str) and KEY.fullmatch(kind) else '')
        available.append(display)
        if re.fullmatch(r'(?:QA[ 　]*)?测试报告', name):
            targets.append(display)
    _check(len(targets) == 1, 'qa_report_field_ambiguous' if targets else 'qa_report_field_missing')
    target = targets[0]
    field = target['key']
    reserved = {'name', 'description', 'planning_version', 'current_nodes', 'workflow_infos'}
    reserved.update(v for k, v in cfg.items() if k.endswith('_field') and isinstance(v, str))
    _check(field not in duplicates | reserved | cases and target['type'] == 'url'
           and not schema[field].get('is_multi') and not schema[field].get('is_read_only'),
           'qa_report_field_unverified')
    return target, cases


def _link(value):
    return value.get('link') if isinstance(value, dict) else value


def _snapshot(cfg, story, version, headers, available):
    actor = headers.get('X-USER-KEY')
    _check(isinstance(actor, str) and actor and actor.strip() == actor, 'qa_node_owner_unverified')
    _check(cfg.get('work_item_type_key') == 'story' and KEY.fullmatch(cfg.get('project_key') or '')
           and _ID.fullmatch(story) and _ID.fullmatch(version), 'qa_report_scope_unverified')
    field, cases = _target(cfg, headers, available)
    key = field['key']
    item = _story(cfg, story, ['name', 'planning_version', 'current_nodes', key, *sorted(cases)], headers)
    title = item.get('name')
    _check(isinstance(title, str) and title.strip() and title == cfg.get('expected_title', title)
           and str(item.get('id')) == story, 'qa_report_scope_unverified')
    _check(planning_version(item) == version, 'qa_version_unverified')
    nodes = item['workflow_infos']['workflow_nodes']
    active = item.get('current_nodes', [])
    _check(isinstance(nodes, list) and isinstance(active, list), 'qa_node_unverified')
    qa = [n for n in nodes if ''.join(n.get('name', '').lower().split()) in QA_NAMES]
    _check(len(qa) == 1, 'qa_node_unverified')
    node = qa[0]
    node_id, finished = node.get('id'), node.get('actual_finish_time')
    _check(KEY.fullmatch(str(node_id or '')) and finished and _valid_finish_time(finished)
           and sum(str(n['id']) == str(node_id) for n in nodes) == 1
           and all(str(n['id']) != str(node_id) for n in active), 'qa_node_unverified')
    owners = node.get('owners')
    _check(isinstance(owners, list) and actor in owners
           and all(isinstance(v, str) and v and v.strip() == v for v in owners), 'qa_node_owner_unverified')

    rows = item['fields']
    _check(all(row.get('field_name', field['name']) == field['name']
               and row.get('field_type_key', field['type']) == field['type']
               for row in rows if row['field_key'] == key), 'qa_report_field_unverified')
    original = _value(rows, key)
    old = _link(original)
    _check(isinstance(old, str) and old, 'qa_report_link_missing')
    _check(not re.search(r'[\s\\\x00-\x1f\x7f]', old), 'qa_report_link_unverified')
    parsed = urlsplit(old)
    host = parsed.hostname
    _check(parsed.scheme in ('http', 'https') and host and parsed.port != 0, 'qa_report_link_unverified')
    _check('agiletc' not in host and '/casemanager/' not in unquote(parsed.path).lower()
           and all(_link(r.get('field_value')) != old for r in rows if r['field_key'] in cases),
           'qa_report_case_link_conflict')
    # Display only a known public host. Link labels, credentials, paths and queries stay private.
    origin = host if host in {'qa-workbench.gongfudou.com', 'project.feishu.cn'} else '已填'
    scope = [cfg['project_key'], cfg.get('app_id'), actor, story, version, title, field,
             node_id, node['name'], finished, sorted(owners)]
    digest = hashlib.sha256(json.dumps([scope, original], ensure_ascii=False,
                                       sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return (dict(status='ready', title=title, field_key=key, field_name=field['name'],
                 old_origin=origin, fields_digest=digest), scope, old)


def inspect_report(cfg, story, version, headers):
    available = []
    try:
        return _snapshot(cfg, story, version, headers, available)[0]
    except _Blocked as exc:
        return dict(status='blocked', reason=str(exc), available_fields=available)
    except _ERRORS:
        return dict(status='blocked', reason='qa_report_scope_unverified', available_fields=available)


def correct_report(cfg, story, version, headers, expected_digest, report_url, verify):
    """Check the immutable report, then re-read Feishu immediately before a single PUT."""
    if not _WRITE.acquire(blocking=False):
        return dict(status='blocked', reason='qa_report_busy')
    attempted = False
    try:
        _check(isinstance(report_url, str) and _REPORT.fullmatch(report_url), 'qa_report_url_invalid')
        _check(isinstance(expected_digest, str) and re.fullmatch('[a-f0-9]{64}', expected_digest),
               'qa_report_preview_changed')
        try:
            checked = verify()
        except _ERRORS + (Missing, sqlite3.Error):
            raise _Blocked('qa_report_evidence_changed') from None
        _check(checked is None or checked is True, 'qa_report_evidence_changed')
        plan, scope, old = _snapshot(cfg, story, version, headers, [])
        _check(expected_digest == plan['fields_digest'], 'qa_report_preview_changed')
        if old != report_url:
            attempted = True
            project.project_put_item(f"/open_api/{cfg['project_key']}/work_item/story/{story}",
                                     {'update_fields': [dict(field_key=plan['field_key'], field_value=report_url)]},
                                     headers=headers)
            _, after, current = _snapshot(cfg, story, version, headers, [])
            _check(after == scope and current == report_url, 'qa_report_readback_unverified')
        return dict(status='corrected', title=plan['title'], field_key=plan['field_key'],
                    field_name=plan['field_name'], report_url=report_url, changed=attempted)
    except _Blocked as exc:
        return dict(status='blocked', reason='qa_report_readback_unverified' if attempted else str(exc))
    except _ERRORS:
        return dict(status='blocked', reason='qa_report_readback_unverified' if attempted else 'qa_report_scope_unverified')
    finally:
        _WRITE.release()
