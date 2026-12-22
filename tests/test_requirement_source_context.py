import pytest
from task_server.services import requirement_source_retry as rr

def markers():
    text={'P1.1':'原型体验','P1.2':'image.png','P1.3':'image.png','P1.4':'需求内容'}
    pics=[dict(id=f'V{i}',sha256=str(i)*64,caption=f'PRD 内嵌图片 {i} · 原型体验') for i in (1,2)]
    return text,pics

def test_pictures_need_count_order_and_heading():
    text,pics=markers()
    r=rr.observations(text,pics)
    assert r['P1.2']['sources']==['P1','V1'] and r['P1.3']['sources']==['P1','V2']
    assert 'P1.2' not in rr.observations(text,pics[:1])
    assert 'P1.2' not in rr.observations({**text,'P1.1':'请上传图片'},pics)
    assert 'P1.2' not in rr.observations({**text,'P1.4':'下载附件'},pics)

@pytest.mark.parametrize('line',[
    '主要面向使用专用客户端进行设备调试的客服、售后及研发测试人员','需求内容',
    '【PRD 文档表格 · 首页优化 第 1 行】优化前 ｜ 优化后 ｜ 页面',
    '【PRD 文档表格 · 总表 第 1 行】一级异常（红框） ｜ 二级异常（蓝框） ｜ 研发上报原文 / 判断条件 ｜',
    '来源：5、业务失败与命令错误'])
def test_candidate_needs_independent_review(line):
    assert rr.observations({'P1.1':line},[])['P1.1']['sources']==['P1']

@pytest.mark.parametrize('line',[
    '主要面向客服，其他用户不可见','仅管理员可调整默认值','需求内容：恢复后显示旧值',
    '【PRD 文档表格 · 首页 第 1 行】优化前 ｜ 优化后 ｜ 不再显示页面',
    '来源：5、业务失败后禁止尝试','上传 image.png','按设备保存成功记录','补齐接口响应后才允许跳转'])
def test_actions_are_not_inferred_as_metadata(line):
    assert not rr.observations({'P2.1':line},[])


def archived():
    headings=['原型体验']*4+['页面展示与联动规则']*3
    names=['image.png']*7
    names[2]='img_v3_02185_56f62663-9122-4c8f-82ce-974f9fa290cg.jpg'
    body=['标题甲','说明一','说明二',headings[0],*names[:4],
          '下一段','行二','行三','需求内容',headings[-1],*names[4:]]
    clauses=[dict(id='P1',text='前文'),dict(id='P2',text='\n'.join(body))]
    # The review text has elided a template heading, leaving no P2.n for it.
    body.remove(headings[0])
    units={f'P2.{i}':v for i,v in enumerate(body,1)}
    pics=[dict(id=f'V{i}',kind='prd_image',sha256=str(i)*64,
               caption=f'PRD 内嵌图片 {i} · {h}') for i,h in enumerate(headings,1)]
    return clauses,units,pics


def test_all_raw_picture_headings_bind_without_altering_inventory():
    clauses,units,pics=archived()
    prior=dict(units)
    result=rr.observations(units,pics,clauses)
    assert units==prior
    for i,key in enumerate([4,5,6,7,13,14,15],1):
        assert result[f'P2.{key}']['sources']==['P2',f'V{i}']
    assert 'P2.6' not in rr.observations(units,pics)


@pytest.mark.parametrize('bad',('count','order','caption','index','kind','digest','heading','upload',
                                'business_file','clause','same_line','wrong_marker','extra','interleaved'))
def test_mismatch_in_one_group_prevents_guessing_any_filename(bad):
    clauses,units,pics=archived()
    row=clauses[1]
    if bad=='count':
        pics.pop()
    elif bad=='order':
        pics.reverse()
    elif bad=='caption':
        pics[-1]['caption']='PRD 内嵌图片 7 · 原型体验'
    elif bad=='index':
        pics[-1]['id']='V6'
    elif bad=='kind':
        pics[2]['kind']='other'
    elif bad=='digest':
        pics[0]['sha256']='a'*63
    elif bad=='heading':
        row['text']+='\n原型体验'
    elif bad=='upload':
        row['text']=row['text'].replace('说明二','请上传以下文件')
    elif bad=='business_file':
        row['text']=row['text'].replace(units['P2.6'],'宣传图.jpg')
        units['P2.6']='宣传图.jpg'
    elif bad=='clause':
        row['id']='P3'
    elif bad=='same_line':
        row['text']=row['text'].replace('原型体验\n','原型体验；')
    elif bad=='wrong_marker':
        units['P2.6']='image.png'
    elif bad=='extra':
        row['text']+='\nimage.png'
    elif bad=='interleaved':
        row['text']=row['text'].replace('原型体验','原型体验\n说明：业务用图')
    assert all(len(v['sources'])==1 for v in rr.observations(units,pics,clauses).values())


