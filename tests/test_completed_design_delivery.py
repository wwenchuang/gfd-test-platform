"""No real Feishu or AgileTC calls. Assert on writes, not just receipt labels."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from task_server.services import completed_design_delivery as delivery


CFG = dict(project_key='p', work_item_type_key='story', figma_field='art')
TARGET = dict(product_line_id=3, biz_id='team', username='qa', create_for_version='52',
              version_label='V2.0.8')
POLICY = dict(case_link_fields=['all_cases', 'smoke_cases'], agiletc=TARGET)
CASES = [dict(id='c1', title='成功次数', precondition='已登录', steps=['打印五次'], expected='达标',
              source_refs=['PRD.9'])]
REQ = 'https://project.feishu.cn/space/story/detail/123'
OLD = 'https://qa-agiletc.gongfudou.com/caseManager/3/12/undefined/0'
URL = 'http://qa-agiletc.gongfudou.com/caseManager/3/51/undefined/0'


@pytest.fixture
def env(monkeypatch, tmp_path):
    a = delivery.agiletc
    root = a._node(REQ, '活动')
    item = dict(id=123, project_key='p', simple_name='space', name='活动', fields=[
        dict(field_key='all_cases', field_value={'link': OLD, 'text': '旧占位'}),
        dict(field_key='smoke_cases', field_value='https://other.invalid/private'),
        dict(field_key='planning_version', field_value=[52, 53])])
    e = SimpleNamespace(item=item, doc=dict(base='0', root=root), writes=[], visible=True, after_save=None,
                        partial=False, lost_ack=False, bad_export=False)
    e.digest = lambda: delivery.inspect_links(CFG, '123', POLICY, item)['fields_digest']
    e.original = e.digest()
    e.run = lambda: delivery.deliver(CFG, '123', POLICY, {}, CASES, lambda: deepcopy(item), e.original)

    e.row = dict(id=51, requirementId=REQ, productLineId=3)
    e.details = dict(e.row, biz=[dict(bizId='team', select=True)])
    e.pages = []

    def query(base, path, params, *, timeout):
        assert base == delivery.case_platform.DEFAULT_CASE_PLATFORM_BASE_URL and timeout == 8
        if path == '/api/case/detail':
            assert params == {'caseId': '51'}
            return dict(code=200, data=deepcopy(e.details))
        assert path == '/api/case/list'
        assert params == dict(pageSize=2, pageNum=1, productLineId='3', caseType=0, channel=1,
                              bizId='root', requirementId=REQ)
        if e.pages:
            return e.pages.pop(0)
        return dict(code=200, data=dict(total=int(e.visible), dataSources=[deepcopy(e.row)] if e.visible else []))

    def create(target, url, title):
        assert target == TARGET and url == REQ and title == '活动'
        e.writes.append('create')
        e.visible = True
        return 51

    class FakeEditor:
        def __init__(self, case_id, user):
            assert (case_id, user) == (51, 'qa')

        def read(self):
            return deepcopy(e.doc)

        def save(self, before, merged):
            assert before == e.doc
            e.writes.append('save')
            e.doc = deepcopy(merged)
            if e.after_save:
                e.after_save()

    def put(path, payload, *, headers):
        assert path == '/open_api/p/work_item/story/123' and list(payload) == ['update_fields']
        e.writes.append('put')
        for field in payload['update_fields']:
            assert field['field_value'] == URL and field['field_key'] in POLICY['case_link_fields']
            old = next(row for row in item['fields'] if row['field_key'] == field['field_key'])
            old['field_value'] = dict(link=URL, text=URL)
            if e.partial:
                break
        if e.lost_ack:
            raise delivery.project.ProjectUnavailable('lost')
        return {'err_code': 0}

    monkeypatch.setattr(delivery.flow.requirement_design, '_root', lambda: tmp_path)
    monkeypatch.setattr(delivery.case_platform, '_json_get', query)
    monkeypatch.setattr(a, 'create_case_set', create)
    monkeypatch.setattr(a, 'Editor', FakeEditor)
    monkeypatch.setattr(a, 'persisted_outline', lambda case_id: ('stale', []) if e.bad_export else a._outline(e.doc['root']))
    monkeypatch.setattr(delivery.time, 'sleep', lambda delay: None)
    monkeypatch.setattr(delivery.project, 'project_put_item', put)
    monkeypatch.setattr(delivery.project, 'project_put_node', lambda *a, **k: pytest.fail('node write'))
    monkeypatch.setattr(delivery.project, 'project_post', lambda *a, **k: pytest.fail('unexpected post'))
    return e


def test_inspection_hides_untrusted_fields_and_pins_even_label_edits(env):
    info = delivery.inspect_links(CFG, '123', POLICY, env.item)
    assert info == dict(existing_links=[OLD], field_count=2, hidden_count=1, fields_digest=env.original)
    assert len(env.original) == 64 and 'private' not in repr(info)
    env.item['fields'].reverse()
    assert env.digest() == env.original
    env.item['fields'][2]['field_value']['text'] = 'changed'
    assert env.digest() != env.original


@pytest.mark.parametrize('existing', [False, True])
def test_placeholder_never_selects_target_and_replay_is_read_only(env, existing):
    env.visible = existing
    assert env.run() == dict(agiletc_url=URL, case_count=1)
    assert '材料依据' not in str(env.doc) and '成功次数' in str(env.doc)
    assert env.run()['agiletc_url'] == URL
    assert env.writes == ([] if existing else ['create']) + ['save', 'put']


def test_lost_feishu_ack_recovered_by_readback(env):
    env.lost_ack = True
    assert env.run()['agiletc_url'] == URL
    assert env.writes == ['save', 'put']


def test_partial_fields_require_fresh_preview_and_do_not_repeat_agiletc_write(env):
    env.partial = True
    with pytest.raises(ValueError, match='feishu_case_link_unverified'):
        env.run()
    with pytest.raises(ValueError, match='design_case_link_changed'):
        env.run()
    env.original = env.digest()
    env.partial = False
    assert env.run()['case_count'] == 1
    assert env.writes == ['save', 'put', 'put']


@pytest.mark.parametrize('when', ['preview', 'after_save'])
def test_field_change_is_not_overwritten(env, when):
    def alter():
        env.item['fields'][1]['field_value'] = 'another'
    if when == 'preview':
        alter()
        env.visible = False
    else:
        env.after_save = alter
    with pytest.raises(ValueError, match='design_case_link_changed'):
        env.run()
    assert env.writes == ([] if when == 'preview' else ['save'])


def test_nonempty_manual_case_set_is_protected(env):
    env.doc['root']['children'].append(delivery.agiletc._node('human', '人工确认'))
    with pytest.raises(ValueError, match='agiletc_content_conflict'):
        env.run()
    assert not env.writes


def test_outdated_export_never_updates_feishu(env):
    env.bad_export = True
    with pytest.raises(ValueError, match='agiletc_persisted_readback_mismatch'):
        env.run()
    assert 'put' not in env.writes


EMPTY = dict(code=200, data=dict(total=0, dataSources=[]))


@pytest.mark.parametrize('bad', [
    None, [], {}, {'code': 403}, dict(code=200), dict(code=200, data=None), dict(code=200, data={}),
    dict(code=200, data={'total': 0}), dict(code=200, data={'dataSources': []}),
    dict(code=200, data={'total': 0, 'dataSources': None}),
    dict(code=200, data={'total': '?', 'dataSources': 'invalid'}),
    dict(code=200, data={'total': False, 'dataSources': []}),
    dict(code=200, data={'total': 0.0, 'dataSources': []}),
    dict(code=200, data={'total': -1, 'dataSources': []}),
    dict(code=200, data={'total': 0, 'dataSources': [None]}),
    dict(code=200, data={'total': 1, 'dataSources': []}),
    dict(code=200, data={'total': 1, 'dataSources': [dict(id=True)]}),
    dict(code=200, data={'total': 1, 'dataSources': [dict(id=51), dict(id=51)]}),
    dict(code=200, data={'total': 2, 'dataSources': [dict(id=51)]}),
    dict(code=200, data={'total': 1, 'dataSources': [dict(id=51, requirementId=REQ+'4')]}),
    dict(code=200, data={'total': 1, 'dataSources': [dict(id=51, productLineId=4)]}),
])
@pytest.mark.parametrize('first_empty', [False, True])
def test_ambiguous_or_unavailable_search_never_creates_or_overwrites(env, first_empty, bad):
    env.visible = False
    env.pages = ([EMPTY] if first_empty else []) + [bad]
    with pytest.raises(ValueError, match='^agiletc_binding_(ambiguous|unverified)$'):
        env.run()
    assert not env.writes and not env.pages
    # A malformed response must not even reserve a future create.
    assert env.run()['case_count'] == 1
    assert env.writes == ['create', 'save', 'put']


@pytest.mark.parametrize('failure', [delivery.case_platform.CasePlatformError, TimeoutError])
@pytest.mark.parametrize('first_empty', [False, True])
def test_search_error_never_reserves_or_leaks_technical_details(env, monkeypatch, failure, first_empty):
    def faulty(*_args, **_kwargs):
        if env.pages:
            return env.pages.pop(0)
        raise failure('sensitive exception details')

    env.visible = False
    env.pages = [EMPTY] if first_empty else []
    with monkeypatch.context() as m:
        m.setattr(delivery.case_platform, '_json_get', faulty)
        with pytest.raises(ValueError, match='^agiletc_binding_unverified$'):
            env.run()
    assert not env.writes and not env.pages
    assert env.run()['case_count'] == 1
    assert env.writes == ['create', 'save', 'put']


@pytest.mark.parametrize('wrong', [
    dict(requirementId=REQ + '4'), dict(productLineId=4), dict(id=12),
    dict(biz=[dict(bizId='team', select=False)]),
])
def test_detail_must_prove_scope_even_for_short_rows(env, wrong):
    env.row = dict(id='51')
    env.details.update(wrong)
    with pytest.raises(ValueError, match='agiletc_scope_mismatch'):
        env.run()
    assert not env.writes


def test_case_appears_between_searches(env):
    env.pages = [EMPTY, dict(code='200', data=dict(total='1', dataSources=[dict(id='51')]))]
    assert env.run()['case_count'] == 1
    assert env.writes == ['save', 'put']


@pytest.mark.parametrize('first', ['normal', 'correction'])
def test_creation_reservation_is_shared_and_lost_ack_recovered(env, monkeypatch, first):
    env.visible = False

    def lost(*_):
        env.writes.append('create')
        raise RuntimeError('lost')

    monkeypatch.setattr(delivery.agiletc, 'create_case_set', lost)

    def correction():
        with pytest.raises(ValueError, match='agiletc_creation_pending'):
            env.run()

    def normal():
        assert delivery.flow.resolve_case_set(TARGET, REQ, '活动') is None

    for run in ((normal, correction) if first == 'normal' else (correction, normal)):
        run()
    assert env.writes == ['create']
    env.visible = True
    assert env.run()['case_count'] == 1
    assert env.writes == ['create', 'save', 'put']


@pytest.mark.parametrize('record', ['row', 'details'])
@pytest.mark.parametrize('field,value', [
    ('description', '版本号：V2.0.7\n备注'), ('description', '版本号: 2.0.80'),
    ('description', '版本号：V2.0.8\n版本: v2.0.7'), ('description', 'Ver 2.0.7'),
    ('description', '智小白3D V2.0.7'), ('description', 'v2.0.7'),
    ('title', '智小白3D-V2.0.7 活动'), ('title', '活动（版本号：2.0.7）'),
])
def test_conflicting_release_is_never_written(env, record, field, value):
    getattr(env, record)[field] = value
    with pytest.raises(ValueError, match='agiletc_scope_mismatch'):
        env.run()
    assert not env.writes


@pytest.mark.parametrize('description', [
    '版本号：V2.0.8\n备注：从 V2.0.7 升级', '测试时间 2026.12.16', '测试5次，参数2.0', None,
])
def test_unrelated_numbers_do_not_override_release(env, description):
    env.details.update(title='智小白3D-V2.0.8 活动', description=description)
    assert env.run()['case_count'] == 1
    assert env.writes == ['save', 'put']


def test_release_drift_after_agiletc_save_prevents_feishu_update(env):
    env.after_save = lambda: env.details.update(description='版本号：V2.0.7')
    with pytest.raises(ValueError, match='agiletc_scope_mismatch'):
        env.run()
    assert env.writes == ['save']


def test_corrupt_postsave_list_blocks_feishu_update(env):
    env.after_save = lambda: env.pages.append(dict(code=200, data=None))
    with pytest.raises(ValueError, match='agiletc_binding_unverified'):
        env.run()
    assert env.writes == ['save']


@pytest.mark.parametrize('key', ['description', 'planning_version', 'art', 'all_cases', 'bad/key'])
def test_bad_policy_field_never_written(env, key):
    with pytest.raises(ValueError):
        delivery.inspect_links(CFG, '123', dict(POLICY, case_link_fields=['all_cases', key]), env.item)
    assert not env.writes


def test_repeated_fields_do_not_get_treated_as_empty(env):
    env.item['fields'].append(dict(env.item['fields'][0]))
    with pytest.raises(ValueError):
        env.run()
    assert not env.writes


def test_missing_version_or_invalid_story_blocks_before_agiletc(env):
    env.item['fields'][2]['field_value'] = [53]
    with pytest.raises(ValueError):
        env.run()
    env.item['id'] = 999
    with pytest.raises(ValueError):
        env.run()
    assert not env.writes


@pytest.mark.parametrize('slug', [None, '', 'a/x', 'a?test'])
def test_invalid_story_slug_cannot_be_used_as_a_requirement_link(env, slug):
    env.item['simple_name'] = slug
    with pytest.raises(ValueError, match='agiletc_scope_mismatch'):
        env.run()
    assert not env.writes


@pytest.mark.parametrize('invalid', [dict(steps='单条字符串'), dict(expected=''), dict(id=None)])
def test_blank_or_malformed_cases_cannot_reserve_a_set(env, invalid):
    env.visible = False
    with pytest.raises(ValueError, match='invalid_agiletc_cases'):
        delivery.deliver(CFG, '123', POLICY, {}, [dict(CASES[0], **invalid)], lambda: env.item, env.original)
    assert not env.writes


def test_late_agiletc_edit_cannot_result_in_a_verified_delivery(env, monkeypatch):
    original = delivery.project.project_put_item

    def put(*a, **k):
        original(*a, **k)
        env.doc['root']['children'].append(delivery.agiletc._node('late', '补充'))

    monkeypatch.setattr(delivery.project, 'project_put_item', put)
    with pytest.raises(ValueError, match='agiletc_persisted_readback_mismatch'):
        env.run()
    assert env.writes == ['save', 'put']
    with pytest.raises(ValueError, match='agiletc_content_conflict'):
        env.run()
    assert env.writes == ['save', 'put']


def test_agiletc_empty_editor_trailing_space_export_and_replay(env, monkeypatch):
    # The exporter drops a trailing ASCII space from the Feishu-derived root only.
    a = delivery.agiletc
    env.item['name'] = env.doc['root']['data']['text'] = '活动 '
    def exported(_):
        name, children = a._outline(env.doc['root'])
        return name.rstrip(' '), children
    monkeypatch.setattr(a, 'persisted_outline', exported)
    assert env.run() == dict(agiletc_url=URL, case_count=1)
    assert env.run() == dict(agiletc_url=URL, case_count=1)
    assert env.writes == ['save','put']
    assert env.item['name'] == env.doc['root']['data']['text'] == '活动 '


@pytest.mark.parametrize('heading,story,persisted', [
    ('活动 ', '活动', '活动'), (' 活动', ' 活动', '活动'),
    ('活 动 ', '活 动 ', '活动'), ('活动 ', '活动 ', '别的活动'),
    ('活动\\t', '活动\\t', '活动')])
def test_root_title_exception_is_not_general_fuzzy_matching(env, monkeypatch, heading, story, persisted):
    env.item['name'] = story
    env.doc['root']['data']['text'] = heading
    monkeypatch.setattr(delivery.agiletc, 'persisted_outline', lambda _: (persisted, []))
    with pytest.raises(ValueError, match='agiletc_persisted_readback_mismatch'):
        env.run()
    assert not env.writes


def test_exported_child_difference_never_ignored_for_trailing_root(env, monkeypatch):
    a = delivery.agiletc
    env.item['name'] = env.doc['root']['data']['text'] = '活动 '
    def exported(_):
        _, children = a._outline(env.doc['root'])
        if children:
            children[0] = (children[0][0]+' ',children[0][1])
        return '活动', children
    monkeypatch.setattr(a, 'persisted_outline', exported)
    with pytest.raises(ValueError, match='agiletc_persisted_readback_mismatch'):
        env.run()
    assert env.writes == ['save']


def test_new_case_title_trim_does_not_change_raw_feishu_name(env):
    env.item['name'] = '活动 '
    env.visible = False
    assert env.run()['case_count'] == 1
    assert env.item['name'] == '活动 ' and env.writes == ['create','save','put']


def _first_case(doc):
    first = doc['root']['children'][0]
    return first['children'][0] if first['data']['text'] == '测试工作台生成用例' else first


def _step_export(env, monkeypatch, change=None, changed_editor=False):
    a = delivery.agiletc
    monkeypatch.setitem(CASES[0], 'steps', ['核对 Download failed:  前缀。', '对照状态'])
    before = a.merge_design(env.doc, '123', [dict(CASES[0], source_refs=[])])
    env.doc = deepcopy(before)

    def exported(_):
        copy = deepcopy(before)
        case = _first_case(copy)
        steps = case['children'][1]['children']
        steps[0]['data']['text'] = '核对 Download failed: 前缀。'
        if change:
            change(case, steps)
        if changed_editor:
            _first_case(env.doc)['children'][1]['children'][0]['data']['text'] = '已被他人修改'
        return a._outline(copy['root'])

    monkeypatch.setattr(a, 'persisted_outline', exported)


def test_internal_step_spacing_requires_exact_editor_on_retry(env, monkeypatch):
    _step_export(env, monkeypatch)
    assert env.run()['case_count'] == 1
    assert env.run()['agiletc_url'] == URL
    assert env.writes == ['put']
    assert _first_case(env.doc)['children'][1]['children'][0]['data']['text'] == CASES[0]['steps'][0]


@pytest.mark.parametrize('bad', ['核对 Download failed:前缀。', '核对 Download failed: 前缀',
                                  '核对 Download failed:\t前缀。', '核对 download failed: 前缀。',
                                  '核对 Download failed: 前缀。 ', '核对 Download failed:　前缀。'])
def test_step_export_preserves_words_and_spacing_boundaries(env, monkeypatch, bad):
    _step_export(env, monkeypatch, lambda c, s: s[0]['data'].update(text=bad))
    with pytest.raises(ValueError, match='agiletc_persisted_readback_mismatch'):
        env.run()
    assert not env.writes


@pytest.mark.parametrize('change', [
    lambda c,s: s.reverse(), lambda c,s: s.pop(),
    lambda c,s: c['data'].update(text='新用例'),
    lambda c,s: c['children'][2]['children'][0]['data'].update(text='新预期'),
    lambda c,s: c['children'][0]['children'][0]['data'].update(text='新条件')])
def test_step_export_preserves_complete_structure(env, monkeypatch, change):
    _step_export(env, monkeypatch, change)
    with pytest.raises(ValueError, match='agiletc_persisted_readback_mismatch'):
        env.run()
    assert not env.writes


def test_step_export_does_not_mask_intervening_edit(env, monkeypatch):
    _step_export(env, monkeypatch, changed_editor=True)
    with pytest.raises(ValueError, match='agiletc_content_conflict'):
        env.run()
    assert not env.writes


def test_step_export_after_put_still_requires_identical_editor(env, monkeypatch):
    _step_export(env, monkeypatch)
    put = delivery.project.project_put_item

    def changed(*args, **kwargs):
        result = put(*args, **kwargs)
        _first_case(env.doc)['children'][1]['children'][0]['data']['text'] = '核对 Download failed: 前缀。'
        return result

    monkeypatch.setattr(delivery.project, 'project_put_item', changed)
    with pytest.raises(ValueError, match='agiletc_content_conflict'):
        env.run()
    assert env.writes == ['put']
