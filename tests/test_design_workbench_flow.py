import json
from copy import deepcopy
import pytest
from task_server.services import (workbench_design_materials as materials, requirement_version_case_design as flow,
    requirement_command_jobs as jobs, requirement_coverage as coverage, requirement_design as designs)
from test_design_sync_threshold import sample, PRIOR

CFG=dict(project_key='project', app_id='app', mode='development_design', user_id='user',
         work_item_type_key='story', acceptance_field='wiki', title_contains='仅供定时导入的试点')
LINK='https://project.feishu.cn/team/story/detail/123'
def story():
    node=dict(name='测试用例设计',id='design',owners=['me'])
    return dict(id=123, name='Ep one 更多设置',simple_name='team', project_key='project', work_item_type_key='story',
        current_nodes=[node],workflow_infos=dict(workflow_nodes=[node]), fields=[
        dict(field_key='planning_version',field_value=[52]),dict(field_key='wiki',field_value=None),
        dict(field_key='description',field_value_mark_down={'markdown':'切换开关后保存。再次进入显示上次选择。'})])

def test_description_replaces_only_absent_doc(monkeypatch):
    item=story()
    doc=materials.document_material(CFG,item)
    assert doc.clauses==['切换开关后保存。再次进入显示上次选择。']
    rev=materials.approval_revision(item,doc.clauses,CFG)
    latest=deepcopy(item)
    latest['fields'][2]['field_value_mark_down']['markdown']='删除此操作'
    assert not materials.current_inputs_match(CFG,{},item,latest,rev,embedded=True)
    item['fields'][1]['field_value']='https://example.com/wiki/denied'
    def denied(*args,**kwargs): raise ValueError('prd_document_blocked')
    monkeypatch.setattr(materials.feishu_wiki_acceptance,'read_wiki_material',denied)
    with pytest.raises(ValueError,match='blocked'):materials.document_material(CFG,item)

@pytest.mark.parametrize('value',['待填',' ', 'https://example.com','[需求](https://example.com)','暂无'])
def test_no_invented_description(value):
    item=story()
    item['fields'][2]['field_value_mark_down']['markdown']=value
    with pytest.raises(ValueError,match='prd_document'): materials.document_material(CFG,item)

def test_link_is_resolved_without_30_day_list_or_model(monkeypatch):
    item=story()
    monkeypatch.setattr(flow.project,'project_headers',lambda:{'X-USER-KEY':'me'})
    monkeypatch.setattr(jobs,'_story',lambda *args:item)
    assert flow.lookup_design('user',[CFG],LINK+'/?share=1')['matches'][0]['version']=='52'
    assert not flow.lookup_design('user',[CFG],LINK.replace('team','other'))['matches']
    item['current_nodes'][0]['owners']=['another']
    match, = flow.lookup_design('user',[CFG],LINK)['matches']
    assert match['read_only_reason'] == 'design_owner_mismatch'
    assert flow.start('user',[CFG],LINK,'52')['reason'] == 'design_owner_mismatch'
    assert not flow.lookup_design('other',[CFG],LINK)['matches']

def test_below_threshold_requires_explicit_draft_approval():
    draft=sample(20,16)
    gaps=coverage.review_gaps(draft)
    assert not coverage.design_sync_coverage(draft,PRIOR,gaps)['eligible']
    assert coverage.design_sync_coverage(draft,PRIOR,gaps,manual=True)['eligible']
    assert not coverage.design_sync_coverage(draft,PRIOR,gaps+[dict(code='source_unused')],manual=True)['eligible']
    assert not coverage.design_sync_coverage(draft,PRIOR,gaps,manual=True)['met']


def test_names_and_explicit_version_selection(tmp_path,monkeypatch):
    from task_server.services import my_test_versions as versions
    monkeypatch.setattr(designs,'_root',lambda:tmp_path)
    docs = {'123':story(), '124':dict(story(),id=124,name='EPONE设置')}
    docs['123']['fields'][0]['field_value']=[52,54]
    monkeypatch.setattr(flow.project,'project_headers',lambda:{'X-USER-KEY':'me'})
    monkeypatch.setattr(jobs,'_story',lambda cfg,key,*args:docs[key])
    monkeypatch.setattr(flow.project, 'project_post', lambda *args, **kwargs: {'data': list(docs.values())})
    monkeypatch.setattr(versions,'_search',lambda post,base,criterion,fields:
                        docs.values() if criterion['param_key']=='updated_at' else [])
    candidates = flow.lookup_design('user',[CFG],'ＥＰone')['matches']
    assert [(r['story'],r['version']) for r in candidates]==[('123','52'),('123','54'),('124','52')]
    assert not (tmp_path/'requirement-design.sqlite3').exists()
    assert flow.start('user',[CFG],LINK,'54')['reason']=='planning_version_ambiguous'
    assert flow.start('user',[CFG],LINK,'54',version_choices=['52','55'])['reason']=='planning_version_mismatch'
    picked = flow.start('user',[CFG],LINK,'54',version_choices=['52','54'])
    assert picked['design_pin']==['123','54','design',['52','54']]
    assert flow.start('user',[CFG],LINK,'54',version_choices=['52','54'])['id']==picked['id']
    with pytest.raises(ValueError):
        flow.start('user',[CFG],LINK,'52',version_choices=['52','54'])


