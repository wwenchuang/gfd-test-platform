"""Release regression for an explicitly selected product/version, using the persisted Feishu inbox."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing

from . import mobile_build_groups as groups


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mobile_release_runs (
        message_id TEXT PRIMARY KEY, owner TEXT NOT NULL, scope TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'received', smoke TEXT, remaining TEXT, installation TEXT)""")


def freeze(db, mid, owner, resolve):
    def existing():
        row = db.execute('SELECT owner,scope FROM mobile_release_runs WHERE message_id=?',(mid,)).fetchone()
        if row and row[0] != owner:
            raise ValueError('release_owner_changed')
        return json.loads(row[1]) if row else None
    saved = existing()
    if saved is not None:
        return saved
    scope = resolve()
    with db:
        db.execute('INSERT OR IGNORE INTO mobile_release_runs(message_id,owner,scope) VALUES(?,?,?)',
                   (mid,owner,json.dumps(scope,ensure_ascii=False)))
    return existing()


def install_spec(scope, batch, attempt, snapshot):
    expected = batch['selection'].get('expected_build') or {}
    meta = snapshot['metadata']
    actual = (meta.get('design_case'),meta.get('release_scope') or meta.get('generated_plan'),expected.get('build_id'),
              expected.get('environment'),expected.get('version_name'),expected.get('version_code'),
              expected.get('package'),attempt['target_resolution']['target_package'],
              attempt['platform'],attempt['runner_id'],attempt['device_id'])
    required = ('overlay-smoke',scope['revision'],scope['message_id'],'qa',scope['version'],scope['code'],
                scope['package'],scope['package'],scope['platform'],scope['runner'],scope['device'])
    if actual != required or not groups.PAGE.fullmatch(scope['url']):
        raise ValueError('release_install_scope_mismatch')
    return {k:scope[k] for k in ('message_id','url','version','code','build')}


