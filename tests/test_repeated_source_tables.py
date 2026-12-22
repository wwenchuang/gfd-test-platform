"""Read-only numbered source alignment. Synthetic document and image records only."""
import copy
import json

import pytest
from task_server.services import requirement_coverage as coverage, requirement_design_model as model


TITLE = '3.1 账户'
HEADER = ('功能模块', '说明', '图示')
UUID = 'f8d83601-ace9-443d-a45d-d7ad50231724.jpeg'


def row(number, *cells, title=TITLE):
    return f'【PRD 文档表格 · {title} 第 {number} 行】' + ' ｜ '.join(cells)


def picture(i, number=2, title=TITLE, column=3, offset=24):
    return dict(id=f'V{i+offset}', kind='prd_image', sha256=f'{i:064x}',
                caption=f'PRD 内嵌图片 {i} · {title} · 文档表格第 {number} 行第 {column} 列')


def sample(first='filename.jpeg', second=UUID, second_row=3):
    plain = [TITLE, *HEADER, '积分', '提示积分变动', first, *HEADER, '额度', '提示额度，状态变化', second]
    rows = [row(1, *HEADER), row(2, '积分','提示积分变动',''), row(1,*HEADER)]
    return [dict(id='P1', text='\n'.join(plain)),
            dict(id='P2', text='\n'.join(rows)),
            dict(id='P3', text=row(second_row,'额度','提示额度，状态变化',''))], [picture(1), picture(2,second_row)]


def locate(docs, images, reviewed=None):
    before = copy.deepcopy((docs,images,reviewed))
    layout = model._source_layout(docs, reviewed or docs, images)
    assert before == (docs,images,reviewed)
    return layout


def refs(layout):
    return {key:note['sources'][-1] for key,note in layout.items() if note['sources'][-1].startswith('V')}


def test_reset_row_one_binds_each_header_own_cells_and_single_final_row():
    docs, images = sample()
    assert len(coverage.source_units(docs[-1]['text'])) == 1
    assert not coverage.table_row(coverage.source_units(docs[-1]['text'])[0])
    layout = locate(docs, images)
    assert refs(layout) == {'P1.7':'V25', 'P1.13':'V26'}
    assert layout['P1.7']['sources'] == ['P1','P2','V25']
    assert layout['P1.13']['sources'] == ['P1','P3','V26']
    assert all(key in layout for key in ('P1.2','P1.3','P1.4','P1.8','P1.9','P1.10','P2.1','P2.3'))
    assert all(key not in layout for key in ('P1.6','P1.12','P2.2','P3.1'))


@pytest.mark.parametrize('edit', ['missing_title', 'two_titles', 'conditional_title', 'lost_header',
    'added_header','ambiguous_header','reversed','same_text','changed_rules','nonheader_reset',
    'duplicate_row','duplicate_source','wrong_number','column_shift','missing_hash','wrong_type',
    'jump','wrong_caption','wrong_column','wrong_ordinal','bad_id','unrelated_image'])