def test_progress_expires_with_worker_lease(tmp_path,monkeypatch):
    from task_server.services import requirement_design_progress as progress
    monkeypatch.setattr(designs,'_root',lambda:tmp_path)
    req = dict(project='project',app_id='app',intent='design_cases',title='example',status='prepare_cases')
    first = jobs.enqueue('user',dict(req,requirement_id='123'))
    second = jobs.enqueue('user',dict(req,requirement_id='124'))
    assert jobs.read('user',second['id'])['design_progress']['ahead']==1
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=1234 WHERE id=?',(first['id'],))
        db.commit()
    with progress.track(dict(first,owner='user',intent='design_cases'),1234):
        from threading import Thread
        worker=Thread(target=progress.bind_worker(lambda:progress.note('checking',request=True)))
        worker.start()
        worker.join()
        state=jobs.read('user',first['id'])['design_progress']
        assert state['calls']==1 and state['stage']=='checking'
        with pytest.raises(designs.Missing):
            jobs.read('other',first['id'])
        with designs._db() as db:
            db.execute('UPDATE requirement_commands SET due=0 WHERE id=?',(first['id'],))
            db.commit()
        progress.note('writing')
        assert jobs.read('user',first['id'])['design_progress']['stage']=='queued'


@pytest.mark.parametrize('disconnect', [False, True])
@pytest.mark.parametrize('partial,disputed', [(False,False),(True,False),(False,True)])
def test_description_and_below_threshold_approval_end_to_end(tmp_path,monkeypatch,disconnect,partial,disputed):
    monkeypatch.setattr(designs,'_root',lambda:tmp_path)
    item=story()
    events=[]
    monkeypatch.setattr(flow.project,'project_headers',lambda:{'X-USER-KEY':'me'})
    monkeypatch.setattr(jobs,'_story',lambda *args:item)
    monkeypatch.setattr(materials,'discover_figma',lambda *a,**k:materials.FigmaDesign([]))
    draft=sample(20,16)
    if disputed:
        draft['evidence']['embedded_prd_audit']['unsupported_cases']={'C1':['待核对']}
        draft['evidence']['audit_sha256']=coverage.audit_fingerprint(draft)
        monkeypatch.setattr(flow,'_current_owned_draft',lambda *a:True)
    if partial:
        audit=draft['evidence']['embedded_prd_audit']
        audit.update(completed=False,reason='incomplete_source_review',rule_review_completed=True)
        audit['source_review'].update(completed=False,pending=[dict(reason='uncertain')])
        draft['evidence']['audit_sha256']=coverage.audit_fingerprint(draft)
        monkeypatch.setattr(flow,'_current_owned_draft',lambda *a:True)
    def generate(cfg,event,links):
        assert event['acceptance_criteria']==['切换开关后保存。再次进入显示上次选择。']
        assert cfg['acceptance_field']=='description' and not links
        events.append('generate')
        if partial:
            return dict(status='design_failed',reason='prd_audit_incomplete',source_id='source',design_id='run')
        return dict(status='design_completed',source_id='source',design_id='run')
    monkeypatch.setattr(flow.generation,'create_design',generate)
    monkeypatch.setattr(designs,'completed_design',lambda *args: (dict(figma_refs=[],prototypes=[]),dict(result=draft)))
    policy=dict(case_link_fields=['all_cases'],agiletc=dict(create_for_version='52',product_line_id=1,
        biz_id='home',username='qa',version_label='V2.0.8'))
    receipt=flow.start('user',[CFG],LINK,'52')
    key=receipt['id']
    row=dict(id=key,owner='user',story='123',result=json.dumps(receipt))
    held=flow.advance(row,CFG,policy)
    assert held['status']=='prd_design_coverage_pending' and held['design_material_source']=='feishu_description'
    revision=held['design_gap_revision']
    if partial:
        assert held['manual_audit']['pending']==1 and held['manual_audit']['rules']==20
        assert 'design_sync_coverage' not in held and not coverage.audit_complete(draft)
    else:
        assert len(held['uncovered_labels'])==4
        with designs._db() as db:
            db.execute('UPDATE requirement_commands SET due=?,result=? WHERE id=?',
                       (jobs.TERMINAL_DUE,json.dumps({**receipt,**held}),key))
            db.commit()
        old={**receipt,**held}
        old.pop('design_gap_revision')
        old.pop('design_sync_audit')
        with designs._db() as db:
            db.execute('UPDATE requirement_commands SET result=? WHERE id=?',(json.dumps(old),key))
            db.commit()
        assert jobs.read('user',key)['can_check_saved_gaps']
        recheck=jobs.check_saved_gaps('user',key,'run')
        assert flow.advance(dict(row,result=json.dumps(recheck)),CFG,policy)['design_gap_revision']==revision
        assert events==['generate']
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=?,result=? WHERE id=?',
                   (jobs.TERMINAL_DUE,json.dumps({**receipt,**held}),key))
        db.commit()
    with pytest.raises(designs.Missing):
        jobs.confirm_design_gaps('other',key,revision)
    with pytest.raises(ValueError):
        jobs.confirm_design_gaps('user',key,'f'*64)
    queued=jobs.confirm_design_gaps('user',key,revision)
    if disputed:
        assert queued['design_gap_approval']['manual_audit']['disputed']==1
        assert queued['design_sync_coverage']['eligible'] is False
    assert queued['status']=='prd_only_sync_queued' and queued['review_requested'] is False
    assert jobs.confirm_design_gaps('user',key,revision)==queued
    row['result']=json.dumps(queued)
    if partial:
        assert queued['design_gap_approval']['manual_audit']==held['manual_audit']
        draft['cases'][0]['expected']='不同的预期'
        assert flow.advance(row,CFG,policy)['status']=='design_inputs_changed'
        draft['cases'][0]['expected']='仅显示蓝色组'
        with monkeypatch.context() as m:
            m.setattr(flow,'_current_owned_draft',lambda *a:False)
            assert flow.advance(row,CFG,policy)['status']=='design_inputs_changed'
            m.setattr(flow,'_current_owned_draft',lambda *a:True)
            m.setattr(coverage,'confirmed_rule_gaps',lambda *a:[dict(code='confirmed_rule_conflict')])
            assert 'design_gap_revision' not in flow.advance(row,CFG,policy)
        assert events==['generate']
    before=deepcopy(item)
    item['fields'][2]['field_value_mark_down']['markdown']='修改原文'
    assert flow.advance(row,CFG,policy)['status']=='design_inputs_changed'
    item=before
    assert events==['generate']
    monkeypatch.setattr(flow,'resolve_case_set',lambda *args:51)
    url='http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
    def sync(*args):
        if disconnect:
            args[2]['_before_case_save']()
        events.append('sync')
        item['fields'].append(dict(field_key='all_cases',field_value=url))
        if disconnect:
            raise TimeoutError()
        return url
    def finish(cfg,story,name,identifier,fetch,headers):
        fetch()
        events.append(name)
        return 'completed'
    real_writeback = jobs._sync_and_writeback
    monkeypatch.setattr(jobs,'_sync_and_writeback',sync)
    monkeypatch.setattr(jobs,'_finish_node',finish)
    if disconnect:
        monkeypatch.setattr(jobs,'actor_from_trusted_username',lambda name:dict(user_id='user',kind='user'))
        monkeypatch.setattr(designs,'authorized',lambda *a:True)
        monkeypatch.setattr(flow.agiletc,'readback_bound_case',lambda *a:url)
        def tick(now):
            with designs._db() as db:
                db.execute('UPDATE requirement_commands SET due=? WHERE id=?',(now+600,key))
                current = dict(db.execute('SELECT * FROM requirement_commands WHERE id=?',(key,)).fetchone())
            jobs._tick_claimed(dict(current,worker_lease=now+600),now,[dict(CFG,username='qa')],{'project':{'123':policy}})
            with designs._db() as db:
                result, due = db.execute('SELECT result,due FROM requirement_commands WHERE id=?',(key,)).fetchone()
            return json.loads(result), due
        interrupted, due = tick(100)
        assert interrupted['reason']=='TimeoutError' and due != jobs.TERMINAL_DUE
        assert interrupted['design_gap_approval']==queued['design_gap_approval']
        if partial:
            # A first export mismatch must keep the submitted checkpoint. Only
            # a fresh explicit click can resume the same approved design.
            monkeypatch.setattr(flow.agiletc,'readback_bound_case',lambda *a:None)
            stalled,due=tick(due)
            assert due==jobs.TERMINAL_DUE and stalled['status']=='draft_writeback_conflict'
            assert stalled['reason'] == 'case_link_agiletc_mismatch'
            retry=jobs.read('user',key)['resume_design_delivery']
            for changes in [dict(review_requested=True),dict(full_lifecycle=True),
                            dict(delivery_checkpoint=dict(stalled['delivery_checkpoint'],phase='reading'))]:
                assert not jobs._submitted_design_retry(dict(row,id=key,due=due,intent='design_cases'),dict(stalled,**changes))
            with pytest.raises(designs.Missing):
                jobs.confirm_design_gaps('other',key,retry)
            resumed=jobs.confirm_design_gaps('user',key,retry)
            assert resumed['delivery_checkpoint']==interrupted['delivery_checkpoint']
            assert resumed['design_gap_approval']==queued['design_gap_approval']
            with pytest.raises(ValueError):
                jobs.confirm_design_gaps('user',key,retry)
            monkeypatch.setattr(flow.agiletc,'readback_bound_case',lambda *a:url)
            # Feishu omits the empty link on the story but returns it on the design form.
            item['fields'].pop()
            form = dict(field_key='all_cases',field_type_key='link',field_value='')
            item['workflow_infos']['workflow_nodes'][0]['fields'] = [form]
            def put(path, data, **kwargs):
                assert data == {'update_fields':[dict(field_key='all_cases',field_value=url)]}
                assert not form['field_value']
                form['field_value'] = url
            monkeypatch.setattr(jobs.project,'project_put_item',put)
            monkeypatch.setattr(jobs,'_sync_and_writeback',real_writeback)
            due=1000
        done, due = tick(due)
        assert due == jobs.TERMINAL_DUE
    else:
        done=flow.advance(row,CFG,policy)
    assert done['status']=='completed'
    if partial:
        assert not done.get('design_sync_coverage') and done['manual_audit']['pending']==1
        assert not coverage.audit_complete(draft) and not done.get('review_node')
        delivered={**queued,**done}
        assert not jobs.design_delivery_view(delivered).get('delivery_unverified')
        delivered.pop('manual_design_delivery')
        assert jobs.design_delivery_view(delivered)['delivery_unverified']
    else:
        assert done['design_sync_coverage']['met'] is False
    assert events==['generate','sync','测试用例设计']


