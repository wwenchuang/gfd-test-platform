"""A filename or an attribution can be reviewed as context, never as a verdict."""
from copy import deepcopy

import pytest

from task_server.services import requirement_coverage as coverage


def image(i, heading='原型体验'):
    return dict(id=f'V{24+i}', kind='prd_image', sha256=f'{i:064x}',
                caption=f'PRD 内嵌图片 {i} · {heading}')


def docs(*blocks):
    return [dict(id=f'P{i}', text=block) for i, block in enumerate(blocks, 1)]


def candidates(rows, images=(), reviewed=None):
    body = rows if reviewed is None else reviewed
    before = deepcopy((rows, body, images))
    notes = coverage.prd_review_candidates(rows, body, images)
    assert before == (rows, body, images)
    return {key: note['sources'] for key, note in notes.items() if note['reason']}


def test_exported_prototype_names_stay_in_text_and_match_archive_after_figma():
    rows = docs('【EPONE】设置优化＋灯语优化需求\n原型体验\nafter-01-device.png',
                '修改后1：当前设备新增耗材颜色\nimage.png\nafter-03-air.png\n修改后3：空气净化独立页\n'
                'after-04-lights.png\n修改后4：灯光设置与灯语展示')
    images = [image(i) for i in range(1, 5)]
    reviewed, trace = coverage.prd_review_text(rows, '更多设置菜单优化', 4, prd_images=images)
    assert not trace and reviewed == rows
    assert candidates(rows, images, reviewed) == {
        'P1.3': ['P1', 'V25'], 'P2.2': ['P2', 'V26'],
        'P2.3': ['P2', 'V27'], 'P2.5': ['P2', 'V28']}


def test_visible_indices_track_masked_template_and_split_sentences():
    rows = docs('原型体验\n页签一；页签二\nimage.png\n页面展示与联动规则\nimage.png\n蓝框显示异常')
    reviewed = docs('\n页签一；页签二\nimage.png\n页面展示与联动规则\nimage.png\n蓝框显示异常')
    assert candidates(rows, [image(1), image(2, '页面展示与联动规则')], reviewed) == {
        'P1.3': ['P1', 'V25'], 'P1.5': ['P1', 'V26']}


@pytest.mark.parametrize('fault', ['foreign', 'image_count', 'same_id', 'bad_sha', 'wrong_order', 'wrong_caption',
                                    'row_caption', 'missing_heading', 'upload', 'business_name', 'wrong_number',
                                    'unknown', 'title_twice', 'changed_review', 'unverified_title', 'wrong_kind'])
def test_image_metadata_needs_its_own_proof(fault):
    rows = docs('原型体验\nafter-03-air.png\n修改后3：空气净化独立页\nimage.png')
    images = [image(1), image(2)]
    text = rows[0]['text']
    review = None
    if fault == 'foreign':
        text += '\n【关联需求文档】'
    elif fault == 'image_count':
        images.pop()
    elif fault == 'same_id':
        images[1]['id'] = 'V25'
    elif fault == 'bad_sha':
        del images[1]['sha256']
    elif fault == 'wrong_order':
        images[1]['caption'] = images[0]['caption']
    elif fault == 'wrong_caption':
        images[1]['caption'] += '甲'
    elif fault == 'row_caption':
        images[0]['caption'] += ' · 文档表格第 1 行第 3 列'
    elif fault == 'missing_heading':
        text = text.replace('原型体验', '正文')
    elif fault == 'upload':
        text = text.replace('原型体验', '原型体验\n只允许上传以下附件')
    elif fault == 'business_name':
        text = text.replace('image.png', '必须保存为 image.png')
    elif fault == 'wrong_number':
        text = text.replace('修改后3', '修改后1')
    elif fault == 'unknown':
        text = text.replace('after-03-air.png', 'my_file.png')
    elif fault == 'title_twice':
        text += '\n原型体验'
    elif fault == 'changed_review':
        review = docs(text.replace('空气净化', '灯光'))
    elif fault == 'unverified_title':
        text = text.replace('原型体验', '正文')
        images = [image(1, '正文'), image(2, '正文')]
    else:
        images[1]['kind'] = 'figma'
    assert candidates(docs(text), images, review) == {}


SOURCE = '来源：3. G-code 下载、TF 卡和打印准备'


def attribution_rows(label=SOURCE):
    return docs(f'下载资源繁忙。{label}\n重新下发任务\n文件无法读取。{label}\n联系客服',
                '【PRD 文档表格 · 异常映射 第 1 行】错误码 ｜ 发生条件 ｜ 建议\n'
                f'【PRD 文档表格 · 异常映射 第 2 行】ErrorA ｜ 下载资源繁忙。{label} ｜ 重新下发任务\n'
                f'【PRD 文档表格 · 异常映射 第 3 行】ErrorB ｜ 文件无法读取。{label} ｜ 联系客服')


