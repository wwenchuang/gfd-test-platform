from hashlib import sha256

import pytest
from task_server.services import workbench_design_materials as wm
from task_server.services import feishu_wiki_acceptance as fw

LINK = 'https://www.figma.com/design/Desk/Test?node-id=1-3'
CFG = dict(figma_field='design', figma_files=['Shared'])
ITEM = dict(id=13, name='desktop', fields=[
    dict(field_key='wiki', field_value='https://example.feishu.cn/wiki/doc'),
    dict(field_key='planning_version', field_value=[25]),
    dict(field_key='design', field_value=LINK)])
PIN = dict(planning_version_id='25', figma_link_sha256=sha256(LINK.encode()).hexdigest())


def test_large_material_is_explicit_and_combined(monkeypatch):
    calls = []
    def read(link, **kw):
        calls.append(kw)
        return fw.DocumentMaterial(['x'],tuple(fw.DocumentImage('image', b'x') for _ in range(34)))
    monkeypatch.setattr(fw, 'read_wiki_material', read)
    for policy in ({}, {'large_prd':1}):
        with pytest.raises(ValueError, match='size_limit'):
            wm.document_material(CFG, ITEM, policy)
    assert calls == [{}, {}]
    assert len(wm.document_material(CFG, ITEM, {'large_prd':True}).images) == 34
    assert calls[-1] == {'large_prd':True}
    with pytest.raises(ValueError, match='size_limit'):
        wm.document_material(CFG, ITEM, {'large_prd':True,'additional_prd_links':['https://example.feishu.cn/wiki/next']})
    monkeypatch.setattr(fw, 'MAX_PRD_IMAGE_BYTES', 33)
    with pytest.raises(ValueError, match='size_limit'):
        wm.document_material(CFG, ITEM, {'large_prd':True})


def test_registered_link_scoped_to_form_and_planning(monkeypatch):
    calls = []
    def load(path,query):
        calls.append((path,query))
        return {'document':{'id':'1:3','type':'FRAME','name':'home'},'version':'v1'}
    monkeypatch.setattr(wm.knowledge_service,'figma_api_json',load)
    for invalid in (dict(PIN,planning_version_id='21'),dict(PIN,figma_link_sha256='a'*64),dict(PIN,figma_link_sha256=None)):
        assert wm.discover_figma(CFG,ITEM,[],invalid).reason == 'figma_binding_changed'
    assert not calls
    assert wm.discover_figma(CFG,ITEM,[],PIN,accept_linked_group=True,include_prd_links=True).links == [LINK]
    assert calls == [('/files/Desk',{'ids':'1:3'})]
    assert CFG['figma_files'] == ['Shared']


def test_pinned_file_unreadable_never_searches_other_files(monkeypatch):
    calls=[]
    def missing(path,query):
        calls.append((path,query))
        raise ValueError('HTTP 404')
    monkeypatch.setattr(wm.knowledge_service,'figma_api_json',missing)
    assert wm.discover_figma(CFG,ITEM,[],PIN,accept_linked_group=True,include_prd_links=True).reason == 'figma_search_unavailable'
    assert calls == [('/files/Desk',{'ids':'1:3'})]


@pytest.mark.parametrize('error,reason', [
    ('HTTP Error 404: Not Found','figma_file_inaccessible'),
    ('HTTP Error 403: Forbidden','figma_file_inaccessible'),
    ('HTTP Error 429: Too Many Requests','figma_search_unavailable'),
    ('timeout', 'figma_search_unavailable')])
def test_preflight_detects_permission_without_download(monkeypatch, error, reason):
    def fail(path, payload):
        assert path == '/files/Desk/nodes'
        assert payload == {'ids':'1:3','depth':1}
        raise ValueError(error)
    monkeypatch.setattr(wm.knowledge_service, 'figma_api_json', fail)
    assert wm.check_linked_design(CFG, ITEM, PIN) == reason


def test_preflight_requires_the_exact_visible_node(monkeypatch):
    def show(path,payload):
        return {'nodes':{'1:3':{'document':doc}}}
    monkeypatch.setattr(wm.knowledge_service, 'figma_api_json', show)
    assert wm.check_linked_design(CFG, ITEM, dict(PIN,planning_version_id='11')) == 'figma_binding_changed'
    doc = {'id':'4:2','type':'FRAME'}
    assert wm.check_linked_design(CFG, ITEM, PIN) == 'figma_frame_unavailable'
    doc.update(id='1:3',visible=False)
    assert wm.check_linked_design(CFG, ITEM, PIN) == 'figma_frame_unavailable'
    doc['visible']=True
    assert wm.check_linked_design(CFG, ITEM, PIN) == ''


def test_pinned_canvas_keeps_exact_selection_and_version(monkeypatch):
    doc = {'id':'1:3','type':'CANVAS','children':[
        {'id':'3:6','type':'FRAME','name':'首页'}, {'id':'4:9','type':'FRAME','name':'登录'},
        {'id':'8:2','type':'FRAME','name':'手机参考'}]}
    state = {'version':'v1','nodes':{'1:3':{'document':doc}}}
    def read(path,query):
        assert path == '/files/Desk/nodes' and query == {'ids':'1:3','depth':1}
        return state
    monkeypatch.setattr(wm.knowledge_service,'figma_api_json',read)
    def discover(**opts):
        config=dict(version='v1',canvas='1:3',frames=['4:9','3:6'])
        config.update(opts)
        return wm.discover_figma(CFG,ITEM,[],dict(PIN,figma_canvas_selection=config),include_prd_links=True)
    assert discover().links == [wm._url('Desk','4:9'), wm._url('Desk','3:6')]
    for invalid in [dict(frames=['9:1']),dict(frames=['4:9']*2),dict(canvas='2:2'),dict(frames=[]),dict(version='v2')]:
        assert discover(**invalid).reason=='figma_binding_changed'
    for key,value in [('visible',False),('type','GROUP')]:
        doc['children'][0][key]=value
        assert not discover().links
        doc['children'][0].pop(key)


def test_desktop_requires_story_and_planning_pair():
    from task_server.services import requirement_version_case_design as flow
    policy=dict(PIN,design_target='desktop_client',app_id='app',design_story='13')
    base=dict(app_id='app',figma_files=['Desk'])
    assert flow._target_scope(base,policy,'13','25')['design_target']=='desktop_client'
    for story,version,app in [('13','24','app'),('15','25','app'),('13','25','other')]:
        with pytest.raises(ValueError,match='design_inputs_changed'):
            flow._target_scope(dict(base,app_id=app),policy,story,version)
    assert 'design_target' not in base
    assert flow._design_fields_revision(CFG,policy,ITEM)!=flow._design_fields_revision(CFG,PIN,ITEM)