def test_feishu_trimmed_fractions_and_import_filter_are_independent(monkeypatch):
    from datetime import datetime
    class ServerClock:
        @staticmethod
        def fromisoformat(value):
            assert '.940000+' in value
            return datetime.fromisoformat(value)
    monkeypatch.setattr(flow,'datetime',ServerClock)
    item=story()
    item['current_nodes']=[]
    item['workflow_infos']['workflow_nodes'][0]['actual_finish_time']='2026-12-22T08:33:31.94Z'
    monkeypatch.setattr(flow.project,'project_headers',lambda:{'X-USER-KEY':'me'})
    monkeypatch.setattr(jobs,'_story',lambda *args:item)
    assert flow.lookup_design('user',[CFG],LINK)['matches'][0]['completed'] is True
    assert flow.start('user',[CFG],LINK,'52')['status']=='version_design_already_completed'
    assert not flow._valid_finish_time('2026-02-30T08:33:31.94Z')
    assert not flow._valid_finish_time('2026-12-22T08:33:31.1234567891Z')


def test_design_events_persist_across_retries_and_reject_stale_worker(tmp_path, monkeypatch):
    from task_server.services import requirement_design_progress as progress
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    req = dict(project='project', app_id='app', intent='design_cases', title='example',
               status='prepare_cases', requirement_id='123')
    key = jobs.enqueue('user', req)['id']
    row = dict(id=key, owner='user', intent='design_cases')
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=1234')
    with progress.track(row, 1234):
        progress.note('checking')
        progress.note('checking', request=True)
        with designs._db() as db:
            db.execute('UPDATE requirement_commands SET due=2345')
        with progress.track(row, 2345):
            progress.note('materials')
        progress.note('writing')
    events = jobs.read('user', key)['design_events']
    assert [e['stage'] for e in events] == ['queued', 'reading', 'checking', 'reading', 'materials']
    assert [e['attempt'] for e in events] == [0, 1, 1, 2, 2]
    assert [e['seq'] for e in events] == [1, 2, 3, 4, 5]
    assert events[2]['calls'] == 1
    assert jobs.read('user', key)['design_events'] == events
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=3456')
    with progress.track(row, 3456):
        for _ in range(40):
            progress.note('repairing')
            progress.note('rechecking')
    tail = jobs.read('user', key)['design_events']
    assert len(tail) == 64 and tail[-1]['seq'] == 86


