from task_server.services.agiletc_requirement_sync import merge_design, sync_existing


def sample():
    return {'base': '0', 'template': 'default', 'root': {
        'data': {'id': 'root', 'text': '多色线盒'}, 'children': [
            {'data': {'id': 'reviewed', 'text': '已评审用例'}, 'children': []}
        ]}}


def cases(expected='显示结果'):
    return [{'id': 'TC01', 'title': '检查线盒', 'precondition': '有设备',
             'steps': ['打开页面'], 'expected': expected}]


def test_merge_updates_only_managed_branch_and_is_idempotent():
    before = sample()
    merged = merge_design(before, '7164507881', cases())
    assert merged['root']['children'][0] == before['root']['children'][0]
    assert len(before['root']['children']) == 1
    assert merge_design(merged, '7164507881', cases()) == merged
    changed = merge_design(merged, '7164507881', cases('显示新结果'))
    assert len(changed['root']['children']) == 2
    assert changed['root']['children'][1] != merged['root']['children'][1]


def test_sync_requires_exact_readback_and_reuses_receipt():
    remote = sample()
    writes = []

    def save(before, tree):
        nonlocal remote
        assert before == remote
        remote = dict(tree, base='1')
        writes.append(tree)

    assert sync_existing('7164507881', cases(), lambda: remote, save) == 'verified'
    assert sync_existing('7164507881', cases(), lambda: remote, save) == 'verified'
    assert len(writes) == 1
    assert sync_existing('7164507881', cases('不同结果'), lambda: remote,
                         lambda before, tree: None) == 'agiletc_readback_mismatch'


def test_waits_for_last_editor_without_replaying_accepted_edit(monkeypatch):
    from task_server.services import agiletc_requirement_sync as connector

    requirement_url = 'https://example.test/story/7169677725'
    story = '7169677725'
    before = sample()
    updated = merge_design(before, story, cases())
    observed = iter([connector._outline(before['root']), connector._outline(updated['root'])])
    writes, delays = [], []
    monkeypatch.setattr(connector, '_case_detail', lambda *a, **kw: {
        'id': 3736, 'productLineId': 1, 'requirementId': requirement_url, 'biz': [{'bizId': 42}],
    })
    monkeypatch.setattr(connector.Editor, 'read', lambda self: before)
    monkeypatch.setattr(connector.Editor, 'save', lambda self, old, new: writes.append((old, new)))
    monkeypatch.setattr(connector, 'persisted_outline', lambda case_id: next(observed))
    monkeypatch.setattr(connector.time, 'sleep', delays.append)

    url = connector.sync_bound_case({'case_id': 3736, 'biz_id': 42, 'username': 'qa'}, requirement_url,
                                    story, cases())
    assert url.endswith('/caseManager/1/3736/undefined/0')
    assert writes == [(before, updated)]
    assert delays == [1]


def test_named_requirement_replaces_previous_agent_cases_and_patches_root():
    from task_server.services.agiletc_requirement_sync import editor_patch

    before = merge_design(sample(), '7169677725', cases('上次试跑'))
    updated = merge_design(before, '7169677725', cases('最新断言'), title='得勋章送耗材方案')
    assert updated['root']['data']['text'] == '得勋章送耗材方案'
    assert updated['root']['children'][0] == before['root']['children'][0]
    assert len(updated['root']['children']) == 2
    assert '上次试跑' not in str(updated)
    assert [(p['op'],p['path']) for p in editor_patch(before,updated)] == [
        ('replace','/root/data/text'),('replace','/root/children/1')]
    just_rename = merge_design(before, '7169677725', cases('上次试跑'),title='得勋章送耗材方案')
    assert editor_patch(before,just_rename) == [
        {'op':'replace','path':'/root/data/text','value':'得勋章送耗材方案'}]


