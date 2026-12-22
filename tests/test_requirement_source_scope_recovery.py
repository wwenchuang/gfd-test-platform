"""Synthetic material from multiple domains. No network, writes or product-specific overrides."""
import json

import pytest

from task_server.services import requirement_coverage as coverage, requirement_design_model as model


def docs(*texts):
    return [dict(id=f'P{i}', text=text) for i, text in enumerate(texts, 1)]


def scope(text):
    return '【PRD 文档表格 · 二、需求范围 第 2 行】' + text


def rule(ref, text):
    return dict(id=ref+'-1', source=ref, kind='text', domain='app', text=text)


def test_roles_devices_pages_are_input_context_without_a_fabricated_coverage_link(monkeypatch):
    role = '目标用户为使用售后 App 进行设备调试的客服、售后及研发测试人员'
    audience = '终端用户为间接受益者'
    pages = 'App 端 ｜ 「网络设置」「检查结果」两个页面'
    devices = '适用机器系列 ｜ XH22 系列'
    rows = docs(role+'\n'+audience+'\n收到完成回执后提示已结束', scope(devices), scope(pages),
                scope('数据要求 ｜ 按设备保存每次成功调整记录'))
    assert coverage.prd_scope_context(rows) == [role, devices, pages]

    def read(_, content, system_prompt):
        document = json.loads(content[0]['text'])
        assert [r['id'] for r in document['clauses']] == ['P1','P4']
        assert document['scope_context'] == [role, devices, pages]
        return {'sources':[dict(id='P1',kind='text',rules=['收到完成回执后提示已结束']),
                           dict(id='P4',kind='text',rules=['按设备保存每次成功调整记录'])]}, {}, 'offline'

    monkeypatch.setattr(model, '_call', read)
    rules, refs = model._inventory_embedded_prd('offline', [dict(type='text', text=json.dumps(dict(clauses=rows)))],
                                                {r['id']:dict(kind='clause') for r in rows})
    assert [r['id'] for r in rules] == ['P1-1','P4-1']
    assert [r['source'] for r in refs] == ['P2','P3']
    assert all(r['domain']=='reference' for r in refs)
    candidates = coverage.prd_review_candidates(rows, rows, [])
    assert set(candidates) == {'P1.1','P1.2'}


@pytest.mark.parametrize('line', [
    '适用机型 ｜ XH22 系列，旧版需升级', '适用机型 ｜ 仅 XH22', '适用机型 ｜ XH22？',
    '适用机型 ｜ XH22; G1 X20 Y50', '适用机型 ｜ V2.0.4', '适用机型 ｜ G28', '适用机型 ｜ G28系列',
    'App 端 ｜ 「设备」「参数」三个页面',
    '目标用户 ｜ 有权限的客服', '目标用户 ｜ 仅售后可用', '目标用户 ｜ 客服能操作吗？',
    'App 端 ｜ 「是否显示」「历史记录」两个页面', 'App 端 ｜ 「结果」页隐藏记录',
    'App 端 ｜ 「登录」「重置」两个页面，仅首次展示','数据要求 ｜ 以成功调整为准',
])
def test_business_and_questions_are_never_classified_as_premises(line):
    assert not coverage.prd_context_note(scope(line))
    assert not coverage.prd_scope_context(docs(scope(line)))


def test_prior_problem_statements_need_anchored_context_and_an_explicit_review():
    body = ['一、需求背景','核心问题：当前调试链路存在两处断点','参数调整后验证成本高',
            '调整结果不直观','设备离线时不可提交','是否新增验证入口？','二、产品目标',
            '验证成本高','页面没有直接入口时应跳转','调整成功才写入记录']
    rows = docs('\n'.join(body))
    reviewed, _ = coverage.prd_review_text(rows, '标题', 0)
    assert all(line in reviewed[0]['text'] for line in body[1:6])
    assert set(coverage.prd_review_candidates(rows, reviewed, [])) == {'P1.1','P1.2','P1.3'}
    assert not coverage.prd_review_candidates(docs(body[2]), docs(body[2]), [])