def test_design_events_saved_with_outcome(tmp_path, monkeypatch):
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    for name, data in [('MIDSCENE_REQUIREMENT_COMMAND_POLICY', {'p': {'123': {'enabled': True}}}),
                       ('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', [])]:
        config = tmp_path / name
        config.write_text(json.dumps(data))
        monkeypatch.setenv(name, str(config))
    key = jobs.enqueue('user', dict(project='p', app_id='app', intent='design_cases', title='T',
                                   status='prepare_cases', requirement_id='123'))['id']
    monkeypatch.setattr(jobs, 'advance', lambda *args: dict(status='prd_design_coverage_pending',
        design_gap_revision='x', reason='scope_uncovered', prompt='secret', design=dict(design_id='run'),
        design_sync_coverage=dict(covered=16, total=20, missing=['sensitive'])))
    jobs.tick()
    receipt = jobs.read('user', key)
    assert 'design_progress' not in receipt
    event = receipt['design_events'][-1]
    assert event == dict(attempt=1, seq=3, updated=receipt['updated_at'], stage=receipt['status'], calls=0,
                         reason='scope_uncovered', completed=16, total=20, evidence='run', next_step='review_gaps')


def test_recent_design_tasks_owner_limit_and_revocation(tmp_path, monkeypatch):
    from task_server import requirement_design_http as http
    from types import SimpleNamespace
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    routes = {}
    http.register_routes(lambda path: lambda fn: routes.setdefault(path, fn), lambda path: lambda fn: fn)
    get = routes[http.BASE + '/design-tasks']
    monkeypatch.setattr(http, 'current_actor', lambda: dict(kind='user', user_id='user', username='me'))
    monkeypatch.setattr(designs, 'authorized', lambda *args: True)
    replies = []
    handler = SimpleNamespace(_json=lambda data, status: replies.append((data, status)))
    get(handler, {})
    assert replies.pop() == (dict(ok=True, items=[]), 200)
    req = dict(project='project', app_id='app', intent='design_cases', status='prepare_cases')
    for i in range(21):
        jobs.enqueue('user', dict(req, requirement_id=i, title=str(i)))
    jobs.enqueue('other', dict(req, requirement_id=1, title='private'))
    jobs.enqueue('user', dict(req, requirement_id=1, title='hidden', intent='run_tests'))
    get(handler, {})
    items = replies.pop()[0]['items']
    assert [item['title'] for item in items] == [str(i) for i in range(20, 0, -1)]
    assert set(items[0]) == {'title', 'updated_at', 'id', 'status', 'design_progress'}
    assert items[0]['design_progress']['stage'] == 'queued'
    monkeypatch.setattr(designs, 'authorized', lambda *args: False)
    get(handler, {})
    assert replies.pop()[1] == 403


