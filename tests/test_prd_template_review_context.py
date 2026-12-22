"""Keep provenance and review all business text when Feishu flattens a PRD template."""
from copy import deepcopy

import pytest

from task_server.services import requirement_coverage as coverage


def inspect(*lines, title='客户端需求', pictures=0):
    clauses = [dict(id='P1', text='\n'.join(lines), origin='fixture')]
    original = deepcopy(clauses)
    data, notes = coverage.prd_review_text(clauses, title, pictures)
    assert clauses == original and data[0]['id'] == 'P1' and data[0]['origin'] == 'fixture'
    return data[0]['text'], notes


def test_flattened_initial_entry_and_chapter_names_are_not_test_conditions():
    lines = [
        '【飞书需求文档】【app+pad】设备装饰', '版本管理', 'V1.0', '2026.11.24', '@人员', '初版',
        '需求背景', '核心问题：入口未展示', '目标用户', '已绑定设备的用户', '用户场景', '首次打开设备详情',
        '产品目标', '至少展示 3 种选择', '原型体验', 'device_detail.png', 'device_decor.png',
        'UI设计', '待补充', '需求范围', '需求内容', '设备离线时是否展示？',
    ]
    text, notes = inspect(*lines, title='机器装扮模块', pictures=2)
    recorded = {2,3,4,5,6,7,9,11,13,15,18,20,21}
    assert set(notes) == {f'P1.{index}' for index in recorded}
    assert all(line in text for index,line in enumerate(lines,1) if index not in recorded)
    assert [line for line in text.splitlines() if line.strip()] == [
        line for index,line in enumerate(lines,1) if index not in recorded]
    assert text.splitlines()[15] == 'device_detail.png'
    assert '待补充' in coverage.source_units(text)


def test_structured_versions_retain_change_descriptions_questions_and_business_dates():
    text, notes = inspect('【app/pad】设备异常分级展示需求', '版本管理', '版本', '日期', '修改人', '修改内容',
                          'V1.0', '2026.12.7', '@人员', '初版：固件异常两级展示及完整映射',
                          'V1.1', '2026.12.08', '@甲', '新增 3 种告警，持续 30 秒是否降级？',
                          '需求背景', 'V1.2', '2026.12.09', '@乙', '初版', '显示 2 秒')
    assert all(f'P1.{i}' in notes for i in (2,3,4,5,6,7,8,9,11,12,13,15))
    assert not set(notes).intersection(f'P1.{i}' for i in (1,10,14,16,17,18,19,20))
    assert '初版：固件异常两级展示及完整映射' in text
    assert '新增 3 种告警，持续 30 秒是否降级？' in text
    assert 'V1.2\n2026.12.09\n@乙\n初版\n显示 2 秒' in text


def test_only_known_header_after_matching_template_section_is_layout():
    text, notes = inspect('需求背景', '要求最多 2 个', '需求范围', '范围', '说明', '应用', 'Android 和 iOS',
                          '需求详情', '模块', '需求详情', '图示', '异常分级', '入口显示', '流程.jpg')
    assert all(f'P1.{index}' in notes for index in (1,3,4,5,8,9,10,11))
    assert '要求最多 2 个' in text and '异常分级\n入口显示\n流程.jpg' in text
    text, notes = inspect('按钮文案', '模块', '需求内容', '页面', '展示')
    assert not notes and '模块\n需求内容\n页面' in text


@pytest.mark.parametrize('version,day,author', [
    ('V1.0', '2026.2.29', '@张三'), ('V1.0', '2026.11.24 起展示', '@张三'),
    ('V1.0 后隐藏', '2026.12.1', '@甲'), ('V1.0', '2026.12.1', '用户组'),
    ('V1.0', '2026.12.1', '@用户可申请吗？'), ('V1.0', '2026.12.1', '@张三 3 次'),
])
def test_incomplete_or_nonregistration_fields_stay_visible(version,day,author):
    text, notes = inspect('版本管理',version,day,author,'初版','必须显示 2 次')
    assert not notes and text.splitlines()[1:5] == [version,day,author,'初版']


def test_a_single_business_line_after_metadata_still_gets_statement_review():
    text, notes = inspect('版本管理','V1.0','2024.2.29','@张三','初版','超过 7 天自动取消')
    assert set(notes)=={f'P1.{i}' for i in range(1,6)}
    assert coverage.source_units(text)==['超过 7 天自动取消']


def test_do_not_erase_a_whole_source_or_use_one_clause_to_drop_metadata_in_another():
    docs = [dict(id='P1',text='版本管理\nV1.0\n2024.2.29\n@甲\n初版'),
            dict(id='P2',text='产品目标\n目标用户\n2026.11.24\n用户场景？'),
            dict(id='P3',text='【PRD 文档表格 · 需求范围 第 2 行】模块 ｜ 需求详情 ｜ 图示\n需求背景')]
    result, trace = coverage.prd_review_text(docs, '客户端', 0)
    assert result==docs and not trace


def archive(headings, start=1):
    return [dict(id=f'V{start+i}', kind='prd_image', sha256=f'{i+1:064x}',
                 caption=f'PRD 内嵌图片 {i+1} · {heading}') for i,heading in enumerate(headings)]


def documents(*blocks, title='【app+pad】设备装饰', change='初版'):
    registration = [title,'版本管理','版本','日期','修改人','修改内容','V1.0','2026.11.24','@甲乙丙',change]
    return [dict(id=f'P{i+1}', text='\n'.join((registration if not i else []) + block))
            for i,block in enumerate(blocks)]


