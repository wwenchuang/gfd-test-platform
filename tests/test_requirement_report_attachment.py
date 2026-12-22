"""No live Feishu calls. The mock rejects all APIs except the exact three allowed reads/write."""
from copy import deepcopy
from types import SimpleNamespace
import hashlib
import json
import pytest

from task_server.services import requirement_report_attachment as report


S = '7205270225'
VERSION = '7179546040'
PDF = b'%PDF-1.4\nfixture\n%%EOF\n'
HEADERS = {'X-USER-KEY':'owner', 'X-PLUGIN-TOKEN':'token'}
UID = '7ac51ca6-2a7b-4123-9970-ca73c58b444f'
NAME = '圣诞活动方案-测试报告.pdf'
ATT = dict(name=NAME, type='application/pdf', uid=UID, size='480KB',url='https://untrusted.invalid/private')
KEY = '67a45d4c1b9ba3fa23a3ca0a'


@pytest.fixture
def f(monkeypatch, tmp_path):
    monkeypatch.setenv('FEISHU_PROJECT_USER_KEY', 'owner')
    monkeypatch.setattr(report.designs, '_root', lambda: tmp_path)
    monkeypatch.setattr(report.time, 'sleep', lambda _:None)
    monkeypatch.setitem(report.REPORTS,S,('圣诞活动方案',NAME,hashlib.sha256(PDF).hexdigest()))
    cfg = dict(project_key=KEY,app_id='com.kfb.model',work_item_type_key='story',expected_title='圣诞活动方案')
    inner = dict(field_key='field_9799e2',field_type_key='multi_file',field_value=[])
    outer = dict(inner,field_name='测试报告report',field_value=[])
    node = dict(id='state_51',name='qa测试环境验证',owners=['owner'],fields=[inner],
                actual_finish_time='2026-12-16T00:00:00Z')
    row = dict(id=int(S),name='圣诞活动方案',project_key=KEY,simple_name='y99fwz',work_item_type_key='story',
               fields=[outer,dict(field_key='planning_version',field_value=[int(VERSION)])],
               workflow_infos=dict(workflow_nodes=[node]),current_nodes=[])
    c = SimpleNamespace(cfg=cfg,row=row,inner=inner,outer=outer,node=node,uploads=[],downloads=[],queries=[],
                        save=True,download=PDF,error=None,root=tmp_path,code=0)
    def read(path, body, *,headers):
        assert headers == HEADERS
        assert path == '/open_api/'+KEY+'/work_item/story/query'
        assert body['fields'] == [] and body['work_item_ids']==[int(S)] and body['expand']['need_workflow']
        c.queries.append(path)
        return dict(data=[deepcopy(row)])

    def saved():
        inner['field_value']=[deepcopy(ATT)]
        outer['field_value']=[deepcopy(ATT)]

    class Conn:
        def __init__(self, host,timeout):
            assert host=='project.feishu.cn'
            self.status=200
            self.headers={}
        def request(self,method,path,body,headers):
            assert method=='POST' and headers['X-USER-KEY']=='owner' and headers['X-PLUGIN-TOKEN']=='token'
            prefix='/open_api/'+KEY+'/work_item/story/'+S+'/file/'
            if path==prefix+'upload':
                assert headers['Content-Type'].startswith('multipart/form-data; boundary=')
                assert b'name="field_key"\r\n\r\nfield_9799e2\r\n' in body
                assert ('name="file"; filename="'+NAME+'"').encode() in body
                assert b'Content-Type: application/pdf\r\n\r\n'+PDF in body
                c.uploads.append(path)
                if c.save:
                    saved()
                if c.error:
                    raise c.error
                self.data=json.dumps(dict(err_code=c.code,err_msg='private')).encode()
                self.status=getattr(c,'status',200)
            else:
                assert path==prefix+'download' and json.loads(body)=={'uuid':UID}
                c.downloads.append(path)
                self.data=c.download
        def getresponse(self):
            return self
        def read(self,count):
            return self.data[:count]
        def close(self):
            pass

    monkeypatch.setattr(report.project,'project_post', read)
    monkeypatch.setattr(report.http.client,'HTTPSConnection',Conn)
    monkeypatch.setattr(report.project,'project_put_item',lambda *a,**kw:pytest.fail('unexpected item update'))
    monkeypatch.setattr(report.project,'project_put_node',lambda *a,**kw:pytest.fail('unexpected node update'))
    c.existing=saved
    c.inspect=lambda pdf=PDF:report.inspect_attachment(cfg,S,VERSION,HEADERS,pdf)
    c.confirm=lambda digest,verify=lambda:True:report.correct_attachment(cfg,S,VERSION,HEADERS,digest,PDF,verify)
    return c


