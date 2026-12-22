"""Read only the current, reviewed phone designs pinned to this packaging receipt."""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

import yaml

from . import mobile_build_groups, mobile_qa_scenarios, requirement_coverage, requirement_design as designs
from . import requirement_design_review, requirement_scripts as scripts
from .feishu_requirement_sync import _config
from .mobile_build_retest import APP
from .my_test_versions import _command_version
from .requirement_command_jobs import TERMINAL_DUE
from .requirement_version_report import CASE_LINK
from .requirement_version_scope import _platforms


# Only navigation controls, explicitly named in the reviewed human-readable steps.
# AI assertions and arbitrary YAML never become actions. Other workflows need their
# own review for input, side effects, permissions and environment restoration.
_VIEWS = frozenset({
    '我的', '首页', '发现', '分类', '推荐', '个人中心', '帮助中心', '关于我们', '常见问题',
    '活动规则', '活动说明', '积分中心', '积分记录', '积分明细', '积分规则', '积分说明',
    '我的积分', '我的勋章', '我的作品', '我的收藏', '收藏列表', '浏览记录', '历史记录',
    '模型列表', '模型详情', '主题专区', '消息中心', '优惠券列表', '使用说明', '使用规则',
})
_TAP = re.compile(r'(?:点击|轻点|轻触|点选|进入|打开)\s*[“「《]([^”」》]+)[”」》]')


def _ui_case(case, platform, refs):
    script = case['scripts'][platform]
    text = script['yaml_content']
    if (case.get('review_note') or script['ready'] is not True or not case.get('source_refs')
            or not set(case['source_refs']) <= refs or not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,70}', case['id'])
            or case['id'] in ('overlay-smoke', 'restore') or requirement_coverage.placeholder_expected(case)
            or not case['expected'].strip() or len(text) > 65536):
        raise ValueError('未核实脚本依据')
    # Navigation is compiled away during design. Accept only the canonical
    # read-only compiler output; rebuild it under today's policy and compare bytes.
    flow = yaml.safe_load(text)['tasks'][0]['flow']
    taps = [step['aiTap'] for step in flow if 'aiTap' in step]
    if (not taps or taps != _TAP.findall('\n'.join(case['steps']))
            or any(label not in _VIEWS for label in taps)):
        raise ValueError('仅支持已评审的只读页面导航')
    path = [dict(label=step['aiTap'], visible=flow[i+1]['aiWaitFor'])
            for i, step in enumerate(flow) if 'aiTap' in step]
    built = scripts.prepare(dict(case, navigation={platform:path}), APP, platform)
    if not built['ready'] or built['yaml_content'] != text or built['revision'] != script['revision']:
        raise ValueError('执行步骤与当前只读脚本不一致')
    return dict(id=case['id'], title=case['title'], expected=case['expected'], yaml_content=text)


