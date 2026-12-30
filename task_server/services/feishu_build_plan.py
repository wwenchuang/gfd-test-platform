"""Plan a reviewed QA smoke batch from the build receipt bound to a transferred story."""
import hashlib
import json
import re

from . import feishu_development_design as development
from . import requirement_scripts, requirement_design, requirement_intake as intake


BUILD_FIELDS = {'project_key','requirement_id','revision','source_id','platform','environment',
                'build_id','package','version_name','version_code'}


def _check_build(cfg,value):
    if not isinstance(value,dict) or set(value)!=BUILD_FIELDS:
        raise ValueError('invalid_qa_build')
    for v in value.values():
        intake._identifier(v)
    if (value['environment']!='qa' or value['package']!=cfg['qa_packages'].get(value['platform'])
            or value['project_key']!=cfg['project_key']):
        raise ValueError('build_scope_mismatch')


def _inbox(db):
    db.execute("""CREATE TABLE IF NOT EXISTS feishu_qa_builds (
        owner TEXT, app_id TEXT, project TEXT, item TEXT, revision TEXT, platform TEXT,
        build_id TEXT, material TEXT NOT NULL,
        PRIMARY KEY(owner,app_id,project,item,revision,platform,build_id))""")


def record_build(cfg,value):
    # Packaging build numbers are monotonic per platform. Use them to resolve out-of-order webhooks.
    if not isinstance(value,dict):
        raise ValueError('invalid_qa_build')
    sequence=value.get('build_sequence')
    if type(sequence) is not int or not 0 < sequence < 2**63:
        raise ValueError('invalid_build_sequence')
    value={k:v for k,v in value.items() if k!='build_sequence'}
    _check_build(cfg,value)
    scope=(cfg['user_id'],cfg['app_id'],value['project_key'],value['requirement_id'],
           value['revision'],value['platform'],value['build_id'])
    material=intake._json({**value,'build_sequence':sequence})
    with requirement_design._db() as db:
        db.execute('BEGIN IMMEDIATE')
        _inbox(db)
        conflict=db.execute("""SELECT 1 FROM feishu_qa_builds WHERE owner=? AND app_id=? AND project=?
            AND item=? AND revision=? AND platform=? AND json_extract(material,'$.build_sequence')=? AND build_id!=?""",
            (*scope[:-1],sequence,scope[-1])).fetchone()
        if conflict:
            raise ValueError('build_receipt_conflict')
        db.execute('INSERT OR IGNORE INTO feishu_qa_builds VALUES (?,?,?,?,?,?,?,?)',(*scope,material))
        prior=db.execute("""SELECT material FROM feishu_qa_builds WHERE owner=? AND app_id=? AND
            project=? AND item=? AND revision=? AND platform=? AND build_id=?""",scope).fetchone()
        if prior['material']!=material:
            raise ValueError('build_receipt_conflict')


def build_context(cfg,item):
    if not isinstance(item,str) or not item.isascii() or not item.isdigit() or len(item)>20:
        raise ValueError('invalid_requirement_id')
    with intake._db() as db:
        row=db.execute("""SELECT revision,design_source,status FROM requirement_stage_progress WHERE
            owner=? AND source=? AND app_id=? AND requirement_id=? AND stage='development_design'""",
            (cfg['user_id'],'feishu-project:'+cfg['project_key'],cfg['app_id'],item)).fetchone()
        if not row or row['status']!='design_completed':
            raise ValueError('design_not_ready')
    return dict(project_key=cfg['project_key'],requirement_id=item,revision=row['revision'],source_id=row['design_source'])