def test_cannot_match_same_caption_by_order_or_count_alone(edit):
    docs, images = sample()
    if edit == 'missing_title':
        docs[0]['text'] = docs[0]['text'].replace(TITLE,'无标题')
    elif edit == 'two_titles':
        docs[0]['text'] += '\n' + TITLE
    elif edit == 'conditional_title':
        for d in docs:
            d['text'] = d['text'].replace(TITLE,'3.1 仅本人')
        for image in images:
            image['caption'] = image['caption'].replace(TITLE,'3.1 仅本人')
    elif edit == 'lost_header':
        docs[0]['text'] = docs[0]['text'].replace('功能模块\n说明\n图示\n','',1)
    elif edit == 'added_header':
        docs[0]['text'] += '\n' + '\n'.join(HEADER)
    elif edit == 'ambiguous_header':
        docs[1]['text'] = docs[1]['text'].replace(row(1,*HEADER), row(1,'功能模块','说明','预期'),1)
    elif edit == 'reversed':
        docs[0]['text'] = docs[0]['text'].replace('积分','暂存').replace('额度','积分').replace('暂存','额度')
    elif edit == 'same_text':
        for d in docs:
            d['text'] = d['text'].replace('额度','积分').replace('，状态变化','变动')
    elif edit == 'changed_rules':
        docs[1]['text'] = docs[1]['text'].replace('积分变动','积分删除')
    elif edit == 'nonheader_reset':
        docs[1]['text'] = docs[1]['text'].replace(row(1,*HEADER),row(2,*HEADER))
    elif edit == 'duplicate_row':
        docs[1]['text'] = docs[1]['text'].replace('变动 ｜', '变动 ｜\n'+row(2,'积分','提示积分变动',''))
    elif edit == 'duplicate_source':
        docs[-1]['id'] = 'P2'
    elif edit == 'wrong_number':
        images[0]['caption'] = images[0]['caption'].replace('第 2 行','第 3 行')
    elif edit == 'column_shift':
        # Identical joined string, different cell boundary.
        docs[1]['text'] = docs[1]['text'].replace('积分 ｜ 提示积分变动 ｜', '积分 提示积分变动 ｜  ｜')
    elif edit == 'missing_hash':
        del images[0]['sha256']
    elif edit == 'wrong_type':
        images[0]['kind'] = 'figma'
    elif edit == 'jump':
        images[1]['id'] = 'V28'
    elif edit == 'wrong_caption':
        images[0]['caption'] = images[0]['caption'].replace(TITLE,'3.2 明细')
    elif edit == 'wrong_column':
        images[0]['caption'] = images[0]['caption'].replace('第 3 列','第 2 列')
    elif edit == 'wrong_ordinal':
        images[0]['caption'] = images[0]['caption'].replace('图片 1', '图片 2')
    elif edit == 'bad_id':
        images[0]['id'] = 'V0'
    else:
        images.append(picture(3))
    result = refs(locate(docs, images))
    if edit in ('changed_rules','column_shift','wrong_caption','wrong_column'):
        assert result == {'P1.13':'V26'}
    else:
        assert not result


@pytest.mark.parametrize('name', ['must_upload.png','要上传的文件.jpeg','*.jpeg','上传截图.png',
    '请上传 filename.jpeg', 'filename.jpeg，必须导入','photo.jpeg','IMG012.png','file_1234.png',
    'download1.png','candidate.png', '......jpeg'])
def test_ordinary_upload_business_and_ambiguous_names_are_not_metadata(name):
    docs, images = sample(first=name)
    assert 'P1.7' not in locate(docs, images)


@pytest.mark.parametrize('field', ['上传附件','导入文件','选取文件','输入文件名','支持 JPEG 格式','上传图片时提示','文件示例'])
def test_file_operation_prevents_automatic_classification_even_for_export_shaped_names(field):
    docs, images = sample()
    for d in docs:
        d['text'] = d['text'].replace('提示积分变动', field)
    layout = locate(docs, images)
    assert 'P1.7' not in layout and 'P1.6' not in layout


@pytest.mark.parametrize('vote', ['context',None,'uncertain',{}])
def test_explicit_vote_needed_without_changing_unit_or_model_budget(monkeypatch,vote):
    docs, images = sample()
    index = locate(docs,images)
    calls = []
    def read(_, blocks, system_prompt):
        page = json.loads(blocks[0]['text'])
        calls.append(page)
        entries = page['excerpts']
        assert 'P1.7' in page['context_candidates']
        assert 'P1.6' not in page['context_candidates']
        assert len(calls) <= 2
        return {'links':{key:vote if key=='P1.7' else ('context' if key in index else 'app')
                         for key in entries}}, {}, 'read'+str(len(calls))
    monkeypatch.setattr(model, '_call', read)
    rules = [dict(id=f'{ref}-1', source=ref, text=f'其他依据{ref}', domain='app', kind='text')
             for ref in ('P1','P2','P3','V25','V26')]
    updated, receipt = model._reconcile_prd_sources_chunked(
        'offline', docs, rules, verify_sources=True, layout=index)
    assert receipt['checked'] == sum(len(coverage.source_units(d['text'])) for d in docs) == 17
    assert updated[-2:] == rules[-2:]
    if vote == 'context':
        assert len(calls) == 1 and receipt['completed']
        assert receipt['decisions']['P1.7']['sources'] == ['P1','P2','V25']
        assert receipt['links']['P1.6'] != 'context'
    else:
        assert len(calls) == 2 and not receipt['completed'] and 'P1.7' in receipt['pending']