def _select(db, owner, policy, row, notice, package):
    project, story, platform = row['project'], row['item'], notice['platform']
    if (not re.fullmatch('[1-9][0-9]{0,19}', story)
            or story in {c['story_id'] for c in mobile_qa_scenarios.catalog()}):
        return
    material = json.loads(row['material'])
    sid, revision = row['design_source'], row['revision']
    if (not revision or type(material.get('build_sequence')) is not int or material != dict(
            source_id=sid, revision=revision, project_key=project, requirement_id=story, platform=platform,
            environment='qa', package=package, build_id=notice['message_id'], version_name=notice['version'],
            version_code=notice['code'], build_sequence=int(notice['build']))):
        return
    commands = db.execute("""SELECT id,result,due FROM requirement_commands WHERE owner=? AND story=?
        AND intent='design_cases' AND config_key=?""", (owner, story, json.dumps([project,APP]))).fetchall()
    if len(commands) != 1 or commands[0]['due'] != TERMINAL_DUE:
        return
    command, raw, _ = commands[0]
    receipt = json.loads(raw)
    version = _command_version(receipt)
    approval = receipt.get('design') or {}
    if (not isinstance(version, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', version)
            or version != policy.get('planning_version_id') or platform not in (_platforms(policy.get('required_platforms')) or ())
            or {'pilot_only','pilot_design_id'}.intersection(policy.get('joint_api') or {}) or receipt.get('material_refresh')
            or receipt.get('status') not in ('completed', 'qa_completed')
            or receipt.get('app_id', APP) != APP or receipt.get('material_revision') != revision
            or receipt.get('design_node') != 'completed' or receipt.get('review_node') != 'completed'
            or approval.get('status') != 'design_completed' or approval.get('source_id') != sid
            or not CASE_LINK.fullmatch(receipt.get('agiletc_url', ''))):
        return
    did = approval['design_id']
    design = db.execute("""SELECT d.result,s.meta FROM designs d JOIN sources s ON s.id=d.source AND s.owner=d.owner
        WHERE d.owner=? AND d.source=? AND d.id=? AND d.status='completed' AND d.error IS NULL AND d.finished IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM designs newer WHERE newer.source=d.source AND newer.owner=d.owner
                        AND newer.id!=d.id AND newer.created>=d.created)""", (owner, sid, did)).fetchone()
    if not design:
        return
    meta = json.loads(design['meta'])
    if (designs._source_id(meta) != sid or meta['app'] != APP or meta['requirement_ref'] != dict(
            source='feishu-project:'+project, requirement_id=story, app_id=APP, revision=revision)):
        return
    draft = json.loads(design['result'])
    requirement_coverage.flag_open_expectations(draft, meta)
    reviewed = requirement_design_review.apply_decisions(draft, did, receipt)
    checks = reviewed['checks']
    if (checks.get('partial') is not False or checks.get('cases_without_plan') != []
            or any(gap['code'] not in ('case_not_automated','script_not_ready')
                   for gap in requirement_coverage.review_gaps(reviewed, [platform]))):
        return
    return owner, notice, material, command, meta, reviewed, receipt, version


def _compile(owner, notice, material, command, meta, reviewed, receipt, version):
    platform, story = notice['platform'], material['requirement_id']
    refs = {r['id'] for r in meta['clauses'] + meta['prototypes']}
    cases = [_ui_case(c, platform, refs) for c in reviewed['cases']
             if c['plan']['kind']=='ui' and platform in c['plan']['platforms']]
    if not cases:
        return
    scope = dict(source_id=material['source_id'], design_id=receipt['design']['design_id'],
                 command_id=command, project_key=material['project_key'],
                 planning_version_id=version, deferred_count=len(reviewed['cases'])-len(cases), title=meta['title'])
    proof = json.dumps([owner, notice, material, scope, reviewed, receipt['agiletc_url']], sort_keys=True)
    scope['review_revision'] = hashlib.sha256(proof.encode()).hexdigest()
    public = dict(story_id=story, title=meta['title'], platforms=[platform], models=[],
                  review_revision=scope['review_revision'], deferred_count=scope['deferred_count'],
                  case_titles=[case['title'] for case in cases],
                  summary='已评审 · 仅验证本端只读页面，不计入正式需求签收。')
    return public, scope, cases


def _matching_notice(notice):
    # Reject conflicting explicit release labels without changing the identity
    # of a legacy job already in flight. Changelogs may mention older versions.
    with closing(sqlite3.connect(mobile_build_groups.DATABASE.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
        row = db.execute("""SELECT branch, release_note FROM mobile_notice_details
            WHERE message_id=:message_id AND edition='phone' AND platform=:platform AND version=:version
                AND code=:code AND build=:build AND url=:url""", notice).fetchone()
    if not row:
        return False
    branch, note = row
    for tag in (branch.strip().split('/')[-1], note.strip()):
        if re.fullmatch(r'[vV]?[0-9]+(?:\.[0-9]+){2}',tag) and tag.lstrip('vV') != notice['version']:
            return False
    return True


def available(owner, username, notice, target):
    """Fail closed without blocking the independent, pre-reviewed template catalog."""
    config_path = os.getenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG')
    policy_path = os.getenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY')
    path = designs._root() / 'requirement-design.sqlite3'
    if not config_path or not policy_path or not path.is_file() or not _matching_notice(notice):
        return {}
    _, phone, runner, package = target
    platform = notice['platform']
    if not designs.authorized(owner, username):
        return {}
    configs = json.loads(Path(config_path).read_text())
    policies = json.loads(Path(policy_path).read_text())
    configs = [c for c in (configs if isinstance(configs, list) else [configs])
               if (c.get('user_id'),c.get('username'),c.get('app_id'),c.get('work_item_type_key'),c.get('mode'))
               == (owner,username,APP,'story','qa_build_smoke')]
    selections = {}
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        rows = db.execute("""SELECT b.*,p.design_source FROM feishu_qa_builds b
            JOIN requirement_stage_progress p ON p.owner=b.owner AND p.app_id=b.app_id
                AND p.source='feishu-project:'||b.project AND p.requirement_id=b.item AND p.revision=b.revision
            WHERE b.owner=? AND b.app_id=? AND b.platform=? AND b.build_id=?
                AND p.stage='development_design' AND p.status='design_completed'""",
            (owner,APP,platform,notice['message_id'])).fetchall()
        counts = Counter(r['item'] for r in rows)
        for row in rows:
            story, project = row['item'], row['project']
            matches = [c for c in configs if c.get('project_key') == project]
            if counts[story]!=1 or len(matches)!=1:
                continue
            cfg = matches[0]
            try:
                _config(cfg)
                target_cfg = cfg.get('generated_targets',{}).get(platform)
                if (cfg.get('build_source')!='packaging_hook' or cfg['qa_packages'].get(platform)!=package
                        or target_cfg and target_cfg!=dict(device_id=phone,runner_id=runner)):
                    continue
                selection = _select(db, owner, policies.get(project,{}).get(story,{}), row, notice, package)
            except (KeyError, TypeError, AttributeError, IndexError, ValueError, RecursionError):
                # A malformed sibling on a shared build cannot supply or suppress this story's approval.
                continue
            if selection:
                selections[story] = selection
    # No read lock on the live workbench database during script validation.
    result = {}
    for story, selection in selections.items():
        try:
            entry = _compile(*selection)
        except (KeyError, TypeError, AttributeError, IndexError, ValueError, RecursionError, yaml.YAMLError):
            continue
        if entry:
            result[story] = entry
    return result
