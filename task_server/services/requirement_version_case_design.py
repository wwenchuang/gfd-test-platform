"""Prepare design from a version card and advance just its owned design node."""

from datetime import datetime
import hashlib
import json
import re

from . import agiletc_requirement_sync as agiletc, case_platform_service as case_platform
from . import feishu_development_design as generation
from . import feishu_project_client as project
from . import requirement_coverage, requirement_design, requirement_design_review, requirement_intake
from . import workbench_design_materials as materials
from .feishu_prd_first import QUALITY_GAPS
from .feishu_requirement_sync import KEY, _item, _value
from .requirement_qa_report import planning_version
from .requirement_version_report import CASE_LINK, FEISHU_LINK

DESIGN_NODE = '测试用例设计'


def _valid_finish_time(value):
    """OpenAPI uses an empty string for unfinished nodes and ISO 8601 for completed ones."""
    if value is None or value == '':
        return True
    if type(value) is int:
        return value >= 0
    if not isinstance(value, str) or not re.fullmatch(
            r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}'
            r'(?:[.][0-9]{1,9})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?', value):
        return False
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return False
    return True


def _node_scope(item, owner, *, historical_draft=False):
    """Keep an unverified assignment distinct from a confirmed mismatch."""
    info = item.get('workflow_infos')
    workflow = info.get('workflow_nodes') if isinstance(info, dict) else None
    active = item.get('current_nodes', [])
    if any(not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
           for rows in (workflow, active)):
        return None, False, 'design_node_unverified'
    nodes = [node for node in workflow if node.get('name') == DESIGN_NODE]
    if len(nodes) != 1 or not KEY.fullmatch(str(nodes[0].get('id') or '')):
        return None, False, 'design_node_unverified'
    node = nodes[0]
    current = [row for row in active if row.get('id') == node['id']]
    if (len(current) > 1 or sum(row.get('id') == node['id'] for row in workflow) != 1
            or not (_valid_finish_time(node.get('actual_finish_time'))
                    or (historical_draft and not current and node.get('actual_finish_time') == 'completed'))):
        return None, False, 'design_node_unverified'
    # As on the version card, an active node must provide its own assignment.
    owners = (current[0] if current else node).get('owners')
    if not owner or not isinstance(owners, list) or not owners or not all(isinstance(v, str) and v for v in owners):
        return None, False, 'design_owner_unverified'
    if owner not in owners:
        return None, False, 'design_owner_mismatch'
    return node, bool(current), None


def design_node(item, owner):
    return _node_scope(item, owner)[:2]


def _version_issue(item, expected):
    actual = planning_version(item)
    if actual:
        if not expected:
            return 'planning_version_unverified'
        return 'planning_version_mismatch' if actual != expected else None
    values = _value(item.get('fields') or [], 'planning_version')
    if (isinstance(values, list) and all(type(v) in (str, int) and str(v).isascii() and str(v).isdigit()
                                        for v in values) and len(set(map(str, values))) > 1):
        return 'planning_version_ambiguous'
    return 'planning_version_unverified'


class _ScopeChanged(ValueError):
    def __init__(self, reason):
        super().__init__('version_design_scope_changed')
        self.reason = reason


def start(owner, configs, link, version, *, full_lifecycle=False):
    from .my_test_versions import _id
    from .requirement_command_jobs import _review_node, _story, enqueue

    version = _id(version)
    target = FEISHU_LINK.fullmatch(link) if isinstance(link, str) else None
    if not target or target[2] != 'story' or not version:
        raise ValueError('请选择版本中的一条需求生成用例')
    slug, _, story = target.groups()
    headers = project.project_headers()
    matches = []
    reasons = set()
    unreadable = False
    for cfg in configs:
        if cfg.get('mode') != 'development_design' or cfg['work_item_type_key'] != 'story':
            continue
        try:
            item = _story(cfg, story, ['name', 'planning_version', 'current_nodes'], headers)
        except (ValueError, project.ProjectRejected):
            unreadable = True
            continue
        if item.get('simple_name') != slug:
            continue
        node, _, issue = _node_scope(item, headers.get('X-USER-KEY'))
        reason = _version_issue(item, version) or issue
        if reason:
            reasons.add(reason)
        else:
            matches.append((cfg, item, node))
    if len(matches) != 1:
        reason = 'design_scope_unverified'
        if not matches and len(reasons) == 1:
            reason, = reasons
        elif not matches and not reasons and unreadable:
            reason = 'design_story_unverified'
        return dict(status='version_design_scope_changed', reason=reason)
    cfg, item, node = matches[0]
    if full_lifecycle and not _review_node(item):
        return dict(status='case_review_node_unverified')
    if node.get('actual_finish_time'):
        return dict(status='version_design_already_completed')
    return enqueue(owner, dict(status='prepare_cases', intent='design_cases', title=item['name'],
                               project=cfg['project_key'], app_id=cfg['app_id'], requirement_id=story,
                               selection=dict(planning_version_id=version, version_case_design=True)),
                   full_lifecycle=full_lifecycle)


def version_case_policy(project_policies, app_id, story, version):
    policy = project_policies.get(story) or {}
    default = project_policies.get('_version_case_sync', {}).get(version) or {}
    if (policy.get('agiletc') or default.get('app_id') != app_id
            or str((default.get('agiletc') or {}).get('version_label', '')).startswith('快速需求')):
        return policy
    return {
        **policy,
        'case_link_fields': policy.get('case_link_fields') or default.get('case_link_fields'),
        'agiletc': dict(default.get('agiletc') or {}, create_for_version=version),
    }