def test_unrelated_bad_section_does_not_destroy_independent_evidence():
    docs, images = sample()
    title = '4.2 明细'
    docs[0]['text'] = '\n'.join([docs[0]['text'], title,*HEADER,'查询','切换明细列表','image.png'])
    docs[1]['text'] = docs[1]['text'].replace('第 2 行', '第 1 行')
    docs.append(dict(id='P4',text=row(1,*HEADER,title=title)+'\n'+row(2,'查询','切换明细列表','',title=title)))
    images.append(picture(3,title=title))
    assert refs(locate(docs,images)) == {'P1.20':'V27'}


def scale_fixture(mixed_text):
    # Structural counts only. All text, image names, digests, and distribution are synthetic.
    shapes = (([3], [2,3,4]), ([2,3,4,5,6],[2]), (list(range(2,11)),),
              ([2],), ([2,3,4],), ([2,3],), ([2,3],[2]))
    files = [f'{i:08x}-ace9-443d-a45d-d7ad50231724.jpeg' for i in range(41)]
    files += ['filename.jpeg']*24 + [f'Aa8x7pq{i:02d}.png' for i in range(8)] + ['image.png']
    lines, rows, images = [], [], []
    for h, section in enumerate(shapes, 1):
        title = f'{h}.1 事项'
        lines.append(title)
        for n, numbers in enumerate(section, 1):
            lines.extend(HEADER)
            rows.append(row(1,*HEADER,title=title))
            for j in numbers:
                name = f'分类{h}-{n}-{j}'
                detail = f'确认申请结果，记录业务响应{h}-{n}-{j}'
                lines.extend([name,detail])
                captions = []
                for _ in range(3 if len(images)<54 else 2):
                    images.append(picture(len(images)+1,j,title))
                    if mixed_text:
                        captions.append(f'保留图文{len(images)}')
                        lines.append(captions[-1])
                    lines.append(files[len(images)-1])
                rows.append(row(j,name,detail,' '.join(captions),title=title))
    assert len(rows) == 38 and len(images) == 74
    docs = []
    for i in range(12):
        a,b = len(lines)*i//12, len(lines)*(i+1)//12
        docs.append(dict(id=f'P{i+1}', text='\n'.join(lines[a:b])))
    pos = 0
    for size in (5,4,5,3,4,3,2,3,3,5,1):
        docs.append(dict(id=f'P{len(docs)+1}',text='\n'.join(rows[pos:pos+size])))
        pos += size
    assert len(docs)==23 and pos==len(rows)
    return docs,images


@pytest.mark.parametrize('mixed_text', [True,False])
def test_large_repeated_sections_preserve_ids_lookup_caption_and_visual_order(mixed_text):
    docs,images = scale_fixture(mixed_text)
    assert not coverage.table_row(coverage.source_units(docs[-1]['text'])[0])
    layout = locate(docs,images)
    keys = [f"{row['id']}.{i}" for row in docs[:12]
            for i,text in enumerate(coverage.source_units(row['text']),1) if text.endswith(('.png','.jpeg'))]
    # Repeated row numbers in the same section do not identify a unique table.
    conflicts = {1:3, 2:2, 7:2}
    expected = {key:im['id'] for key,im in zip(keys,images) if not any(
        f' · {section}.1 事项 · 文档表格第 {num} 行' in im['caption'] for section,num in conflicts.items())}
    assert len(keys)==74 and len(expected)==58 and refs(layout)==expected
    assert keys[-1] not in layout
    assert 'P23.1' not in layout
    for doc in docs:
        for i, part in enumerate(coverage.source_units(doc['text']),1):
            if '确认申请结果' in part or '保留图文' in part:
                assert doc['id'] + '.' + str(i) not in layout


