"""Regression checks for the workbench version card and the Feishu review boundary."""
import hashlib
import json
import pytest

from task_server.services import requirement_command_jobs as jobs, requirement_version_case_design as flow
from task_server.services.feishu_wiki_acceptance import DocumentImage, DocumentMaterial


def field(key, value):
    return {'field_key': key, 'field_value': value}


@pytest.fixture
def version(monkeypatch):
    poster = 'https://www.figma.com/design/Mobile/share?node-id=2-1'
    share = 'https://www.figma.com/design/Mobile/share?node-id=2-2'
    tablet = 'https://www.figma.com/design/Tablet/share?node-id=3-1'
    private = 'https://www.figma.com/design/Unapproved/other?node-id=4-1'
    design = dict(id='design', name=flow.DESIGN_NODE, owners=['tester'])
    review = dict(id='review', name=jobs.CASE_REVIEW, owners=['tester'])
    item = dict(id=123, simple_name='project', name='展示优化、新增去炫耀',
                workflow_infos={'workflow_nodes': [design, review]}, current_nodes=[design],
                fields=[field('planning_version', [52]), field('wiki', 'https://tenant.feishu.cn/wiki/approved'),
                        field('design', poster), field('description', '分享给微信好友')])
    policy = {'case_link_fields': ['cases'], 'requirement_url': 'https://project.feishu.cn/project/story/detail/123',
              'agiletc': {'case_id': 51}}
    cfg = dict(project_key='project', mode='development_design', app_id='app', acceptance_field='wiki',
               figma_field='design', figma_files=['Mobile', 'Tablet'])
    saved = dict(selection={'planning_version_id':'52'}, review_requested=True)
    def run():
        return flow.advance(dict(story='123',owner='owner',result=json.dumps(saved)), cfg, policy)
    calls = []
    inputs = {}
    material = DocumentMaterial(['内嵌表格 · 保存成功', share, poster, tablet, private],
                                (DocumentImage('规则图', b'draft'),))
    def figma(path, query):
        assert 'Unapproved' not in path
        return {'version': 'v1', 'document': {'type': 'DOCUMENT', 'children': [
            {'id':node,'type':'FRAME','name':'分享'} for node in query['ids'].split(',')]}}
    def generate(config, event, links):
        inputs.update(links=links, images=config['prd_images'], clauses=event['acceptance_criteria'])
        return {'status':'design_completed','source_id':'source','design_id':'run'}
    def sync(cfg, story, policy, fields, headers, design, fetch):
        calls.append('sync')
        url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
        item['fields'].append(field('cases', url))
        return url
    def finish(cfg, story, name, node, fetch, headers):
        fetch()
        calls.append(node)
        if node == 'design':
            design['actual_finish_time'] = 10
            item['current_nodes'] = [review]
        return 'completed'
    cases = dict(cases=[{'id':'C1','title':'保存图片'}], checks={'draft_complete':True},
                 coverage={'requirements':[{'source':'P1','case_ids':['C1']}]})
    monkeypatch.setattr(flow.project, 'project_headers', lambda: {'X-USER-KEY': 'tester'})
    monkeypatch.setattr(jobs, '_story', lambda *args:item)
    monkeypatch.setattr(flow.materials, 'document_material', lambda *args:material)
    monkeypatch.setattr(flow.materials.knowledge_service, 'figma_api_json', figma)
    monkeypatch.setattr(flow.generation, 'create_design', generate)
    refs = [('Mobile','2:1'), ('Mobile','2:2'), ('Tablet','3:1')]
    source = dict(figma_refs=[dict(file_key=key,node_id=node,version='v1') for key,node in refs],
                  prototypes=[dict(id=f'V{i}',sha256=hashlib.sha256(node.encode()).hexdigest())
                              for i,(_, node) in enumerate(refs,1)])
    source['prototypes'].append(dict(id='V4', kind='prd_image', sha256=material.images[0].sha256))
    monkeypatch.setattr(flow.requirement_design, 'completed_design', lambda *args: (source, {'result':cases}))
    monkeypatch.setattr(jobs, '_sync_and_writeback', sync)
    monkeypatch.setattr(jobs, '_finish_node', finish)
    monkeypatch.setattr(flow.agiletc, 'verify_review_cases', lambda *args:True)
    return run, saved, item, inputs, calls, [poster, share, tablet], material


def test_first_version_design_merges_linked_figma_frames_with_prd_without_losing_tables_or_images(version):
    run, _, _, inputs, calls, links, material = version
    result = run()
    assert inputs['links'] == links
    assert inputs['images'] == material.images
    assert any('内嵌表格' in clause for clause in inputs['clauses'])
    assert result['figma_frame_count'] == 3 and result['figma_origin'] == 'feishu_and_prd'
    assert [x['reason'] for x in result['figma_unavailable']] == ['figma_frame_out_of_scope']
    assert calls == ['sync','design','review']