def test_timeline_write_failure_does_not_requeue_committed_business_action(tmp_path, monkeypatch):
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    key = jobs.enqueue('user', dict(project='p', app_id='app', intent='design_cases', title='T',
                                   status='prepare_cases', requirement_id='123'))['id']
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=1600')
        row = db.execute('SELECT * FROM requirement_commands').fetchone()
        db.execute("""CREATE TRIGGER unavailable_event BEFORE INSERT ON design_events
                      BEGIN SELECT RAISE(ABORT, 'timeline unavailable'); END""")
    monkeypatch.setattr(jobs, 'advance', lambda *args: dict(status='completed'))
    jobs._tick_claimed(dict(row, worker_lease=1600), 1000, [], {'p': {'123': {'enabled': True}}})
    assert jobs.read('user', key)['status'] == 'completed'
    with designs._db() as db:
        assert db.execute('SELECT due FROM requirement_commands').fetchone()[0] == jobs.TERMINAL_DUE


@pytest.mark.parametrize('delivered, lifecycle, expected', [
    (False, None, 'delivery_unverified'),
    (False, 'smoke_pending', 'delivery_unverified'),
    (True, 'smoke_pending', 'smoke_pending'),
    (True, None, 'completed'),
])
def test_recent_design_task_effective_status(tmp_path, monkeypatch, delivered, lifecycle, expected):
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    receipt = jobs.enqueue('user', dict(project='p', app_id='app', intent='design_cases', title='T',
        status='prepare_cases', requirement_id='123', selection=dict(version_case_design=True)))
    key = receipt.pop('id')
    receipt.update(status='completed', design_node='completed')
    if lifecycle:
        receipt['lifecycle_status'] = lifecycle
    if delivered:
        receipt.update(case_count=3, agiletc_url='https://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0',
                       design=dict(status='design_completed', design_id='run', source_id='source'))
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET result=?,due=? WHERE id=?',
                   (json.dumps(receipt), jobs.TERMINAL_DUE, key))
    assert jobs.recent_design_tasks('user')[0]['status'] == expected
    assert jobs.read('user', key)['status'] == 'completed'


def test_manual_draft_ownership_and_new_attempt(tmp_path,monkeypatch):
    monkeypatch.setattr(designs,'_root',lambda:tmp_path)
    target=dict(source_id='s',design_id='r')
    def add(i,owner,state,stamp):
        with designs._db() as db:
            db.execute('INSERT INTO designs(id,source,owner,request,status,created) VALUES(?,?,?,?,?,?)',
                       (i,'s',owner,i,state,stamp))
    add('r','a','completed',1)
    assert flow._current_owned_draft('a',target)
    assert not flow._current_owned_draft('b',target)
    add('other','b','running',2)
    assert flow._current_owned_draft('a',target)
    add('new','a','running',3)
    assert not flow._current_owned_draft('a',target)
    assert not flow._current_owned_draft('a',dict(target,design_id='new'))


@pytest.mark.parametrize('bad',['empty','duplicate','blank','unsealed','wrong_revision'])
def test_manual_incomplete_rejects_unusable_drafts(bad):
    draft=sample(20,16)
    audit=draft['evidence']['embedded_prd_audit']
    audit.update(completed=False,reason='incomplete_source_review')
    if bad=='empty': draft['cases'].clear()
    if bad=='duplicate': draft['cases']*=2
    if bad=='blank': draft['cases'][0]['steps']=[' ']
    if bad=='wrong_revision': audit['skill_revision']='past'
    if bad!='unsealed': draft['evidence']['audit_sha256']=coverage.audit_fingerprint(draft)
    assert flow._manual_audit_summary(draft) is None


def test_search_all_visible_titles_older_pages_and_partial_outage(monkeypatch):
    docs = [dict(story(), id=n, name='ＥＰ one ' + str(n)) for n in range(1, 74)]
    docs[-1]['workflow_infos'] = {}
    docs[-2]['fields'][0]['field_value'] = []
    docs[-3]['current_nodes'][0]['owners'] = ['else']
    docs[0]['name'] = 'epone'
    calls = []
    def post(path, body, **kwargs):
        if '/other/' in path:
            raise flow.project.ProjectUnavailable()
        calls.append(path)
        if path.endswith('/query'):
            return dict(data=[d for d in docs if d['id'] in body['work_item_ids']])
        assert body['search_group']['search_params'][0]['value'] == 10**12
        pos = (body['page_num'] - 1) * 50
        return dict(data=docs[pos:pos+50], pagination={'total':len(docs)})
    monkeypatch.setattr(flow.project,'project_headers',lambda:{'X-USER-KEY':'me'})
    monkeypatch.setattr(flow.project,'project_post',post)
    result = flow.lookup_design('user',[CFG,CFG,dict(CFG,project_key='other')],'epone')
    assert result['partial'] and len(calls) == 4
    rows = {m['story']:m for m in result['matches']}
    assert len(rows) == 73 and result['matches'][0]['story'] == '1'
    assert rows['73']['read_only_reason'] == 'design_node_unverified'
    assert rows['72']['version'] == ''
    assert rows['71']['read_only_reason'] == 'design_owner_mismatch'
    assert not rows['3'].get('read_only_reason')