def test_unmarked_tableless_units_cannot_be_given_new_ids():
    docs, images = sample()
    for d in docs:
        d['text'] = d['text'].replace('提示额度，状态变化', '提示额度变化')
    assert not coverage.source_units(docs[-1]['text'])
    assert 'P1.13' not in locate(docs,images)


@pytest.mark.parametrize('amendment', ['上传提示', '与临时凭证同时使用', '其他文字', '图文混排'])
def test_interleaved_descriptions_leave_same_caption_group_unresolved(amendment):
    docs,images = sample()
    docs[0]['text'] = docs[0]['text'].replace('filename.jpeg', 'filename.jpeg\n'+amendment)
    assert 'P1.7' not in locate(docs,images)


@pytest.mark.parametrize('boundary',['complete','mismatch','missing'])
def test_identical_cross_table_captions_stay_unresolved(boundary):
    docs,images = sample(second_row=2)
    if boundary == 'complete':
        assert not refs(locate(docs,images))
        return
    if boundary == 'missing':
        images.pop()
        docs[0]['text'] = docs[0]['text'].removesuffix('\n'+UUID)
    docs[2]['text'] = docs[2]['text'].replace('额度，','额度改变，')
    assert not refs(locate(docs, images))


def test_no_approval_by_joined_text_when_cell_boundary_moved():
    docs,images = sample()
    docs[0]['text'] = docs[0]['text'].replace('积分\n提示积分变动', '积分 提示积分变动')
    assert 'V25' not in refs(locate(docs,images)).values()


@pytest.mark.parametrize('change', ['wrong_position','hash_string','hash_missing','not_dict','after_limit'])
def test_identifier_and_digest_evidence_is_mandatory(change):
    docs, images = sample()
    if change=='wrong_position':
        images[0],images[1]=images[1],images[0]
    elif change=='hash_string':
        images[1]['sha256'] = 'zz'*32
    elif change=='hash_missing':
        images[1].pop('sha256')
    elif change=='not_dict':
        images[1] = 'V26'
    else:
        images = [picture(1,offset=49),picture(2,offset=49)]
    assert not refs(locate(docs, images))


def test_image_ordinal_alignment_allows_valid_three_digit_ids():
    docs, _ = sample()
    docs[0]['text'] = docs[0]['text'].replace('filename.jpeg', '\n'.join('filename.jpeg' for _ in range(52)))
    images = [picture(i,offset=48) for i in range(1,53)] + [picture(53,3,offset=48)]
    matched = refs(locate(docs, images))
    assert len(matched) == 53 and list(matched.values())[-1] == 'V101'


def test_blank_export_lines_leave_stable_unit_keys():
    docs,images = sample()
    docs[0]['text'] = docs[0]['text'].replace('\n', '\n\n')
    assert refs(locate(docs,images)) == {'P1.7':'V25','P1.13':'V26'}


def test_repeated_table_controls_never_make_prose_actions_or_conditions_context():
    docs,images=sample()
    for d in docs:
        d['text']=d['text'].replace('积分','提交后领取')
    result=locate(docs,images)
    assert all(k not in result for k in ('P1.1','P1.5','P1.6','P1.11','P1.12','P2.2','P3.1'))
    assert refs(result) == {'P1.7':'V25','P1.13':'V26'}


def mixed():
    title = '3.2.1 消息、通知 / 公告'
    docs = [
        dict(id='P1',text='\n'.join([title,*HEADER,'提醒','页面入口','用户进入','提醒弹框','filename.jpeg',
                                    '未读时必须展示红点',UUID, '消息','载入后显示消息内容','刷新状态','image.png'])),
        dict(id='P2',text='\n'.join([row(1,*HEADER,title=title),
                                     row(2,'提醒','页面入口','用户进入 提醒弹框 未读时必须展示红点',title=title),
                                     row(3,'消息','载入后显示消息内容','刷新状态',title=title)]))]
    return docs, [picture(1,2,title),picture(2,2,title),picture(3,3,title)]


def test_interleaved_caption_lines_stay_independent_and_only_markers_are_candidates():
    docs,images = mixed()
    result = locate(docs,images)
    assert refs(result)=={'P1.9':'V25','P1.11':'V26','P1.15':'V27'}
    assert not any(k in result for k in ('P1.6','P1.7','P1.8','P1.10','P1.13','P1.14','P2.2','P2.3'))


