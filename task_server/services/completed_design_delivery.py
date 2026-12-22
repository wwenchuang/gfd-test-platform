"""Attach reviewed designs to completed stories without advancing any workflow node."""

import hashlib
import json
import re
import time

from . import agiletc_requirement_sync as agiletc
from . import case_platform_service as case_platform
from . import feishu_project_client as project
from . import requirement_version_case_design as flow
from .feishu_requirement_sync import KEY, _scoped_id
from .requirement_version_report import CASE_LINK, FEISHU_LINK


def _fields(cfg, story, policy, item):
    if (cfg.get('work_item_type_key') != 'story' or not KEY.fullmatch(cfg.get('project_key') or '')
            or _scoped_id(cfg, item, allow_missing=True) != story):
        raise ValueError('feishu_story_mismatch')
    keys = policy.get('case_link_fields')
    reserved = {'name', 'planning_version', 'description', 'current_nodes', 'workflow_infos'}
    for mapping in (cfg, policy):
        reserved.update(v for k, v in mapping.items() if k.endswith('_field') and isinstance(v, str))
    rows = item.get('fields')
    if (not isinstance(keys, list) or not keys or not isinstance(rows, list)
            or not all(isinstance(k, str) and KEY.fullmatch(k) and k not in reserved for k in keys)
            or len(set(keys)) != len(keys) or not all(isinstance(row, dict) for row in rows)):
        raise ValueError('feishu_command_mapping_unconfigured')
    fields = {}
    for key in sorted(keys):
        matches = [row for row in rows if row.get('field_key') == key]
        if len(matches) > 1:
            raise ValueError('design_case_link_changed')
        # An omitted optional field, a null and an empty string have different receipts.
        fields[key] = [row.get('field_value') for row in matches]
    workflow_scope(item, policy, fields)
    return fields


def workflow_scope(item, policy, fields=None):
    """Only the verified design link value can change during a correction."""
    from .requirement_qa_report import QA_NAMES
    nodes = item.get('workflow_infos', {}).get('workflow_nodes', [])
    scope = []
    keys = set(policy['case_link_fields'])
    for node in nodes:
        # Feishu exposes the same story field in both design and QA verification forms.
        # A single PUT updates all of its projections. No separate QA mutation is needed.
        rows = node.get('fields')
        mirrored = isinstance(rows, list) and any(
            isinstance(row, dict) and row.get('field_key') in keys for row in rows)
        if node.get('name') != flow.DESIGN_NODE:
            if not mirrored:
                scope.append(node)
                continue
            if ''.join(str(node.get('name', '')).lower().split()) not in QA_NAMES:
                raise ValueError('design_case_link_changed')
        elif 'fields' not in node:
            scope.append(node)
            continue
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError('design_case_link_changed')
        for key in keys:
            values = [row.get('field_value') for row in rows if row.get('field_key') == key]
            if len(values) != 1 or (fields is not None and _link(values) != _link(fields[key])):
                raise ValueError('design_case_link_changed')
        scope.append(dict(node, fields=[{k:v for k,v in row.items() if k != 'field_value'}
                                        if row.get('field_key') in keys else row for row in rows]))
    return scope


def _link(values):
    value = values[0] if values else None
    return value.get('link') if isinstance(value, dict) else value


