import copy
import pytest
from task_server.services import requirement_design_revision as revision


def inputs():
    source = dict(clauses=[dict(id='P1', text='筛选后，按颜色分组')], title='筛选', prototypes=[])
    plan = dict(rules=[dict(id='P1-1', source='P1', text='筛选后，按颜色分组')], references=[],
                source_review=dict(links={'P1.1':['P1-1']}, added=[], decisions={}))
    return source, plan


def test_inventory_never_trusts_supplied_verdict():
    source, plan = inputs()
    review = revision.source_review(source, plan, {'P1'})
    assert review['checked'] == 1 and review['completed'] and not review['pending']
    assert 'completed' not in plan['source_review']


@pytest.mark.parametrize('key', ['missing','other','invented','dupe','no_reason','blank','missing_rule','added','orphan'])
def test_refuse_incomplete_or_unbound_rule_index(key):
    source, plan = inputs()
    review = plan['source_review']
    if key == 'missing': review['links'] = {}
    if key == 'other': review['links']['P1.1'] = ['P2-1']
    if key == 'invented': review['links']['P1.2'] = ['P1-1']
    if key == 'dupe': plan['rules'].append(copy.deepcopy(plan['rules'][0]))
    if key == 'no_reason': review['links']['P1.1'] = 'context'
    if key == 'blank': plan['rules'][0]['text'] = ' '
    if key == 'missing_rule': plan['rules'] = []
    if key == 'added': review['added'].append('P2-1')
    if key == 'orphan': plan['rules'][0]['source'] = 'P2'
    with pytest.raises(ValueError):
        revision.source_review(source, plan, {'P1'})


def test_context_needs_verbatim_text_and_a_reason():
    source, plan = inputs()
    source['clauses'].append(dict(id='P2', text='背景说明，仅供参考'))
    plan['source_review']['links']['P2.1'] = 'context'
    plan['source_review']['decisions']['P2.1'] = dict(excerpt='背景说明，仅供参考', sources=['P2'], reason='仅作背景')
    plan['rules'].append(dict(id='P2-1', source='P2', text='背景'))
    revision.source_review(source, plan, {'P1','P2'})
    plan['source_review']['decisions']['P2.1']['excerpt'] = '别的句子'
    with pytest.raises(ValueError):
        revision.source_review(source, plan, {'P1','P2'})


def _stage(tmp_path, monkeypatch):
    import hashlib
    import json
    from task_server.services import requirement_command_jobs as jobs
    from task_server.services import requirement_design as d
    monkeypatch.setattr(d, '_root', lambda: tmp_path)
    owner, parent, current = 'owner', '1'*32, '2'*32
    command = 'a'*64
    sid = 'b'*64
    req = hashlib.sha256(('material-refresh/batch/'+sid).encode()).hexdigest()[:32]
    source, prop = inputs()
    source.update(requirement_ref={'requirement_id':'123'}, id=sid, material_scope='refreshed')
    prior = dict(points=[], cases=[], questions=[], coverage=dict(requirements=[dict(
        source='P1',audit_rule='P1-1')]), evidence=dict(input_sha256='digest', source_manifest={'P1':{}},
        embedded_prd_audit=dict(rule_count=1)))
    digest = prior['evidence']['audit_sha256'] = revision.coverage.audit_fingerprint(prior)
    prop.update(parent=parent, parent_digest=digest, version='456', command=command)
    folder = tmp_path/'design-revisions'
    folder.mkdir()
    path = folder/(command+'.json')
    path.write_text(json.dumps(prop))
    receipt = dict(material_refresh=dict(repair_draft=True,id='batch'),design_only_recovery=True,
                   selection=dict(planning_version_id='456'))
    with d._db() as db:
        jobs._schema(db)
        db.execute('INSERT INTO sources VALUES(?,?,?,1)',(owner, 'old',json.dumps(source)))
        db.execute("INSERT INTO designs VALUES(?,?,?,'prev','completed',1,2,?,NULL)",
                   (parent, owner, 'old', json.dumps(prior)))
        db.execute("INSERT INTO designs VALUES(?,?,?,?,'running',3,NULL,NULL,NULL)",(current,owner,sid,req))
        db.execute("INSERT INTO requirement_commands VALUES(?,?,'config','123','design_cases',?,0)",
                   (command,owner,json.dumps(receipt)))
    return owner, source, current, path, prop


def test_load_active_owned_repair_only(tmp_path, monkeypatch):
    owner, source, current, path, prop = _stage(tmp_path, monkeypatch)
    assert revision._load(owner, source, current)['parent'] == prop['parent']
    assert revision._load('another', source, current) is None
    assert revision._load(owner, dict(source, id='different'), current) is None
    assert revision._load(owner, source, 'else') is None
    assert revision._load(owner, dict(source, material_scope='prd_only'), current) is None
    with revision.designs._db() as db:
        db.execute("UPDATE designs SET request='other' WHERE status='running'")
    assert revision._load(owner, source, current) is None


@pytest.mark.parametrize('key',['version','parent_digest','references','parent','command','rules'])
def test_broken_or_foreign_parent_cannot_supply_draft(tmp_path, monkeypatch, key):
    import json
    owner, source, current, path, prop = _stage(tmp_path, monkeypatch)
    prop[key] = [] if key in ('rules',) else 'wrong'
    path.write_text(json.dumps(prop))
    with pytest.raises(ValueError):
        revision._load(owner, source, current)