@pytest.mark.parametrize('line',[
    '主要面向使用智小白 App 并绑定 EPONE 的用户，核心为 6–12 岁儿童及其家长',
    '主要面向使用智小白 App 并绑定 EPONE 的用户，核心为 6—12 岁儿童及其家长',
    '同时服务于客服、测试和研发联调人员，使其对用户端所见异常有一致理解',
    '【PRD 文档表格 · 设置 第 1 行】优化前 ｜ 优化后 ｜ 调整方式 ｜ 页面',
    '【PRD 文档表格 · 异常 第 1 行】一级异常（红框） ｜ 二级异常（蓝框） ｜ 研发上报原文／判断条件 ｜ 研发文档文字描述 ｜ 解决方式 @研发 ｜ 用户是否能够解决 ｜ 方案录入整理 @服务'])
def test_role_context_and_column_names(line):
    assert rr.observations({'P1.1':line},[])['P1.1']['sources']==['P1']


@pytest.mark.parametrize('line',[
    '主要面向使用智小白 App 仅允许绑定 EPONE 的用户，核心为 6–12 岁儿童及其家长',
    '主要面向使用智小白 App 并绑定 EPONE 的用户，核心为 6–12 岁儿童及其家长，其他人不可见',
    '同时服务于客服、测试和研发联调人员，使其对用户端所见异常有一致理解，未登录需跳转登录',
    '【PRD 文档表格 · 异常 第 1 行】调整方式 ｜ 解决方式 @研发 点击重试 ｜ 页面',
    '【PRD 文档表格 · 异常 第 2 行】调整方式 ｜ 解决方式 @研发 ｜ 页面'])
def test_qualifications_or_steps_are_not_context(line):
    assert not rr.observations({'P1.1':line},[])


def test_snapshot_restores_header_indices_without_auto_approving(monkeypatch):
    import json
    clauses,_,pictures=archived()
    raw=clauses[1]['text'].replace('需求内容','页面说明')
    clauses[1]['text']='版本管理\nV1.0\n2026.01.01\n@作者\n初版\n'+raw
    source=dict(title='功能说明',clauses=clauses,prototypes=pictures)
    rows,trace=rr.coverage.prd_review_text(clauses,source['title'],len(pictures),prd_images=pictures)
    assert trace['P2.9']=='章节标题'
    rules=[dict(id=r['id']+'-1',source=r['id'],text='测试目标') for r in clauses+pictures]
    pending=[f'P2.{i}' for i in range(1,16)]
    review=dict(checked=15,pending=pending,links={},added=[],completed=False,document_lines=trace)
    _,_,units,candidates,_=rr._snapshot(source,rules,review,[])
    assert [candidates[f'P2.{key}']['sources'][1] for key in (4,5,6,7,13,14,15)]==[
        p['id'] for p in pictures]
    def unresolved(engine,blocks,system_prompt):
        prompt=json.loads(blocks[0]['text'])
        assert 'P2.6' in prompt['context_candidates']
        return {'links':{k:'uncertain' for k in prompt['excerpts']}},{},'unsure'
    monkeypatch.setattr(rr.model,'_request_model',unresolved)
    retained,receipt=rr.retry_source_review('fixture',source,rules,review,max_calls=1)
    assert retained==rules and receipt['pending']==pending
    assert not receipt['links'] and not receipt['completed'] and len(units)==15


def test_no_guess_when_identical_filenames_appear_out_of_order():
    clauses,units,pics=archived()
    keys=list(units)
    keys[3],keys[4]=keys[4],keys[3]
    out=rr.observations({k:units[k] for k in keys},pics,clauses)
    assert 'P2.4' not in out