def test_inspection_does_not_write_and_single_upload_is_verified(f):
    plan=f.inspect()
    assert plan['status']=='ready' and not plan['already_uploaded'] and plan['filename']==NAME
    assert not list(f.root.iterdir()) and not f.uploads and not f.downloads
    assert 'private' not in str(plan)
    result=f.confirm(plan['fields_digest'])
    assert result['status']=='corrected' and result['changed'] and result['uid']==UID
    assert len(f.uploads)==1 and f.downloads and len(f.queries)>=3
    plan=f.inspect()
    assert plan['already_uploaded']
    assert f.confirm(plan['fields_digest'])['changed'] is False and len(f.uploads)==1


@pytest.mark.parametrize('change',[
    lambda f:f.cfg.update(expected_title='机器装扮模块'),lambda f:f.row.update(name='机器装扮模块'),
    lambda f:f.cfg.update(app_id='other'),lambda f:f.row.update(simple_name='other'),
    lambda f:f.row.update(project_key='other'),lambda f:f.row.update(id=1),
    lambda f:f.cfg.update(case_link_fields=['field_9799e2']),lambda f:f.cfg.update(prd_field='field_9799e2'),
    lambda f:f.node.update(id='state_40'),lambda f:f.node.update(owners=['other']),
    lambda f:f.node.update(actual_finish_time=''),lambda f:f.node.update(actual_finish_time='yesterday'),
    lambda f:f.node.update(name='测试冒烟'),lambda f:f.row.update(current_nodes=[dict(id='state_51')]),
    lambda f:f.row['workflow_infos']['workflow_nodes'].append(dict(f.node,id='other')),
    lambda f:f.row['fields'][1].update(field_value=[int(VERSION),77]),
    lambda f:f.row['fields'][1].update(field_value=[77]),
    lambda f:f.row['fields'].append(f.outer),lambda f:f.node['fields'].append(f.inner),
    lambda f:f.inner.update(field_name='测试用例'),lambda f:f.inner.update(field_type_key='link'),
    lambda f:f.outer.update(field_name='测试报告'),lambda f:f.outer.update(field_type_key='link'),
    lambda f:f.inner.update(field_value=None),lambda f:f.outer.update(field_value=''),
    lambda f:f.inner.update(field_value=[ATT]),lambda f:f.outer.update(field_value=[ATT]),
])
def test_confirm_drift_prevents_upload(f,change):
    digest=f.inspect()['fields_digest']
    change(f)
    assert f.confirm(digest)['status']=='blocked' and not f.uploads


def test_rejected_files_scopes_and_actor(f,monkeypatch):
    for wrong in [PDF+b'x', None, b'',bytearray(PDF)]:
        assert f.inspect(wrong)['status']=='blocked'
    for s,v in [('7170255146',VERSION),('7201619427',VERSION),(S,'81')]:
        assert report.inspect_attachment(f.cfg,s,v,HEADERS,PDF)['status']=='blocked'
    monkeypatch.setenv('FEISHU_PROJECT_USER_KEY','another')
    assert f.inspect()['status']=='blocked' and not f.uploads and not f.queries