@pytest.mark.parametrize('changed',['hash','manifest','neither'])
def test_only_same_input_uses_compiler(tmp_path, monkeypatch, changed):
    owner, source, current, path, prop = _stage(tmp_path, monkeypatch)
    monkeypatch.setattr(revision.model, '_input', lambda *args: ([], {} if changed=='manifest' else {'P1':{}},
                                                                 'other' if changed=='hash' else 'digest'))
    monkeypatch.setattr(revision.model, 'generate', lambda *args:'full')
    monkeypatch.setattr(revision, 'compile_review', lambda *args:'targeted')
    assert revision.generate(owner,source,current,tmp_path) == ('targeted' if changed=='neither' else 'full')


@pytest.mark.parametrize('failure', ['none', 'rejected', 'unavailable'])
def test_current_audit_controls_delivery_and_input_is_recompiled(monkeypatch, failure):
    import json
    from task_server.services import feishu_prd_first as ff
    source, plan = inputs()
    source.update(app='example',version='2',id='a'*64)
    case=dict(id='C1', title='选择红色', precondition='有红色和蓝色数据',steps=['筛选红色'],
              expected='出现红色分组',point_ids=['T1'])
    plan.update(parent='a'*32, parent_digest='0'*64,
                draft=dict(cases=[case],points=[dict(id='T1',title=case['title'],expected=case['expected'],
                                                    refs=['P1'])],questions=[]))
    manifest={'P1':dict(kind='clause',sha256='b'*64)}
    content=[dict(type='text',text=json.dumps(source))]
    seen=[]
    def audit(engine, blocks, *, system_prompt):
        seen.append(blocks)
        if failure=='unavailable':
            raise TimeoutError()
        return dict(coverage={'P1-1':['C1']},unsupported={'C1':['不存在该状态']} if failure=='rejected' else {}),{},'live-test'
    def no_mutation(*args,**kw):
        raise RuntimeError()
    monkeypatch.setattr(revision.model,'_call',audit)
    monkeypatch.setattr(revision.model,'_repair_embedded_prd',no_mutation)
    result=revision.compile_review(source,plan,content,manifest,'0'*64)
    assert len(seen)==1 and seen[0][0]==content[0]
    assert result['evidence']['revision']['parent']==plan['parent']
    eligible=revision.coverage.audit_complete(result) and not any(
        g['code'] in ff.QUALITY_GAPS for g in revision.coverage.review_gaps(result))
    assert eligible == (failure=='none')


def _frame_fixture():
    source,plan = inputs()
    source.update(title='筛选',prototypes=[dict(id='V1',file='prototype-1.png',caption='筛选页',sha256='new')])
    frame=dict(id='T2',refs=['V1'],title='过期图示',expected='旧图文字')
    plan.update(draft=dict(points=[dict(id='T1',refs=['P1']),frame],cases=[
        dict(id='C1',point_ids=['T1'],title='分组'),dict(id='C2',point_ids=['T2'],title='旧图')],questions=[]))
    plan['rules'].append(dict(id='V1-1',source='V1',text='旧图文字'))
    content=[dict(type='text',text=revision.model._json(source)), dict(type='text',text='{"id":"V1","caption":"筛选页"}'),
             dict(type='image_url',image_url=dict(url='fresh-pixels'))]
    return source,plan,content


def test_changed_image_gets_fresh_inventory_and_cases(monkeypatch):
    source,plan,content=_frame_fixture()
    calls=[]
    def call(engine,blocks,*,system_prompt):
        calls.append(blocks)
        assert content[-1] in blocks and '旧图' not in str(blocks)
        if len(calls)==1:
            return dict(sources=[dict(id='V1',kind='ui',rules=['显示颜色列表'])]),{},'new1'
        return dict(checks=[dict(rule_ids=['V1-1'],replaces=[],title='颜色列表',
                  precondition='已经登录',steps=['打开筛选页'],expected='显示颜色列表',evidence='截图')],questions=[]),{},'new2'
    monkeypatch.setattr(revision.model,'_call',call)
    fresh=revision.refresh_frames(plan,content,{'V1':dict(kind='prototype')})
    assert len(calls)==2
    assert '旧图' not in str(fresh) and '旧图' in str(plan)
    assert fresh['draft']['cases'][0]==plan['draft']['cases'][0]
    assert fresh['rules'][0]==plan['rules'][0] and fresh['rules'][1]['text']=='显示颜色列表'
    assert fresh['draft']['cases'][1]['expected']=='显示颜色列表'


@pytest.mark.parametrize('mixed',['points','api','question'])
def test_never_silently_drop_compound_scenarios(mixed):
    source,plan,content=_frame_fixture()
    if mixed=='points':plan['draft']['points'][-1]['refs'].append('P1')
    if mixed=='api':plan['draft']['cases'][-1]['api_scenarios']=[{}]
    if mixed=='question':plan['source_review']['added'].append('V1-1')
    assert revision.refresh_frames(plan,content,{'V1':dict(kind='prototype')}) is None


def test_refresh_does_not_mix_replaced_frames_with_changed_text_or_prd_images():
    source,plan,content=_frame_fixture()
    previous=copy.deepcopy(source)
    previous['prototypes'][0]['sha256']='old'
    assert revision._changed_frames(previous,source)=={'V1'}
    assert not revision._changed_frames(source,source)
    assert not revision._changed_frames(previous,dict(source,confirmed_source_ids=['P1']))
    different=copy.deepcopy(source)
    different['prototypes'][0]['caption']='different'
    assert not revision._changed_frames(previous,different)
    previous['prototypes'][0]['kind']=source['prototypes'][0]['kind']='prd_image'
    assert not revision._changed_frames(previous,source)