def test_mixed_title_with_verified_prototype_and_reference_note():
    title = '【APP+pad+测试助手】设备测试与 Log 调整反馈需求'
    head = [title,'版本管理','版本','日期','修改人','修改内容','V1.0','2026.12.17','@甲',
            '初版：新增设备测试、Log 当前值、调整反馈与历史记录','原型体验']
    body = ['以下为用户提供的页面方案图，用于确认功能位置、字段和展示形式',
            '最终视觉样式以设计稿为准','image.png','收到回执后需记录','设备测试显示 Log 当前值','提供调整反馈与历史记录']
    images = [dict(id='V1', kind='prd_image', sha256='a'*64, caption='PRD 内嵌图片 1 · 原型体验')]
    rows = docs('\n'.join(head + body))
    visible, trace = coverage.prd_review_text(rows, '设备测试', 1, prd_images=images)
    assert trace['P1.1']=='文档标题' and trace['P1.14']=='V1'
    options = coverage.prd_review_candidates(rows, visible, images)
    assert {v['reason'] for v in options.values()}
    assert all('回执' not in v['reason'] for v in options.values())
    assert len(options) == 3
    untrusted, _ = coverage.prd_review_text(rows, '设备测试', 1, prd_images=[dict(images[0],sha256='')])
    assert 'image.png' in untrusted[0]['text']
    for value in ['【APP+Pad+测试助手】启用 NFC 后隐藏入口','【APP+Pad+测试助手】必须导入文件需求',
                  '【APP+Pad+测试助手】登录后允许操作','【APP+Pad+测试助手】G28 指令']:
        changed = docs(rows[0]['text'].replace(title, value))
        assert value in coverage.prd_review_text(changed, '设备测试', 1, prd_images=images)[0][0]['text']


def test_registration_summaries_need_dates_and_cannot_contain_behavior_or_questions():
    header = '【PRD 文档表格 · 版本管理 第 2 行】V1.0 ｜ 2026.12.17 ｜ @甲 ｜ 初版：新增'
    text = header+'设备测试、Log 当前值、调整反馈与历史记录'
    evidence = ['设备测试显示 Log 当前值', '提供调整反馈与历史记录']
    assert '版本' in coverage.prd_context_note(text, material=evidence)
    assert not coverage.prd_context_note(text)
    assert not coverage.prd_context_note(text, material=[text,*evidence[:1]])
    assert not coverage.prd_context_note(text, material=[*evidence[:1], '是否提供调整反馈与历史记录？'])
    for change in ['异常记录、超过十条隐藏','设备入口、登录后可用','通知、发券吗？','金额、扣款失败重试',
                   '参数设置、G28','规则、只开放给客服','设备测试、最多三次','记录、提交即扣费']:
        assert not coverage.prd_context_note(header+change, material=[change])
    assert not coverage.prd_context_note(header.replace('12.17','02.30')+'设备测试、历史记录', material=evidence)


def reconcile(monkeypatch, rows, inventory, replies):
    calls = []

    def read(_, content, system_prompt):
        calls.append(json.loads(content[0]['text']))
        return {'links':replies[len(calls)-1]}, {}, 'offline'

    monkeypatch.setattr(model, '_call', read)
    output, review = model._reconcile_prd_sources_chunked('offline', rows, inventory, verify_sources=True)
    assert review['checked'] == len(review['links']) + len(review['pending']) + len(review.get('deferred',{}))
    return output, review, calls


def test_intact_command_with_two_comments_keeps_all_historical_keys_and_independent_errors(monkeypatch):
    code = 'G28;//XYZ三轴归零；G1 X60 Y50;//XY移动到中心位置'
    rows = docs('收到回执后提示完成；读取初始值', '点击后执行\n'+code+'\n超时提示重试')
    inventory = [rule('P1','读取初始值'),rule('P2','点击后执行')]
    replies = [{'P1.1':['P2-1'], **{f'P2.{i}':'app' for i in range(2,7)}}, {'P1.1':['P2-1']}]
    out, receipt, calls = reconcile(monkeypatch, rows, inventory, replies)
    assert len(calls)==2 and set(calls[1]['excerpts'])=={'P1.1'}
    assert receipt['pending']==['P1.1'] and not receipt['completed']
    assert receipt['added']==['P2-2','P2-3']
    assert [(r['id'],r['text']) for r in out[-2:]]==[('P2-2',code),('P2-3','超时提示重试')]
    assert all(receipt['links'][f'P2.{i}']==['P2-2'] for i in range(2,6))


def test_partial_command_does_not_approve_an_unknown_comment(monkeypatch):
    rows = docs('触发后执行\nG28;//复位；G1 X50;//移动到指定位置')
    votes = {'P1.2':'app','P1.3':'app','P1.4':'app','P1.5':'uncertain'}
    _, receipt, _ = reconcile(monkeypatch, rows, [rule('P1','触发后执行')], [votes, votes])
    assert not receipt['completed'] and 'P1.5' in receipt['pending']
    assert 'P1.5' not in receipt['links']