@pytest.mark.parametrize('kind',['digest','verify','verify_changed','drift','owner'])
def test_approval_and_current_state_checked_together(f,kind):
    plan=f.inspect()
    digest=plan['fields_digest']
    if kind=='digest':
        digest='0'*64
    if kind=='drift':
        f.node['actual_finish_time']='2026-12-15T01:02:03Z'
    def verify():
        if kind=='verify':
            return False
        if kind=='verify_changed':
            raise ValueError('private')
        if kind=='owner':
            f.node['owners']=['other']
    result=f.confirm(digest,verify)
    assert result['status']=='blocked' and not f.uploads and 'private' not in str(result)


@pytest.mark.parametrize('kind',['name','uid','size','two','hash','malformed'])
def test_conflicting_attachment_never_replaced(f,kind):
    f.existing()
    if kind=='name':
        for field in [f.outer,f.inner]:
            field['field_value'][0]['name']='other.pdf'
    if kind=='uid':
        f.outer['field_value'][0]['uid']='other'
    if kind=='size':
        f.download=PDF+b'x'
    if kind=='two':
        for field in [f.outer,f.inner]:
            field['field_value'].append(ATT)
    if kind=='hash':
        f.download=PDF.replace(b'fixture',b'invalid')
    if kind=='malformed':
        f.inner['field_value']=['private']
    result=f.inspect()
    assert result['status']=='blocked' and not f.uploads and 'private' not in str(result)


@pytest.mark.parametrize('kind',['timeout','business','http','lost','hash','badcode'])
def test_inconclusive_write_never_automatically_repeats(f,kind):
    digest=f.inspect()['fields_digest']
    if kind!='hash':
        f.save=False
    if kind=='timeout':
        f.error=TimeoutError('private')
    if kind=='business':
        f.code=10301
    if kind=='badcode':
        f.code=False
    if kind=='http':
        f.status=401
        f.code=10301
    if kind=='hash':
        f.download=b'wrong'
    result=f.confirm(digest)
    assert result['status']=='blocked' and 'private' not in str(result)
    if kind in ('business','http'):
        assert '10301' in result['reason']
    assert f.confirm(digest)['status']=='blocked' and len(f.uploads)==1


def test_decoration_keeps_real_space_in_raw_name_only(f, monkeypatch):
    story = '7170255146'
    title, name, _ = report.REPORTS[story]
    monkeypatch.setitem(report.REPORTS, story, (title, name, hashlib.sha256(PDF).hexdigest()))
    monkeypatch.setattr(report.jobs, '_story', lambda *args:f.row)
    f.cfg.update(expected_title=title+' ')
    f.row.update(name=title+' ', id=int(story))
    def plan():
        return report.inspect_attachment(f.cfg, story, VERSION, HEADERS, PDF)
    original = plan()
    assert original['status']=='ready' and original['filename']==title+'-测试报告.pdf'
    f.row.update(name=title)
    assert plan()['status']=='blocked'
    f.cfg.update(expected_title=title)
    assert original['fields_digest'] != plan()['fields_digest']
    f.cfg.update(expected_title=title+'  ')
    f.row.update(name=title+'  ')
    assert plan()['status']=='blocked'


@pytest.mark.parametrize('uid', ['x'*151+'=', 'Y'*150+'=='])
def test_real_padded_uid_never_becomes_a_path(f, uid):
    field = dict(f.outer, field_value=[dict(ATT,uid=uid)])
    assert report._field_uid([field], NAME, nested=False) == uid


@pytest.mark.parametrize('uid', ['a===', 'a=a', 'a/../b', 'a\n', 'u'*257])
def test_reject_invalid_attachment_uid(f, uid):
    with pytest.raises(report._Blocked):
        report._field_uid([dict(f.outer, field_value=[dict(ATT,uid=uid)])],NAME,nested=False)