def inspect_links(cfg, story, policy, item):
    """Bind approval to the original values. Do not reflect arbitrary URLs or label text."""
    fields = _fields(cfg, story, policy, item)
    data = json.dumps([cfg['project_key'], story, fields], ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode()
    links = []
    hidden = 0
    for values in fields.values():
        url = _link(values)
        if isinstance(url, str) and CASE_LINK.fullmatch(url):
            if url not in links:
                links.append(url)
        elif values and values[0] not in (None, '', []):
            hidden += 1
    return dict(fields_digest=hashlib.sha256(data).hexdigest(), existing_links=links,
                field_count=len(fields), hidden_count=hidden)


_NUMBER = r'([0-9]+(?:\.[0-9]+){1,3})(?![0-9.])'
_LABEL = re.compile(r'(?:版本号?|\bver(?:sion)?\b)[ \t:：=-]*v?' + _NUMBER, re.I)
_TITLE = re.compile(r'(?<![a-z])v' + _NUMBER, re.I)
_TAG = re.compile(r'(?:[^\s:：;；]+[ \t-]+)?v' + _NUMBER, re.I)


def _check_version(target, record):
    """Respect explicit release labels, never infer one from dates or test parameters."""
    expected = target['version_label'][1:]
    for key in ('title', 'description'):
        text = record.get(key)
        if text is None:
            continue
        if not isinstance(text, str):
            raise ValueError('agiletc_binding_unverified')
        versions = _LABEL.findall(text)
        if key == 'title':
            versions.extend(_TITLE.findall(text))
        else:
            for line in text.splitlines():
                tag = _TAG.fullmatch(line.strip())
                if tag:
                    versions.append(tag[1])
        if any(value != expected for value in versions):
            raise ValueError('agiletc_scope_mismatch')


def _lookup(target, requirement_url):
    """Require an explicit empty list. The generic search normalizes incomplete pages to zero."""
    product = str(target['product_line_id'])
    params = dict(pageSize=2, pageNum=1, productLineId=product, caseType=0, channel=1,
                  bizId='root', requirementId=requirement_url)
    try:
        result = case_platform._json_get(case_platform.DEFAULT_CASE_PLATFORM_BASE_URL,
                                         '/api/case/list', params, timeout=8)
    except (case_platform.CasePlatformError, OSError):
        raise ValueError('agiletc_binding_unverified') from None
    if not isinstance(result, dict) or str(result.get('code')) != '200' or not isinstance(result.get('data'), dict):
        raise ValueError('agiletc_binding_unverified')
    rows = result['data'].get('dataSources')
    total = result['data'].get('total')
    if (type(total) not in (int, str) or not re.fullmatch(r'0|[1-9][0-9]*', str(total))
            or not isinstance(rows, list)):
        raise ValueError('agiletc_binding_unverified')
    if str(total) == '0' and not rows:
        return None
    if str(total) != '1' or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError('agiletc_binding_ambiguous')
    row = rows[0]
    # Some list views only return IDs. The detail must always prove the full binding before a write.
    if (not re.fullmatch(r'[1-9][0-9]{0,19}', str(row.get('id')))
            or row.get('requirementId', requirement_url) != requirement_url
            or str(row.get('productLineId', product)) != product):
        raise ValueError('agiletc_binding_ambiguous')
    _check_version(target, row)
    return int(row['id'])


def _resolve_after_empty(target, requirement_url, title):
    # resolve_case_set performs its own permissive search. Keep this second read strict,
    # sharing its durable reservation so either workflow can safely recover a lost POST.
    found = _lookup(target, requirement_url)
    if found is not None:
        return found
    with flow.requirement_design._db() as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS requirement_agiletc_creations (
            requirement_url TEXT PRIMARY KEY)""")
        reserved = db.execute('INSERT OR IGNORE INTO requirement_agiletc_creations VALUES(?)',
                              (requirement_url,)).rowcount
    if not reserved:
        return None
    try:
        return agiletc.create_case_set(target, requirement_url, title)
    except (RuntimeError, ValueError, OSError):
        return None


def _check_binding(rule, requirement_url):
    detail = agiletc._verified_bound_case(rule, requirement_url)
    _check_version(rule, detail)
    # Some AgileTC responses also enumerate unselected business lines.
    if not any(b.get('bizId') == rule['biz_id'] and b.get('select', True) in (True, 1)
               for b in detail['biz']):
        raise ValueError('agiletc_scope_mismatch')


def _same_export(expected, persisted, raw_title):
    # AgileTC's XMind writer drops trailing spaces from a copied Feishu
    # root. Only accept that exact transform of this story's unmodified
    # title. No tolerance for a different root or any child text or order.
    return (persisted == expected or
            (expected[0] == raw_title and persisted == (raw_title.rstrip(' '), expected[1])))


def _step_export_outline(empty, story, cases):
    """Model XMind's ASCII space folding in prose steps only, never edit the saved case."""
    view = [dict(case, steps=[re.sub(r'(?<=\S) {2,}(?=\S)', ' ', text)
                              for text in case['steps']]) for case in cases]
    if view == cases:
        return None
    return agiletc._outline(agiletc.merge_design(empty, story, view)['root'])


def _require_exact_editor(editor, expected):
    if agiletc._outline(editor.read()['root']) != expected:
        raise ValueError('agiletc_content_conflict')


def _ensure_cases(rule, requirement_url, story, cases, recheck, replay, raw_title):
    """Only populate an empty map, or verify an identical map on a retry."""
    _check_binding(rule, requirement_url)
    editor = agiletc.Editor(rule['case_id'], rule['username'])
    before = editor.read()
    # Compare against a fresh empty map. Protect even changes inside a generated branch.
    empty = dict(before, root=dict(before['root'], children=[]))
    merged = agiletc.merge_design(empty, story, cases)
    expected = agiletc._outline(merged['root'])
    if before['root']['children']:
        if agiletc._outline(before['root']) != expected:
            raise ValueError('agiletc_content_conflict')
    else:
        if replay:
            raise ValueError('design_case_link_changed')
        if not _same_export(agiletc._outline(before['root']), agiletc.persisted_outline(rule['case_id']), raw_title):
            raise ValueError('agiletc_persisted_readback_mismatch')
        recheck()
        _check_binding(rule, requirement_url)
        # Editor.save also compares the live map and version to the exact document we reviewed.
        editor.save(before, merged)
    folded = _step_export_outline(empty, story, cases)
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        persisted = agiletc.persisted_outline(rule['case_id'])
        if _same_export(expected, persisted, raw_title):
            return persisted, None
        # Only accept a complete, deterministic export projection. Both fresh
        # editor reads still have to equal every character of the audited tree.
        if folded is not None and persisted == folded:
            _require_exact_editor(editor, expected)
            return persisted, (editor, expected)
    raise ValueError('agiletc_persisted_readback_mismatch')


def deliver(cfg, story, policy, headers, cases, verify, expected_digest):
    """verify() must revalidate actor, completed nodes, pinned version and material on every read."""
    item = verify()
    info = inspect_links(cfg, story, policy, item)
    target = policy.get('agiletc') or {}
    version = target.get('create_for_version')
    requirement_url = f"https://project.feishu.cn/{item.get('simple_name', '')}/story/detail/{story}"
    title = item.get('name')
    if (not isinstance(item.get('simple_name'), str) or not FEISHU_LINK.fullmatch(requirement_url)
            or not isinstance(title, str)
            or not title.strip() or len(title) > 200
            or policy.get('requirement_url', requirement_url) != requirement_url
            or type(target.get('product_line_id')) is not int or target['product_line_id'] <= 0
            or not KEY.fullmatch(str(target.get('biz_id') or '')) or target['biz_id'] in ('root', '-1')
            or not KEY.fullmatch(target.get('username') or '')
            or not re.fullmatch(r'V[0-9]+(?:\.[0-9]+){1,3}', target.get('version_label') or '')
            or (version and version not in flow._design_versions(item))
            or (not version and not target.get('case_id'))):
        raise ValueError('agiletc_scope_mismatch')
    if not isinstance(expected_digest, str) or not re.fullmatch('[a-f0-9]{64}', expected_digest):
        raise ValueError('design_case_link_changed')
    if not isinstance(cases, list) or not cases:
        raise ValueError('empty_agiletc_design')
    clean = []
    for case in cases:
        keys = ('id', 'title', 'precondition', 'expected')
        if (not isinstance(case, dict) or not all(isinstance(case.get(k), str) and case[k].strip() for k in keys)
                or not isinstance(case.get('steps'), list) or not case['steps']
                or not all(isinstance(step, str) and step.strip() for step in case['steps'])):
            raise ValueError('invalid_agiletc_cases')
        clean.append({k: case[k] for k in (*keys, 'steps')})
    # Reject invalid input before a possible creation reservation.
    agiletc.merge_design(dict(base=0, root=agiletc._node(requirement_url, title)), story, clean)
    replay = info['fields_digest'] != expected_digest

    def current():
        latest = verify()
        if latest.get('simple_name') != item['simple_name'] or latest.get('name') != title:
            raise ValueError('design_inputs_changed')
        if version and version not in flow._design_versions(latest):
            raise ValueError('design_inputs_changed')
        return latest

    def recheck():
        latest = current()
        if inspect_links(cfg, story, policy, latest)['fields_digest'] != expected_digest:
            raise ValueError('design_case_link_changed')

    case_id = _lookup(target, requirement_url)
    if case_id is None:
        if replay:
            raise ValueError('design_case_link_changed')
        if target.get('case_id'):
            raise ValueError('agiletc_scope_mismatch')
        recheck()
        case_id = _resolve_after_empty(target, requirement_url, title.rstrip(' '))
        if not case_id:
            raise ValueError('agiletc_creation_pending')
    if target.get('case_id') and str(target['case_id']) != str(case_id):
        raise ValueError('agiletc_scope_mismatch')
    url = f"{case_platform.DEFAULT_CASE_PLATFORM_BASE_URL}/caseManager/{target['product_line_id']}/{case_id}/undefined/0"

    def pending(snapshot):
        return [key for key, values in _fields(cfg, story, policy, snapshot).items() if _link(values) != url]

    if replay and pending(item):
        raise ValueError('design_case_link_changed')
    rule = dict(target, case_id=case_id)
    outline, editor_check = _ensure_cases(rule, requirement_url, story, clean, recheck, replay, title)
    if _lookup(target, requirement_url) != case_id:
        raise ValueError('agiletc_binding_unverified')
    _check_binding(rule, requirement_url)
    fresh = current()
    missing = pending(fresh)
    if missing:
        if replay or inspect_links(cfg, story, policy, fresh)['fields_digest'] != expected_digest:
            raise ValueError('design_case_link_changed')
        path = f"/open_api/{cfg['project_key']}/work_item/story/{story}"
        updates = [dict(field_key=key, field_value=url) for key in missing]
        try:
            project.project_put_item(path, {'update_fields': updates}, headers=headers)
        except project.ProjectUnavailable:
            # A timed-out PUT may have succeeded. Never send it a second time here.
            pass
        if pending(current()):
            raise ValueError('feishu_case_link_unverified')
    _check_binding(rule, requirement_url)
    if agiletc.persisted_outline(case_id) != outline:
        raise ValueError('agiletc_persisted_readback_mismatch')
    if editor_check:
        _require_exact_editor(*editor_check)
    return dict(agiletc_url=url, case_count=len(clean))