def resolve_case_set(target, requirement_url, title):
    """Find the official binding first, and reserve at most one new-case request."""
    product = str(target['product_line_id'])
    result = case_platform.search_case_platform_cases(
        requirement_link=requirement_url, product_line_id=product,
        base_url=case_platform.DEFAULT_CASE_PLATFORM_BASE_URL, limit=2, timeout=8)
    rows = result['items']
    if result['remote_total'] or rows:
        if (result['remote_total'] != 1 or len(rows) != 1
                or rows[0]['requirement_link'] != requirement_url
                or rows[0]['product_line_id'] != product):
            raise ValueError('agiletc_binding_ambiguous')
        identifier = rows[0]['id']
        if not re.fullmatch(r'[1-9][0-9]{0,19}', identifier):
            raise ValueError('agiletc_scope_mismatch')
        return int(identifier)
    with requirement_design._db() as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS requirement_agiletc_creations (
            requirement_url TEXT PRIMARY KEY)""")
        reserved = db.execute('INSERT OR IGNORE INTO requirement_agiletc_creations VALUES(?)',
                              (requirement_url,)).rowcount
    if not reserved:
        return None
    # An interrupted POST can have succeeded. Later ticks look up its binding without replaying it.
    try:
        return agiletc.create_case_set(target, requirement_url, title)
    except (RuntimeError, ValueError, OSError):
        return None


def _node_snapshot(item, name, account, expected_id=None):
    """Only a readable workflow can establish the absence of a separate review."""
    info = item.get('workflow_infos')
    nodes = info.get('workflow_nodes') if isinstance(info, dict) else None
    current = item.get('current_nodes', [])
    unknown = dict(status='unverified')
    if (not isinstance(nodes, list) or not nodes or not isinstance(current, list)
            or not all(isinstance(n, dict) and isinstance(n.get('name'), str) and n['name'].strip() for n in nodes)
            or not all(isinstance(n, dict) and KEY.fullmatch(str(n.get('id') or '')) for n in current)):
        return unknown
    found = [n for n in nodes if n['name'] == name]
    if not found and name != DESIGN_NODE:
        if (expected_id is not None or any(n.get('name') == name for n in current)
                or not any(n['name'] == DESIGN_NODE for n in nodes)):
            return unknown
        return dict(status='not_configured')
    if len(found) != 1:
        return unknown
    node, = found
    node_id = node.get('id')
    if (not KEY.fullmatch(str(node_id or '')) or (expected_id is not None and expected_id != node_id)
            or sum(n.get('id') == node_id for n in nodes) != 1):
        return unknown
    active = [n for n in current if n['id'] == node_id]
    finished = node.get('actual_finish_time')
    if len(active) > 1 or not _valid_finish_time(finished):
        return unknown
    if 'current_nodes' not in item and not finished:
        return unknown
    owners = (active[0] if active else node).get('owners')
    owner = 'unverified'
    if (account and isinstance(owners, list) and owners
            and all(isinstance(v, str) and v and v == v.strip() for v in owners)):
        owner = 'assigned' if account in owners else 'other'
    return dict(status='completed' if finished else 'active' if active else 'waiting', owner=owner)


def read_feishu_status(owner, username, identifier):
    """Read only the authenticated command's live scope. Never revise its saved receipt."""
    from contextlib import closing
    import os
    from pathlib import Path
    import sqlite3

    from .feishu_requirement_sync import _config
    from .my_test_versions import _command_version, _id
    from .requirement_command_jobs import CASE_REVIEW, _story, can_resume_design_only

    if not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{64}', identifier):
        raise ValueError('任务编号无效')
    path = requirement_design._root() / 'requirement-design.sqlite3'
    if not path.is_file() or path.is_symlink():
        raise requirement_design.Missing()
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
            row = db.execute("""SELECT config_key,story,result,due FROM requirement_commands
                                WHERE id=? AND owner=? AND intent='design_cases'""", (identifier, owner)).fetchone()
    except sqlite3.Error:
        raise ValueError('原任务暂时无法读取，请稍后重试') from None
    if not row:
        raise requirement_design.Missing()
    try:
        project_key, app = json.loads(row[0])
        story = _id(row[1])
        receipt = json.loads(row[2])
        expected = _id(_command_version(receipt))
        raw = json.loads(Path(os.environ['MIDSCENE_FEISHU_REQUIREMENT_CONFIG']).read_text(encoding='utf-8'))
        configs = raw if isinstance(raw, list) else [raw]
        if not story or receipt.get('app_id', app) != app:
            raise ValueError
        # Match the original job exactly, even in a shared configuration file.
        cfg, = [c for c in configs if c.get('user_id') == owner and c.get('project_key') == project_key
                and c.get('app_id') == app and c.get('mode') == 'development_design'
                and c.get('work_item_type_key') == 'story']
        _config(cfg)
        if cfg['username'] != username:
            raise ValueError
    except (OSError, KeyError, TypeError, AttributeError, ValueError):
        return dict(id=identifier, status='unverified', reason='design_scope_unverified')
    case_fields = []
    document_fields = []
    if expected and can_resume_design_only(receipt, row[3]):
        try:
            policies = json.loads(Path(os.environ['MIDSCENE_REQUIREMENT_COMMAND_POLICY']).read_text())
            policy = version_case_policy(policies[project_key], app, story, expected)
            fields = policy.get('case_link_fields')
            if (not (policy.get('agiletc') or {}).get('case_id') and isinstance(fields, list)
                    and fields and all(isinstance(k, str) and KEY.fullmatch(k) for k in fields)):
                if receipt['status'] != 'version_design_scope_changed' or receipt.get('confirmed_criteria'):
                    document_fields = [materials.document_field(cfg, policy), 'description']
                    document_fields.extend(cfg[k] for k in ('scenario_field', 'revision_field') if k in cfg)
                case_fields = fields
        except (AttributeError, TypeError, KeyError, ValueError, OSError):
            pass  # Status remains readable. A missing policy cannot authorize recovery.
    try:
        headers = project.project_headers()
        item = _story(cfg, story, ['planning_version', 'current_nodes', *case_fields, *document_fields], headers)
        actual = _id(planning_version(item))
        issue = _version_issue(item, expected)
    except (OSError, project.ProjectUnavailable, project.ProjectRejected, KeyError, TypeError, ValueError):
        return dict(id=identifier, status='unverified', reason='design_story_unverified')
    account = headers.get('X-USER-KEY')
    design = _node_snapshot(item, DESIGN_NODE, account)
    versions = _design_versions(item)
    node, active, problem = _node_scope(item, account)
    recovery = dict(available=False)
    if (case_fields and expected in versions and node and active and not problem
            and not node.get('actual_finish_time') and design == dict(status='active', owner='assigned')
            and not _existing_link(item, case_fields)):
        recovery = dict(available=True, planning_version_ids=versions, design_node_id=str(node['id']),
                        prior_full_lifecycle=bool(receipt.get('full_lifecycle') or receipt.get('review_requested')))
        if document_fields and _value(item['fields'], document_fields[0]):
            try:
                material = materials.document_material(cfg, item, policy)
                revision = materials.approval_revision(item, material.clauses, cfg, policy, images=material.images)
                criteria = receipt.get('confirmed_criteria') or policy.get('design_clarifications')
                notes = []
                if criteria and criteria.get('revision') == revision:
                    notes = _design_clarifications(dict(design_clarifications=criteria), story, expected, revision)
                source, _ = _item(dict(cfg, acceptance_field=document_fields[0]), item, story,
                                  document_clauses=material.clauses)
                recovery.update(prd_revision=revision, confirmed_notes=notes,
                                prd_clause_count=len(source['acceptance_criteria']))
            except (ValueError, OSError, KeyError, AttributeError, TypeError, RuntimeError):
                recovery = dict(available=False, reason='prd_document_unverified')
        elif receipt['status'] != 'version_design_scope_changed' or receipt.get('confirmed_criteria'):
            recovery = dict(available=False, reason='prd_document_unverified')
    return dict(id=identifier, status='checked', expected_version=expected, current_version=actual,
                story=story, current_versions=versions, recovery=recovery, version_issue=issue, design=design,
                review=_node_snapshot(item, CASE_REVIEW, account, receipt.get('review_node_id')))