def test_first_use_recovers_a_saved_case_after_a_lost_create_receipt(monkeypatch, tmp_path):
    import sqlite3
    from contextlib import closing

    from task_server.services import requirement_version_case_design as workflow

    link = 'https://project.feishu.cn/y99fwz/story/detail/123'
    target = dict(product_line_id=1, biz_id='home', username='qa', version_label='V2.0.8')
    remote = []
    creates = []

    def search(**kwargs):
        assert kwargs['requirement_link'] == link
        return {'remote_total': len(remote), 'items': remote}

    def create(rule, requirement_url, title):
        assert (rule, requirement_url, title) == (target, link, '新需求')
        creates.append(title)
        raise RuntimeError('response_lost')

    monkeypatch.setattr(workflow.requirement_design, '_db', lambda: closing(sqlite3.connect(tmp_path / 'commands.db')))
    monkeypatch.setattr(workflow.case_platform, 'search_case_platform_cases', search)
    monkeypatch.setattr(workflow.agiletc, 'create_case_set', create)

    assert workflow.resolve_case_set(target, link, '新需求') is None
    assert workflow.resolve_case_set(target, link, '新需求') is None
    assert creates == ['新需求']
    remote.append({'id': '51', 'product_line_id': '1', 'requirement_link': link})
    assert workflow.resolve_case_set(target, link, '新需求') == 51
    assert creates == ['新需求']


def test_first_use_does_not_create_when_search_results_are_ambiguous(monkeypatch):
    import pytest

    from task_server.services import requirement_version_case_design as workflow

    link = 'https://project.feishu.cn/y99fwz/story/detail/123'
    target = dict(product_line_id=1, biz_id='home', username='qa', version_label='V2.0.8')
    monkeypatch.setattr(workflow.case_platform, 'search_case_platform_cases', lambda **_: {
        'remote_total': 2, 'items': [{'id': '51', 'product_line_id': '1', 'requirement_link': link}],
    })
    with pytest.raises(ValueError, match='agiletc_binding_ambiguous'):
        workflow.resolve_case_set(target, link, '新需求')


def test_first_use_calls_the_existing_http_create_contract(monkeypatch):
    import json

    from task_server.services import agiletc_requirement_sync as sync

    target = dict(product_line_id=1, biz_id='home', username='qa', version_label='V2.0.8')
    link = 'https://project.feishu.cn/y99fwz/story/detail/123'

    class Server:
        def create_case_set(self, payload):
            assert payload['requirementId'] == link
            assert payload['creator'] == 'qa' and payload['productLineId'] == 1 and payload['bizId'] == 'home'
            assert payload['description'] == '版本号：V2.0.8'
            assert json.loads(payload['caseContent'])['root']['data']['text'] == '新需求'
            return {'code': 200, 'data': 51}

    monkeypatch.setattr(sync, 'get_case_platform_client', lambda base, timeout: Server())
    assert sync.create_case_set(target, link, '新需求') == 51


def test_review_checks_cases_in_the_same_layout_as_sync(monkeypatch):
    from task_server.services import agiletc_requirement_sync as connector

    story = '7204899655'
    rule = {'case_id': 3765}
    requirements = cases()
    direct_merge = connector.merge_design

    def merge_without_wrapper(document, story, cases):
        merged = direct_merge(document, story, cases)
        merged['root']['children'] = merged['root']['children'][0]['children']
        return merged

    monkeypatch.setattr(connector, 'merge_design', merge_without_wrapper)
    monkeypatch.setattr(connector, '_verified_bound_case', lambda *args: {'name': '种草激励方案'})
    draft = merge_without_wrapper({'base': 0, 'root': connector._node('review', '种草激励方案')}, story, requirements)
    _, expected = connector._outline(draft['root'])
    monkeypatch.setattr(connector, 'persisted_outline', lambda _: ('种草激励方案', [('人工维护节点', []), *expected]))
    assert connector.verify_review_cases(rule, 'requirement', story, requirements)

    altered = merge_without_wrapper({'base': 0, 'root': connector._node('review', '种草激励方案')}, story, cases('不同预期'))
    monkeypatch.setattr(connector, 'persisted_outline', lambda _: connector._outline(altered['root']))
    assert not connector.verify_review_cases(rule, 'requirement', story, requirements)