def test_retry_cannot_erase_first_reference_or_hide_an_independent_recovery(monkeypatch):
    rows = docs('获取参数；保存结果', '进入钱包；余额不足不可支付')
    inventory = [rule('P1','首次下载配置'),rule('P2','进入钱包')]
    first = {'P1.1':['P1-1'], 'P1.2':'uncertain', 'P2.2':'uncertain'}
    second = {'P1.2':['P1-1'], 'P2.2':'app'}
    output, receipt, _ = reconcile(monkeypatch, rows, inventory, [first, second])
    assert not receipt['completed'] and receipt['pending']==['P1.2']
    assert receipt['links']=={'P1.1':['P1-1'],'P2.1':['P2-1'],'P2.2':['P2-2']}
    assert output[-1]['text']=='余额不足不可支付'


@pytest.mark.parametrize('cell', ['等待完成回执，显示状态','等待完成回执；显示状态','等待完成回执'])
def test_mixed_prototype_and_numbered_row_require_real_locations(cell):
    rows = docs('原型体验\nimage.png\n需求内容\n模块\n需求内容\n页面\n检测状态\n等待完成回执\nimage.png',
                '【PRD 文档表格 · 需求内容 第 1 行】模块 ｜ 需求内容 ｜ 页面',
                '【PRD 文档表格 · 需求内容 第 2 行】检测状态 ｜ 等待完成回执 ｜')
    images = [dict(id=f'V{i}',kind='prd_image',sha256='a'*64,caption=f'PRD 内嵌图片 {i} · {name}')
              for i,name in enumerate(['原型体验','需求内容 · 文档表格第 2 行第 3 列'], 1)]
    for row in rows:
        row['text'] = row['text'].replace('等待完成回执',cell)
    visible, _ = coverage.prd_review_text(rows,'验收',len(images),prd_images=images)
    layout = model._source_layout(rows, visible, images)
    if not coverage.source_units(rows[-1]['text']):
        # Unindexed cells cannot supply a visual anchor.
        assert 'P1.1' not in layout and 'P1.2' not in layout
        return
    assert layout['P1.1']['sources']==['P1','V1']
    assert layout['P1.2']['sources']==['P1','P3','V2']
    images[1]['caption']=images[1]['caption'].replace('2 行','1 行')
    invalid = model._source_layout(rows, visible, images)
    assert not any('V1' in row['sources'] or 'V2' in row['sources'] for row in invalid.values())


def test_premise_returned_as_a_rule_needs_exact_same_source_proof(monkeypatch):
    role = '目标用户为客服、售后及研发测试人员'
    action = '调整成功才更新记录'
    rows = docs(role+'\n'+action, '页面显示文字「'+role+'」')

    def read(_, content, system_prompt):
        return {'sources':[dict(id='P1',kind='text',rules=[role, action]),
                           dict(id='P2',kind='text',rules=[role])]}, {}, 'offline'

    monkeypatch.setattr(model, '_call', read)
    rules, refs = model._inventory_embedded_prd('offline', [dict(type='text', text=json.dumps(dict(clauses=rows)))],
                                                {r['id']:dict(kind='clause') for r in rows})
    assert not refs and [(item['id'],item['text']) for item in rules]==[('P1-1',action),('P2-1',role)]


def test_title_never_eats_a_question_or_an_explicit_threshold():
    for text in ['是否清除历史？','仅本人可见','运行失败后重试','达到 3 次重新提醒','G28']:
        visible, notes = coverage.prd_review_text(docs(text+'\n本次方案'),text,0)
        assert text in visible[0]['text'] and not notes