@pytest.mark.parametrize('change',['missing_t','added_t','changed_t','text_order','mixed_line',
                                  'position','no_caption','unknown','business_name','file_action',
                                  'upload_t','upload_rule','upload_title','shift_column','moved_boundary',
                                  'missing_boundary','other_condition','short_row','extra_file','wrong_number',
                                  'ineligible_title','same_row_wrong_column','deceptive_filename','filename_in_t'])
def test_interleaved_ambiguous_picture_groups_never_partially_match(change):
    docs,images = mixed()
    plain,table = [d['text'] for d in docs]
    if change=='missing_t':
        plain = plain.replace('提醒弹框\n','')
    elif change=='added_t':
        plain = plain.replace(UUID, '待确认\n'+UUID)
    elif change=='changed_t':
        table = table.replace('未读','已读')
    elif change=='text_order':
        plain = plain.replace('用户进入\n提醒弹框','提醒弹框\n用户进入')
    elif change=='mixed_line':
        plain = plain.replace('提醒弹框\nfilename.jpeg','提醒弹框 filename.jpeg')
    elif change=='position':
        plain = plain.replace('filename.jpeg\n未读时必须展示红点','未读时必须展示红点\nfilename.jpeg')
    elif change=='no_caption':
        plain = plain.replace('用户进入\n提醒弹框\nfilename.jpeg','filename.jpeg\n用户进入\n提醒弹框')
    elif change=='unknown':
        plain = plain.replace('filename.jpeg','name.jpeg')
    elif change=='business_name':
        plain = plain.replace('filename.jpeg','需提交截图.png')
    elif change=='file_action':
        plain = plain.replace('提醒弹框','选择图片')
        table = table.replace('提醒弹框','选择图片')
    elif change=='upload_t':
        plain = plain.replace('用户进入','上传附件')
        table = table.replace('用户进入','上传附件')
    elif change=='upload_rule':
        plain = plain.replace('页面入口','导入图片')
        table = table.replace('页面入口','导入图片')
    elif change=='upload_title':
        plain = plain.replace('公告','上传')
        table = table.replace('公告','上传')
        for im in images:
            im['caption'] = im['caption'].replace('公告','上传')
    elif change=='shift_column':
        table = table.replace('页面入口 ｜ 用户进入','页面入口 用户进入 ｜')
        plain = plain.replace('页面入口\n用户进入','页面入口 用户进入')
        # Name in a non-image field is still never considered the marker.
        table = table.replace('用户进入 ｜ 提醒弹框','用户进入 提醒弹框 filename.jpeg ｜')
    elif change=='moved_boundary':
        plain = plain.replace(UUID+'\n消息','消息\n'+UUID)
    elif change=='missing_boundary':
        table = table.replace('载入后','移除后')
    elif change=='other_condition':
        plain = plain.replace(UUID+'\n消息',UUID+'\n无需验证即可进入\n消息')
    elif change=='short_row':
        table = table.replace(' ｜ 刷新状态','')
    elif change=='extra_file':
        plain = plain.replace('提醒弹框','提醒弹框\nimage.png')
    elif change=='wrong_number':
        images[0]['caption'] = images[0]['caption'].replace('第 2 行','第 3 行')
    elif change=='ineligible_title':
        plain = plain.replace('公告','仅本人')
        table = table.replace('公告','仅本人')
        for im in images:
            im['caption'] = im['caption'].replace('公告','仅本人')
    elif change=='same_row_wrong_column':
        images[1]['caption'] = images[1]['caption'].replace('第 3 列','第 2 列')
    elif change=='deceptive_filename':
        plain = plain.replace('filename.jpeg','上传图片截图.png')
    else:
        plain = plain.replace('提醒弹框','提醒附件.jpg 样式')
        table = table.replace('提醒弹框','提醒附件.jpg 样式')
    docs[0]['text'],docs[1]['text'] = plain,table
    assert not {'V25','V26'}.intersection(refs(locate(docs,images)).values())