def test_lookup_reads_actual_release_title_without_personal_list(monkeypatch):
    item=story()
    item['relation_fields_detail']=[dict(field_key='planning_version',detail=[
        dict(project_key='project',work_item_type_key='release',story_id=52)])]
    monkeypatch.setattr(flow.project,'project_headers',lambda:{'X-USER-KEY':'me'})
    monkeypatch.setattr(jobs,'_story',lambda *a:item)
    monkeypatch.setattr(flow.project,'project_post',lambda *a,**kw:dict(data=[
        dict(id=52,project_key='project',work_item_type_key='release',name='快速需求2026-11')]))
    read_only=dict(CFG,mode='qa_build_smoke')
    result=flow.lookup_design('user',[read_only],LINK)['matches'][0]
    assert result['version_label']=='快速需求2026-11'
    assert result['read_only_reason']=='design_scope_unverified'
    assert not flow.lookup_design('user',[read_only,CFG],LINK)['matches'][0].get('read_only_reason')


def test_resume_only_fills_verified_empty_design_fields(monkeypatch):
    item = story()
    url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
    node = item['workflow_infos']['workflow_nodes'][0]
    node['fields'] = [dict(field_key='cases', field_type_key='link', field_value='')]
    item['fields'].append(dict(field_key='other', field_value={'link':url, 'text':'查看全量用例'}))
    writes = []
    def update(path, body, **kwargs):
        writes.append(body['update_fields'])
        node['fields'][0]['field_value'] = url
    monkeypatch.setattr(jobs.project, 'project_put_item', update)
    for _ in range(2):
        assert jobs._sync_and_writeback(CFG, '123', {}, ['cases', 'other'], {}, {},
                                        lambda: item, prior_url=url) == url
    assert writes == [[dict(field_key='cases', field_value=url)]]


@pytest.mark.parametrize('issue', ['missing','duplicate','wrong_type','no_value','different','disagree','other_node','bad_value','misleading_label'])
def test_resume_never_treats_unknown_or_conflicting_fields_as_empty(monkeypatch, issue):
    item = story()
    url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
    nodes = item['workflow_infos']['workflow_nodes']
    field = dict(field_key='cases', field_type_key='link', field_value='')
    nodes[0]['fields'] = [field]
    if issue == 'missing': nodes[0]['fields'] = []
    if issue == 'duplicate': nodes[0]['fields'].append(field)
    if issue == 'wrong_type': field['field_type_key'] = 'text'
    if issue == 'no_value': field.pop('field_value')
    if issue == 'different': field['field_value'] = url.replace('/51/', '/52/')
    if issue == 'bad_value': field['field_value'] = {'text':'hidden'}
    if issue == 'misleading_label':
        field['field_value'] = {'link':url, 'text':url.replace('/51/', '/52/')}
    if issue == 'disagree': item['fields'].append(dict(field, field_value=url))
    if issue == 'other_node': nodes.append(dict(id='other', name='其他', fields=[dict(field,field_value=url)]))
    monkeypatch.setattr(jobs.project,'project_put_item',lambda *a, **kw: pytest.fail('unsafe write'))
    with pytest.raises(ValueError,match='^case_link_'):
        jobs._sync_and_writeback(CFG, '123', {}, ['cases'], {}, {}, lambda: item, prior_url=url)


@pytest.mark.parametrize('option', ['not_configured','unverified','not_assigned','completed'])
def test_design_approval_cannot_request_an_unavailable_review(tmp_path, monkeypatch, option):
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    receipt = jobs.enqueue('user',dict(project='p',app_id='app',intent='design_cases',title='T',
        status='prepare_cases',requirement_id='123',selection=dict(version_case_design=True)))
    revision = 'b'*64
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET result=?,due=?', (json.dumps(dict(receipt,
            status='prd_only_design_ready',review_option=option,prd_sync_confirmation_revision=revision)),jobs.TERMINAL_DUE))
    with pytest.raises(ValueError, match='评审节点'):
        jobs.confirm_prd_sync('user',receipt['id'],revision,finish_review=True)
    saved = jobs.confirm_prd_sync('user',receipt['id'],revision)
    assert not saved['review_requested'] and saved['status']=='prd_only_sync_queued'