def prototype_docs():
    return documents(['原型体验','device_detail.png','device_decor.png','UI设计','待补充',
                      '需求范围','范围','说明','用户端','适用两种机型','需求内容','模块','需求内容','页面',
                      '点击后可以返回','device_detail.png','device_decor.png'],
                     ['后台配置','image.png','入口是否可见？','image.png'])


def test_verified_archive_binds_file_lines_to_actual_v_ids_after_figma_without_editing_sources():
    docs = prototype_docs()
    pictures = archive(['原型体验']*2 + ['需求内容']*4, start=4)
    original = deepcopy((docs,pictures))
    result, notes = coverage.prd_review_text(docs,'机器装扮模块',6,prd_images=pictures)
    assert (docs,pictures)==original
    assert notes['P1.1']=='文档标题'
    for index,line in enumerate(['P1.12','P1.13','P1.26','P1.27','P2.2','P2.4'],4):
        assert notes[line]==f'V{index}'
    assert all('.png' not in row['text'] for row in result)
    assert result[0]['text'].splitlines()[14]=='待补充'
    assert coverage.source_units(result[1]['text'])==['后台配置','入口是否可见？']


@pytest.mark.parametrize('ext', ['png','jpg'])
def test_feishu_generated_image_tokens_can_follow_archived_headings_across_clauses(ext):
    files = [f'img_v3_02185_56f62663-9122-4c83-ab19-06009c59e80{i}g.{ext}' for i in range(4)]
    docs = documents(['原型体验',*files,'UI设计','待补充'],
                     ['其他条件','页面展示与联动规则','一二级异常同时展示总表','image.png',
                      '异常时长为 3 秒','image.png','image.png'],
                     title='【app/pad】EPONE设备异常分级展示需求',change='初版：固件异常两级展示及完整映射')
    images = archive(['原型体验']*4+['页面展示与联动规则']*3)
    result, trace = coverage.prd_review_text(docs,'客户端侧异常分级展示',7,prd_images=images)
    assert trace['P1.1']=='文档标题'
    assert [trace[f'P1.{i}'] for i in (12,13,14,15)]==['V1','V2','V3','V4']
    assert [trace[f'P2.{i}'] for i in (4,6,7)]==['V5','V6','V7']
    assert '初版：固件异常两级展示及完整映射' in result[0]['text']
    assert '待补充' in result[0]['text'] and '异常时长为 3 秒' in result[1]['text']
    assert '一二级异常同时展示总表' in result[1]['text']


@pytest.mark.parametrize('fault', ['count','kind','sha','id','order','heading','ordinal','ambiguous_name',
                                    'missing_registration','wrong_version','captioned','token','body','cross_document'])
def test_never_guess_a_partial_mapping_or_drop_ordinary_filenames(fault):
    docs = prototype_docs()
    images = archive(['原型体验']*2+['需求内容']*4)
    if fault=='count':
        images.pop()
    elif fault=='kind':
        images[0]['kind']='figma'
    elif fault=='sha':
        images[1]['sha256']='123'
    elif fault=='id':
        images[1]['id']='V1'
    elif fault=='order':
        images[2]['id']='V7'
    elif fault=='heading':
        images[0]['caption']='PRD 内嵌图片 1 · 需求范围'
    elif fault=='ordinal':
        images[1]['caption']='PRD 内嵌图片 1 · 原型体验'
    elif fault=='ambiguous_name':
        docs[0]['text']=docs[0]['text'].replace('device_detail.png','example_upload.png',1)
    elif fault=='missing_registration':
        docs[0]['text']=docs[0]['text'].replace('版本管理','用户头像')
    elif fault=='wrong_version':
        docs[0]['text']=docs[0]['text'].replace('2026.11.24','2026.2.30')
    elif fault=='captioned':
        docs[0]['text']=docs[0]['text'].replace('device_detail.png','必须保存为 device_detail.png',1)
    elif fault=='token':
        docs[0]['text']=docs[0]['text'].replace('device_detail.png','img_v3_123.png')
    elif fault=='body':
        docs[0]['text']='【飞书需求描述】'+docs[0]['text']
    else:
        docs[1]['text']='【关联需求文档】\n'+docs[1]['text']
    result, notes = coverage.prd_review_text(docs,'主题',6,prd_images=images)
    assert not any(note.startswith('V') for note in notes.values())
    assert result[0]['text'].count('.png') == 4


@pytest.mark.parametrize('title', ['【app+pad】设备装饰需要登录','【app/pad】7天后隐藏','【app+pad】禁止进入',
                                   '【APP/PAD】是否显示？','【app+pad】点击后切换','【app+pad】登录才可用',
                                   '【app+pad】仅显示一次','通知规则'])
def test_scope_badge_is_not_permission_to_drop_an_assertion(title):
    docs = prototype_docs()
    docs[0]['text']=docs[0]['text'].replace('【app+pad】设备装饰',title)
    images = archive(['原型体验']*2+['需求内容']*4)
    result, notes = coverage.prd_review_text(docs,'设备主题',6,prd_images=images)
    assert result[0]['text'].splitlines()[0]==title and 'P1.1' not in notes


@pytest.mark.parametrize('label',['离线禁用入口','自动开启提醒','满三件赠送优惠券','必须登录','同意后继续','是否显示？'])
def test_even_an_exact_match_with_the_task_title_must_keep_scoped_rules(label):
    title = '【app+pad】' + label
    docs = prototype_docs()
    docs[0]['text'] = docs[0]['text'].replace('【app+pad】设备装饰',title)
    images = archive(['原型体验']*2+['需求内容']*4)
    result, notes = coverage.prd_review_text(docs,title,6,prd_images=images)
    assert result[0]['text'].splitlines()[0]==title and 'P1.1' not in notes