def test_correct_reviewed_text_preserves_neighbors_and_rejects_stale_text():
    import copy
    import pytest
    from task_server.services import agiletc_requirement_sync as sync
    original = sample()
    children = original['root']['children']
    for name in ['a', 'b']:
        children.append({'data': {'id': name, 'text': '相同步骤', 'priority': 2}})
    corrected, patches = sync.reviewed_text_patch(original, {'b': ('相同步骤', '新步骤')})
    assert patches == [{'op':'replace','path':'/root/children/2/data/text','value':'新步骤'}]
    assert children[1:] == [dict(data=dict(id=n,text='相同步骤',priority=2)) for n in ['a','b']]
    assert corrected['root']['children'][2]['data']['priority'] == 2
    for bad in [{'a': ('已被别人改动', '新步骤')}, {'missing': ('相同步骤','新步骤')}, {}]:
        with pytest.raises(ValueError):
            sync.reviewed_text_patch(original, bad)
    children.append(copy.deepcopy(children[1]))
    with pytest.raises(ValueError):
        sync.reviewed_text_patch(original, {'a': ('相同步骤','新步骤')})


def test_text_patch_replay_does_not_save_again(monkeypatch):
    from task_server.services import agiletc_requirement_sync as sync
    original = sample()
    original['root']['children'].append({'data': {'id': 'one', 'text': 'old'}})
    changes={'one': ('old','new')}
    live,_=sync.reviewed_text_patch(original,changes)
    monkeypatch.setattr(sync,'_verified_bound_case',lambda *args:None)
    monkeypatch.setattr(sync.Editor,'read',lambda self:live)
    monkeypatch.setattr(sync,'persisted_outline',lambda cid:sync._outline(live['root']))
    monkeypatch.setattr(sync.Editor,'save',lambda *a,**k:1/0)
    assert sync.correct_bound_text(dict(case_id=123,username='test'),'url',original,changes)==live


def test_export_line_break_projection_requires_exact_original(monkeypatch):
    from task_server.services import agiletc_requirement_sync as a
    import pytest
    story, url = '42', 'https://project.feishu.cn/example/story/detail/42'
    target = dict(case_id=51, username='qa', biz_id='b')
    draft = [dict(cases()[0], precondition='1. 扫码；\n2. 设备空闲；\n3. 应用在前台')]
    def tree(data):
        return merge_design(sample(), story, data)
    original = tree(draft)
    folded = tree([dict(draft[0], precondition=draft[0]['precondition'].replace('\n',' '))])
    monkeypatch.setattr(a, '_verified_bound_case', lambda *args: dict(productLineId=1))
    monkeypatch.setattr(a.Editor, 'read', lambda self: original)
    monkeypatch.setattr(a.Editor, 'save', lambda *args, **kw: pytest.fail('must not save again'))
    monkeypatch.setattr(a, 'persisted_outline', lambda _: a._outline(folded['root']))
    monkeypatch.setattr(a.time, 'sleep', lambda _: None)
    receipt = a.sync_bound_case(target,url,story,draft)
    assert receipt.endswith('/1/51/undefined/0')
    assert a.readback_bound_case(target,url,story,draft) == receipt
    assert a.verify_review_cases(target,url,story,draft)
    monkeypatch.setattr(a.Editor, 'read', lambda self: folded)
    assert not a.readback_bound_case(target,url,story,draft)
    monkeypatch.setattr(a.Editor, 'read', lambda self: original)
    for bad in [dict(draft[0],precondition='1. 扫码； 2. 设备繁忙； 3. 应用在前台'),
                dict(draft[0],steps=[]),dict(draft[0],expected='其他结果')]:
        if bad['steps']:
            changed=tree([bad])
        else:
            import copy
            changed=copy.deepcopy(folded)
            changed['root']['children'][-1]['children'][0]['children'].pop()
        monkeypatch.setattr(a, 'persisted_outline', lambda _: a._outline(changed['root']))
        assert not a.readback_bound_case(target,url,story,draft)
        with pytest.raises(ValueError, match='persisted_readback_mismatch'):
            a.sync_bound_case(target,url,story,draft)