def archived_table():
    clauses,_,pics=archived()
    heading='页面展示与联动规则'
    row1=['状态栏','红色信息显示状态','蓝色信息显示原因','恢复时更新状态']
    row2=['提示条','打印中展示任务','异常时显示异常','进入详情查看说明','支持手动返回',
          '缩小时保留内容','切换设备刷新内容','关机时不再显示']
    body=clauses[1]['text'].splitlines()[:13]
    body[-2]='场景说明'
    body=['版本管理','V1.0','2026.01.01','@作者','初版']+body+[
        '模块','需求内容','页面',*row1,'image.png',*row2,'image.png','image.png']
    assert body[17]==heading and all(body[i-1]=='image.png' for i in [26,35,36])
    clauses[1]['text']='\n'.join(body)
    matrix=[['模块','需求内容','页面'],[row1[0],' '.join(row1[1:]),''],[row2[0],' '.join(row2[1:]),'']]
    table='\n'.join(f'【PRD 文档表格 · {heading} 第 {i} 行】'+' ｜ '.join(cells)
                                         for i,cells in enumerate(matrix,1))
    clauses.append(dict(id='P3',text=table))
    rows,trace=rr.coverage.prd_review_text(clauses,'测试',len(pics),prd_images=pics)
    assert trace['P2.22']=='P3.2' and trace['P2.34']=='P3.3'
    units={f"{r['id']}.{i}":s for r in rows for i,s in enumerate(rr.coverage.source_units(r['text']),1)}
    assert units['P2.12']==heading and units['P2.13']=='image.png'
    return clauses,units,pics


def test_matching_exported_table_links_only_filenames_and_context():
    clauses,units,pics=archived_table()
    result=rr.observations(units,pics,clauses)
    for i,key in enumerate([4,5,6,7,13,14,15],1):
        assert f'V{i}' in result[f'P2.{key}']['sources']
    assert all('P3' in result[f'P2.{n}']['sources'] for n in (13,14,15))
    assert 'P3.2' not in result and 'P3.3' not in result


@pytest.mark.parametrize('bad',['missing','columns','sequence','duplicate','different','changed_raw',
                                'moved','wrong_row','wrong_col','text_cell','actions','misordered'])
def test_bad_table_does_not_hide_independent_archived_heading(bad):
    clauses,units,pics=archived_table()
    table=clauses[-1]
    if bad=='missing':
        clauses.pop()
    elif bad=='columns':
        table['text']=table['text'].replace(' ｜ 页面',' ｜ 备注')
    elif bad=='sequence':
        table['text']=table['text'].replace('第 3 行','第 4 行')
    elif bad=='duplicate':
        table['text']+='\n'+table['text']
    elif bad=='different':
        table['text']=table['text'].replace('红色信息','绿色信息')
    elif bad=='changed_raw':
        clauses[1]['text']=clauses[1]['text'].replace('支持手动返回','退出应用')
    elif bad=='moved':
        clauses[1]['text']=clauses[1]['text'].replace('image.png\n提示条','提示条\nimage.png')
    elif bad=='wrong_row':
        pics[-1]['caption']+=' · 文档表格第 2 行第 3 列'
    elif bad=='wrong_col':
        pics[-1]['caption']+=' · 文档表格第 3 行第 2 列'
    elif bad=='text_cell':
        table['text']+='具体上传图见附件'
    elif bad=='actions':
        table['text']=table['text'].replace('恢复时更新状态','用户点击上传')
        clauses[1]['text']=clauses[1]['text'].replace('恢复时更新状态','用户点击上传')
    elif bad=='misordered':
        rows=table['text'].splitlines()
        table['text']='\n'.join([rows[0],rows[2],rows[1]])
    result=rr.observations(units,pics,clauses)
    assert all(f'P2.{n}' in result for n in (4,5,6,7))
    assert not any(f'P2.{n}' in result for n in (13,14,15))


def test_table_header_must_have_matching_cells_and_no_behavior():
    clauses,units,pics=archived_table()
    assert rr.observations(units,pics,clauses)['P2.12']['sources']==['P2','P3']
    for pic in pics:
        if pic['id'] in ['V5','V6','V7']:
            row='2' if pic['id']=='V5' else '3'
            pic['caption']+=f' · 文档表格第 {row} 行第 3 列'
    result=rr.observations(units,pics,clauses)
    assert all(f'P2.{n}' in result for n in (12,13,14,15))
    for row in clauses:
        row['text']=row['text'].replace('页面展示与联动规则','只允许管理员查看的规则')
    for key,text in units.items():
        units[key]=text.replace('页面展示与联动规则','只允许管理员查看的规则')
    for pic in pics:
        pic['caption']=pic['caption'].replace('页面展示与联动规则','只允许管理员查看的规则')
    assert 'P2.12' not in rr.observations(units,pics,clauses)