def _same_design_title(item, prior):
    """Compare display titles. Keep the unmodified Feishu name for all material hashes."""
    raw, saved = item.get('name'), prior.get('title')
    return (isinstance(raw, str) and isinstance(saved, str) and bool(raw.strip())
            and raw.strip() == saved.strip())


def refresh_materials(row, cfg, policy, refresh_id):
    """Read current linked materials and create a new draft for an already completed node."""
    from .requirement_command_jobs import CASE_REVIEW, _story

    prior = json.loads(row['result'])
    story = row['story']
    headers = project.project_headers()
    prd_field = materials.document_field(cfg, policy)
    figma_field = materials.design_field(cfg, policy)
    fields = ['name', 'description', 'planning_version', 'current_nodes', prd_field]
    fields.extend(cfg[key] for key in ('scenario_field', 'revision_field') if key in cfg)
    if figma_field:
        fields.append(figma_field)
    item = _story(cfg, story, list(dict.fromkeys(fields)), headers)
    refresh = prior.get('material_refresh') or {}
    repair = refresh.get('repair_draft') is True
    node, active, issue = _node_scope(item, headers.get('X-USER-KEY'), historical_draft=not repair)
    previous_version = (prior.get('selection') or {}).get('planning_version_id')
    if repair:
        saved = prior.get('design_pin') or []
        reason = issue
        if (active or not _same_design_title(item, prior) or prior.get('design_only_recovery') is not True
                or prior.get('agiletc_url') or len(saved) != 4 or refresh.get('id') != refresh_id):
            reason = 'design_scope_unverified'
        if not reason:
            pin = (*saved[:3], tuple(saved[3]))
            reason = _pinned_design_issue(item, prior, story, node, pin)
        if 'confirmed_criteria' in prior:
            policy = dict(policy, design_clarifications=prior['confirmed_criteria'])
    else:
        prior_versions = prior.get('planning_version_ids') or []
        version = planning_version(item)
        reason = _version_issue(item, previous_version or version) or issue
        if not reason and prior_versions and version not in prior_versions:
            reason = 'planning_version_mismatch'
    if reason or not node.get('actual_finish_time'):
        return dict(status='blocked', reason='version_design_scope_changed',
                    scope_reason=reason or 'design_node_inactive')

    review = _node_snapshot(item, CASE_REVIEW, headers.get('X-USER-KEY'), prior.get('review_node_id'))
    scope = dict(design_node='completed',
                 review_node='unchanged' if review['status'] in ('active', 'waiting') else review['status'])
    notes = []
    try:
        material = materials.document_material(cfg, item, policy)
        if repair:
            from .completed_design_source import refresh_inputs
            selected, choice, notes = refresh_inputs(cfg, item, policy, prior, story, previous_version, material)
            if choice:
                scope['figma_section_selection'] = choice
        else:
            selected = materials.discover_figma(cfg, item, material.clauses, policy,
                                                accept_linked_group=True, include_prd_links=True)
    except ValueError as error:
        return dict(scope, status='blocked', reason=str(error))
    evidence = dict(scope, prd_image_count=len(material.images), figma_frame_count=len(selected.links),
                    figma_unavailable=selected.unavailable, figma_origin=selected.origin,
                    prd_revision=materials.approval_revision(item, material.clauses, cfg, policy,
                                                             images=material.images))
    if not selected.links:
        return dict(evidence, status='blocked', reason=selected.reason)
    source_cfg = dict(materials.generation_scope(cfg, selected), acceptance_field=prd_field,
                      prd_images=material.images)
    source_cfg = _target_scope(source_cfg, policy, story, previous_version)
    if notes:
        source_cfg['design_clarifications'] = notes
    focus = refresh.get('focus')
    if focus:
        source_cfg['pilot_focus'] = focus
    if figma_field:
        source_cfg['figma_field'] = figma_field
    source, _ = _item(source_cfg, item, story, document_clauses=material.clauses)
    event = requirement_intake._event(source)
    try:
        result = generation.create_refresh_design(source_cfg, event, selected.links, refresh_id)
    except ValueError as error:
        return dict(evidence, status='blocked', reason=str(error))
    if result['status'] in ('design_busy', 'design_running'):
        return dict(evidence, status='queued')
    if result['status'] != 'design_completed':
        return dict(evidence, status='blocked', reason=result['status'], design=result)
    _, saved = requirement_design.completed_design(row['owner'], result['source_id'], result['design_id'])
    design = saved['result']
    gaps = [gap for gap in requirement_coverage.review_gaps(design)
            if gap['code'] in QUALITY_GAPS | {'expectations_unresolved'}]
    return dict(evidence, status='draft_ready', design=result, case_count=len(design['cases']),
                review_gaps=gaps)