@pytest.mark.parametrize('outer,expected', [
    ('lifecycle_pending', 'qa_report_pending'),
    ('lifecycle_blocked', 'lifecycle_blocked'),
    ('command_blocked', 'command_blocked'),
    ('qa_completed', 'qa_completed'),
])
def test_completed_execution_does_not_finish_design_lifecycle(tmp_path, monkeypatch, outer, expected):
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    receipt = jobs.enqueue('user', dict(project='p', app_id='app', intent='design_cases', title='T',
        status='prepare_cases', requirement_id='123', selection=dict(version_case_design=True)))
    key = receipt.pop('id')
    receipt.update(status=outer, full_lifecycle=True, lifecycle_status='completed',
                   lifecycle_execution=dict(status='completed'))
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET result=? WHERE id=?', (json.dumps(receipt), key))
    assert jobs.recent_design_tasks('user')[0]['status'] == expected
    result = jobs.read('user', key)
    assert result['status'] == outer
    assert result['lifecycle_status'] == expected
    with designs._db() as db:
        raw, = db.execute('SELECT result FROM requirement_commands WHERE id=?', (key,)).fetchone()
    assert json.loads(raw)['lifecycle_status'] == 'completed'

def test_title_only_version_design_requires_separate_generation_and_delivery(tmp_path, monkeypatch):
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    item = story()
    item.update(name='ep7波点耗材适配+rfid适配')
    item['fields'].pop()
    monkeypatch.setattr(flow.project, 'project_headers', lambda: {'X-USER-KEY':'me'})
    monkeypatch.setattr(jobs, '_story', lambda *args: item)
    monkeypatch.setattr(materials, 'discover_figma', lambda *a, **k: materials.FigmaDesign([]))
    policy = dict(case_link_fields=['all_cases'], agiletc=dict(create_for_version='52', product_line_id=1,
        biz_id='home', username='qa', version_label='V2.0.8'))
    receipt = flow.start('user', [CFG], LINK, '52')
    key = receipt['id']
    calls = []
    def generate(cfg, event, links):
        assert event['acceptance_criteria'] == ['【飞书需求标题】' + item['name']]
        assert cfg['material_scope'] == 'description_only'
        assert '待确认' in cfg['pilot_focus']
        calls.append(event['revision'])
        return dict(status='design_completed', source_id='source', design_id='run')
    monkeypatch.setattr(flow.generation, 'create_design', generate)
    monkeypatch.setattr(designs, 'completed_design', lambda *args: (dict(figma_refs=[], prototypes=[]),
        dict(result=sample(20,20))))
    def advance(data):
        return flow.advance(dict(id=key, owner='user', story='123', result=json.dumps(data)), CFG, policy)
    held = advance(receipt)
    assert held['status'] == 'awaiting_design_confirmation' and not calls
    assert held['design_material_source'] == 'feishu_title'
    assert held['materials'][0]['source'] == 'title'
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=?,result=? WHERE id=?',
                   (jobs.TERMINAL_DUE, json.dumps({**receipt, **held}), key))
        db.commit()
    accepted = jobs.confirm_prd_only('user',key,held['confirmation_revision'])
    title = item['name']
    item['name'] = 'EP7 新增另一种耗材'
    assert advance(accepted)['status'] == 'design_inputs_changed' and not calls
    item['name'] = title
    item['fields'].append(story()['fields'][2])
    assert advance(accepted)['status'] == 'design_inputs_changed' and not calls
    item['fields'].pop()
    draft = advance(accepted)
    assert draft['status'] == 'prd_only_design_ready' and len(calls) == 1
    assert draft['design_material_source'] == 'feishu_title' and not draft.get('agiletc_url')
    assert draft['prd_sync_confirmation_revision'] != held['confirmation_revision']


@pytest.mark.parametrize('text', ['', '待填', '暂无', '未命名需求','https://example.com', '123', '---'])
def test_empty_or_placeholder_title_does_not_unlock_design(text):
    item = story()
    item['fields'].pop()
    item['name'] = text
    with pytest.raises(ValueError, match='prd_document_required'):
        materials.document_material(dict(CFG,_allow_title_draft=True),item)


def test_title_fallback_never_replaces_protected_document_or_other_story(monkeypatch):
    cfg = dict(CFG,_allow_title_draft=True)
    item = story()
    assert materials.document_material(cfg,item).clauses == ['切换开关后保存。再次进入显示上次选择。']
    item['fields'].pop()
    with pytest.raises(ValueError, match='prd_document_required'):
        materials.document_material(CFG,item)
    with pytest.raises(ValueError, match='item_scope_mismatch'):
        materials.document_material(cfg,dict(item,project_key='other'))
    assert materials.document_material(cfg,item).clauses == ['【飞书需求标题】Ep one 更多设置']
    item['fields'][1]['field_value'] = 'https://example.com/wiki/denied'
    def denied(*args,**kwargs): raise ValueError('prd_document_blocked')
    monkeypatch.setattr(materials.feishu_wiki_acceptance,'read_wiki_material',denied)
    with pytest.raises(ValueError, match='prd_document_blocked'):
        materials.document_material(cfg,item)


