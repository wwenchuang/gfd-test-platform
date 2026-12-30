"""Work through the authenticated command routes without any network, Runner or scheduler."""
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from task_server import requirement_design_http as http
from task_server.services import (nps_flow as flow, requirement_command_jobs as jobs,
                                  requirement_design as design, requirement_auto_smoke as smoke)
from test_nps_flow_evidence import api_rows, pc_receipt

KEY = 'c' * 64
CLAIM = 'abcde123' + 'd' * 24
PC = '3' * 32
URL = http.BASE + '/command/nps-flow'


def source(key=KEY):
    plan = dict(story=flow.STORY, version=flow.VERSION, account_mask='189****0000')
    sel = dict(planning_version_id=flow.VERSION, auto_smoke_node='state_65', test_plan_revision=flow._digest(plan))
    return dict(status='auto_smoke_submitted', auto_cases={'id': '3806'}, auto_version='2.1.0',
                auto_targets=[dict(batches=['uib_'+key[:32]])], selection=sel, test_plan=plan)


def seed(key=KEY, value=None):
    with design._db() as db:
        jobs._schema(db)
        db.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)',
                   (key, 'me', json.dumps(['project','com.kfb.model']), flow.STORY, 'run_tests',
                    json.dumps(value or source(key)), jobs.TERMINAL_DUE))


@pytest.fixture
def rig(tmp_path, monkeypatch):
    actor = dict(kind='user', user_id='me', username='qa')
    profile = dict(user_id='me', status='active', scope={'ui_apps':'*'},
                   permissions=['platform.configure','ui.view','ui.execute','api.view','api.execute'])
    monkeypatch.setattr(design, '_root', lambda: tmp_path)
    monkeypatch.setattr(design.identity, 'get_access_profile', lambda user: profile)
    monkeypatch.setattr(http, 'current_actor', lambda: actor)
    monkeypatch.setattr(smoke, 'current_results', lambda a,r: dict(r, smoke_results={'existing':'failed'}))
    now = [1800000011]
    monkeypatch.setattr(flow, 'time', SimpleNamespace(time=lambda:now[0]))
    seed()
    seed(flow.LEGACY)
    reads, posts = {}, {}
    http.register_routes(lambda p: lambda f:reads.setdefault(p,f), lambda p: lambda f:posts.setdefault(p,f))
    def call(action='', rev=0, key=KEY, status=200, command=False, length=10, **extra):
        h=Mock(headers={'Content-Length':str(length)})
        h._body.return_value=dict(id=key, revision=rev, action=action, **extra)
        if action:
            posts[URL](h,{})
        else:
            reads[http.BASE+'/command' if command else URL](h,dict(id=key))
        data, code=h._json.call_args.args
        assert code==status, (code,data)
        return data if command or status!=200 else data['nps_flow']
    return call, actor, profile, now


def record(call):
    assert call('queue')['revision']==1
    assert call('api_start',1,claim=CLAIM)['api']=='running'
    return call('api_finish',2,claim=CLAIM,evidence=api_rows())


def test_read_only_resume(rig):
    call,_,_,_=rig
    original=call(command=True)
    assert original['nps_flow']['revision']==0
    written=record(call)
    assert written['api_result']['count']==len(written['samples'])==22
    assert 'claim' not in json.dumps(written)
    call('pc_start',3,claim=PC)
    assert call('pc_login',4,claim=PC)['pc']=='login_required'
    assert call('defer',5)['pc']=='deferred'
    call('pc_start',6,claim=PC,status=400)
    assert call('resume',6)['pc']=='queued'
    call('pc_start',7,claim=PC)
    call('pc_finish',8,claim=CLAIM,evidence=pc_receipt(),status=400)
    assert call('pc_finish',8,claim=PC,evidence=pc_receipt())['pc']=='passed'
    call('api_start',9,claim=CLAIM,status=400)
    call('queue',9,status=400)
    new=call(command=True)
    assert new.pop('nps_flow')['api_result']==written['api_result']
    original.pop('nps_flow')
    assert new==original
    with design._db() as db:
        assert db.execute('SELECT count(*) FROM nps_qa_flow_events').fetchone()[0]==9
        assert db.execute('SELECT result,due FROM requirement_commands WHERE id=?',(KEY,)).fetchone()[:] == (
            json.dumps(source()),jobs.TERMINAL_DUE)


def test_read_permissions_and_foreign_tasks(rig):
    call,actor,profile,_=rig
    call('queue',length=65537,status=400)
    call(key='0'*64,status=404)
    profile['permissions'].remove('api.execute')
    assert not call()['can_edit']
    call('queue',status=403)
    profile['permissions'].remove('api.view')
    call(status=403)
    assert 'nps_flow' not in call(command=True)
    profile['permissions'].append('api.view')
    actor['user_id']=profile['user_id']='other'
    call(status=404)