def _design_clarifications(policy, story, version, revision):
    # Only scoped server policy or decisions saved by the owner. Never accept them from a PRD or model.
    if 'design_clarifications' not in policy:
        return []
    value = policy['design_clarifications']
    if (not isinstance(value, dict) or value.get('story') != story or value.get('version') != version
            or not isinstance(revision, str) or not re.fullmatch('[a-f0-9]{64}', revision)
            or value.get('revision') != revision or not isinstance(value.get('notes'), list)
            or not value['notes']):
        raise ValueError('design_inputs_changed')
    notes = [requirement_design._text(text, 880) for text in value['notes']]
    if (len(notes) > 100 or len(notes) != len(set(notes))
            or any(len(note.splitlines()) != 1 or chr(0) in note for note in notes)):
        raise ValueError('请逐行填写不重复的补充口径')
    return notes


def _target_scope(cfg, policy, story, version):
    if 'design_target' not in policy:
        return cfg
    if (policy['design_target'] != 'desktop_client' or policy.get('design_story') != story
            or not version or policy.get('planning_version_id') != version
            or not cfg.get('app_id') or cfg['app_id'] != policy.get('app_id')):
        raise ValueError('design_inputs_changed')
    if 'figma_canvas_selection' in policy and policy.get('figma_link_sha256') and 'figma_section' not in policy:
        cfg = dict(cfg, verified_figma_canvas=policy['figma_canvas_selection'])
    return dict(cfg, design_target=policy['design_target'])


def _design_fields_revision(cfg, policy, item):
    """Pin inputs outside the wiki snapshot without storing clear-text story content."""
    fields = item['fields']
    keys = [materials.design_field(cfg, policy), cfg.get('scenario_field'), cfg.get('revision_field')]
    values = [item.get('name'), _value(fields, 'description', rich_text=True),
              [(key, _value(fields, key)) for key in keys if key]]
    if 'design_clarifications' in policy:
        values.append(policy['design_clarifications'])
    for key in ('design_target', 'design_story', 'figma_canvas_selection', 'figma_link_sha256'):
        if key in policy:
            values.append([key, policy[key]])
    return hashlib.sha256(requirement_intake._json(values).encode()).hexdigest()


def _existing_link(item, keys):
    for key in keys:
        matches = [field for field in item.get('fields') or [] if field.get('field_key') == key]
        if len(matches) > 1 or (matches and matches[0].get('field_value') not in (None, '', [])):
            return True
    return False


def _design_versions(item):
    values = _value(item.get('fields') or [], 'planning_version')
    if (not isinstance(values, list) or not values or not all(type(x) in (int, str)
            and re.fullmatch(r'[1-9][0-9]{0,19}', str(x)) for x in values)):
        return []
    actual = sorted(map(str, values))
    return actual if len(set(actual)) == len(values) else []


def _matches_quick_release(item, cfg, story, version, label, headers):
    """A monthly label must come from the one release linked by this exact story."""
    key = cfg['project_key']
    if (item.get('project_key') != key or item.get('work_item_type_key') != 'story'
            or str(item.get('id')) != story or _design_versions(item) != [version]):
        return False
    details = item.get('relation_fields_detail')
    if not isinstance(details, list):
        return False
    links = [f.get('detail') for f in details if isinstance(f, dict) and f.get('field_key') == 'planning_version']
    if len(links) != 1 or not isinstance(links[0], list) or len(links[0]) != 1 or not isinstance(links[0][0], dict):
        return False
    rel = links[0][0]
    kind = rel.get('work_item_type_key')
    if (not isinstance(kind, str) or not KEY.fullmatch(kind) or kind == 'story'
            or rel.get('project_key') != key or str(rel.get('story_id')) != version
            or any(rel.get(field) not in (None, '', label) for field in ('name', 'work_item_name'))):
        return False
    rows = project.project_post(f'/open_api/{key}/work_item/{kind}/query',
                                dict(work_item_ids=[int(version)], fields=['name']), headers=headers).get('data')
    return (isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict)
            and rows[0].get('project_key') == key and rows[0].get('work_item_type_key') == kind
            and str(rows[0].get('id')) == version and rows[0].get('name') == label)


def _pinned_design_issue(item, prior, story, node, pin):
    """Operator-only design recovery. Pin all associations, including the secondary version."""
    saved = prior.get('selection') or {}
    target = saved.get('planning_version_id')
    if pin is None:
        return _version_issue(item, target)
    if (not saved.get('version_case_design') or not node
            or any(prior.get(k) for k in ('review_requested', 'full_lifecycle', 'joint_required'))
            or str(item.get('id')) != story or pin[:3] != (story, target, str(node['id']))):
        return 'design_scope_unverified'
    actual = _design_versions(item)
    if not actual or target not in actual or tuple(actual) != pin[3]:
        return 'planning_version_mismatch'
    return None


def _can_retry_generation(prior, pin, revision):
    """Only the pinned design command can recover an unsynchronized failed generation."""
    design = prior.get('design')
    return (pin is not None and prior.get('design_only_recovery') is True
            and prior.get('status') == 'design_failed' and prior.get('confirmed_prd_revision') == revision
            and isinstance(design, dict) and design.get('status') == 'design_failed'
            and bool(design.get('design_id') and design.get('source_id'))
            and not any(prior.get(key) for key in ('agiletc_url', 'design_node', 'review_node', 'review_requested',
                                                  'full_lifecycle', 'joint_required', 'review_node_id',
                                                  'design_node_requested', 'prd_only_completed')))