@pytest.fixture
def waiting_assigned_prd(tmp_path, monkeypatch):
    docs = materials.feishu_wiki_acceptance
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_HOST', 'team.feishu.cn')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_IDENTITY', 'user')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS', '')
    item = story()
    item['fields'].pop()
    item['fields'][1]['field_value'] = 'https://team.feishu.cn/docx/TaskPrd'
    monkeypatch.setattr(flow.project, 'project_headers', lambda: {'X-USER-KEY': 'me'})
    monkeypatch.setattr(jobs, '_story', lambda *args: item)
    monkeypatch.setattr(materials, 'discover_figma', lambda *a, **kw: materials.FigmaDesign([]))
    policy = dict(case_link_fields=['all_cases'], planning_version_id='52',
                  agiletc=dict(create_for_version='52', product_line_id=1,
                               biz_id='home', username='qa', version_label='V2.0.8'))
    receipt = flow.start('user', [CFG], LINK, '52')
    receipt.update(status='awaiting_materials', manual_design_approval=True,
                   materials=[dict(source='prd', status='blocked', reason='prd_document_out_of_scope')])
    calls = []
    def read(link, **kw):
        docs.wiki_reference(link)
        calls.append('read')
        return docs.DocumentMaterial(['不区分颜色时不生成擦料塔。'])
    def generate(cfg, event, links):
        assert event['acceptance_criteria'] == ['不区分颜色时不生成擦料塔。']
        calls.append('generate')
        return dict(status='design_completed', source_id='source', design_id='run')
    monkeypatch.setattr(docs, 'read_wiki_material', read)
    monkeypatch.setattr(flow.generation, 'create_design', generate)
    monkeypatch.setattr(designs, 'completed_design', lambda *args: (dict(figma_refs=[], prototypes=[]),
        dict(result=sample(20,20))))
    def advance(data):
        return flow.advance(dict(id=receipt['id'], owner='user', story='123', result=json.dumps(data)), CFG, policy)
    return item, receipt, advance, calls


def test_manual_waiting_prd_recovers_on_original_command_and_requires_both_confirmations(waiting_assigned_prd):
    item, receipt, advance, calls = waiting_assigned_prd
    held = advance(receipt)
    assert held['status'] == 'awaiting_design_confirmation' and calls == ['read']
    assert held['materials'][0] == dict(source='prd', status='verified')
    assert 'TaskPrd' not in json.dumps(held)
    with pytest.raises(ValueError, match='out_of_scope'):
        materials.feishu_wiki_acceptance.wiki_reference(item['fields'][1]['field_value'])
    with designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=?,result=? WHERE id=?',
                   (jobs.TERMINAL_DUE, json.dumps({**receipt, **held}), receipt['id']))
    accepted = jobs.confirm_prd_only('user', receipt['id'], held['confirmation_revision'])
    draft = advance(accepted)
    assert draft['status'] == 'prd_only_design_ready' and calls.count('generate') == 1
    assert draft['prd_sync_confirmation_revision'] != held['confirmation_revision']
    assert not draft.get('agiletc_url')


@pytest.mark.parametrize('change', ['owner', 'inactive', 'tenant', 'duplicate', 'version', 'field', 'node', 'title'])
def test_manual_waiting_prd_does_not_follow_scope_changes(waiting_assigned_prd, change):
    item, receipt, advance, calls = waiting_assigned_prd
    held = advance(receipt)
    assert held['status'] == 'awaiting_design_confirmation'
    calls.clear()
    if change == 'owner':
        item['current_nodes'][0]['owners'] = ['someone']
    elif change == 'inactive':
        item['current_nodes'] = []
    elif change == 'tenant':
        item['fields'][1]['field_value'] = 'https://foreign.feishu.cn/docx/TaskPrd'
    elif change == 'duplicate':
        item['fields'].append(deepcopy(item['fields'][1]))
    elif change == 'version':
        item['fields'][0]['field_value'] = [53]
    elif change == 'field':
        item['fields'][1]['field_value'] = 'https://team.feishu.cn/docx/Other'
    elif change == 'node':
        item['current_nodes'][0]['id'] = 'other'
    else:
        item['name'] = 'other title'
    result = advance(dict(receipt, **held, prd_only_revision=held['confirmation_revision']))
    assert result['status'] in {'design_inputs_changed', 'version_design_scope_changed'}
    assert not calls


def test_manual_prd_with_verified_design_still_waits_on_recovery(waiting_assigned_prd, monkeypatch):
    item, receipt, advance, calls = waiting_assigned_prd
    monkeypatch.setattr(materials, 'discover_figma', lambda *a, **kw: materials.FigmaDesign(['frame']))
    held = advance(receipt)
    assert held['status'] == 'awaiting_design_confirmation'
    assert [r['status'] for r in held['materials']] == ['verified', 'verified']
    assert calls == ['read']
    assert advance(dict(receipt, **held))['status'] == held['status']
    assert calls == ['read', 'read']


def test_manual_prd_revision_and_scope_reset_on_failure(waiting_assigned_prd, monkeypatch):
    item, receipt, advance, calls = waiting_assigned_prd
    docs = materials.feishu_wiki_acceptance
    held = advance(receipt)
    approved = dict(receipt, **held, prd_only_revision=held['confirmation_revision'])
    monkeypatch.setattr(docs, 'read_wiki_material', lambda *a, **kw: docs.DocumentMaterial(['修改后']))
    assert advance(approved)['status'] == 'design_inputs_changed'
    def unavailable(*a, **kw):
        raise ValueError('prd_document_unavailable')
    monkeypatch.setattr(docs, 'read_wiki_material', unavailable)
    assert advance(approved)['status'] == 'awaiting_materials'
    with pytest.raises(ValueError, match='out_of_scope'):
        docs.wiki_reference(item['fields'][1]['field_value'])
    assert calls == ['read']
