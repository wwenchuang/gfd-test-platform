import json
import pytest
from task_server.services import requirement_command_jobs as jobs


@pytest.mark.parametrize('result_status,terminal',[
    ('prd_only_design_ready',True), ('prd_design_coverage_pending',True), ('design_failed',True),
    ('command_blocked',True), ('design_inputs_changed',True), ('design_running',False),
    ('case_review_waiting',False), ('case_review_blocked',False), ('awaiting_materials',False)])
def test_manual_desktop_pauses_until_action(monkeypatch,tmp_path,result_status,terminal):
    monkeypatch.setattr(jobs.designs, '_root',lambda:tmp_path)
    prior=dict(status='queued',selection=dict(version_case_design=True,planning_version_id='5'))
    policy=dict(design_target='desktop_client',manual_design_approval=True,planning_version_id='5',design_story='12')
    monkeypatch.setattr(jobs,'advance',lambda row,configs,pol:dict(status=result_status))
    with jobs.designs._db() as db:
        jobs._schema(db)
        db.execute('INSERT INTO requirement_commands VALUES(?,?,?,?,?,?,?)',('job','u','["p","a"]','12','design_cases',json.dumps(prior),1600))
        row=dict(db.execute('select * from requirement_commands').fetchone(),worker_lease=1600)
    jobs._tick_claimed(row,1000,[],{'p':{'12':policy}})
    with jobs.designs._db() as db:
        due=db.execute('select due from requirement_commands').fetchone()[0]
    assert (due==jobs.TERMINAL_DUE) is terminal


@pytest.mark.parametrize("review",[True,False])
def test_confirmation_during_worker_run_is_queued(tmp_path,monkeypatch,review):
    monkeypatch.setattr(jobs.designs, '_root',lambda:tmp_path)
    revision='8'*64
    prior=dict(status='prd_only_design_ready',selection=dict(version_case_design=True,planning_version_id='5'),
               prd_sync_confirmation_revision=revision)
    policy=dict(design_target='desktop_client',manual_design_approval=True,planning_version_id='5',design_story='12')
    def publish(*args):
        jobs.confirm_prd_sync('u','job',revision,finish_review=review)
        return {**prior}
    monkeypatch.setattr(jobs,'advance',publish)
    with jobs.designs._db() as db:
        jobs._schema(db)
        db.execute('INSERT INTO requirement_commands VALUES(?,?,?,?,?,?,?)',('job','u','["p","a"]','12','design_cases',json.dumps(prior),1600))
        row=dict(db.execute('select * from requirement_commands').fetchone(),worker_lease=1600)
    jobs._tick_claimed(row,1000,[],{'p':{'12':policy}})
    with jobs.designs._db() as db:
        due,raw=db.execute('select due,result from requirement_commands').fetchone()
    assert due==json.loads(raw)['updated_at']
    assert json.loads(raw)['status']=='prd_only_sync_queued'
    assert json.loads(raw)['review_requested']==review