def _manual_approval(policy, prior):
    """An outstanding approval survives a worker restart or a missing configuration flag."""
    return (policy.get('manual_design_approval') is True or policy.get('design_target') == 'desktop_client'
            or prior.get('manual_design_approval') is True or prior.get('design_target') == 'desktop_client'
            or bool(prior.get('figma_frame_count') and (prior.get('prd_sync_confirmation_revision')
                                                        or prior.get('prd_sync_approved_revision'))))


def _sync_revision(cfg, policy, prior, proof, item, node_id, links, frozen, cases, target):
    """Use the same evidence before publishing and when recovering an interrupted review."""
    from .requirement_command_jobs import _review_node

    field = materials.design_field(cfg, policy)
    run_id = proof['design']['design_id']
    inputs = [str(item['id']), prior['selection']['planning_version_id'], proof['prd_review_revision'],
              proof['material_revision'], _value(item['fields'], field) if field else None, run_id, cases]
    if links:
        inputs.extend([proof['design_fields_revision'], links, frozen['figma_refs'],
                       [image['sha256'] for image in frozen['prototypes']],
                       target, policy.get('case_link_fields') or [], node_id, (_review_node(item) or {}).get('id')])
    if proof.get('design_sync_audit'):
        inputs.append(dict(design_sync_audit=proof['design_sync_audit']))
    decisions = requirement_design_review.current_decisions(run_id, prior)
    if decisions:
        inputs.append(decisions)
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def advance(row, cfg, policy, *, design_pin=None):
    prior = json.loads(row['result'])
    manual = _manual_approval(policy, prior)
    result = _advance(row, cfg, policy, prior, manual, design_pin)
    if manual:
        result['manual_design_approval'] = True
    return result


