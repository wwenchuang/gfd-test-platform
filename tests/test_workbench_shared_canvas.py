"""A shared release canvas is not itself the prototype of each story."""
import pytest
from task_server.services import workbench_design_materials as materials
from test_workbench_design_materials import config, story, field


def page(key,title,y,banner=False):
    return dict(id=key,name='Frame 78' if banner else title,type='FRAME',
                children=[dict(type='TEXT',characters=title)] if banner else [],
                absoluteBoundingBox=dict(x=0,y=y,width=2200 if banner else 375,height=100 if banner else 812))


@pytest.fixture
def shared(monkeypatch,config):
    canvas=dict(type='CANVAS',id='1:1',name='V2.0.8 汇总',children=[
        page('2:1','勋章分享',-3300,True),page('2:2','保存成功',-3100),
        page('3:1','异常问题分级展示+机器装扮',-1900,True),page('3:2','设备异常',-1700),
        page('3:3','模型列表',-1600),page('4:1','圣诞活动',60,True),page('4:2','首页',200)])
    item=story(field('design','https://www.figma.com/design/Mobile/Req?node-id=1-1'))
    def check(title, **policy):
        item['name']=title
        got=materials.discover_figma(config,item,['背景'],dict(figma_search_version='V2.0.8',**policy),
                                      accept_linked_group=True,include_prd_links=True)
        return [materials._reference(x)[1] for x in got.links]
    monkeypatch.setattr(materials.knowledge_service,'figma_api_json',
                        lambda *args:dict(document=dict(type='DOCUMENT',children=[canvas])))
    return check,canvas


def test_official_canvas_reads_one_exact_title_only(shared):
    check,canvas=shared
    assert check('圣诞活动方案')==['4:2']
    assert not check('圣诞')
    assert not check('机器装扮模块')
    canvas['children'].append(page('4:5','圣诞活动',1800,True))
    assert not check('圣诞活动方案')


@pytest.mark.parametrize('change',['none','wrong_title','other_canvas','missing','outside','drift','hidden','wrong_version','duplicate'])
def test_shared_title_needs_verified_story_partition(shared,change):
    check,canvas=shared
    group=dict(canvas='1:1',heading='异常问题分级展示+机器装扮',members=['3:2','3:3'],frames=['3:2'])
    if change=='wrong_title':group['heading']='其他'
    if change=='other_canvas':group['canvas']='9:9'
    if change=='missing':group['members']=['3:2']
    if change=='outside':group['frames']=['4:2']
    if change=='duplicate':group['frames']=['3:2','3:2']
    if change=='drift':canvas['children'].append(page('3:6','新页面',-1540))
    if change=='hidden':canvas['children'][3]['visible']=False
    if change=='wrong_version':canvas['name']='V2.0.9 汇总'
    assert check('客户端侧：设备异常分级展示',figma_section=group)==(['3:2'] if change=='none' else [])