def test_wrong_version_or_account(rig):
    call,_,_,_=rig
    for i,override in enumerate([{'auto_version':'2.0.8'}, {'auto_cases':{'id':'3792'}},
                                 {'test_plan':dict(source()['test_plan'],account_mask='138****0000')},
                                 {'auto_targets':[]}, {'status':'auto_smoke_preview'}]):
        key=str(i)*64
        seed(key,dict(source(key),**override))
        call(key=key,status=404)


def test_timeouts_retain_api_and_recover_pc(rig):
    call,_,_,now=rig
    call('queue')
    call('api_start',1,claim=CLAIM)
    assert call('defer',2)['pc']=='deferred'
    now[0]+=3650
    assert call()['api']=='attention'
    call('api_start',3,claim=PC,status=400)
    call('api_finish',2,claim=CLAIM,evidence=api_rows()[:-1],status=400)
    assert call('api_finish',2,claim=CLAIM,evidence=api_rows())['pc']=='deferred'
    call('resume',4)
    call('pc_start',5,claim=PC)
    now[0]+=910
    assert call()['pc']=='blocked'
    call('pc_finish',6,claim=PC,evidence=pc_receipt(),status=400)
    call('resume',6)
    call('pc_start',7,claim=CLAIM)
    call('pc_finish',8,claim=CLAIM,evidence=pc_receipt(),status=400)
    assert call('pc_stop',8,claim=CLAIM)['pc']=='blocked'


def test_only_approved_archive_on_legacy_task(rig,monkeypatch):
    call,_,_,_=rig
    k=flow.LEGACY
    assert call(key=k)['can_import']
    call('queue',key=k,status=400)
    rows=api_rows()
    call('api_import',key=k,evidence=rows,status=400)
    pc=pc_receipt()
    hist=dict(command=k,batches=['uib_'+k[:32]],api=rows,history={'pc_runs':2},
              pc=[pc,dict(pc,at=pc['finished']+1,finished=pc['finished']+2)])
    call('history_import',key=k,evidence=hist,status=400)
    monkeypatch.setattr(flow,'LEGACY_ROWS',flow._digest(rows))
    monkeypatch.setattr(flow,'LEGACY_ARCHIVE',flow._digest(hist))
    call('history_import',key=KEY,evidence=hist,status=400)
    new=call('history_import',key=k,evidence=hist)
    assert new['pc']=='passed' and new['history']['pc_runs']==2 and not new['can_import']
    assert call('history_import',1,key=k,evidence=hist)==new
    call('api_import',1,key=k,evidence=rows,status=400)
    call('queue')
    call('api_start',1,claim=CLAIM)
    call('api_finish',2,claim=CLAIM,evidence=rows,status=400)


def test_simultaneous_writer_claims(rig):
    call,_,_,_=rig
    call('queue')
    def start(claim):
        try:
            flow.access('me','qa',KEY,dict(action='api_start',revision=1,claim=claim))
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(start,[PC,CLAIM]))==1
    assert call()['revision']==2


def test_denies_production_even_if_original_command_looks_complete(rig):
    call,*_ = rig
    doc = source()
    doc['selection']['test_environment']='production'
    seed('d'*64,doc)
    call('queue',key='d'*64,status=404)


def test_current_details_are_readable_without_borrowing_a_previous_result(rig):
    call,*_ = rig
    record(call)
    call('pc_start',3,claim=PC)
    data=pc_receipt()
    check=next(c for c in data['checks'] if c['key']=='keyword_matches')
    check.update(actual=[22],expected=[22])
    call('pc_finish',4,claim=PC,evidence=data)
    current=call()
    assert current['pc_detail']['rendered']==22 and current['pc']=='passed'
    assert len(current['pc_detail']['checks'])==87
    assert 'claim' not in json.dumps(current['pc_detail'])
    previous=call('resume',5)
    assert 'pc_detail' not in previous
    call('pc_start',6,claim=PC)
    again=call('pc_login',7,claim=PC)
    assert 'pc_detail' not in again and again['pc']=='login_required'
    assert again['api']=='recorded'


def test_old_client_page_one_cannot_complete_an_active_run(rig):
    call,*_ = rig
    record(call)
    call('pc_start',3,claim=PC)
    data=pc_receipt()
    check=next(c for c in data['checks'] if c['key']=='keyword_matches')
    check.update(actual=[10],expected=[10])
    result=call('pc_finish',4,claim=PC,evidence=data)
    assert result['pc']=='blocked' and result['pc_result']['blocked']==1
    assert result['pc_detail']['rendered'] is None
    assert call('resume',5)['api']=='recorded'