def test_paragraph_context_preserves_business_siblings_ids_and_requires_explicit_votes(monkeypatch):
    paragraphs = [
        '一、需求背景',
        '核心问题：当前设置流程存在两处断点。调试后验证成本高；调整结果不直观。成功后必须写入记录。',
        '现有页面没有直接验证入口，操作步骤多，无法在页面内完成。缺少状态反馈，管理员难以确认保存是否生效。',
        '二、目标用户',
        '客服和售后参与调试；终端用户为间接受益者。仅售后可以提交。',
        '三、原型体验',
        '以下为用户提供的页面方案图，用于确认功能位置、字段和展示形式。最终视觉样式以设计稿为准；超时后展示提示。',
        'image.png',
    ]
    rows = docs('\n'.join(paragraphs))
    images = [dict(id='V1',kind='prd_image',sha256='a'*64,caption='PRD 内嵌图片 1 · 三、原型体验')]
    visible, _ = coverage.prd_review_text(rows,'独立验收',1,prd_images=images)
    units = coverage.source_units(visible[0]['text'])
    layout = coverage.prd_review_candidates(rows, visible, images)
    assert len(units) == 13 and set(layout) == {f'P1.{i}' for i in (1,2,3,5,6,8,10,11,13)}
    assert layout['P1.13']['sources'] == ['P1','V1']
    assert all(layout[f'P1.{i}']['sources']==['P1'] for i in (1,2,3,5,6,8,10,11))
    allowed = set(layout)
    calls = []

    def review(_, content, system_prompt):
        page = json.loads(content[0]['text'])
        calls.append(page)
        votes = {k: ('uncertain' if k == 'P1.3' else 'context' if k in allowed else 'app')
                 for k in page['excerpts']}
        return {'links':votes}, {}, 'offline'

    monkeypatch.setattr(model, '_call', review)
    rules = [rule('P1','成功后必须写入记录')]
    out, receipt = model._reconcile_prd_sources_chunked('offline',visible,rules,verify_sources=True,layout=layout)
    assert len(calls)==2 and set(calls[1]['excerpts']) == {'P1.3'}
    assert not receipt['completed'] and receipt['pending'] == ['P1.3']
    assert receipt['checked']==13 and set(receipt['decisions']) == allowed - {'P1.3'}
    assert receipt['decisions']['P1.8']['excerpt']=='终端用户为间接受益者'
    assert [item['text'] for item in out] == [units[i-1] for i in (4,7,9,12)]


@pytest.mark.parametrize('paragraph', [
    '输出文案。终端用户为间接受益者。', '需求背景。调整结果不直观。',
    '终端用户为间接受益者；需求背景。页面验证成本高。',
    '原型体验。最终视觉样式以设计稿为准。',
])
def test_mid_sentence_section_name_cannot_establish_context(paragraph):
    rows = docs('一、需求内容\n'+paragraph)
    visible, _ = coverage.prd_review_text(rows,'独立验收',0)
    assert not coverage.prd_review_candidates(rows, visible, [])


def test_context_splitting_never_authorizes_conditions_quotes_commands_or_file_names():
    rows = docs('一、需求背景\n调整结果不直观？调整后是否验证成本高；提交后提示验证成本高。'
                '没有记录时弹出提示，操作步骤多。点击后没有操作权限，难以继续。G1 X10;//调整结果不直观。'
                '必须提供提示。二、目标用户\n终端用户为间接受益者；必须保存。\n'
                '三、原型体验\n最终视觉样式以设计稿为准；image.png。')
    visible, _ = coverage.prd_review_text(rows,'独立验收',0)
    assert not coverage.prd_review_candidates(rows, visible, [])


@pytest.mark.parametrize('paragraph', [
    '一、目标用户\n展示文案「请注意；终端用户为间接受益者；说明结束」。',
    '一、需求背景\n输入“说明；操作成本高；结束”。',
    '一、需求背景\n输入“文字「说明；操作成本高；结束」”。',
    '一、需求背景\n设备未连接时写入失败记录，验证成本高。订单发出后新增记录，确认不便。',
    '一、需求背景\n禁止操作；固件在线时上报状态，操作不便。',
    '一、目标用户\n终端用户为间接受益者？；若终端用户为间接受益者则发放折扣。',
])
def test_quotes_and_behavior_in_a_background_paragraph_stay_in_scope(paragraph):
    rows = docs(paragraph)
    visible, _ = coverage.prd_review_text(rows,'独立验收',0)
    assert not coverage.prd_review_candidates(rows, visible, [])


def test_indirect_user_after_explicit_audience_keeps_its_own_id_without_a_section_header():
    rows = docs('目标用户为客服、售后及研发测试人员。终端用户为间接受益者。进入设备页后显示当前值。')
    layout = coverage.prd_review_candidates(rows,rows,[])
    assert set(layout) == {'P1.2'}


def test_supported_scope_lists_are_carried_without_dropping_actions_or_platform_exceptions():
    devices = '适用终端：App、pad、测试助手'
    pages = '适用页面：「参数调整」、「调试记录」'
    action = '成功调整后新增记录并刷新本次调整量'
    rows = docs('\n'.join([devices, pages, action]))
    assert coverage.prd_scope_context(rows)==[devices, pages]
    assert set(coverage.prd_review_candidates(rows, rows, []))=={'P1.1', 'P1.2'}
    for text in ['适用终端：App、Pad 不可用','适用终端：App、pad，需登录',
                 '适用页面：「首页」、「提交成功后更新」','适用页面：「参数调整」首次进入',
                 '适用页面：「记录」「点击跳转」','适用终端：测试助手？','适用页面：「G28」「记录」',
                 '适用页面：「使用记录」、「只读模式」']:
        assert not coverage.prd_context_note(text)
