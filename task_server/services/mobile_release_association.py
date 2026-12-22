"""Associate a scoped mobile regression with its owned design and original Feishu story."""
import json
import re

from . import feishu_project_client as project, requirement_design
from .feishu_requirement_sync import _scoped_id

C2_TITLE = '切换人气图案预设并验证选中态变化及下一步状态'


def _mobile_scope(title, platform):
    if not isinstance(title, str):
        return False
    if re.search(r'ipad|pad|平板', title, re.I) and '手机' not in title:
        # Tablet apps also use the word App. Require a separate phone scope in mixed titles.
        if not re.search(r'[【\[]app[】\]]|app\s*[+、/与和&]\s*(?:i?pad|平板)|'
                         r'(?:i?pad|平板)\s*[+、/与和&]\s*app', title, re.I):
            return False
    named = set(re.findall(r'android|ios|安卓', title.lower()))
    if named:
        return platform in named or (platform == 'android' and '安卓' in named)
    return bool(re.search(r'手机|(?<![a-z])app(?![a-z])', title, re.I))


def _original_case(result, platform, smoke_id=None):
    checks = result.get('checks', {})
    if (checks.get('draft_complete') is not True or checks.get('partial') is not False
            or any(checks.get(k) != [] for k in ('cases_without_plan','unreferenced_source_ids','uncovered_point_ids'))):
        return None
    matches = [c for c in result.get('cases', []) if c.get('id') == (smoke_id or 'C2')
               and (smoke_id or c.get('title') == C2_TITLE)]
    if len(matches) != 1:
        return None
    case = matches[0]
    plan, script = case.get('plan', {}), case.get('scripts', {}).get(platform, {})
    if (plan.get('kind') == 'ui' and platform in plan.get('platforms', [])
            and script.get('ready') is True and script.get('yaml_content')
            and re.fullmatch('[0-9a-f]{64}', str(script.get('revision', '')))):
        return dict(id=case['id'], title=case['title'], script_revision=script['revision'])


def _designs(cfg, platform, feature, smoke_id=None):
    found = []
    with requirement_design._db() as db:
        rows = db.execute("""SELECT s.id source_id, s.meta, s.created source_created,
                               d.id design_id, d.finished, d.result
                             FROM sources s JOIN designs d ON s.id=d.source AND s.owner=d.owner
                             WHERE s.owner=? AND d.status='completed' AND d.result IS NOT NULL
                               AND d.finished IS NOT NULL AND d.error IS NULL
                             ORDER BY s.created DESC, d.finished DESC, s.id, d.id""", (cfg['user_id'],))
        for row in rows:
            meta = json.loads(row['meta'])
            ref = meta.get('requirement_ref') or {}
            title = meta.get('title', '')
            if (ref.get('app_id') != cfg['app_id'] or meta.get('app') != cfg['app_id']
                    or ref.get('source') not in ('workbench', 'feishu-project:' + cfg['project_key'])
                    or feature not in title or not _mobile_scope(title, platform)
                    or not re.fullmatch(r'[1-9][0-9]{0,19}', str(ref.get('requirement_id', '')))):
                continue
            case = _original_case(json.loads(row['result']), platform, smoke_id)
            if case:
                found.append(dict(requirement_id=str(ref['requirement_id']), source_id=row['source_id'],
                                  source_title=title, source_origin=ref['source'], source_revision=ref.get('revision'),
                                  source_created=row['source_created'], design_id=row['design_id'],
                                  design_finished=row['finished'], match_case=case))
    return found


def resolve(cfg, platform, rule, *, observed_note=None):
    feature, version = rule.get('feature'), rule.get('version')
    smoke_id = rule.get('design_smoke_case')
    if (platform not in ('ios','android') or not isinstance(feature,str) or not feature.strip()
            or (smoke_id is None and feature != '拼图')
            or (smoke_id is not None and not re.fullmatch(r'C[1-9][0-9]*',str(smoke_id)))
            or not isinstance(version, str) or not re.fullmatch(r'\d+(\.\d+)+', version)):
        raise ValueError('release_regression_rule_invalid')
    found = _designs(cfg, platform, feature, smoke_id)
    item_filter = rule.get('story_id')
    if item_filter is not None or rule.get('notice_note') is not None:
        if (not isinstance(item_filter, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', item_filter)
                or not observed_note or observed_note != rule.get('notice_note')):
            raise ValueError('release_notice_story_mismatch')
        found = [entry for entry in found if entry['requirement_id'] == item_filter]
    if not found:
        raise ValueError('release_design_missing')
    if len({c['requirement_id'] for c in found}) != 1:
        raise ValueError('release_requirement_ambiguous')
    selected = found[0]
    item, key = selected['requirement_id'], cfg['project_key']
    rolling = 'latest_notice' in rule
    query = dict(work_item_ids=[int(item)], fields=['name','planning_version'])
    if rolling:
        query['fields'].append('current_nodes')
        query['expand'] = {'need_workflow': True}
    rows = project.project_post(f'/open_api/{key}/work_item/story/query', query).get('data')
    if not isinstance(rows, list) or len(rows) != 1 or _scoped_id(
            dict(project_key=key, work_item_type_key='story'), rows[0]) != item:
        raise ValueError('release_story_mismatch')
    story = rows[0]
    name = story.get('name') or ''
    neutral = item_filter == item and not re.search(r'app|手机|pad|平板|ios|iphone|android|安卓|鸿蒙|windows|桌面|web|后台|固件|服务端', name, re.I)
    if not (_mobile_scope(name, platform) or neutral) or feature not in name:
        raise ValueError('release_story_scope_mismatch')
    values = [f.get('field_value') for f in story.get('fields') or []
              if isinstance(f, dict) and f.get('field_key') == 'planning_version']
    if (len(values) != 1 or not isinstance(values[0], list) or not values[0]
            or any(not re.fullmatch(r'[1-9][0-9]{0,19}', str(v)) for v in values[0])):
        raise ValueError('release_story_planning_version_missing')
    planning_versions = [str(v) for v in values[0]]
    proof = dict(match_basis='release_regression_rule', release_version=version, feature=feature,
                 platform=platform, project_key=key, work_item_type_key='story', story_title=story['name'],
                 planning_version_ids=planning_versions, match_case=selected['match_case'],
                 eligible_designs=found)
    if item_filter:
        proof['notice_note'] = observed_note
    if rolling:
        if planning_versions != [rule.get('planning_version_id')]:
            raise ValueError('release_story_version_mismatch')
        nodes = story.get('current_nodes')
        if not isinstance(nodes, list) or any(
                not isinstance(node, dict) or not isinstance(node.get('id'), str) for node in nodes):
            raise ValueError('release_story_nodes_unavailable')
        active = {node['id'] for node in nodes}
        if not active.intersection(rule.get('current_node_ids') or []):
            raise ValueError('release_story_not_in_qa')
        proof['current_node_ids'] = sorted(active)
    return dict(requirement_id=item, source_id=selected['source_id'], design_id=selected['design_id'], proof=proof)
