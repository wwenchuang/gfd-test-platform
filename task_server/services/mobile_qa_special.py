"""Owned mobile checks that do not advance a release or send notifications."""
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime

from . import mobile_build_groups as groups, mobile_build_retest as ret
from . import mobile_qa_scenarios as scenarios, requirement_design as designs
from . import ui_execution_contract as contract, ui_execution_service as execution
from .operation_attribution import actor_context, actor_from_trusted_username, current_actor
from .ui_execution_store import default_db_path

APP = ret.APP
REMAINING_CAPACITY = 200  # ui_execution_service._normalize_request, one target per special
ACTIVE = ('queued', 'running', 'restoring')
LABEL = {'smoke':'冒烟', 'remaining':'其余用例', 'restore':'恢复环境'}
ENV = {'正式':'production', '测试':'qa', '网页预发布':'h5_pre'}
LOG = logging.getLogger(__name__)
_LOCK = threading.Lock()
_worker = None


def _path():
    return designs._root() / 'mobile-qa-special.sqlite3'


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def _db():
    path = _path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS runs(
          id TEXT PRIMARY KEY,owner TEXT NOT NULL,op TEXT NOT NULL,mid TEXT NOT NULL,
          request TEXT NOT NULL,payload TEXT NOT NULL,active_device TEXT UNIQUE,
          UNIQUE(owner,op))""")
        db.execute("CREATE INDEX IF NOT EXISTS recent ON runs(owner,mid)")
        yield db


def validate(body):
    keys = {'message_id','story_id','model','mode','device_id','operation_id'}
    if isinstance(body, dict) and 'review_revision' in body:
        keys.add('review_revision')
        if body.get('model') or not re.fullmatch('[0-9a-f]{64}', str(body['review_revision'])):
            raise ValueError('请选择本次评审范围')
    if (not isinstance(body, dict) or set(body) != keys
            or any(not isinstance(v, str) or len(v)>160 or (not v and k!='model') for k,v in body.items())
            or body['mode'] not in ('installed','overlay')
            or not re.fullmatch('[0-9a-f]{32}', body['operation_id'])):
        raise ValueError('请选择需求、机型、手机和安装方式')
    return body.copy()


def _prior(db, owner, req):
    row = db.execute('SELECT request,payload FROM runs WHERE owner=? AND op=?',
                     (owner,req['operation_id'])).fetchone()
    if row:
        if json.loads(row[0]) != req:
            raise ValueError('重复提交时选择已改变，请刷新')
        return json.loads(row[1])


def _insert(db, owner, req, payload):
    run = dict(payload, id=uuid.uuid4().hex, owner=owner, request=req, status='queued',
               phase='smoke', created=time.time(), detail='等待平台检查设备和回归计划')
    try:
        db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?)',
                   (run['id'],owner,req['operation_id'],req['message_id'],_json(req),_json(run),req['device_id']))
    except sqlite3.IntegrityError as exc:
        if _prior(db, owner, req):
            return
        raise ValueError('这台手机已有专项进行中，请等待恢复环境') from exc


def _notice(mid):
    if not isinstance(mid,str) or not 0 < len(mid) <= 160:
        raise ValueError('无效构建')
    with closing(sqlite3.connect(groups.DATABASE.as_uri()+'?mode=ro',uri=True,timeout=4)) as db:
        rows = db.execute("""SELECT n.platform,n.version,n.code,n.build,n.url FROM mobile_build_notices n
          JOIN mobile_notice_details m USING(message_id) WHERE n.message_id=? AND m.edition='phone'""",(mid,)).fetchall()
    if len(rows)!=1 or rows[0][0] not in ('android','ios') or not groups.PAGE.fullmatch(rows[0][-1] or ''):
        raise ValueError('需要原打包群的手机构建')
    platform, version, code, build, url = rows[0]
    return dict(message_id=mid,platform=platform,version=str(version),code=str(code),build=str(build),url=url)


def _source(owner, story):
    with designs._db() as db:
        rows = db.execute("""SELECT s.id,d.id,s.meta FROM sources s JOIN designs d
          ON d.owner=s.owner AND d.source=s.id WHERE s.owner=? AND d.status='completed'
          AND CAST(json_extract(s.meta,'$.requirement_ref.requirement_id') AS TEXT)=?
          ORDER BY d.finished DESC""",(owner,story))
        for sid,did,meta in rows:
            ref = json.loads(meta)['requirement_ref']
            if ref.get('app_id')==APP and re.fullmatch(r'feishu-project:[a-zA-Z0-9_-]+',ref.get('source') or ''):
                return dict(source_id=sid,design_id=did)
    raise ValueError('该账号没有这条需求的已完成工作台设计')


def _target(row):
    return ret.P40 if row['platform']=='android' else ret.DEVICES['ios']


def _installed(resolved,row,pkg):
    apps = (resolved.get('device_snapshot') or {}).get('app_versions') or []
    return (resolved.get('ok') and resolved.get('target_package')==pkg and len(apps)==1
            and apps[0].get('installed') is True and apps[0].get('package')==pkg
            and apps[0].get('version_name')==row['version'] and str(apps[0].get('version_code'))==row['code'])


def _ready(row, mode=None, phase='smoke'):
    from . import sonic_service as sonic, ui_batch_dispatch, ui_schedule_service
    name,d,r,pkg = _target(row)
    if not ui_batch_dispatch.enabled():
        raise ValueError('平台未开启真机执行')
    if phase!='restore':
        for entry in ui_schedule_service.list_schedules():
            if entry['target']['device_id']==d and datetime.fromisoformat(entry['next_run_at']).timestamp()-time.time()<2700:
                raise ValueError('即将开始定时回归，暂不接收专项')
    with closing(sqlite3.connect(default_db_path().as_uri()+'?mode=ro',uri=True,timeout=4)) as db:
        if db.execute("""SELECT 1 FROM batches b JOIN case_attempts a USING(ui_batch_id)
                           WHERE a.device_id=? AND b.execution_settled=0 LIMIT 1""",(d,)).fetchone():
            raise ValueError('手机已有执行任务')
    resolved = contract.resolve_ui_target(APP, dict(device_id=d,runner_id=r,platform=row['platform']),
                                          permission='ui.execute' if mode else 'ui.view')
    if not resolved.get('ok') or resolved.get('target_package') != pkg:
        raise ValueError('执行器或目标应用未就绪')
    if sonic.device_occupancy_blocker(sonic.sonic_list_device_statuses(force=True),d):
        raise ValueError('Sonic 暂时无法确认手机空闲')
    match = _installed(resolved,row,pkg)
    if mode and not match and not (phase=='smoke' and mode=='overlay'):
        raise ValueError('当前安装版本或版本号与打包通知不同')
    return match


def _public(run):
    req = run['request']
    # A successful homepage check cannot certify an absent or conflicting
    # environment receipt. Keep the original batch untouched and reachable.
    batches = [dict(b) for b in run['batches']]
    if run['status']=='restore_failed':
        for batch in batches:
            if batch['label']==LABEL['restore'] and batch['status']=='passed':
                batch['status']='restore_failed'
    meta = {key:run['source'][key] for key in ('title','deferred_count') if key in run.get('source', {})}
    return dict(**meta,id=run['id'],device_name=run['device_name'],device_id=req['device_id'],story_id=req['story_id'],
                model=req['model'],batches=batches,status=run['status'],detail=run['detail'])


def _reviewed(owner, actor, row):
    from . import mobile_qa_reviewed
    try:
        return mobile_qa_reviewed.available(owner, actor['username'], row, _target(row))
    except (OSError, sqlite3.Error, KeyError, ValueError, TypeError, AttributeError, IndexError, RecursionError):
        return {}


def _selected(owner, actor, row, req):
    contract.require_ui_actor(actor,permission='ui.view',app_id=APP)
    approved = _reviewed(owner, actor, row).get(req['story_id'])
    if not approved or approved[1]['review_revision'] != req['review_revision']:
        raise ValueError('本次构建或评审范围已变化，请刷新后重新选择')
    return approved[1:]


def read(mid):
    profile = contract.require_ui_actor(permission='ui.view',app_id=APP)
    row = _notice(mid)
    name,d,_,_ = _target(row)
    with _db() as db:
        runs = [_public(json.loads(v)) for v, in db.execute(
            'SELECT payload FROM runs WHERE owner=? AND mid=? ORDER BY rowid DESC LIMIT 20',(profile['user_id'],mid))]
        busy = db.execute('SELECT 1 FROM runs WHERE active_device=?',(d,)).fetchone()
    match = False
    try:
        if 'ui.execute' not in profile['permissions']:
            raise ValueError('仅有查看权限')
        if busy:
            raise ValueError('专项执行或恢复中')
        match = _ready(row)
        detail = '手机空闲，版本和版本号相符' if match else '版本不同，需要覆盖安装'
        ready = True
    except ValueError as exc:
        ready,detail = False,str(exc)
    except Exception:
        LOG.exception('Special device check failed')
        ready,detail = False,'设备状态暂不可用'
    stories = scenarios.catalog()
    if 'ui.execute' in profile['permissions']:
        stories.extend(item[0] for item in _reviewed(profile['user_id'], current_actor(), row).values())
    return dict(stories=stories,runs=runs,devices=[dict(device_id=d,name=name,ready=ready,detail=detail,supports_installed=match)])


def submit(body):
    actor = current_actor()
    owner = contract.require_ui_actor(actor,app_id=APP)['user_id']
    req = validate(body)
    mid = req['message_id']
    with _db() as db:
        prior = _prior(db,owner,req)
    if not prior:
        row = _notice(mid)
        name,d,runner,pkg = _target(row)
        if req['device_id']!=d:
            raise ValueError('手机不属于该平台的专项范围')
        if req.get('review_revision'):
            source, cases = _selected(owner, actor, row, req)
        else:
            cases = scenarios.cases_for(req['story_id'],row['platform'],req['model'])
            source = _source(owner,req['story_id'])
        _ready(row,req['mode'])
        with _db() as db:
            _insert(db,owner,req,dict(username=actor['username'],device_name=name,runner=runner,package=pkg,
                                       notice=row,source=source,cases=cases,batches=[],restore=None))
    start_worker()
    return read(mid)


def _next(run, passed):
    if run['phase']=='restore':
        return 'done'
    if passed and run['phase']=='smoke' and len(run['cases'])>1:
        return 'remaining'
    return 'restore' if run['restore'] in ('production','h5_pre') else 'done'


def _phase_key(run):
    if run['phase']=='remaining' and run.get('offset',1)>1:
        return 'remaining-'+str(run['offset'])
    return run['phase']


def _phase_cases(run):
    if run['phase']=='smoke':
        return run['cases'][:1]
    start = run.get('offset',1)
    return run['cases'][start:start+REMAINING_CAPACITY]


def _plan(run):
    import yaml
    from . import requirement_scripts as scripts, feishu_build_plan as bp
    req, row, phase = run['request'],run['notice'],run['phase']
    p = row['platform']
    overlay = phase=='smoke' and req['mode']=='overlay'
    target = dict(device_id=req['device_id'],runner_id=run['runner'])
    cases = _phase_cases(run)
    if phase=='restore':
        cases = [scenarios._case('restore','恢复原环境与首页检查',[
            {'launch':APP},scenarios._wait('智小白3D主页底部导航可见「我的」，没有遮挡导航的弹窗')],
            '智小白3D首页能看到底部导航「我的」，无登录或崩溃提示')]
    compiled = []
    for case in cases:
        text = case['yaml_content']
        flow = yaml.safe_load(text)['tasks'][0]['flow']
        roles = ['launch' if 'launch' in step else 'guard' if 'aiWaitFor' in step else 'business' for step in flow]
        static = scripts.validate_yaml_static_executable(text,strict=True)
        score = scripts.score_midscene_yaml_executable(text,generated=True,compiler_roles=[roles])
        dry = scripts.dry_run_midscene_yaml(text,app_package=APP)
        if not (static['ok'] and not static['warnings'] and score['ok'] and dry['ok']
                and not dry['runnerTouched'] and not dry['deviceTouched']):
            raise ValueError('专项脚本未通过校验')
        compiled.append(dict(id='overlay-smoke' if overlay else case['id'],title=case['title'],
            expected=case['expected'],scripts={p:dict(ready=True,revision=_hash(text),yaml_content=text)}))
    # Keep a separate environment scope per operation so even repeated runs must
    # observe the initial environment. Retain the original source in the receipt.
    sid = _hash(_json([run['source'],run['id']]))
    rev = _hash(_json([sid,row,req,phase,compiled,target]))
    cfg = dict(app_id=APP,generated_targets={p:target})
    plan = scripts.build_plan(cfg,dict(cases=compiled),sid,p,rev)
    if not plan.get('assets') or plan['deferred'] or plan['smoke']['notifications']['enabled']:
        raise ValueError('未生成完整专项计划')
    plan['build'] = dict(environment='qa' if overlay else 'installed',package=run['package'],
                         version_name=row['version'],version_code=row['code'],build_id=row['message_id'])
    if overlay:
        from . import mobile_release_replay as release
        # Only formal releases may claim the single requirement_id used by
        # node reconciliation and defect retests. Retain the story as context.
        scope = dict(row,revision=rev,runner=run['runner'],device=req['device_id'],package=run['package'],
                     purpose='workbench-special',requirement_id='',requirement_ids=[req['story_id']],**run['source'])
        with closing(sqlite3.connect(groups.DATABASE.as_uri()+'?mode=rw', uri=True,timeout=4)) as db:
            release.schema(db)
            if release.freeze(db,'workbench-special:'+rev,run['owner'],lambda:scope)!=scope:
                raise ValueError('安装范围已发生变化')
    if bp.freeze_script_plan(run['owner'],APP,rev,lambda _:plan)!=plan:
        raise ValueError('原始快照发生变化')
    batch = dict(plan['smoke'],cases=plan['smoke']['cases']+plan['remaining'],expected_build=plan['build'],
                 runtime_environment=run['restore'] if phase=='restore' else 'qa')
    return batch,plan['assets']


def _initial(batch):
    for attempt in batch['case_attempts']:
        log = (attempt.get('result') or {}).get('stdout') or ''
        found = re.search(r'^环境预检：当前(正式|测试|网页预发布)，目标测试\s*$',log,re.M)
        if found:
            return ENV[found[1]]


def _verified_restore(attempts, target):
    if len(attempts)!=1 or not attempts[0].get('job_id') or target not in ('production','h5_pre'):
        return False
    log = (attempts[0].get('result') or {}).get('stdout') or ''
    readings = []
    for line in log.splitlines():
        if line.startswith('环境预检：当前'):
            if ENV.get(line.partition('，目标')[2])!=target:
                return False
        for prefix in ('已核验当前环境为','切换后已关闭并重启 App，回读环境为'):
            if line.startswith(prefix):
                readings.append(ENV.get(line[len(prefix):]))
    return bool(readings) and all(value==target for value in readings)


def _reviewed_proof(run, batch):
    """Match the frozen source, queue selection and each distinct Runner job."""
    req, platform = run['request'], run['notice']['platform']
    sid = _hash(_json([run['source'], run['id']]))
    overlay = run['phase'] == 'smoke' and req['mode'] == 'overlay'
    # These are the case identifiers issued by requirement_scripts.build_plan.
    cases = _phase_cases(run)
    expected = {('req-' + sid[:24] + '-' + ('overlay-smoke' if overlay else c['id']) + '-' + platform,
                 _hash(c['yaml_content'])) for c in cases}
    requested = (batch.get('selection') or {}).get('cases') or []
    attempts = batch.get('case_attempts') or []
    if not expected or not len(expected) == len(cases) == len(attempts) == len(requested):
        return False
    if {(c.get('case_id'), c.get('revision')) for c in requested} != expected:
        return False
    jobs = set()
    for attempt in attempts:
        pair = (attempt.get('case_id'), attempt.get('case_revision'))
        job = attempt.get('job_id')
        if (pair not in expected or not isinstance(job, str) or not job.strip() or job in jobs
                or attempt.get('attempt_no') != 1 or attempt.get('platform') != platform
                or attempt.get('device_id') != req['device_id'] or attempt.get('runner_id') != run['runner']):
            return False
        expected.remove(pair)
        jobs.add(job)
    return not expected


def _settled(run,batch):
    from . import feishu_build_plan as bp, mobile_release_replay as release
    req,row,phase = run['request'],run['notice'],run['phase']
    status = batch['status']
    attempts = batch['case_attempts']
    # A summary cannot certify skipped cases, wrong revisions, or attempts without a Runner job.
    incomplete = False
    if req.get('review_revision') and phase!='restore':
        incomplete = not _reviewed_proof(run, batch)
        if incomplete and run['batches']:
            run['batches'][-1]['status']='blocked'
    ok = (not incomplete and status=='passed' and bool(attempts) and all(a['status']=='passed' and a['device_id']==req['device_id']
           and a['runner_id']==run['runner'] for a in attempts))
    if phase=='restore':
        proof = _verified_restore(attempts,run['restore'])
        if not ok or not proof:
            run.update(status='restore_failed', detail=run['outcome']+'。恢复原环境未核实，请查看恢复批次')
        else:
            run.update(status=run['outcome_status'],detail=run['outcome']+'。已回读原环境')
        return
    if phase=='smoke':
        run['restore'] = _initial(batch)
        ok = ok and bp._smoke_gate(batch,batch['selection'])=='continue'
        if req['mode']=='overlay':
            rc = release._receipt(batch) or {}
            ok = ok and rc.get('device')==req['device_id'] and rc.get('build')==row['build'] and rc.get('job_id') in {a.get('job_id') for a in attempts}
            if ok:
                run['installation'] = rc
        if not run['restore']:
            run.update(status='restore_failed' if any(a.get('job_id') for a in attempts) else 'blocked',
                       detail='没有取得原环境回执，未续跑或猜测环境。请核对首条执行')
            return
    if phase=='remaining' and ok and req.get('review_revision'):
        end = run.get('offset',1)+len(attempts)
        if end<len(run['cases']):
            run.update(offset=end,status='running',detail='已完成 '+str(end)+' 条，下一批开始前将重新检查设备和评审范围')
            return
    following = _next(run,ok)
    if following=='remaining':
        run.update(phase=following,status='running',detail='冒烟通过，等待其余用例')
        return
    errors = ' '.join(str((a.get('result') or {}).get('stderr','')) for a in attempts)
    # Midscene writes its assertion failure to stdout on both Mac runners.
    # A successful earlier precondition can also be printed in a task trace.
    missing_model = any('Assertion failed: 测试前提必须满足' in ((a.get('result') or {}).get('stdout') or '')
                        for a in attempts if a['status']=='failed')
    blocked = incomplete or status not in ('passed','failed') or missing_model or any(a.get('block_code') for a in attempts) or any(
        term in errors for term in ('环境预检阻塞','覆盖安装阻塞','测试前提必须满足','设备离线','设备未就绪'))
    count = sum(a['status']=='passed' for a in attempts)
    outcome = LABEL[phase]+'通过 '+str(count)+'/'+str(len(attempts))
    if incomplete:
        outcome = LABEL[phase]+'执行凭证不完整，请核对原批次和具体用例'
    elif missing_model:
        outcome = '未确认所选机型，装扮列表未执行。请核对当前设备和截图'
    elif not ok:
        outcome += '，请查原始回执' if not blocked else '，执行条件未满足'
    if req.get('review_revision'):
        end = 1 if phase=='smoke' else run.get('offset',1)+len(_phase_cases(run))
        if end<len(run['cases']):
            outcome += '。后续 '+str(len(run['cases'])-end)+' 条未执行'
    if req['mode']=='installed':
        outcome += '。只核实已安装版本和版本号'
    _finish(run,'passed' if ok else 'blocked' if blocked else 'failed',outcome)


def _finish(run,status,outcome):
    if run['phase']=='restore':
        run.update(status='restore_failed',detail=run['outcome']+'。恢复未完成，'+outcome)
    elif run.get('restore') in ('production','h5_pre'):
        run.update(phase='restore',status='restoring',outcome=outcome,outcome_status=status,
                   detail=outcome+'。正在恢复原环境')
    else:
        run.update(status=status,detail=outcome+('。原环境为 QA' if run.get('restore')=='qa' else ''))


def _advance(run, actor):
    from . import requirement_scripts as scripts
    phase,req,row = run['phase'],run['request'],run['notice']
    if contract.require_ui_actor(actor,app_id=APP)['user_id']!=run['owner']:
        raise contract.AccessDenied('owner_changed')
    phase_key = _phase_key(run)
    label = LABEL[phase]
    if phase=='remaining' and len(run['cases'])-1>REMAINING_CAPACITY:
        start = run.get('offset',1)
        label += ' 第 '+str(start+1)+' 至 '+str(start+len(_phase_cases(run)))+' 条'
    key = 'mobile-special-'+run['id']+'-'+phase_key
    old = execution.UiExecutionStore().find_idempotent(run['owner'],key)
    if old:
        # A crash can leave a persisted batch before the worker has saved
        # its phase receipt. Reconstruct only that phase, never submit again.
        expected = run.get('request_hashes',{}).get(phase_key)
        if not expected:
            frozen,_ = _plan(run)
            expected = execution._request_hash(execution._normalize_request(frozen))
        same_phase = run['batches'] and run['batches'][-1]['label']==label
        if old['request_hash']!=expected or (same_phase and run['batches'][-1]['id']!=old['ui_batch_id']):
            raise ValueError('原批次与本次设备、构建、环境或用例不一致')
        batch = execution.get_ui_batch(actor,old['ui_batch_id'])
    else:
        if run['batches'] and run['batches'][-1]['label']==label:
            raise ValueError('找不到原批次，停止重复提交')
        if _target(row)[1:] != (req['device_id'],run['runner'],run['package']):
            raise ValueError('已登记的执行设备发生变化')
        if phase!='restore' and _notice(req['message_id'])!=row:
            raise ValueError('构建记录发生变化')
        if phase!='restore' and req.get('review_revision'):
            if _selected(run['owner'], actor, row, req) != (run['source'], run['cases']):
                raise ValueError('评审范围已变化，请重新核对')
        _ready(row,req['mode'],phase)
        request,assets = _plan(run)
        expected = execution._request_hash(execution._normalize_request(request))
        token = scripts.active_assets.set(assets)
        try:
            if not execution.preflight_ui_batch(actor,request)['ready']:
                raise ValueError('设备或构建预检未通过')
            batch = execution.create_ui_batch(actor,request,key)
        finally:
            scripts.active_assets.reset(token)
    if not batch or batch['owner_user_id']!=run['owner']:
        raise ValueError('找不到本账号的执行记录')
    run.setdefault('request_hashes',{})[phase_key] = expected
    receipt = dict(label=label,id=batch['ui_batch_id'],status=batch['status'])
    if run['batches'] and run['batches'][-1]['id']==receipt['id']:
        run['batches'][-1] = receipt
    else:
        run['batches'].append(receipt)
    run.update(status='restoring' if phase=='restore' else 'running',detail=label+'执行中')
    if batch['execution_settled']:
        _settled(run,batch)


def _tick():
    if not _path().exists():
        return
    with _db() as db:
        rows = db.execute('SELECT payload FROM runs WHERE active_device IS NOT NULL').fetchall()
    for raw, in rows:
        run = json.loads(raw)
        try:
            actor = actor_from_trusted_username(run['username'])
            with actor_context(actor):
                _advance(run,actor)
            run.pop('retry_since',None)
        except (ValueError,contract.AccessDenied) as error:
            # Never abandon a sent batch on a transient read/dispatch error.
            if isinstance(error,contract.AccessDenied):
                run.update(status='restore_failed' if run['batches'] else 'blocked',detail='执行权限已失效，请核对手机环境')
            elif time.time()-run.setdefault('retry_since',time.time()) < 90:
                run['detail'] = '等待设备或执行回执，平台会自动复查'
            else:
                _finish(run,'blocked',str(error)[:120])
        except Exception:
            LOG.exception('Mobile QA reconciliation failed for %s',run['id'])
            run['detail'] = '暂未取得执行回执，正在重查原批次'
        value = _json(run)
        if value!=raw:
            with _db() as db:
                db.execute('UPDATE runs SET payload=?,active_device=? WHERE id=? AND payload=?',
                           (value,run['request']['device_id'] if run['status'] in ACTIVE else None,run['id'],raw))


def start_worker():
    global _worker
    def loop():
        while True:
            try:
                _tick()
            except Exception:
                LOG.exception('Cannot read mobile QA operations')
            time.sleep(5)
    with _LOCK:
        if not _worker or not _worker.is_alive():
            _worker = threading.Thread(name='mobile-qa-special',target=loop,daemon=True)
            _worker.start()
