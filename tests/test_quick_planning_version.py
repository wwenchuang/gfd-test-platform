"""Per-story planning labels must not migrate to another version or request a run."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from task_server.services import agiletc_requirement_sync as sync, requirement_version_case_design as flow
from test_review_design_materials import version

LABEL = '快速需求2026-12'
URL = 'https://project.feishu.cn/project/story/detail/123'


@pytest.fixture
def monthly(version, monkeypatch):
    _, prior, item, materials, writes, _, _ = version
    prior['selection']['version_case_design'] = True
    prior.pop('review_requested', None)
    cfg = dict(project_key='project', mode='development_design', app_id='app',
               acceptance_field='wiki', figma_field='design', figma_files=['Mobile', 'Tablet'])
    item.update(project_key='project', work_item_type_key='story')
    relation = dict(story_id=52, work_item_type_key='release-type', project_key='project')
    item['relation_fields_detail'] = [dict(field_key='planning_version', detail=[relation])]
    version_row = dict(id=52, project_key='project', work_item_type_key='release-type', name=LABEL)
    response = [version_row]
    rule = dict(create_for_version='52', version_label=LABEL, product_line_id=1, biz_id='home', username='qa')
    policy = dict(planning_version_id='52', case_link_fields=['cases'], agiletc=rule)
    reads = []

    def query(path, body, **kw):
        assert path == '/open_api/project/work_item/release-type/query'
        assert body == dict(work_item_ids=[52], fields=['name'])
        reads.append(path)
        return dict(data=response)

    def create(target, url, title):
        assert target['version_label'] == LABEL and url == URL
        writes.append('create')
        return 51

    def run():
        scoped = flow.version_case_policy({'123': policy}, 'app', '123', '52')
        return flow.advance(dict(owner='owner', story='123', result=json.dumps(prior)), cfg, scoped)

    monkeypatch.setattr(flow.project, 'project_post', query)
    monkeypatch.setattr(flow, 'resolve_case_set', create)
    return SimpleNamespace(run=run, cfg=cfg, prior=prior, item=item, relation=relation, release=version_row,
                           response=response, policy=policy, target=rule, reads=reads, writes=writes, inputs=materials)


def test_current_exact_month_can_create_only_for_its_story(monthly):
    result = monthly.run()
    assert result['status'] == 'completed', result
    assert result['design_node'] == 'completed' and result.get('review_node') is None
    assert len(monthly.reads) >= 3
    assert monthly.writes == ['create', 'sync', 'design']


def test_no_global_month_inheritance(monthly):
    policy = dict(monthly.policy, app_id='app')
    policies = {'_version_case_sync': {'52': policy}, '123': monthly.policy}
    assert flow.version_case_policy(policies, 'app', '123', '52') == monthly.policy
    assert not flow.version_case_policy(policies, 'app', 'other', '52').get('agiletc')


@pytest.mark.parametrize('change', ['multi','duplicate','relation_missing','relation_other','project','kind',
                                    'version','label','two_results','no_result','stale_relation','pinned',
                                    'auto_missing','wrong_auto','invalid_month','injected','unicode','old_label'])
def test_uncertain_month_never_generates_or_writes(monthly, change):
    m = monthly
    if change == 'multi': m.item['fields'][0]['field_value'] = [52, 53]
    if change == 'duplicate': m.item['fields'][0]['field_value'] = [52, 52]
    if change == 'relation_missing': m.item['relation_fields_detail'] = []
    if change == 'relation_other': m.relation['project_key'] = 'another'
    if change == 'project': m.release['project_key'] = 'another'
    if change == 'kind': m.release['work_item_type_key'] = 'story'
    if change == 'version': m.release['id'] = 53
    if change == 'label': m.release['name'] = '快速需求2026-11'
    if change == 'two_results': m.response.append(m.release)
    if change == 'no_result': m.response.clear()
    if change == 'stale_relation': m.relation['work_item_name'] = 'V2.0.8'
    if change == 'pinned': m.policy['planning_version_id'] = '53'
    if change == 'auto_missing': del m.target['create_for_version']
    if change == 'wrong_auto': m.target['create_for_version'] = '53'
    if change == 'invalid_month': m.target['version_label'] = m.release['name'] = '快速需求2026-13'
    if change == 'injected': m.target['version_label'] = m.release['name'] = LABEL + '\nV2.0.8'
    if change == 'unicode': m.target['version_label'] = m.release['name'] = '快速需求２０２６-12'
    if change == 'old_label': m.target['planning_version_label'] = 'V2.0.8'
    assert m.run()['status'] in ('version_design_scope_changed', 'case_sync_target_missing')
    assert not m.writes and not m.inputs


def test_version_rename_after_generation_blocks_even_case_creation(monthly, monkeypatch):
    generate = flow.generation.create_design

    def rename(*args):
        output = generate(*args)
        monthly.release['name'] = '快速需求2027-01'
        return output

    monkeypatch.setattr(flow.generation, 'create_design', rename)
    assert monthly.run()['status'] == 'design_inputs_changed'
    assert monthly.inputs and not monthly.writes


@pytest.mark.parametrize('description', ['版本号：V2.0.8', '版本号：快速需求2026-11', '',
                                          '版本号：快速需求2026-12\n版本号：V2.0.8'])
def test_monthly_case_set_cannot_reuse_a_different_version(monkeypatch, description):
    item = dict(id=51, productLineId=1, requirementId=URL, biz=[dict(bizId='home')], description=description)
    target = dict(case_id=51, product_line_id=1, biz_id='home', create_for_version='52', version_label=LABEL)
    monkeypatch.setattr(sync, '_case_detail', lambda *a, **kw: item)
    with pytest.raises(ValueError, match='agiletc_scope_mismatch'):
        sync._verified_bound_case(target, URL)
    item['description'] = '版本号：' + LABEL + '\n保留原有说明'
    assert sync._verified_bound_case(target, URL) == item


def test_story_can_request_review_without_enabling_full_lifecycle(monthly):
    monthly.policy.update(finish_review_node=True)
    result = monthly.run()
    assert result['review_node'] == 'completed' and not result.get('full_lifecycle')
    assert monthly.writes == ['create', 'sync', 'design', 'review']


@pytest.mark.parametrize('flag', [False, 'true', 1])
def test_non_boolean_true_or_design_only_does_not_grant_review(monthly, flag):
    monthly.policy.update(finish_review_node=flag)
    assert not monthly.run().get('review_node')


@pytest.mark.parametrize('review', [False, True])
def test_figma_confirmation_uses_existing_approval_and_respects_design_only_choice(monthly, review):
    monthly.policy.update(manual_design_approval=True, finish_review_node=True)
    ready = monthly.run()
    assert ready['status'] == 'prd_only_design_ready' and ready['figma_frame_count'] == 3
    assert not monthly.writes
    monthly.prior.update(ready, status='prd_only_sync_queued', review_requested=review,
                         prd_sync_approved_revision=ready['prd_sync_confirmation_revision'])
    done = monthly.run()
    assert done['status'] == 'completed'
    assert monthly.writes == ['create','sync','design'] + (['review'] if review else [])


def test_figma_render_hash_change_revokes_approval(monthly):
    monthly.policy.update(manual_design_approval=True)
    ready = monthly.run()
    assert not monthly.writes
    monthly.prior.update(ready, status='prd_only_sync_queued',
                         prd_sync_approved_revision=ready['prd_sync_confirmation_revision'])
    source, _ = flow.requirement_design.completed_design('owner', 'source', 'run')
    source['prototypes'][0]['sha256'] = 'b'*64
    retry = monthly.run()
    assert retry['status'] == 'prd_only_design_ready'
    assert retry['prd_sync_confirmation_revision'] != ready['prd_sync_confirmation_revision']
    assert not monthly.writes


def test_manual_finish_of_design_node_does_not_skip_approval(monthly):
    monthly.policy.update(manual_design_approval=True, finish_review_node=True)
    ready = monthly.run()
    assert not monthly.writes
    monthly.prior.update(ready)
    design, review = monthly.item['workflow_infos']['workflow_nodes']
    design['actual_finish_time'] = 1
    monthly.item['current_nodes'] = [review]
    monthly.item['fields'].append(dict(field_key='cases',
        field_value='http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'))
    assert monthly.run()['status'] == 'case_review_blocked'
    assert not monthly.writes


def test_create_month_label_exactly_and_require_explicit_version(monkeypatch, monthly):
    calls = []
    client = SimpleNamespace(create_case_set=lambda body: calls.append(body) or dict(code=200, data=51))
    monkeypatch.setattr(sync, 'get_case_platform_client', lambda *a, **kw: client)
    assert sync.create_case_set(monthly.target, URL, '测试') == 51
    assert calls[0]['description'] == '版本号：' + LABEL
    with pytest.raises(ValueError, match='agiletc_scope_mismatch'):
        sync.create_case_set(dict(monthly.target, create_for_version=None), URL, '测试')
    assert len(calls) == 1


def test_verify_month_label_again_after_save(monkeypatch, monthly):
    rule = dict(monthly.target, case_id=51)
    item = dict(id=51, productLineId=1, requirementId=URL, biz=[dict(bizId='home')],
                description='版本号：' + LABEL)
    monkeypatch.setattr(sync, '_case_detail', lambda *a, **kw: item)
    initial = dict(base=0, root=sync._node('test','测试'))
    saved = []
    def save(_, value):
        saved.append(value)
        item['description'] = '版本号：V2.0.8'
    monkeypatch.setattr(sync, 'Editor', lambda *a: SimpleNamespace(read=lambda: initial, save=save))
    monkeypatch.setattr(sync, 'persisted_outline', lambda _: sync._outline(saved[0]['root']))
    with pytest.raises(ValueError, match='agiletc_scope_mismatch'):
        sync.sync_bound_case(rule, URL, '123', [dict(id='C', title='用例', precondition='前提', steps=['操作'], expected='预期')])


def test_pinned_missing_design_cannot_fall_back_to_previously_approved_prd(monthly, monkeypatch):
    monthly.policy.update(figma_link_sha256='c'*64)
    monthly.prior['prd_only_revision'] = 'same'
    monkeypatch.setattr(flow.materials, 'approval_revision', lambda *a,**kw:'same')
    monkeypatch.setattr(flow.materials, 'discover_figma', lambda *a,**kw:
                        flow.materials.FigmaDesign(reason='figma_binding_changed'))
    result = monthly.run()
    assert result['status'] == 'awaiting_materials'
    assert result['materials'][0]['reason'] == 'figma_binding_changed'
    assert not monthly.inputs and not monthly.writes


def test_review_reuses_verified_story_file_outside_default_project_catalog(monthly, monkeypatch):
    monthly.cfg.update(figma_files=['OldProjectFile'])
    monthly.policy.update(finish_review_node=True, figma_link_sha256='d'*64)
    seen = []
    def discover(*a, **kw):
        seen.append(kw)
        return flow.materials.FigmaDesign([flow.materials._url('Mobile', '2:1')], 'feishu', '')
    monkeypatch.setattr(flow.materials, 'discover_figma', discover)
    source, _ = flow.requirement_design.completed_design('owner', 'source', 'run')
    source['figma_refs'] = source['figma_refs'][:1]
    source['prototypes'] = source['prototypes'][:1] + source['prototypes'][-1:]
    result = monthly.run()
    assert result.get('review_node') == 'completed', result
    assert len(seen) > 1
    assert monthly.cfg['figma_files'] == ['OldProjectFile']


@pytest.mark.parametrize('files', [[], ['UnrelatedCatalog']])
def test_pinned_approval_roundtrip_uses_same_frames_with_or_without_project_catalog(monthly, tmp_path, monkeypatch, files):
    from task_server.services import requirement_command_jobs as jobs

    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    link = next(field['field_value'] for field in monthly.item['fields'] if field['field_key'] == 'design')
    monthly.cfg.update(figma_files=files)
    monthly.policy.update(finish_review_node=True, manual_design_approval=True,
                          figma_link_sha256=hashlib.sha256(link.encode()).hexdigest())
    source, _ = flow.requirement_design.completed_design('owner', 'source', 'run')
    source['figma_refs'] = source['figma_refs'][:2]
    source['prototypes'] = source['prototypes'][:2] + source['prototypes'][-1:]
    ready = monthly.run()
    assert ready['status'] == 'prd_only_design_ready' and ready['figma_frame_count'] == 2
    assert not monthly.writes
    with jobs.designs._db() as db:
        jobs._schema(db)
        db.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)',
                   ('id', 'owner', '[]', '123', 'design_cases', json.dumps({**monthly.prior, **ready}), 0))
    reply = jobs.confirm_prd_sync('owner', 'id', ready['prd_sync_confirmation_revision'], finish_review=True)
    monthly.prior.update(reply)
    assert monthly.run()['review_node'] == 'completed'
    assert monthly.writes == ['create', 'sync', 'design', 'review']
    assert monthly.cfg['figma_files'] == files


@pytest.mark.parametrize('change', ['owner', 'folder', 'fields', 'manual', 'policy_app', 'negative_folder'])
def test_invalid_story_authorization_cannot_bypass_manual_review_or_create(monthly, change):
    if change == 'owner':
        monthly.target['username'] = None
    if change == 'folder':
        monthly.target['biz_id'] = None
    if change == 'negative_folder':
        monthly.target['biz_id'] = -1
    if change == 'fields':
        monthly.policy['case_link_fields'] = ['cases', 'cases']
    if change == 'manual':
        monthly.policy['manual_design_approval'] = 'true'
    if change == 'policy_app':
        monthly.policy['app_id'] = 'other'
    assert monthly.run()['status'] == 'case_sync_target_missing'
    assert not monthly.writes and not monthly.inputs


def test_large_document_checks_pinned_access_before_media_downloads(monthly, monkeypatch):
    monthly.policy.update(large_prd=True,figma_link_sha256='a'*64)
    monkeypatch.setattr(flow.materials,'check_linked_design',lambda *args:'figma_file_inaccessible')
    monkeypatch.setattr(flow.materials,'document_material',lambda *args:pytest.fail('unnecessary downloads'))
    assert monthly.run()==dict(status='awaiting_materials', materials=[
        dict(source='figma',status='blocked',reason='figma_file_inaccessible')])
    assert not monthly.writes


def _mark_design_complete(m):
    design, review = m.item['workflow_infos']['workflow_nodes']
    design['actual_finish_time'] = 1
    m.item['current_nodes'] = [review]
    m.item['fields'].append(dict(field_key='cases',
        field_value='http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'))


@pytest.mark.parametrize('legacy', [False, True])
def test_pending_manual_approval_survives_configuration_loss(monthly, legacy):
    monthly.policy.update(manual_design_approval=True, finish_review_node=True)
    ready = monthly.run()
    assert ready['status'] == 'prd_only_design_ready'
    monthly.prior.update(ready)
    if legacy:
        monthly.prior.pop('manual_design_approval', None)
    else:
        monthly.prior.pop('prd_sync_confirmation_revision')
    del monthly.policy['manual_design_approval']
    result = monthly.run()
    assert not monthly.writes
    assert result['status'] == 'prd_only_design_ready'
    assert result['manual_design_approval'] is True


def test_old_approval_cannot_authorize_another_design_after_worker_discards_challenge(monthly):
    monthly.policy.update(manual_design_approval=True, finish_review_node=True)
    ready = monthly.run()
    monthly.prior.update(ready, review_requested=True,
                         prd_sync_approved_revision=ready['prd_sync_confirmation_revision'])
    monthly.target['username'] = 'otherqa'
    pending = monthly.run()
    assert pending['status'] == 'prd_only_design_ready'
    monthly.prior.update(pending)
    _mark_design_complete(monthly)
    for _ in range(2):
        held = monthly.run()
        assert held['status'] == 'case_review_blocked'
        assert not monthly.writes
        monthly.prior.update(held)
        monthly.prior.pop('prd_sync_confirmation_revision', None)


@pytest.mark.parametrize('change', ['none','render','target','story','app','node','frozen','platform','case'])
def test_desktop_review_rechecks_approval_and_scope_on_restart(monthly, change):
    monthly.policy.update(manual_design_approval=True, finish_review_node=True,
                          design_target='desktop_client', design_story='123', app_id='app')
    frozen, run = flow.requirement_design.completed_design('owner','source','run')
    frozen['design_target'] = 'desktop_client'
    ready = monthly.run()
    assert ready['status'] == 'prd_only_design_ready'
    monthly.prior.update(ready, review_requested=True,
                         prd_sync_approved_revision=ready['prd_sync_confirmation_revision'])
    monthly.prior.pop('prd_sync_confirmation_revision')
    _mark_design_complete(monthly)
    if change == 'render':
        frozen['prototypes'][0]['sha256'] = 'd'*64
    if change == 'target':
        monthly.target['username'] = 'otherqa'
    if change == 'story':
        monthly.policy['design_story'] = '234'
    if change == 'app':
        monthly.policy.pop('app_id')
    if change == 'node':
        monthly.item['workflow_infos']['workflow_nodes'][0]['id'] = 'renamed'
    if change == 'frozen':
        frozen.pop('design_target')
    if change == 'platform':
        monthly.policy.pop('design_target')
    if change == 'case':
        run['result']['cases'][0]['title'] = '其他用例'
    result = monthly.run()
    if change == 'none':
        assert result.get('review_node') == 'completed', result
        assert monthly.writes == ['review']
    else:
        assert result['status'] in ('design_inputs_changed', 'case_review_blocked')
        assert not monthly.writes


def test_desktop_story_cannot_skip_initial_manual_confirmation_when_switch_missing(monthly):
    monthly.policy.update(design_target='desktop_client', design_story='123', app_id='app')
    frozen, _ = flow.requirement_design.completed_design('owner','source','run')
    frozen['design_target'] = 'desktop_client'
    result = monthly.run()
    assert result['status'] == 'prd_only_design_ready'
    assert not monthly.writes


@pytest.mark.parametrize('mode', ['pinned', 'no_link', 'legacy_section', 'no_selection'])
def test_verified_canvas_is_forwarded_only_for_pinned_desktop_selection(monthly, mode):
    selection = dict(version='abc', frames=['1:2', '3:4'])
    monthly.policy.update(design_target='desktop_client', design_story='123', app_id='app',
                          figma_link_sha256='c'*64, figma_canvas_selection=selection)
    if mode == 'no_link':
        monthly.policy.pop('figma_link_sha256')
    if mode == 'legacy_section':
        monthly.policy['figma_section'] = {}
    if mode == 'no_selection':
        monthly.policy.pop('figma_canvas_selection')
    cfg = flow._target_scope(monthly.cfg, monthly.policy, '123', '52')
    assert cfg.get('verified_figma_canvas') == (selection if mode == 'pinned' else None)
    assert 'verified_figma_canvas' not in monthly.cfg


def routed(monthly):
    route = dict(business_id='family', case_link_fields=['cases'],
                 agiletc=dict(product_line_id=1,biz_id='home',username='qa'))
    monthly.item['fields'].append(dict(field_key='business',field_value='family'))
    monthly.policy.clear()
    monthly.policy.update(flow.version_case_policy({'_business_case_sync':{'app':route}},'app','123','52'))
    return route


def test_new_month_resolves_from_story_and_waits_for_click(monthly):
    routed(monthly)
    ready = monthly.run()
    assert ready['status']=='prd_only_design_ready' and not monthly.writes
    monthly.prior.update(ready, status='prd_only_sync_queued', review_requested=False,
                         prd_sync_approved_revision=ready['prd_sync_confirmation_revision'])
    assert monthly.run()['status']=='completed'
    assert monthly.writes==['create','sync','design']


@pytest.mark.parametrize('change',['business','cross_project','duplicate','release','name','directory','other_app'])
def test_unknown_or_changed_destination_cannot_reuse_confirmation(monthly,change):
    route = routed(monthly)
    ready = monthly.run()
    monthly.prior.update(ready, status='prd_only_sync_queued', review_requested=False,
                         prd_sync_approved_revision=ready['prd_sync_confirmation_revision'])
    if change=='business': monthly.item['fields'][-1]['field_value']='other'
    if change=='cross_project': monthly.relation['project_key']='other'
    if change=='duplicate': monthly.item['relation_fields_detail'][0]['detail'].append(monthly.relation)
    if change=='release': monthly.release['id']=999
    if change=='name': monthly.release['name']='智小白3D-v2.1.0'
    if change=='directory': route['agiletc']['biz_id']='another'
    if change=='other_app':
        assert not flow.version_case_policy({'_business_case_sync':{'app':route}},'another','123','52')
        return
    assert monthly.run()['status'] != 'completed'
    assert not monthly.writes


def test_verified_business_cannot_overwrite_a_different_version(monkeypatch):
    target = dict(case_id=51,product_line_id=1,biz_id='home',version_label='智小白3D-v2.1.0',verified_business='family')
    item = dict(id=51,productLineId=1,requirementId=URL,biz=[dict(bizId='home')],description='版本号：V2.0.8')
    monkeypatch.setattr(sync,'_case_detail',lambda *a,**kw:item)
    with pytest.raises(ValueError,match='agiletc_scope_mismatch'):
        sync._verified_bound_case(target,URL)


def timed(monthly, monkeypatch, eligible=True, *, complete=True):
    if complete:
        material = flow.materials.document_material()
        assert 'Unapproved' in material.clauses[-1]
        material.clauses.pop()
    monthly.prior.update(daily_design_node='design', daily_audited_delivery=True, review_requested=True,
                         review_node_id='review', manual_design_approval=True,
                         design_sync_policy=flow.requirement_coverage.DESIGN_SYNC_POLICY)
    monkeypatch.setattr(flow.requirement_coverage, 'design_sync_coverage',
                        lambda *a, **kw: dict(total=20,covered=20,met=True,eligible=eligible,missing=[]))


def test_timed_review_rechecks_library_and_does_not_launch_smoke(monthly, monkeypatch):
    timed(monthly, monkeypatch)
    result = monthly.run()
    assert result['status'] == 'completed', result
    assert result['review_node'] == 'completed' and result['daily_delivery_revision']
    assert monthly.writes == ['create','sync','design','review']
    assert 'prd_sync_approved_revision' not in result


def test_timed_design_holds_when_audit_missing_or_blocked(monthly, monkeypatch):
    timed(monthly, monkeypatch, False)
    assert monthly.run()['status'] == 'prd_only_design_ready'
    assert not monthly.writes


def test_timed_review_does_not_finish_for_different_owner(monthly, monkeypatch):
    timed(monthly, monkeypatch)
    monthly.item['workflow_infos']['workflow_nodes'][1]['owners'] = ['other']
    assert monthly.run()['status'] == 'case_review_owner_unverified'
    assert monthly.writes == ['create','sync','design']


def test_timed_design_does_not_publish_partial_figma(monthly, monkeypatch):
    timed(monthly, monkeypatch, complete=False)
    assert monthly.run()['status'] == 'prd_only_design_ready'
    assert not monthly.writes


def test_timed_delayed_review_resumes_after_workflow_activation(monthly, monkeypatch):
    from task_server.services import requirement_command_jobs as commands
    timed(monthly, monkeypatch)
    finish = commands._finish_review_node
    monkeypatch.setattr(commands, '_finish_review_node', lambda *a, **kw: {
        'status':'case_review_waiting','design_node':'completed'})
    first = monthly.run()
    assert first['status'] == 'case_review_waiting'
    monthly.prior.update(first)
    monkeypatch.setattr(commands, '_finish_review_node', finish)
    review = monthly.run()
    assert review.get('review_node') == 'completed', (review['status'], review.get('reason'))
    assert monthly.writes == ['create', 'sync', 'design', 'review']