def install_delivery(batch,attempt,snapshot):
    if snapshot['metadata'].get('design_case') != 'overlay-smoke':
        return {}
    mid = batch['selection']['expected_build']['build_id']
    with closing(sqlite3.connect(groups.DATABASE.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        row = db.execute("""SELECT scope FROM mobile_release_runs WHERE message_id IN (?,?,?) AND owner=?
                            AND json_extract(scope,'$.revision')=?""",
                         (mid, mid+'@'+attempt['device_id'], 'workbench-special:'+str(snapshot['metadata'].get('generated_plan')),
                          batch['owner_user_id'],
                          snapshot['metadata'].get('release_scope') or snapshot['metadata'].get('generated_plan'))).fetchone()
    if not row:
        raise ValueError('missing_release_scope')
    spec = install_spec(json.loads(row[0]),batch,attempt,snapshot)
    operation = batch.get('idempotency_key') or ''
    if re.fullmatch(r'defect-retest-[0-9a-f]{64}', operation):
        spec['defect_retest_key'] = operation
    return {'release_install':spec}


def admits_version_upgrade(owner, selection, target, resolution):
    """An owned, frozen install job may start with an older installed version."""
    from .requirement_scripts import active_assets
    if len(selection['targets']) != 1 or len(selection['cases']) != 1:
        return False
    case = selection['cases'][0]
    asset = (active_assets.get() or {}).get(case['case_id']) or {}
    if (asset.get('design_case') != 'overlay-smoke' or asset.get('revision') != case['revision']
            or asset.get('app_package') != selection['app_id'] or asset.get('platform') != resolution['platform']):
        return False
    batch = {'owner_user_id': owner, 'selection': selection}
    attempt = {**target, 'platform': resolution['platform'], 'target_resolution': resolution}
    try:
        return bool(install_delivery(batch, attempt, {'metadata': asset}))
    except (sqlite3.Error, ValueError):
        return False


def _receipt(batch):
    for a in (batch or {}).get('case_attempts',[]):
        for line in (a.get('result') or {}).get('stdout','').splitlines():
            if line.startswith('WORKBENCH_OVERLAY '):
                return json.loads(line.split(' ',1)[1])


def confirms_installed_retry(batch, attempt, snapshot, current):
    if attempt.get('attempt_no', 1) <= 1 or snapshot['metadata'].get('design_case') != 'overlay-smoke':
        return False
    prior = [a for a in batch['case_attempts'] if a['snapshot_id'] == attempt['snapshot_id']
             and a['attempt_no'] < attempt['attempt_no']]
    history = sorted(prior+[attempt], key=lambda a:a['attempt_no'])
    if not valid_smoke_history(history):
        return False
    spec = install_delivery(batch, attempt, snapshot)['release_install']
    receipt = _receipt({'case_attempts': prior}) or {}
    return (receipt.get('verified') is True and receipt.get('mode') == 'upgrade'
            and receipt.get('job_id') in {a['job_id'] for a in prior}
            and receipt.get('device') == attempt['device_id']
            and receipt.get('package') == attempt['target_resolution']['target_package']
            and all(receipt.get(k) == spec[k] for k in ('build','version','code','message_id'))
            and (str(current['version_name']), str(current['version_code'])) == (spec['version'],spec['code']))


def _resume_reason(attempt):
    if attempt['status'] != 'failed':
        return None
    result = attempt.get('result') or {}
    if (attempt['platform'] == 'ios' and result.get('stderr') in {
            '覆盖安装阻塞：未从 Safari 地址栏核实蒲公英官方域名', '覆盖安装阻塞：iPhone 前台应用不匹配'}):
        return 'before_install'
    text = result.get('stdout','')
    receipt = _receipt({'case_attempts':[attempt]})
    if (attempt['platform'] == 'android' and not receipt
            and result.get('stderr') == '覆盖安装阻塞：分发页的 Build 与所选构建不一致'):
        return 'distribution_build_changed'
    if (attempt['platform'] == 'android' and not receipt
            and result.get('stderr') == '覆盖安装阻塞：同一通知已有安装操作，须核对原批次回执'):
        return 'distribution_retry_intent'
    if (attempt['platform'] == 'android' and receipt and receipt.get('verified') is True
            and receipt.get('job_id') == attempt['job_id'] and receipt.get('mode') == 'upgrade'):
        if result.get('stderr') == '环境预检阻塞：无法在当前应用界面定位「我的 → 设置」，请检查登录状态。业务冒烟未执行。':
            return 'qa_navigation'
        if result.get('stderr') == '环境预检阻塞：当前界面不属于目标应用。业务冒烟未执行。':
            return 'qa_foreground'
    if (receipt and receipt.get('verified') is True and receipt.get('mode') == 'upgrade'
            and '数据加载失败' in text and '刷新重试' in text):
        return 'page_load'
    return None


def valid_smoke_history(attempts):
    if not attempts or len(attempts) > 4:
        return False
    first = attempts[0]
    keys = ('platform','runner_id','device_id','case_id','case_revision','snapshot_id')
    if any(a['attempt_no'] != n or any(a[k] != first[k] for k in keys)
           for n,a in enumerate(attempts,1)):
        return False
    reasons = [_resume_reason(a) for a in attempts[:-1]]
    return reasons in ([], ['before_install'], ['page_load'], ['qa_navigation'], ['before_install','page_load'],
                       ['distribution_build_changed'], ['distribution_build_changed','distribution_retry_intent'],
                       ['distribution_build_changed','distribution_retry_intent','qa_foreground'])


def can_resume_smoke(attempts, *, resolve_history=False, recovered_intent=False):
    if not valid_smoke_history(attempts):
        return False
    reasons = [_resume_reason(a) for a in attempts]
    if resolve_history and reasons == ['distribution_build_changed']:
        return True
    if resolve_history and recovered_intent and reasons in (
            ['distribution_build_changed','distribution_retry_intent'],
            ['distribution_build_changed','distribution_retry_intent','qa_foreground']):
        return True
    return reasons in (['before_install'], ['page_load'], ['qa_navigation'], ['before_install','page_load'])


def release_target(rule, platform, mid):
    from .mobile_build_retest import DEVICES, P40
    target = DEVICES[platform]
    override = rule.get('device_id')
    if not override or override == target[1]:
        return mid, target
    if platform == 'android' and override == P40[1]:
        return mid + '@' + override, P40
    raise ValueError('release_target_invalid')


def loading_acceptance_plan(settings, scope, design):
    from . import page_loading_probe, requirement_scripts as scripts
    from .mobile_build_retest import DEVICES
    _, device, runner, package = DEVICES['android']
    build = {k:scope['identity'][k] for k in ('package','version_name','version_code','environment','build_id')}
    if ((scope['requirement_id'], scope['platform'], scope['device'], scope['runner'], settings['app_id'])
            != (page_loading_probe.REQUIREMENT, 'android', device, runner, package)
            or (build['version_name'], build['environment'], build['package']) != ('2.0.6','qa',package)):
        raise ValueError('loading_release_scope_mismatch')
    expected = '掐丝珐琅页面已显示挂件、书签和吧唧三项内容。'
    smoke = dict(id='overlay-smoke', title='全局加载优化冒烟 · 掐丝珐琅首屏', expected=expected,
                 plan=dict(kind='ui', platforms=['android']), steps=['点击“掐丝珐琅”'],
                 navigation={'android':[dict(label='掐丝珐琅', visible=expected)]})
    smoke['scripts'] = {'android': scripts.prepare(smoke, package, 'android')}
    if not smoke['scripts']['android']['ready']:
        return {'status':'no_admitted_scripts'}
    sid, revision = scope['source_id'], scope['revision']
    plan = scripts.build_plan(settings, {'cases':[smoke, *design['cases']]}, sid, 'android', revision)
    if 'status' in plan:
        return plan
    plan['build'] = build
    request = plan['smoke']
    request['runtime_environment'] = 'qa'
    measurement = page_loading_probe.make_plan(sid, scope['design_id'], request['targets'][0], build)
    for case_id, asset in measurement['assets'].items():
        plan['assets'][case_id] = {**asset, 'generated_plan':revision}
    plan['remaining'].extend(measurement['smoke']['cases'])
    return plan


def advance(db,cfg,rule,notice):
    from . import feishu_build_plan as bp, requirement_intake as intake, requirement_design as designs
    from . import requirement_scripts as scripts, mobile_release_association, mobile_puzzle_selection
    from .mobile_build_retest import make_plan
    from .operation_attribution import actor_context,actor_from_trusted_username
    from . import ui_execution_service as execution, feishu_project_defects as defects, mobile_notice_retest
    mid,p,version,code,build,url = notice
    run_id, (_,device,runner,package) = release_target(rule,p,mid)
    actor = actor_from_trusted_username(cfg['username'])
    if actor.get('user_id') != cfg['user_id'] or actor.get('kind') != 'user':
        raise ValueError('release_owner_unavailable')
    with actor_context(actor):
        def associate():
            if 'notice_note' in rule or 'story_id' in rule:
                detail = db.execute('SELECT release_note FROM mobile_notice_details WHERE message_id=? AND platform=? AND edition=?',
                                    (mid, p, 'phone')).fetchone()
                match = mobile_release_association.resolve(cfg, p, rule, observed_note=detail[0] if detail else None)
            else:
                match = mobile_release_association.resolve(cfg, p, rule)
            smoke_id=rule.get('design_smoke_case')
            script_revision=(match['proof']['match_case']['script_revision'] if smoke_id else
                             mobile_puzzle_selection.make_case(p)['scripts'][p]['revision'])
            identity=dict(environment='qa',build_id=mid,version_name=version,version_code=code,package=package,
                          source_id=match['source_id'],design_id=match['design_id'],device_id=device,
                          validation='fresh-overlay',selection_revision=script_revision)
            if smoke_id:
                identity['design_smoke_case']=smoke_id
            if rule.get('loading_probe') is True:
                identity['loading_probe'] = True
            return dict(match,message_id=mid,platform=p,version=version,code=code,build=build,url=url,
                        runner=runner,device=device,package=package,identity=identity,
                        revision=hashlib.sha256(intake._json(identity).encode()).hexdigest())
        scope=freeze(db,run_id,cfg['user_id'],associate)
        if (scope['platform'],scope['version'],scope['code'],scope['build'],scope['url']) != (p,version,code,build,url):
            raise ValueError('release_notice_changed')
        if 'latest_notice' in rule and scope['requirement_id'] != rule['story_id']:
            raise ValueError('release_notice_story_mismatch')
        sid=scope['source_id']
        src,design=designs.completed_design(cfg['user_id'],sid,scope['design_id'])
        event=dict(src['requirement_ref'],source='feishu-project:'+cfg['project_key'],title=src['title'],
                   acceptance_criteria=[c['text'] for c in src['clauses']])
        settings=dict(cfg,generated_targets={p:dict(device_id=device,runner_id=runner)})
        def create(_):
            if rule.get('loading_probe') is True:
                return loading_acceptance_plan(settings, scope, design['result'])
            cases=design['result']['cases']
            smoke_id=scope['identity'].get('design_smoke_case')
            if smoke_id:
                entry,=[c for c in cases if c['id']==smoke_id]
                if entry['scripts'][p]['revision'] != scope['identity']['selection_revision']:
                    raise ValueError('smoke_changed_after_freeze')
                items=[dict(entry,id='overlay-smoke')]+[c for c in cases if c['id']!=smoke_id]
            else:
                _,smoke=make_plan(p,mid,version,code)
                asset=next(iter(smoke['assets'].values()))
                entry=dict(id='overlay-smoke',title=asset['task_name'],expected=asset['expected'],
                           scripts={p:dict(ready=True,revision=asset['revision'],yaml_content=asset['yaml_content'])})
                case=mobile_puzzle_selection.make_case(p)
                if case['scripts'][p]['revision'] != scope['identity']['selection_revision']:
                    raise ValueError('selection_changed_after_freeze')
                items=[entry]+[case if c['id']==case['id'] else c for c in design['result']['cases']]
            plan=scripts.build_plan(settings,{'cases':items},sid,p,scope['revision'])
            plan['build']={k:scope['identity'][k] for k in ('package','version_name','version_code','environment','build_id')}
            return plan
        bp.freeze_script_plan(cfg['user_id'],cfg['app_id'],scope['revision'],create)
        res=bp.submit_design(settings,event,sid,p,scope['identity'],design['result'],origin='integration')
        from .mobile_notice_acceptance import phase_result
        phase,bid,state=phase_result(res)
        col='smoke' if phase=='smoke' else 'remaining'
        with db:
            db.execute(f'UPDATE mobile_release_runs SET status=?, {col}=COALESCE({col},?) WHERE message_id=?',(state,bid,run_id))
        smoke_id=db.execute('SELECT smoke FROM mobile_release_runs WHERE message_id=?',(run_id,)).fetchone()[0]
        if smoke_id:
            smoke_batch=execution.get_ui_batch(actor,smoke_id)
            attempts=sorted(smoke_batch['case_attempts'],key=lambda a:a['attempt_no'])
            if smoke_batch['execution_settled'] and can_resume_smoke(
                    attempts, resolve_history='latest_notice' in rule,
                    recovered_intent=rule.get('recovered_install_intent') == build):
                from .ui_execution_store import UiExecutionStore
                last=attempts[-1]
                UiExecutionStore().append_case_attempt(smoke_id,last['case_id'],last['case_revision'],
                    last,last['compiled_case'],expected_dispatch_key=last['dispatch_key'])
            receipt=_receipt(smoke_batch)
            if receipt and receipt.get('message_id')==mid and receipt.get('build')==build:
                with db:
                    db.execute('UPDATE mobile_release_runs SET installation=COALESCE(installation,?) WHERE message_id=?',
                               (json.dumps(receipt),run_id))
        if bid:
            batch=execution.get_ui_batch(actor,bid)
            if batch and batch['execution_settled']:
                mobile_notice_retest.observe(db,cfg,scope,batch,defects.batch_review(batch),defects._config(cfg['app_id']))
        if (state == 'smoke_blocked' and rule.get('reviewed_mobile_filters') is True
                and str(rule.get('story_id'))=='7164507881' and smoke_id
                and (p,build,device) in {('android','524','UQG0220513008845'),('ios','235','00008110-000150CC21C2801E')}):
            from .mobile_multicolor_filters import submit_reviewed
            return submit_reviewed(db,settings,scope,run_id,event,design['result'],smoke_batch)
        return p,phase,bid,state


def _rolling_notices(db, owner, rule):
    scope = rule['latest_notice']
    node_ids = rule.get('current_node_ids')
    if (not isinstance(scope, dict) or set(scope) != {'platform','branch','min_build'}
            or scope['platform'] not in ('android','ios')
            or not isinstance(scope['branch'], str) or not scope['branch'].strip()
            or type(scope['min_build']) is not int or not 0 < scope['min_build'] < 10**18
            or not isinstance(rule.get('notice_note'), str) or not rule['notice_note'].strip()
            or not re.fullmatch(r'[1-9][0-9]{0,19}', str(rule.get('story_id', '')))
            or not re.fullmatch(r'[1-9][0-9]{0,19}', str(rule.get('planning_version_id', '')))
            or not isinstance(node_ids, list) or not node_ids
            or not all(isinstance(node, str) and node for node in node_ids)):
        raise ValueError('rolling_release_rule_invalid')
    rows = db.execute("""SELECT n.message_id,n.platform,n.version,n.code,n.build,n.url
                        FROM mobile_build_notices n JOIN mobile_notice_details d USING (message_id)
                        WHERE n.platform=? AND n.version=? AND d.edition='phone'
                          AND d.branch=? AND d.release_note=?
                          AND length(n.build) BETWEEN 1 AND 18 AND n.build NOT GLOB '*[^0-9]*'
                          AND CAST(n.build AS INTEGER)>=?
                        ORDER BY CAST(n.build AS INTEGER) DESC,n.created,n.message_id""",
                      (scope['platform'],rule['version'],scope['branch'],rule['notice_note'],scope['min_build'])).fetchall()
    if not rows:
        return []
    # Finish a previously dispatched batch before starting a newer build on its device.
    for notice in reversed(rows):
        run_id, _ = release_target(rule, notice[1], notice[0])
        if db.execute("""SELECT 1 FROM mobile_release_runs WHERE message_id=? AND owner=?
                        AND json_extract(scope,'$.requirement_id')=?
                        AND smoke IS NOT NULL AND status IN ('received','queued','running','partial')""",
                      (run_id, owner, rule['story_id'])).fetchone():
            return [notice]
    latest = rows[0]
    if any(int(row[4]) == int(latest[4]) and row[1:] != latest[1:] for row in rows):
        raise ValueError('rolling_release_build_ambiguous')
    return [latest]


def _rule_notices(db, owner, rule):
    if 'latest_notice' in rule:
        return _rolling_notices(db, owner, rule)
    return [row for p, number in rule['builds'].items() for row in db.execute(
        """SELECT message_id,platform,version,code,build,url FROM mobile_build_notices
           WHERE platform=? AND version=? AND build=? ORDER BY created,message_id""",
        (p,rule['version'],number))]


def tick(db,cfg,rules):
    from . import mobile_release_status
    schema(db)
    active = set()
    for rule in rules:
        try:
            notices = _rule_notices(db, cfg['user_id'], rule)
        except ValueError as error:
            print('RELEASE', 'rule_blocked', str(error), flush=True)
            continue
        for notice in notices:
            p = notice[1]
            try:
                result = advance(db,cfg,rule,notice)
                if result[2]:
                    active.add(result[2])
                print('RELEASE',*result,flush=True)
            except Exception as error:
                reason = str(error)
                if not re.fullmatch(r'[a-z][a-z0-9_]{0,99}', reason):
                    reason = type(error).__name__
                print('RELEASE',p,notice[4],'blocked',reason,flush=True)
                try:
                    run_id, _ = release_target(rule,p,notice[0])
                except ValueError:
                    continue
                with db:
                    db.execute("UPDATE mobile_release_runs SET status='blocked' WHERE message_id=? AND owner=?",
                               (run_id,cfg['user_id']))

    try:
        updated = mobile_release_status.reconcile(db, cfg, active)
        print('RELEASE_HISTORY', 'updated', updated, flush=True)
    except (OSError, sqlite3.Error) as error:
        # A busy history store must not block normal acceptance or the next poll.
        print('RELEASE_HISTORY', 'deferred', type(error).__name__, flush=True)