def _advance(row, cfg, policy, prior, manual, design_pin):
    from .requirement_command_jobs import _finish_node, _linked, _review_node, _story, _sync_and_writeback

    story = row['story']
    version = prior['selection']['planning_version_id']
    headers = project.project_headers()
    case_fields = policy.get('case_link_fields') or []
    target = policy.get('agiletc') or {}
    valid_fields = case_fields and all(isinstance(field, str) and KEY.fullmatch(field) for field in case_fields)
    bound = bool(target.get('case_id') and policy.get('requirement_url') and valid_fields)
    label = str(target.get('version_label', ''))
    quick = label.startswith('快速需求')
    auto = (not target.get('case_id') and target.get('create_for_version') == version and valid_fields
            and isinstance(target.get('product_line_id'), int) and target['product_line_id'] > 0
            and KEY.fullmatch(str(target.get('biz_id', ''))) and target['biz_id'] not in ('root', '-1')
            and KEY.fullmatch(str(target.get('username', '')))
            and (re.fullmatch(r'V[0-9]+(?:\.[0-9]+){1,3}', label) or agiletc.QUICK_LABEL.fullmatch(label)))
    scoped = (prior['selection'].get('version_case_design') is True and policy.get('planning_version_id') == version)
    if quick and (not auto or not scoped or target.get('planning_version_label')
                  or policy.get('app_id', cfg['app_id']) != cfg['app_id']
                  or type(policy.get('manual_design_approval', False)) is not bool
                  or not isinstance(case_fields, list) or len(case_fields) != len(set(case_fields))
                  or not isinstance(target.get('username'), str) or type(target.get('product_line_id')) is not int
                  or type(target.get('biz_id')) not in (str, int) or str(target['biz_id']) == '-1'
                  or not isinstance(version, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', version)):
        return dict(status='case_sync_target_missing')
    try:
        _target_scope(cfg, policy, story, version)
    except ValueError:
        return dict(status='design_inputs_changed')
    if prior.get('design_target') and prior['design_target'] != policy.get('design_target'):
        return dict(status='design_inputs_changed')
    # An explicit choice at confirmation takes precedence over the story default.
    if (scoped and policy.get('finish_review_node') is True and design_pin is None
            and not prior.get('design_only_recovery') and 'review_requested' not in prior):
        prior['review_requested'] = True
    prd_field = materials.document_field(cfg, policy)
    figma_field = materials.design_field(cfg, policy)
    fields = ['description', 'planning_version', 'current_nodes', prd_field, *case_fields]
    fields.extend(cfg[key] for key in ('scenario_field', 'revision_field') if key in cfg)
    if figma_field:
        fields.append(figma_field)

    def fetch():
        item = _story(cfg, story, fields, headers)
        if quick and not _matches_quick_release(item, cfg, story, version, label, headers):
            raise ValueError('design_inputs_changed')
        return item

    try:
        item = fetch()
    except ValueError as error:
        if str(error) != 'design_inputs_changed':
            raise
        return dict(status='version_design_scope_changed', reason='planning_version_mismatch')
    node, active, issue = _node_scope(item, headers.get('X-USER-KEY'))
    reason = issue or _pinned_design_issue(item, prior, story, node, design_pin)
    if reason:
        return dict(status='version_design_scope_changed', reason=reason)
    if design_pin is not None and not node.get('actual_finish_time'):
        if not active:
            return dict(status='version_design_scope_changed', reason='design_node_inactive')
        if not auto or bound or _existing_link(item, case_fields):
            return dict(status='draft_writeback_conflict')
    if node.get('actual_finish_time'):
        if not prior.get('review_requested') or not prior.get('design'):
            return dict(status='completed', design_node='completed')
        if manual and not prior.get('prd_sync_approved_revision'):
            return dict(status='case_review_blocked', design_node='completed', reason='design_inputs_changed')
        # Recover the link if the worker stopped after Feishu completed the design node.
        url = prior.get('agiletc_url')
        if not url and case_fields:
            first = _value(item['fields'], case_fields[0])
            url = first.get('link') if isinstance(first, dict) else first
        if not isinstance(url, str) or not CASE_LINK.fullmatch(url):
            return dict(status='case_review_blocked', design_node='completed',
                        reason='agiletc_review_content_unverified')
        return _review_synced_design(row, cfg, policy,
                                    dict(prior, design_node='completed', agiletc_url=url), fetch, headers)

    binding_pending = prior.get('status') == 'case_sync_target_missing' and not (bound or auto)
    if binding_pending:
        return dict(status='case_sync_target_missing')
    if prior.get('status') in {'design_waiting_node', 'prd_sync_waiting_node'} and not active:
        return dict(status=prior['status'])
    if policy.get('large_prd') is True and 'figma_link_sha256' in policy:
        issue = materials.check_linked_design(cfg, item, policy)
        if issue:
            return dict(status='awaiting_materials', materials=[
                dict(source='figma', status='blocked', reason=issue)])
    try:
        material = materials.document_material(cfg, item, policy)
        prd = material.clauses
    except ValueError as error:
        if not str(error).startswith('prd_document_'):
            raise
        return dict(status='awaiting_materials', materials=[
            dict(source='prd', status='blocked', reason=str(error))])

    revision = materials.approval_revision(item, prd, cfg, policy, images=material.images)
    choice = prior.get('figma_section_selection')
    if ('confirmed_prd_revision' in prior or 'confirmed_criteria' in prior or 'figma_section_selection' in prior):
        if (design_pin is None or prior.get('design_only_recovery') is not True
                or prior.get('confirmed_prd_revision') != revision):
            return dict(status='design_inputs_changed')
        if 'confirmed_criteria' in prior:
            policy = dict(policy, design_clarifications=prior['confirmed_criteria'])
    # Use supplemental PRD frames on the first run too, within the configured files.
    # A legacy canvas binding must stay on its single explicitly selected layer.
    combine = 'figma_link_sha256' in policy or (bool(cfg.get('figma_files')) and not cfg.get('figma_canvas_frame'))
    if 'figma_section_selection' in prior:
        selected = materials.selected_section(cfg, item, prd, policy, choice)
        if not selected.links or prior.get('prd_only_revision'):
            return dict(status='design_inputs_changed')
    else:
        selected = materials.discover_figma(cfg, item, prd, policy, accept_linked_group=True,
                                            include_prd_links=combine)
    field_revision = _design_fields_revision(cfg, policy, item)
    if 'figma_link_sha256' in policy and not selected.links:
        return dict(status='awaiting_materials', materials=[
            dict(source='figma', status='blocked', reason=selected.reason or 'figma_binding_changed')])
    if not selected.links and prior.get('prd_only_revision') != revision:
        confirmation = materials.confirmation(item, prd, selected, cfg, policy)
        confirmation['confirmation_revision'] = revision
        if (selected.candidates and auto and active and not _existing_link(item, case_fields)
                and prior['selection'].get('version_case_design') is True
                and not any(prior.get(k) for k in ('review_requested', 'full_lifecycle', 'joint_required'))):
            confirmation['section_design_pin'] = [story, version, str(node['id']), _design_versions(item)]
        else:
            confirmation.pop('figma_candidates', None)
        return confirmation

    source_cfg = dict(materials.generation_scope(cfg, selected), acceptance_field=prd_field,
                      prd_images=material.images)
    try:
        source_cfg = _target_scope(source_cfg, policy, story, version)
        decisions = _design_clarifications(policy, story, version, revision)
    except ValueError:
        return dict(status='design_inputs_changed')
    if decisions:
        source_cfg['design_clarifications'] = decisions
    if selected.links and figma_field:
        source_cfg['figma_field'] = figma_field
    try:
        source, _ = _item(source_cfg, item, story, document_clauses=prd)
        event = requirement_intake._event(source)
        design_cfg = dict(source_cfg, clause_count=len(event['acceptance_criteria']))
        if (active and auto and not bound and 'worker_lease' in row
                and _can_retry_generation(prior, design_pin, revision)):
            design_cfg['_allow_embedded_algorithm_retry'] = True
            design_cfg['_embedded_retry_origin'] = (prior['design']['source_id'], prior['design']['design_id'])
        result = generation.create_design(design_cfg, event, selected.links or None)
    except ValueError as error:
        reason = str(error)
        if not reason.startswith(('figma_', 'prd_document_')):
            raise
        source_type = 'figma' if reason.startswith('figma_') else 'prd'
        return dict(status='awaiting_materials', materials=[dict(source=source_type, status='blocked', reason=reason)])
    result = dict(result)
    failure = generation.design_failure_code(result.pop('reason', None))
    evidence = dict(design=result, planning_version_ids=[version], material_revision=event['revision'],
                    prd_review_revision=revision, prd_image_count=len(material.images),
                    design_fields_revision=field_revision, figma_frame_count=len(selected.links),
                    figma_origin=selected.origin, figma_unavailable=selected.unavailable)
    if source_cfg.get('design_target'):
        evidence['design_target'] = source_cfg['design_target']
    if prior.get('review_requested') and (review_node := _review_node(item)):
        evidence['review_node_id'] = review_node['id']
    if result['status'] != 'design_completed':
        if result['status'] == 'design_failed' and failure:
            evidence['reason'] = result['reason'] = failure
        return dict(evidence, status=result['status'])
    try:
        frozen, saved = requirement_design.completed_design(row['owner'], result['source_id'], result['design_id'])
    except requirement_design.Missing:
        return dict(evidence, status='design_inputs_changed')
    if frozen.get('design_target') != source_cfg.get('design_target'):
        return dict(evidence, status='design_inputs_changed')
    checked_frames = {}
    run_id = result['design_id']
    reviewed = requirement_design_review.apply_decisions(saved['result'], run_id, prior)
    cases = reviewed['cases']
    evidence['case_count'] = len(cases)
    evidence['coverage_review_findings'] = list(requirement_design_review.findings(reviewed))
    evidence['material_references'] = reviewed.get('coverage', {}).get('references', [])
    gaps = requirement_coverage.review_gaps(reviewed)
    design_gaps = QUALITY_GAPS
    if prior.get('review_requested'):
        design_gaps = design_gaps | {'expectations_unresolved'}
    stats = requirement_coverage.design_sync_coverage(reviewed, prior, gaps)
    if stats:
        evidence['design_sync_coverage'] = stats
        if stats['missing'] and stats['eligible']:
            evidence['design_sync_audit'] = reviewed['evidence']['audit_sha256']
    if not cases or (not stats.get('eligible') and any(gap['code'] in design_gaps for gap in gaps)):
        return dict(evidence, status='prd_design_coverage_pending', review_gaps=gaps)
    if not selected.links or manual:
        confirmation = _sync_revision(cfg, policy, prior, evidence, item, node['id'],
                                      selected.links, frozen, cases, target)
        if prior.get('prd_sync_approved_revision') != confirmation:
            return dict(evidence, status='prd_only_design_ready', prd_sync_confirmation_revision=confirmation)
    if not active:
        return dict(evidence, status='design_waiting_node' if selected.links else 'prd_sync_waiting_node')
    if not (bound or auto):
        return dict(evidence, status='case_sync_target_missing')

    def verified_scope(*, finishing=False):
        if 'worker_lease' in row:
            if not requirement_design.authorized(row['owner'], cfg['username']):
                raise PermissionError('permission_forbidden')
            with requirement_design._db() as db:
                current_job = db.execute("""SELECT result FROM requirement_commands
                       WHERE id=? AND owner=? AND story=? AND intent='design_cases' AND due=?""",
                       (row['id'], row['owner'], story, row['worker_lease'])).fetchone()
            if not current_job or current_job['result'] != row['result']:
                raise ValueError('design_inputs_changed')
        latest = fetch()
        current, is_active, issue = _node_scope(latest, headers.get('X-USER-KEY'))
        if issue or current['id'] != node['id']:
            raise _ScopeChanged(issue or 'design_node_unverified')
        completed_by_workflow = bool(finishing and current.get('actual_finish_time'))
        if not (is_active or completed_by_workflow):
            raise _ScopeChanged('design_node_inactive')
        if (_pinned_design_issue(latest, prior, story, current, design_pin)
                or _design_fields_revision(cfg, policy, latest) != field_revision
                or not materials.current_inputs_match(cfg, policy, item, latest, revision,
                                                      embedded=True, same_stage=not completed_by_workflow)):
            raise ValueError('design_inputs_changed')
        if choice and materials.selected_section(cfg, latest, prd, policy, choice).links != selected.links:
            raise ValueError('design_inputs_changed')
        if isinstance(frozen, dict) and frozen.get('figma_section'):
            fresh = materials.discover_figma(cfg, latest, prd, policy, accept_linked_group=True,
                                             include_prd_links=combine)
            if fresh.section != frozen['figma_section'] or fresh.links != selected.links:
                raise ValueError('figma_frame_unavailable' if fresh.reason == 'figma_search_unavailable'
                                 else 'design_inputs_changed')
        materials.verify_bound_frames(source_cfg, frozen, checked_frames, links=selected.links)
        return latest

    def field_case_ids(latest):
        ids = set()
        for key in case_fields:
            value = _value(latest['fields'], key)
            url = value.get('link') if isinstance(value, dict) else value
            if not url:
                continue
            link = CASE_LINK.fullmatch(url) if isinstance(url, str) else None
            if not link:
                raise ValueError('draft_writeback_conflict')
            if auto and url.split('/')[4] != str(target['product_line_id']):
                raise ValueError('draft_writeback_conflict')
            ids.add(int(link[1]))
        return ids

    case_id = target.get('case_id')

    def verified(*, finishing=False):
        latest = verified_scope(finishing=finishing)
        if field_case_ids(latest) - {case_id}:
            raise ValueError('draft_writeback_conflict')
        return latest

    try:
        if auto:
            current = verified_scope()
            if design_pin is not None and _existing_link(current, case_fields):
                return dict(evidence, status='draft_writeback_conflict')
            linked_ids = field_case_ids(current)
            if len(linked_ids) > 1:
                raise ValueError('draft_writeback_conflict')
            requirement_url = f"https://project.feishu.cn/{current['simple_name']}/story/detail/{story}"
            if not FEISHU_LINK.fullmatch(requirement_url):
                raise _ScopeChanged('design_scope_unverified')
            case_id = next(iter(linked_ids)) if linked_ids else resolve_case_set(target, requirement_url, current['name'])
            if case_id is None:
                return dict(evidence, status='agiletc_creation_pending')
            policy = dict(policy, requirement_url=requirement_url, agiletc=dict(target, case_id=case_id))
        elif str(case_id).isdigit():
            case_id = int(case_id)
        verified()
        clean_cases = [{key: value for key, value in case.items() if key != 'source_refs'} for case in cases]
        url = _sync_and_writeback(cfg, story, policy, case_fields, headers,
                                  {'result': {'cases': clean_cases}}, verified)

        def linked():
            latest = verified(finishing=True)
            if not _linked(latest, case_fields, url):
                raise ValueError('design_case_link_changed')
            return latest

        phase = _finish_node(design_cfg, story, DESIGN_NODE, node['id'], linked, headers)
        receipt = dict(evidence, status='completed' if phase == 'completed' else 'design_node_pending',
                       design_node=phase, agiletc_url=url, **({'reason': phase} if phase != 'completed' else {}))
        if phase == 'completed' and prior.get('review_requested'):
            return _review_synced_design(row, cfg, policy, receipt, fetch, headers, approval_target=target)
        return receipt
    except _ScopeChanged as error:
        return dict(evidence, status=str(error), reason=error.reason)
    except ValueError as error:
        if str(error) in {'version_design_scope_changed', 'design_inputs_changed', 'draft_writeback_conflict',
                          'design_case_link_changed', 'agiletc_binding_ambiguous', 'agiletc_scope_mismatch'}:
            return dict(evidence, status=str(error))
        if str(error) == 'figma_frame_unavailable':
            return dict(evidence, status='awaiting_materials',
                        materials=[dict(source='figma', status='blocked', reason=str(error))])
        if str(error).startswith('prd_document_'):
            return dict(evidence, status='design_inputs_changed')
        raise


def _review_synced_design(row, cfg, policy, receipt, fetch, headers, *, approval_target=None):
    """Review an explicitly selected version design after the saved cases and design node are verified."""
    from .requirement_command_jobs import _finish_review_node, _linked, _review_node

    prior = json.loads(row.get('result') or '{}')
    manual = _manual_approval(policy, prior) or receipt.get('manual_design_approval') is True
    version = (prior.get('selection') or {}).get('planning_version_id')
    if manual and (not version or prior.get('review_requested') is not True
                   or not prior.get('prd_sync_approved_revision')):
        return dict(receipt, status='case_review_blocked', reason='design_inputs_changed')
    try:
        _target_scope(cfg, policy, row['story'], version)
    except ValueError:
        return dict(receipt, status='case_review_blocked', reason='design_inputs_changed')
    fields = policy.get('case_link_fields') or []
    target = policy.get('agiletc') or {}
    url = receipt['agiletc_url']
    link = CASE_LINK.fullmatch(url)
    if not fields or not link or (target.get('case_id') and str(target['case_id']) != link[1]):
        return dict(receipt, status='case_review_blocked', reason='agiletc_review_content_unverified')
    try:
        current = fetch()
    except ValueError as error:
        if str(error) != 'design_inputs_changed':
            raise
        return dict(receipt, status='case_review_blocked', reason=str(error))
    node = _review_node(current)
    if not node or node['id'] != receipt.get('review_node_id', node['id']):
        return dict(receipt, status='case_review_node_unverified')
    saved = receipt['design']
    try:
        frozen, run = requirement_design.completed_design(row['owner'], saved['source_id'], saved['design_id'])
    except requirement_design.Missing:
        return dict(receipt, status='case_review_blocked', reason='design_inputs_changed')
    checked_frames = {}
    if ((frozen or {}).get('design_target') != policy.get('design_target')
            or receipt.get('design_target') != policy.get('design_target')):
        return dict(receipt, status='case_review_blocked', reason='design_inputs_changed')
    design = requirement_design_review.apply_decisions(run['result'], saved['design_id'], prior or receipt)
    review_gaps = [gap for gap in requirement_coverage.review_gaps(design)
                   if gap['code'] in QUALITY_GAPS | {'expectations_unresolved'}]
    if review_gaps:
        return dict(receipt, status='case_review_blocked', review_gaps=review_gaps)

    def verified():
        item = fetch()
        if not _linked(item, fields, url):
            raise ValueError('design_case_link_changed')
        if ('design_fields_revision' in receipt
                and _design_fields_revision(cfg, policy, item) != receipt['design_fields_revision']):
            raise ValueError('design_inputs_changed')
        material = materials.document_material(cfg, item, policy)
        if materials.approval_revision(item, material.clauses, cfg, policy, images=material.images) != receipt.get('prd_review_revision'):
            raise ValueError('design_inputs_changed')
        scope = cfg
        links = None
        pinned = 'figma_link_sha256' in policy
        large_section = isinstance(frozen, dict) and 'figma_section' in frozen
        if pinned or large_section or (isinstance(frozen, dict) and frozen.get('figma_refs')
                                      and (manual or not cfg.get('figma_files'))):
            # Rediscover the same links as generation before comparing the approval digest.
            combine = pinned or (bool(cfg.get('figma_files')) and not cfg.get('figma_canvas_frame'))
            selected = materials.discover_figma(cfg, item, material.clauses, policy,
                                                accept_linked_group=True, include_prd_links=combine)
            if (pinned or manual or large_section) and not selected.links:
                raise ValueError('figma_frame_unavailable' if selected.reason == 'figma_search_unavailable'
                                 else 'design_inputs_changed')
            scope = materials.generation_scope(cfg, selected)
            links = selected.links
        materials.verify_bound_frames(scope, frozen, checked_frames, links=links, count=receipt.get('figma_frame_count'))
        if manual:
            finished, active, issue = _node_scope(item, headers.get('X-USER-KEY'))
            if (issue or active or not finished.get('actual_finish_time') or str(item.get('id')) != row['story']
                    or _version_issue(item, version) or not receipt.get('material_revision')
                    or not receipt.get('design_fields_revision')):
                raise ValueError('design_inputs_changed')
            # An auto-created AgileTC id is learned after approval. Hash the original target.
            digest = _sync_revision(cfg, policy, prior, receipt, item, finished['id'], links,
                                    frozen, design['cases'], approval_target or target)
            if prior['prd_sync_approved_revision'] != digest:
                raise ValueError('design_inputs_changed')
        return item

    try:
        verified()
        cases = [{key: value for key, value in case.items() if key != 'source_refs'} for case in design['cases']]
        requirement_url = f"https://project.feishu.cn/{current['simple_name']}/story/detail/{row['story']}"
        if not agiletc.verify_review_cases(dict(target, case_id=int(link[1])), requirement_url, row['story'], cases):
            return dict(receipt, status='case_review_blocked', reason='agiletc_review_content_unverified')
        review_receipt = {key: value for key, value in receipt.items() if key != 'reason'}
        return {**review_receipt, **_finish_review_node(dict(cfg, clause_count=len(design['coverage']['requirements'])),
                                                       row['story'], verified, headers, expected_id=node['id'])}
    except ValueError as error:
        reason = str(error)
        if reason in {'design_inputs_changed', 'design_case_link_changed', 'agiletc_scope_mismatch', 'figma_frame_unavailable'} or reason.startswith('prd_document_'):
            return dict(receipt, status='case_review_blocked', reason=reason)
        raise