def resume_recorded_qa(cfg, item_id, observed_build=None):
    """On material outage, reconcile only build phases this scope already started."""
    owner, app, project = cfg['user_id'], cfg['app_id'], cfg['project_key']
    with intake._db() as db:
        scopes = db.execute("""SELECT revision, design_source FROM requirement_stage_progress
            WHERE owner=? AND source=? AND app_id=? AND requirement_id=? AND stage LIKE 'qa_build_smoke.%'
            AND design_source!='' ORDER BY changed DESC""", (owner, 'feishu-project:' + project, app, item_id)).fetchall()
    resumed = {}
    for row in scopes:
        sid, revision = row['design_source'], row['revision']
        if cfg.get('build_source') == 'packaging_hook':
            with requirement_design._db() as db:
                _inbox(db)
                rows = db.execute("""SELECT material FROM feishu_qa_builds
                    WHERE owner=? AND app_id=? AND project=? AND item=? AND revision=?
                    ORDER BY json_extract(material,'$.build_sequence') DESC""",
                    (owner, app, project, item_id, revision))
                candidates = [json.loads(build['material']) for build in rows]
                for value in candidates:
                    value.pop('build_sequence', None)
        else:
            candidates = [json.loads(observed_build) if isinstance(observed_build, str) and len(observed_build) < 4096
                          else observed_build] if observed_build else []
        for value in candidates:
            if (not isinstance(value, dict) or value.get('platform') in resumed or
                    value.get('source_id') != sid or value.get('revision') != revision):
                continue
            try:
                _check_build(cfg, value)
            except ValueError:
                continue
            build_revision = hashlib.sha256(intake._json(value).encode()).hexdigest()
            smoke_revision = hashlib.sha256(f'{build_revision}/smoke'.encode()).hexdigest()
            with intake._db() as db:
                started = db.execute("""SELECT 1 FROM requirement_build_context
                    WHERE owner=? AND app_id=? AND revision=?""", (owner, app, smoke_revision)).fetchone()
                if not started:
                    continue
                _, source = requirement_design._source(db, owner, sid)
            reference = source.get('requirement_ref') or {}
            if reference != dict(source='feishu-project:' + project, app_id=app, requirement_id=item_id, revision=revision):
                continue
            event_id = item_id + '.' + hashlib.sha256(revision.encode()).hexdigest()
            event = intake._event(dict(reference, title=source['title'], event_id=event_id,
                                      acceptance_criteria=[clause['text'] for clause in source['clauses']]))
            result = submit_build(cfg, event, None, value, current_source=sid)
            intake.record_stage(event, 'qa_build_smoke.' + value['platform'], result)
            resumed[value['platform']] = result['status']
    return tuple(resumed.values())


def current_builds(cfg, event, sequences=None):
    """Keep optional display sequences outside the frozen build and its idempotency hash."""
    with requirement_design._db() as db:
        _inbox(db)
        rows=db.execute("""SELECT material FROM feishu_qa_builds WHERE owner=? AND app_id=? AND
            project=? AND item=? AND revision=? ORDER BY json_extract(material,'$.build_sequence') DESC""",
            (cfg['user_id'],cfg['app_id'],cfg['project_key'],event['requirement_id'],event['revision']))
        found={}
        for row in rows:
            data=json.loads(row['material'])
            platform = data['platform']
            if platform in found:
                continue
            sequence = data.pop('build_sequence', None)
            if sequences is not None and type(sequence) is int and sequence > 0:
                sequences[platform] = dict(build_id=data['build_id'], sequence=sequence)
            found[platform] = data
    return list(found.values())


def specified_build(cfg, event, source_id, selection):
    # IDs and sequence numbers are verified against the persisted packaging inbox.
    with requirement_design._db() as db:
        _inbox(db)
        rows = db.execute('''SELECT material FROM feishu_qa_builds WHERE owner=? AND app_id=?
                             AND project=? AND item=? AND revision=?''',
                          (cfg['user_id'], cfg['app_id'], cfg['project_key'],
                           event['requirement_id'], event['revision'])).fetchall()
    matches = []
    for row in rows:
        value = json.loads(row['material'])
        sequence = value.pop('build_sequence')
        target = selection.get('platform')
        if target and value['platform'] != target:
            continue
        if value['source_id'] != source_id:
            continue
        if ('sequence' in selection and sequence == selection['sequence']
                or 'id' in selection and value['build_id'] == selection['id']):
            _check_build(cfg, value)
            matches.append((value, sequence))
    if len(matches) > 1:
        return 'specified_build_ambiguous', None, None
    if not matches:
        return 'specified_build_missing', None, None
    value, sequence = matches[0]
    return 'ready', value, sequence