@pytest.mark.parametrize('key,new', [('description','分享给朋友圈'), ('design','https://www.figma.com/design/Mobile/share?node-id=2-4')])
def test_material_changes_while_waiting_for_review_do_not_approve_previous_design(version, key, new):
    run, prior, item, _, calls, _, _ = version
    item['workflow_infos']['workflow_nodes'][1]['owners'] = ['other']
    prior.update(run())
    assert prior['status'] == 'case_review_owner_unverified'
    item['workflow_infos']['workflow_nodes'][1]['owners'] = ['tester']
    next(f for f in item['fields'] if f['field_key']==key)['field_value']=new
    held = run()
    assert held['status'] == 'case_review_blocked' and held['reason'] == 'design_inputs_changed'
    assert calls == ['sync','design']


def test_new_node_with_same_name_cannot_replace_selected_review(monkeypatch):
    state = dict(id='review',name=jobs.CASE_REVIEW,owners=['tester'])
    item = dict(workflow_infos={'workflow_nodes':[state]},current_nodes=[state])
    writes = []
    def finish(cfg,story,name,node,fetch,headers):
        writes.append(node)
        state['id']='replacement'
        return 'completed'
    monkeypatch.setattr(jobs, '_finish_node', finish)
    design = dict(cases=[dict(id='c',plan=dict(kind='ui',platforms=['ios']),scripts={'ios':{'ready':True}})],
                  checks={'draft_complete':True},coverage={'requirements':[{'case_ids':['c']}]})
    result = jobs._review_design({}, '123', dict(design_node_name=flow.DESIGN_NODE,design_node_id='design'),
                                 {'result':design}, lambda:item, {'X-USER-KEY':'tester'})
    assert result['status']=='case_review_node_unverified' and writes==['design']


@pytest.mark.parametrize('change', ['before_schedule','after_schedule','duplicate','wrong_owner_type'])
def test_review_rechecks_owner_and_unique_node_on_each_read(monkeypatch,change):
    writes=[]
    schedule = {'owners':['tester']}
    node=dict(id='review',name=jobs.CASE_REVIEW,owners=['tester'],schedules=[schedule])
    other=dict(node,id='replacement')
    reads=0
    def fetch():
        nonlocal reads
        reads+=1
        nodes=[node]
        if change=='duplicate' and reads>=2:
            nodes.append(other)
        owner=['tester']
        if (change=='before_schedule' and reads>=2) or (change=='after_schedule' and writes):
            owner=['other']
        if change=='wrong_owner_type':
            owner='tester-other'
        return dict(id=123,current_nodes=[dict(id='review',owners=owner)],workflow_infos={'workflow_nodes':nodes})
    def put(path,body,headers):
        writes.append('schedule')
        node.update(body)
    monkeypatch.setattr(jobs.project,'project_put_node',put)
    monkeypatch.setattr(jobs.project,'project_post',lambda *a,**kw:writes.append('confirm'))
    result=jobs._finish_review_node(dict(project_key='project',clause_count=1),'123',fetch,{'X-USER-KEY':'tester'})
    assert result['status']==('case_review_node_unverified' if change=='duplicate' else 'case_review_owner_unverified')
    assert writes==(['schedule'] if change=='after_schedule' else [])


@pytest.mark.parametrize('change', ['none', 'new_review', 'new_rule_image', 'new_rule_text'])
def test_restarting_worker_only_finishes_the_review_of_the_same_design(version, monkeypatch, change):
    run, prior, item, _, calls, _, material = version
    review = item['workflow_infos']['workflow_nodes'][1]
    review['owners'] = ['other']
    prior.update(run())
    assert prior['status'] == 'case_review_owner_unverified'
    review['owners'] = ['tester']
    if change == 'new_review':
        review['id'] = 'new_review'
    elif change == 'new_rule_image':
        monkeypatch.setattr(flow.materials, 'document_material',
                            lambda *args: DocumentMaterial(material.clauses, (DocumentImage('规则图', b'edited'),)))
    elif change == 'new_rule_text':
        material.clauses[0] = '内嵌表格 · 分享取消'
    result = run()
    if change == 'none':
        assert result['status'] == result['review_node'] == 'completed'
        assert calls == ['sync', 'design', 'review']
    else:
        assert result['status'] == ('case_review_node_unverified' if change=='new_review' else 'case_review_blocked')
        assert calls == ['sync','design']


def test_owner_confirmed_and_already_finished_review_is_not_advanced_twice(monkeypatch):
    writes = []
    node = dict(id='review', name=jobs.CASE_REVIEW, owners=['tester'], schedules=[{'owners':['tester']}])
    story = dict(id=123, current_nodes=[node], workflow_infos={'workflow_nodes':[node]})
    def put(path, body, headers):
        writes.append('schedule')
        node.update(body)
    def confirm(path, body, headers):
        writes.append('confirm')
        node['actual_finish_time'] = 1000
        story['current_nodes'] = []
    monkeypatch.setattr(jobs.project, 'project_put_node', put)
    monkeypatch.setattr(jobs.project, 'project_post', confirm)
    for _ in range(2):
        result = jobs._finish_review_node(dict(project_key='project',clause_count=1), '123', lambda:story,
                                          {'X-USER-KEY':'tester'}, expected_id='review')
        assert result['review_node'] == 'completed'
    assert writes == ['schedule','confirm']