def test_repeated_chapter_titles_are_candidates_only_in_prose_not_business_rows():
    rows = attribution_rows()
    assert candidates(rows) == {'P1.2': ['P1'], 'P1.5': ['P1']}
    assert candidates(rows[:1]) == {}
    for i, label in enumerate(('打印流、暂停恢复和断电续打', '业务失败与命令错误', '容易被判成打印失败的消息'), 4):
        assert candidates(attribution_rows(f'来源：{i}. {label}')) == {'P1.2': ['P1'], 'P1.5': ['P1']}


@pytest.mark.parametrize('label', ['来源：3. 必须下载后继续', '来源：3. 下载时显示说明', '来源：3. 仅限三次',
                                    '来源：3. 5 秒内完成', '来源：3. G-code 下载？', '请查看来源：3. 打印准备',
                                    '来源：打印准备', '来源：3. 点击下载', '来源：3. 打印准备，默认启用'])
def test_repeated_conditions_are_not_attribution(label):
    assert not candidates(attribution_rows(label))


@pytest.mark.parametrize('fault', ['wrong_column', 'same_record', 'wrong_text', 'mixed', 'instruction'])
def test_repetition_never_suffices_without_independent_rows(fault):
    rows = attribution_rows()
    if fault == 'wrong_column':
        rows[1]['text'] = rows[1]['text'].replace('发生条件', '用户提示文案')
    elif fault == 'same_record':
        rows[1]['text'] = rows[1]['text'].replace('第 3 行', '第 2 行')
    elif fault == 'wrong_text':
        rows[1]['text'] = rows[1]['text'].replace('文件无法读取', '文件无法下载')
    elif fault == 'mixed':
        rows[0]['text'] += '\n【关联需求文档】'
    else:
        rows[0]['text'] = rows[0]['text'].replace('文件无法读取。', '页面文案。')
    assert not candidates(rows)


def test_standalone_attribution_requires_the_just_preceding_cell_description():
    rows = attribution_rows()
    rows[0]['text'] = rows[0]['text'].replace('。来源', '。\n来源')
    rows[1]['text'] = rows[1]['text'].replace('。来源', '。 来源')
    assert candidates(rows) == {'P1.2': ['P1'], 'P1.5': ['P1']}
    rows[0]['text'] = rows[0]['text'].replace('。\n来源', '。\n用户提示\n来源')
    assert not candidates(rows)


@pytest.mark.parametrize('fault', ['reversed', 'repeat', 'equivocal'])
def test_ambiguous_repeated_attribution_rows_must_stay_pending(fault):
    rows = attribution_rows()
    if fault == 'reversed':
        rows[0]['text'] = rows[0]['text'].replace('下载资源繁忙', 'X').replace('文件无法读取', '下载资源繁忙').replace('X', '文件无法读取')
    elif fault == 'repeat':
        rows[0]['text'] += f'\n文件无法读取。{SOURCE}'
    else:
        rows[1]['text'] += '\n' + rows[1]['text'].splitlines()[-1].replace('第 3 行', '第 4 行')
    assert not candidates(rows)


@pytest.mark.parametrize('decision', ['uncertain', 'context'])
def test_still_requires_explicit_review_and_never_creates_an_image_rule(monkeypatch, decision):
    from task_server.services import requirement_design_model as model

    rows = docs('原型体验\nimage.png\n蓝框显示二级异常')
    layout = coverage.prd_review_candidates(rows, rows, [image(1)])
    rules = [dict(id='P1-1', source='P1', text='蓝框显示二级异常', kind='text', domain='app'),
             dict(id='P1-2', source='P1', text='原型体验', kind='text', domain='operations'),
             dict(id='V25-1', source='V25', text='二级异常图示', kind='text', domain='app')]

    def answer(*args, **kwargs):
        return {'links': {'P1.2': decision}}, {}, 'offline'

    monkeypatch.setattr(model, '_call', answer)
    output, receipt = model._reconcile_prd_sources_chunked(
        'offline', rows, rules, verify_sources=True, layout=layout)
    assert output == rules and receipt['checked'] == 3
    assert receipt['completed'] == (decision == 'context')
    if receipt['completed']:
        assert receipt['decisions']['P1.2']['excerpt'] == 'image.png'
        assert receipt['decisions']['P1.2']['sources'] == ['P1', 'V25']
    else:
        assert receipt['pending'] == ['P1.2']


def test_repeated_filename_requires_same_verified_bytes_in_the_second_section():
    rows = docs('原型体验\nafter-01-device.png',
                '修改后1：当前设备新增耗材颜色\nimage.png\n当前设备页优化\nafter-01-device.png\n更多设置页优化')
    images = [image(1), image(2), image(3, '当前设备页优化')]
    assert not candidates(rows, images)
    images[-1]['sha256'] = images[0]['sha256']
    assert candidates(rows, images) == {
        'P1.2': ['P1', 'V25'], 'P2.2': ['P2', 'V26'], 'P2.4': ['P2', 'V27']}
    rows[1]['text'] = rows[1]['text'].replace('修改后1', '修改后2')
    assert not candidates(rows, images)