def _frozen_plan(cfg,event,sid,platform,revision,design,build,*,use_bindings=True):
    def create(db):
        _,source=requirement_design._source(db,cfg['user_id'],sid)
        coverage={'title':source['title'], 'clauses':[c['text'] for c in source['clauses']],
                  'frames':[{'file_key':r['file_key'],'node_id':r['node_id'],'sha256':p['sha256']}
                            for r,p in zip(source.get('figma_refs',[]),source['prototypes'])]}
        mapped=dict(intake._binding({**event,'revision':sid},None,release_plan=True,coverage=coverage)) if use_bindings else {}
        if platform in mapped:
            smoke,remaining=mapped[platform]
            plan={'smoke':smoke,'remaining':remaining}
        else:
            plan = requirement_scripts.build_plan(cfg, design, sid, platform, revision)
            if 'status' in plan:
                return plan
            plan['build'] = build
        return plan
    return freeze_script_plan(cfg['user_id'],cfg['app_id'],revision,create)


def freeze_script_plan(owner,app_id,revision,create):
    scope=(owner,app_id,revision)
    with requirement_design._db() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""CREATE TABLE IF NOT EXISTS feishu_qa_plans (
            owner TEXT, app TEXT, revision TEXT, plan TEXT NOT NULL, PRIMARY KEY(owner,app,revision))""")
        row=db.execute('SELECT plan FROM feishu_qa_plans WHERE owner=? AND app=? AND revision=?',scope).fetchone()
        if row:
            return json.loads(row['plan'])
        plan=create(db)
        if 'status' in plan:
            return plan
        db.execute('INSERT INTO feishu_qa_plans VALUES (?,?,?,?)',(*scope,intake._json(plan)))
        return plan


def _smoke_gate(batch,request):
    from .requirement_environment import missing_readback
    if not batch or not batch.get('execution_settled'):
        return 'smoke_running'
    if batch['status'] not in ('passed','failed') or missing_readback(batch):
        return 'smoke_blocked'
    # Only original attempts on the frozen device and published revisions count.
    attempts=[a for a in batch['case_attempts'] if a['attempt_no']==1]
    expected={(c['case_id'],c['revision']) for c in request['cases']}
    if (len(attempts)!=len(expected) or {(a['case_id'],a['case_revision']) for a in attempts}!=expected
            or any(a['status'] not in ('passed','failed') for a in attempts)):
        return 'smoke_blocked'
    if any(c['case_id'].endswith(('-overlay-smoke-android','-overlay-smoke-ios')) for c in request['cases']):
        from .mobile_release_replay import _receipt
        proof = _receipt(batch)
        from .mobile_release_replay import valid_smoke_history
        history = sorted(batch['case_attempts'], key=lambda a:a['attempt_no'])
        if len(history) > 1:
            if not valid_smoke_history(history):
                return 'smoke_blocked'
            final_receipt = _receipt({'case_attempts':[history[-1]]})
            if not final_receipt or final_receipt != proof or proof.get('job_id') not in {a.get('job_id') for a in history}:
                return 'smoke_blocked'
            attempts = [history[-1]]
        build = request.get('expected_build') or {}
        if (not proof or proof.get('verified') is not True or proof.get('mode') != 'upgrade'
                or (proof.get('message_id'),proof.get('package'),proof.get('version'),proof.get('code')) !=
                (build.get('build_id'),build.get('package'),build.get('version_name'),build.get('version_code'))):
            return 'smoke_blocked'
    return 'continue' if 2*sum(a['status']=='passed' for a in attempts)>=len(expected) else 'smoke_blocked'


def submit_build(cfg, event, link, value, *, current_source=None, hold_remaining=False, replay_after=None):
    if not value:
        return {'status':'awaiting_qa_build'}
    if isinstance(value,str) and len(value) < 4096:
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError('invalid_qa_build') from None
    _check_build(cfg,value)
    platform = value['platform']
    if (value['revision'] != event['revision']
            or value['requirement_id'] != event['requirement_id']):
        raise ValueError('build_scope_mismatch')
    sid = current_source or development.store_source(cfg,event,link)
    if value['source_id'] != sid:
        return {'status':'design_changed_since_build'}
    revision = hashlib.sha256(intake._json(value).encode()).hexdigest()
    with requirement_design._db() as db:
        # Older design receipts can only resume the exact plan frozen before a Skill upgrade.
        has_plans = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='feishu_qa_plans'").fetchone()
        frozen = has_plans and db.execute(
            'SELECT 1 FROM feishu_qa_plans WHERE owner=? AND app=? AND revision=?',
            (cfg['user_id'], cfg['app_id'], revision)).fetchone()
        design = development.last_design(db,cfg['user_id'],sid,allow_legacy=bool(frozen))
    if not design or design['status'] != 'completed' or not json.loads(design['result']).get('cases'):
        return {'status':'awaiting_design'}
    return submit_design(cfg,event,sid,platform,value,json.loads(design['result']),origin='integration', hold_remaining=hold_remaining,
                         **({'replay_after': replay_after} if replay_after is not None else {}))


def submit_design(cfg,event,sid,platform,value,design,*,origin,hold_remaining=False,replay_after=None):
    # Pin reviewed cases to this exact design, never to a broad scenario fallback.
    revision = hashlib.sha256(intake._json(value).encode()).hexdigest()
    build = {k:value[k] for k in ('package','version_name','version_code','environment','build_id')}
    plan = _frozen_plan(cfg,event,sid,platform,revision,design,build,use_bindings=origin=='integration')
    if 'status' in plan:
        return {**plan,'source_id':sid}
    request = {**plan['smoke'], 'expected_build':build}
    def submit_phase(phase,cases):
        suffix = ''
        if replay_after is not None:
            if (not hold_remaining or phase != 'smoke' or origin != 'integration'
                    or build['environment'] != 'qa' or not re.fullmatch('[0-9a-f]{64}', replay_after)):
                raise ValueError('invalid_smoke_replay')
            suffix = '/confirmed-replay/' + replay_after
        run_revision = hashlib.sha256(f'{revision}/{phase}{suffix}'.encode()).hexdigest()
        context=dict(requirement_revision=event['revision'],source_id=sid,phase=phase,platform=platform,**build)
        if plan.get('assets'):
            context.update(script_origin='requirement',generated_count=len(plan['assets']),deferred=plan['deferred'])
        with intake._db() as db:
            db.execute('INSERT OR IGNORE INTO requirement_build_context VALUES (?,?,?,?)',
                       (cfg['user_id'],cfg['app_id'],run_revision,intake._json(context)))
        material = {**event,'event_id':event['requirement_id']+'.'+run_revision,'revision':run_revision}
        token = requirement_scripts.active_assets.set(plan.get('assets'))
        try:
            return intake.submit(material,origin=origin,build_plan=[(platform,{**request,'cases':cases})])
        finally:
            requirement_scripts.active_assets.reset(token)
    smoke = submit_phase('smoke',request['cases'])
    if (not plan['remaining'] and not hold_remaining) or smoke['status']!='submitted':
        return smoke
    batch = intake.execution.get_ui_batch(intake.current_actor(),smoke['batches'][0]['ui_batch_id'])
    gate = _smoke_gate(batch,request)
    if gate!='continue':
        return {**smoke,'status':gate}
    if hold_remaining:
        if batch['status'] != 'passed':
            return {**smoke, 'status':'smoke_blocked'}
        return {**smoke, 'status':'smoke_passed'}
    if not plan['remaining']:
        return smoke
    if origin == 'integration':
        from . import requirement_joint_guard as guard
        if guard.held(cfg,event['requirement_id'],dict(build,platform=platform)):
            # An existing remaining batch still belongs to its original worker.
            previous = hashlib.sha256(f'{revision}/remaining'.encode()).hexdigest()
            existing = intake.read(event['source'],event['requirement_id']+'.'+previous)
            if existing and any(row.get('ui_batch_id') for row in existing.get('batches', ())):
                return existing
            return {**smoke,'status':'joint_api_blocked'}
    return submit_phase('remaining',plan['remaining'])
