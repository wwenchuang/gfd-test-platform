"""No live Feishu, Figma, AgileTC or device access."""
import pytest
from test_review_design_materials import version
from test_review_command_materials import command, workflow
from task_server.services import requirement_version_case_design as flow


def waiting(version):
    run, prior, item, _, calls, _, _ = version
    review = item['workflow_infos']['workflow_nodes'][1]
    review['owners'] = ['other']
    prior.update(run())
    assert prior['status'] == 'case_review_owner_unverified'
    review['owners'] = ['tester']
    source, _ = flow.requirement_design.completed_design('owner', 'source', 'run')
    return run, prior, calls, source


@pytest.mark.parametrize('change', ['unrelated', 'image', 'missing', 'hidden', 'no_version', 'timeout',
                                    'export_error', 'concurrent', 'other_node'])
def test_same_link_rechecks_only_bound_frames_and_hashes(version, monkeypatch, change):
    run, prior, calls, source = waiting(version)
    checks = []
    original = flow.materials.knowledge_service.figma_api_json
    def current(path, query):
        data = original(path, query)
        if path == '/files/Mobile':
            data['version'] = 'v2'
            nodes = data['document']['children']
            if change == 'missing':
                nodes.pop()
            if change == 'hidden':
                nodes[0]['visible'] = False
            if change == 'no_version':
                data.pop('version')
            if change == 'timeout':
                raise TimeoutError()
            nodes.append(dict(id='2:9',type='FRAME',name='不相关的改动'))
        return data
    def export(cfg, link):
        key, node = flow.generation.prototype_reference(cfg, link)
        checks.append((key, node))
        if change == 'export_error':
            raise ValueError('figma_export_unavailable')
        image = b'new' if change == 'image' and node == '2:2' else node.encode()
        return dict(file_key=key,node_id='8:8' if change=='other_node' else node,
                    version='v3' if change=='concurrent' else 'v2'), image
    monkeypatch.setattr(flow.materials.knowledge_service,'figma_api_json',current)
    monkeypatch.setattr(flow.generation,'_prototype',export)
    result = run()
    assert all(ref['version']=='v1' for ref in source['figma_refs'])
    if change == 'unrelated':
        assert result['status']=='completed' and calls == ['sync','design','review']
    else:
        assert result['status']=='case_review_blocked' and calls==['sync','design']
    if change in ('unrelated', 'image'):
        assert checks == [('Mobile','2:1'),('Mobile','2:2')]


@pytest.mark.parametrize('change', ['empty','partial','missing_digest','wrong_kind','wrong_file','duplicate'])
def test_incomplete_saved_source_never_approves(version, change):
    run, _, calls, source = waiting(version)
    if change=='empty':
        source.clear()
    elif change=='partial':
        source['figma_refs'].pop()
    elif change=='missing_digest':
        source['prototypes'][0].pop('sha256')
    elif change=='wrong_kind':
        source['prototypes'][0]['kind']='prd_image'
    elif change=='wrong_file':
        source['figma_refs'][0]['file_key']='Unapproved'
    elif change=='duplicate':
        source['figma_refs'][1]=source['figma_refs'][0]
    assert run()['status']=='case_review_blocked'
    assert calls==['sync','design']


def test_unverified_source_cannot_even_write_the_design(version):
    run, _, _, _, calls, _, _ = version
    source, _ = flow.requirement_design.completed_design('owner','source','run')
    source.clear()
    assert run()['status']=='design_inputs_changed'
    assert not calls


def test_frame_changed_after_agiletc_readback_is_not_confirmed(version,monkeypatch):
    run, _, calls, _ = waiting(version)
    def verify(*args):
        monkeypatch.setattr(flow.materials.knowledge_service,'figma_api_json',lambda *_: {})
        return True
    monkeypatch.setattr(flow.agiletc,'verify_review_cases',verify)
    assert run()['status']=='case_review_blocked'
    assert calls==['sync','design']


def test_material_choices_show_snapshot_time_and_keep_source_ownership(tmp_path,monkeypatch):
    store=flow.requirement_design
    monkeypatch.setattr(store,'_root',lambda:tmp_path)
    meta=dict(title='同名需求',version='b'*64,requirement_ref={'requirement_id':'123'},
              figma_refs=[dict(file_key='App',node_id='2:1',version='v9')],prototypes=[])
    sid=store._store('me',meta,{})
    store._store('other',dict(meta,title='其他用户'),{})
    rows=store.overview('me')['sources']
    assert len(rows)==1 and rows[0]['id']==sid and rows[0]['created']>0
    assert rows[0]['requirement_id']=='123' and rows[0]['frame_count']==1
    assert not {'figma_refs','prototypes','requirement_ref'}.intersection(rows[0])


