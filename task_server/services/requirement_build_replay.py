"""Run a verified mobile packaging receipt through the existing overlay installer."""
from contextlib import closing
import hashlib
import json
import sqlite3

from . import feishu_build_plan, mobile_build_groups, mobile_release_replay
from . import requirement_intake, requirement_scripts


def prepare(cfg, event, source, design, build, sequence, planning_versions):
    platform = build['platform']
    target = cfg.get('generated_targets', {}).get(platform)
    if not target:
        return {'status': 'awaiting_qa_target'}
    database = mobile_build_groups.DATABASE
    if not database.exists():
        return {'status': 'specified_build_download_unverified'}

    with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_notice_details'").fetchone():
            return {'status': 'specified_build_download_unverified'}
        query = '''SELECT n.platform,n.version,n.code,n.build,n.url
                   FROM mobile_build_notices n JOIN mobile_notice_details d USING(message_id)
                   WHERE n.message_id=? AND d.edition='phone' AND d.platform=n.platform'''
        notice = db.execute(query, (build['build_id'],)).fetchone()
        if not notice or tuple(str(v) for v in notice[:4]) != (
                platform, build['version_name'], build['version_code'], str(sequence)):
            return {'status': 'specified_build_download_unverified'}
        url = notice[4]
        if not isinstance(url, str) or not mobile_build_groups.PAGE.fullmatch(url):
            return {'status': 'specified_build_download_unverified'}
        original = design['result']
        # Use the first executable scenario of the selected requirement as smoke.
        initial = requirement_scripts.build_plan(cfg, original, source, platform, 'candidate')
        if 'status' in initial:
            return initial
        admitted = next(iter(initial['assets'].values()))
        entry, = [c for c in original['cases'] if c['id'] == admitted['design_case']]
        if any(c['id'] == 'overlay-smoke' and c is not entry for c in original['cases']):
            return {'status': 'case_design_reserved_id'}
        items = [dict(entry, id='overlay-smoke'), *[c for c in original['cases'] if c['id'] != entry['id']]]
        value = {**build, 'validation': 'fresh-overlay', 'selection_revision': admitted['revision']}
        revision = hashlib.sha256(requirement_intake._json(value).encode()).hexdigest()
        scope = dict(requirement_id=event['requirement_id'], source_id=source, message_id=build['build_id'],
                     platform=platform, version=build['version_name'], code=build['version_code'],
                     build=str(sequence), url=url, runner=target['runner_id'], device=target['device_id'],
                     package=build['package'], identity=value, revision=revision,
                     proof={'project_key': cfg['project_key'], 'planning_version_ids': planning_versions})
        run_id = build['build_id'] + '@' + target['device_id']
        mobile_release_replay.schema(db)
        saved = mobile_release_replay.freeze(db, run_id, cfg['user_id'], lambda: scope)
        if saved != scope:
            return {'status': 'specified_build_scope_changed'}

    plan = requirement_scripts.build_plan(cfg, {'cases': items}, source, platform, revision)
    if 'status' in plan:
        return plan
    plan['build'] = {k: build[k] for k in ('package','version_name','version_code','environment','build_id')}
    feishu_build_plan.freeze_script_plan(cfg['user_id'], cfg['app_id'], revision, lambda _: plan)
    return dict(status='ready', value=value, run_id=run_id, device=target['device_id'], sequence=str(sequence))


def submit(cfg, event, source, design, prepared, *, hold_remaining):
    platform = prepared['value']['platform']
    receipt = feishu_build_plan.submit_design(cfg, event, source, platform, prepared['value'],
                                             design['result'], origin='integration',
                                             hold_remaining=hold_remaining)
    batch = (receipt.get('batches') or [{}])[0].get('ui_batch_id')
    phase = (receipt.get('build_context') or {}).get('phase')
    if batch and phase in {'smoke', 'remaining'}:
        installation = None
        if phase == 'smoke':
            from .operation_attribution import current_actor
            from .ui_execution_service import get_ui_batch

            snapshot = get_ui_batch(current_actor(), batch)
            proof = mobile_release_replay._receipt(snapshot) if snapshot else None
            if (proof and proof.get('verified') is True and proof.get('mode') == 'upgrade'
                    and proof.get('job_id') in {a['job_id'] for a in snapshot['case_attempts']}
                    and proof.get('device') == prepared['device'] and proof.get('build') == prepared['sequence']
                    and proof.get('message_id') == prepared['value']['build_id']):
                installation = json.dumps(proof, ensure_ascii=False)
        with closing(sqlite3.connect(mobile_build_groups.DATABASE.as_uri() + '?mode=rw', uri=True, timeout=3)) as db:
            with db:
                db.execute(f'''UPDATE mobile_release_runs SET status=?, {phase}=?,
                              installation=COALESCE(installation,?) WHERE message_id=? AND owner=?''',
                           (receipt['status'], batch, installation, prepared['run_id'], cfg['user_id']))
    return receipt
