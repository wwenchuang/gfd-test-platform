"""Advance reviewed mobile release scopes using the workbench requirement and Runner queues."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from . import mobile_build_groups as groups


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mobile_acceptance (
        message_id TEXT PRIMARY KEY, scope TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'received',
        smoke_batch TEXT, remaining_batch TEXT, detail TEXT NOT NULL DEFAULT '')""")


def pin(db, mid, scope):
    value = json.dumps(scope, sort_keys=True, separators=(',', ':'))
    db.execute('INSERT OR IGNORE INTO mobile_acceptance (message_id,scope) VALUES (?,?)', (mid,value))
    if db.execute('SELECT scope FROM mobile_acceptance WHERE message_id=?',(mid,)).fetchone()[0] != value:
        raise ValueError('scope_changed')


def phase_result(result):
    phase = result.get('build_context', {}).get('phase', 'smoke')
    if phase not in ('smoke', 'remaining'):
        raise ValueError('unknown_build_phase')
    batch = next(iter(result.get('batches', [])), {})
    state = result['status']
    if state == 'submitted':
        state = batch.get('status', state)
    return phase, batch.get('ui_batch_id'), state


def advance(db, cfg, scope):
    from . import requirement_design, feishu_build_plan, requirement_intake, requirement_scripts
    from .mobile_build_retest import DEVICES, make_plan
    from .operation_attribution import actor_context, actor_from_trusted_username
    mid = scope['message_id']
    row = db.execute("""SELECT n.platform,n.build,n.version,n.code,e.device,e.installation
                     FROM mobile_build_notices n LEFT JOIN mobile_build_evidence e USING(message_id)
                     WHERE n.message_id=?""", (mid,)).fetchone()
    if not row:
        return
    platform, build_no, version, code, installed_device, install = row
    if (platform, build_no, version, code) != tuple(scope[k] for k in ('platform','build','version','code')):
        raise ValueError('notice_does_not_match_release')
    with db:
        pin(db, mid, {**scope, 'owner':cfg['user_id'], 'project_key':cfg['project_key']})
    name, device, runner, package = DEVICES[platform]
    if install != 'covered' or name != installed_device:
        with db:
            db.execute("UPDATE mobile_acceptance SET status='awaiting_installation' WHERE message_id=?", (mid,))
        return
    actor = actor_from_trusted_username(cfg['username'])
    if actor.get('kind') != 'user' or actor.get('user_id') != cfg['user_id']:
        raise ValueError('release_owner_unavailable')
    sid = scope['source_id']
    with actor_context(actor):
        source, design = requirement_design.completed_design(cfg['user_id'], sid, scope['design_id'])
        ref = source['requirement_ref']
        if ref['app_id'] != cfg['app_id'] or ref['requirement_id'] != scope['requirement_id']:
            raise ValueError('requirement_does_not_match_design')
        event = dict(ref,source='feishu-project:'+cfg['project_key'],title=source['title'],
                     acceptance_criteria=[c['text'] for c in source['clauses']])
        identity = dict(environment='qa',build_id=mid,version_name=version,version_code=code,
                        package=package,source_id=sid,design_id=scope['design_id'],device_id=device)
        settings = dict(cfg,generated_targets={platform:dict(device_id=device,runner_id=runner)})
        # Freeze this source's reviewed scripts, including the recorded non-executable cases.
        import hashlib
        revision = hashlib.sha256(requirement_intake._json(identity).encode()).hexdigest()
        def build_plan(_db):
            cases = list(design['result']['cases'])
            if scope.get('smoke') == 'puzzle_entry':
                if ref['requirement_id'] != '7082224050':
                    raise ValueError('entry_smoke_requirement_mismatch')
                _, entry = make_plan(platform,mid,version,code)
                asset = next(iter(entry['assets'].values()))
                cases.insert(0, dict(id='entry-smoke',title=asset['task_name'],expected=asset['expected'],
                    scripts={platform:dict(ready=True,revision=asset['revision'],yaml_content=asset['yaml_content'])}))
            plan = requirement_scripts.build_plan(settings, {'cases':cases}, sid, platform, revision)
            if 'status' not in plan:
                plan['build'] = {k:identity[k] for k in ('package','version_name','version_code','environment','build_id')}
            return plan
        feishu_build_plan.freeze_script_plan(cfg['user_id'],cfg['app_id'],revision,build_plan)
        result = feishu_build_plan.submit_design(settings,event,sid,platform,identity,design['result'],origin='integration')
    phase, batch_id, state = phase_result(result)
    column = 'smoke_batch' if phase == 'smoke' else 'remaining_batch'
    detail = ','.join(b.get('code','') for b in result.get('blockers',[]))
    with db:
        db.execute(f'UPDATE mobile_acceptance SET status=?,{column}=COALESCE({column},?),detail=? WHERE message_id=?',
                   (state,batch_id,detail,mid))
    if batch_id:
        from . import feishu_project_defects as defects, mobile_notice_retest
        from . import ui_execution_service as execution
        with actor_context(actor):
            batch = execution.get_ui_batch(actor,batch_id)
            if batch and batch['execution_settled']:
                mobile_notice_retest.observe(db,cfg,scope,batch,defects.batch_review(batch),defects._config(cfg['app_id']))
    return phase, batch_id, state, detail


def main():
    config = json.loads(Path(os.environ['MIDSCENE_MOBILE_ACCEPTANCE_CONFIG']).read_text())
    failed = False
    with closing(sqlite3.connect(groups.DATABASE,timeout=20)) as db:
        schema(db)
        if config.get('release_regressions'):
            from .mobile_release_replay import tick
            tick(db, config['service'], config['release_regressions'])
        for rule in config.get('smoke_node_writebacks', []):
            if rule.get('smoke_node_id'):
                from .mobile_smoke_node import reconcile
                try:
                    print('SMOKE_NODE',rule['story_id'],reconcile(db,config['service'],rule),flush=True)
                except Exception as exc:
                    failed = True
                    print('SMOKE_NODE',rule['story_id'],'writeback_blocked',str(exc)[:150],flush=True)
        for scope in config['builds']:
            try:
                result = advance(db, config['service'], scope)
                if result:
                    print(scope['platform'], *result, flush=True)
            except Exception as exc:
                failed = True
                print(scope['platform'], 'acceptance_blocked', type(exc).__name__, flush=True)
                with db:
                    db.execute('UPDATE mobile_acceptance SET detail=? WHERE message_id=?',
                               (type(exc).__name__,scope['message_id']))
        if policy_path := os.getenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY'):
            from . import h5_defect_retest, mobile_defect_retest
            try:
                policies = json.loads(Path(policy_path).read_text())
                h5_defect_retest.tick(config['service'], policies)
                mobile_defect_retest.tick(db, config['service'], policies)
            except (RuntimeError, ValueError, PermissionError, OSError, sqlite3.Error) as exc:
                failed = True
                print('DEFECT_RETEST', 'reconciliation_blocked', type(exc).__name__, flush=True)
    from . import requirement_command_jobs
    requirement_command_jobs.tick()
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