@pytest.mark.parametrize('stage', ['before_sync', 'before_review'])
def test_regular_command_checks_figma_before_each_write(command, monkeypatch, stage):
    from task_server.services import requirement_command_jobs as jobs
    changed=[]
    def metadata(*args):
        state = 'v2' if stage == 'before_sync' or 'design_verified' in command.calls else 'v1'
        return dict(version=state,document=dict(id='1:2',type='FRAME',name='示例需求'))
    def export(cfg, link):
        changed.append(link)
        return dict(file_key='Mobile',node_id='1:2',version='v2'), b'changed'
    monkeypatch.setattr(jobs.design_materials.knowledge_service, 'figma_api_json', metadata)
    monkeypatch.setattr(flow.generation, '_prototype', export)
    result = command.run()
    assert result['status']=='design_inputs_changed' and len(changed)==1
    assert command.calls == ([] if stage=='before_sync' else ['case_link_verified','design_verified'])


def test_unavailable_snapshot_never_advances_review(version, monkeypatch):
    run, _, calls, _ = waiting(version)
    def missing(*_):
        raise flow.requirement_design.Missing()
    monkeypatch.setattr(flow.requirement_design,'completed_design',missing)
    assert run()['status']=='case_review_blocked'
    assert calls==['sync','design']


def test_legacy_canvas_checks_the_bound_layer_and_exports_the_bound_frame(monkeypatch):
    import hashlib
    canvas = dict(file_key='Mobile',canvas_id='1:1',frame_id='2:1',layer_id='3:1',layer_name='分享')
    cfg = dict(figma_files=['Mobile'],figma_canvas_frame=canvas)
    frozen = dict(figma_refs=[dict(file_key='Mobile',node_id='2:1',version='v1')],
                  prototypes=[dict(id='V1',sha256=hashlib.sha256(b'original').hexdigest())])
    seen = []
    def current(key,node,binding):
        assert key=='Mobile' and node=='1:1' and binding==canvas
        return '2:1','v2'
    def export(scope,link):
        seen.append(flow.generation.prototype_reference(scope,link))
        return dict(file_key='Mobile',node_id='2:1',version='v2'), b'original'
    monkeypatch.setattr(flow.generation,'_canvas_frame',current)
    monkeypatch.setattr(flow.generation,'_prototype',export)
    flow.materials.verify_bound_frames(cfg,frozen,{},links=['https://www.figma.com/design/Mobile/?node-id=1-1'])
    assert seen==[('Mobile','1:1')]


def test_visible_text_design_checks_linked_frame_before_sync(monkeypatch):
    from task_server.services import feishu_prd_first as pilot
    row=dict(owner='qa',story='37',result='{}')
    cfg=dict(project_key='project',app_id='mobile',acceptance_field='wiki')
    policy=dict(description_design=True,aliases=['分享'],design_node_id='node',design_node_name='测试用例设计',
                case_link_fields=['cases'],agiletc={'case_id':51},requirement_url='https://example.test/share',
                figma_field='design')
    item=dict(id=37,name='分享',current_nodes=[dict(id='node')],fields=[
        dict(field_key='description',field_value='打开分享入口核对海报。'),
        dict(field_key='design',field_value='https://www.figma.com/design/Mobile/?node-id=1-1')])
    source=dict(figma_refs=[dict(file_key='Mobile',node_id='1:1',version='v1')],
                prototypes=[dict(id='V1',sha256='a'*64)])
    monkeypatch.setattr(pilot.project,'project_headers',lambda:{})
    monkeypatch.setattr(pilot.knowledge_service,'figma_api_json',lambda *_:
                        dict(version='v2',document=dict(id='1:1',type='FRAME',name='分享')))
    monkeypatch.setattr(pilot.generation,'create_design',lambda *_:
                        dict(status='design_completed',source_id='source',design_id='design'))
    monkeypatch.setattr(pilot.requirement_design,'completed_design',
                        lambda *_:(source,dict(result={'cases':[dict(id='C1')]})))
    monkeypatch.setattr(pilot.requirement_coverage,'review_gaps',lambda *_:[])
    monkeypatch.setattr(pilot.generation,'_prototype',lambda *_:
                        (dict(file_key='Mobile',node_id='1:1',version='v2'),b'changed'))
    monkeypatch.setattr(pilot,'sync_bound_case',lambda *_:pytest.fail('stale frame'))
    assert pilot.advance_description(row,cfg,policy,story_reader=lambda *_:item)['status']=='description_changed'
