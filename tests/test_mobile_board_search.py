"""Search configured mobile design files without a pasted frame link."""
from copy import deepcopy
import pytest
from task_server.services import workbench_design_materials as wm, requirement_design as des, requirement_design_model as model
from test_workbench_design_materials import config, field, story
from test_workbench_shared_canvas import page
from test_requirement_many_images import example

@pytest.fixture
def sheets(monkeypatch, config):
    heading = page('1:2','手机配网新流程',0,True)
    boundary = page('2:1','设置优化',5200,True)
    boundary['children']=[dict(type='COMPONENT',name='调节精度+设置优化')]
    canvas=dict(type='CANVAS',id='1:1',name='V2.1.0-手机配网新流程+设置优化',
                children=[heading,boundary,page('2:2','设置',5400)])
    for i in range(24):
        frame=page('3:'+str(i),'流程画板',200+i//5*900)
        frame['absoluteBoundingBox']['x']=i%5*400
        canvas['children'].append(frame)
    root=dict(type='DOCUMENT',children=[canvas])
    item=story()
    item['name']='手机配网流程优化'
    item.update(project_key='project',work_item_type_key='story')
    config.update(mode='development_design',work_item_type_key='story')
    def tree(path, query):
        assert path == '/files/Mobile'
        return dict(document=root,version='version-1')
    monkeypatch.setattr(wm.knowledge_service,'figma_api_json',tree)
    def fetch():
        return wm.discover_figma(config,item,['本次修改配网流程'],{'figma_search_version':'V2.1.0'},
                                 accept_linked_group=True,include_prd_links=True)
    return fetch,config,item,canvas,root

@pytest.mark.parametrize('kind', ['COMPONENT','INSTANCE','TEXT'])
@pytest.mark.parametrize('official',[True,False])
def test_boundary_prevents_mixing_adjacent_stories(sheets,kind,official):
    fetch,cfg,item,canvas,_=sheets
    canvas['children'][1]['children'][0]['type']=kind
    if official:item['fields'].append(field('design',wm._url('Mobile','1:1')))
    found=fetch()
    assert [wm._reference(link)[1] for link in found.links]==['3:'+str(i) for i in range(24)]
    assert wm.generation_scope(cfg,found)['verified_figma_section']==dict(
        file_key='Mobile',canvas='1:1',frames=['3:'+str(i) for i in range(24)],version='version-1')
    assert found.origin==('feishu' if official else 'search')

@pytest.mark.parametrize('case',['other-version','other-title','other-action','duplicate','invisible','same-words','shared','short','hidden-canvas','malformed','mixed','too-many','unplanned','invalid-ref','other-project','two-version-ids','extra-frame'])
def test_no_fuzzy_or_ambiguous_automatic_selection(sheets,case):
    fetch,cfg,item,canvas,root=sheets
    if case=='other-version':canvas['name']=canvas['name'].replace('V2.1.0','V2.0.8')
    if case=='other-title':canvas['name']='V2.1.0-手表配网新流程+设置优化'
    if case=='other-action':item['name']='手机解绑流程优化'
    if case=='duplicate':root['children'].append(dict(deepcopy(canvas),id='2:3'))
    if case=='invisible':canvas['children'][0]['children'][0]['visible']=False
    if case=='same-words':item['name']='手机配网失败流程优化'
    if case=='shared':canvas['children'][0]['children'][0]['characters']+=' + 设置优化'
    if case=='short':item['name']='配网流程优化'
    if case=='hidden-canvas':canvas['visible']=False
    if case=='malformed':canvas['children'][0]['absoluteBoundingBox']['height']=None
    if case=='mixed':canvas['name']+=' V2.0.8'
    if case=='too-many':
        for n in range(25):canvas['children'].append(page(f'4:{n}','更多',300))
    if case=='unplanned':item['fields']=[]
    if case=='invalid-ref':item['fields'].append(field('design','wrong link'))
    if case=='other-project':item['project_key']='other'
    if case=='two-version-ids':item['fields'][0]['field_value'].append(73)
    if case=='extra-frame':canvas['children'].append(deepcopy(canvas['children'][-1]))
    assert not fetch().links

def test_large_validated_source_retains_all_frame_and_prd_ids(tmp_path):
    src=example(tmp_path,48,84)
    src['figma_section']=dict(file_key='abc',canvas='1:1',frames=[r['node_id'] for r in src['figma_refs']],version='2')
    src['id']=des._source_id(src)
    content,manifest,_=model._input(src,tmp_path)
    assert len(content)==265 and len(manifest)==133 and 'V132' in manifest
    for k in ('file_key','canvas','version','frames'):
        bad=deepcopy(src)
        bad['figma_section'][k]=['2:1'] if k=='frames' else 'bad'
        bad.pop('id')
        with pytest.raises(ValueError): model._input(bad,tmp_path)

@pytest.mark.parametrize('change', ['none','version','hidden','moved','frames','order','count','scope'])
def test_large_section_reverified_before_delivery(sheets, monkeypatch, tmp_path, change):
    fetch,cfg,item,canvas,root=sheets
    picked=fetch()
    scope=wm.generation_scope(cfg,picked)
    src=example(tmp_path,24,1)
    src['title']=item['name']
    src['figma_section']=deepcopy(picked.section)
    src['figma_refs']=[dict(file_key='Mobile',node_id=n,version='version-1') for n in picked.section['frames']]
    src['id']=des._source_id(src)
    if change=='hidden':canvas['visible']=False
    if change=='moved':canvas['children'][1]['absoluteBoundingBox']['y']=1900
    if change=='frames':canvas['children'].append(page('6:1','插入页面',3920))
    if change=='order':picked.links.reverse()
    if change=='scope':scope.pop('verified_figma_section')
    def read(path,query):
        assert query == {'ids':'1:1','depth':3}
        return dict(document=root,version='version-2' if change=='version' else 'version-1')
    monkeypatch.setattr(wm.knowledge_service,'figma_api_json',read)
    def verify():
        wm.verify_bound_frames(scope,src,{},links=picked.links,count=23 if change=='count' else 24)
    if change=='none':
        verify()
    else:
        with pytest.raises(ValueError,match='design_inputs_changed'):
            verify()


def test_preview_and_design_resolve_same_linked_page(sheets):
    fetch,cfg,item,_,_=sheets
    item['fields'].append(field('design',wm._url('Mobile','1:1')))
    preview=wm.discover_figma(cfg,item,['本次修改配网流程'],{'figma_search_version':'V2.1.0'})
    assert preview.section and preview.section==fetch().section


@pytest.mark.parametrize('change',['broken-boundary','mixed-banner','file-unavailable','missing-version',
                                   'other-link','second-match','wrong-version-heading'])
def test_ambiguous_file_search_cannot_authorize_section(sheets,change):
    fetch,cfg,item,canvas,root=sheets
    if change=='broken-boundary':canvas['children'][1]['absoluteBoundingBox']['height']=None
    if change=='mixed-banner':
        canvas['children'].append(page('4:1','手机配网新流程 + 提醒设置',8700,True))
    if change=='file-unavailable':
        cfg['figma_files'].append('Unreachable')
        def unavailable(path,query):
            if path.endswith('Unreachable'):raise RuntimeError('offline')
            return dict(document=root,version='v')
        from unittest.mock import patch
        with patch.object(wm.knowledge_service,'figma_api_json',unavailable):
            assert not fetch().links
        return
    if change=='missing-version':canvas['name']=canvas['name'].replace('V2.1.0','')
    if change=='other-link':item['fields'].append(field('design',wm._url('OtherFile','5:6')))
    if change=='second-match':canvas['children'].append(page('4:3','手机配网流程优化',8700))
    if change=='wrong-version-heading':canvas['children'][0]['children'][0]['characters']='V2.0.9手机配网新流程'
    assert not fetch().links


def test_reread_requires_same_ordered_current_links(sheets):
    fetch,cfg,item,_,_=sheets
    selected=fetch()
    selected.links.reverse()
    with pytest.raises(ValueError,match='figma_binding_changed'):
        wm.generation_scope(cfg,selected)
