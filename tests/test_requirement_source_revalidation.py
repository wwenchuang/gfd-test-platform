"""Targeted continuation never edits the frozen product or its historical decisions."""
import json
import socket
from copy import deepcopy

import pytest

from task_server.services import requirement_design_model as model
from task_server.services import requirement_source_retry as retry


def snapshot(text, existing, *, title='校准测试优化', links=None, prototypes=()):
    source = dict(title=title, clauses=[dict(id='P1', text=text)], prototypes=list(prototypes))
    rules = [dict(source='P1', id=f'P1-{i}', kind='text', domain='app', text=t)
             for i, t in enumerate(existing, 1)]
    rules.extend(dict(source=p['id'], id=p['id']+'-1', kind='image', domain='app', text='检查截图')
                 for p in prototypes)
    rows, lines = retry.coverage.prd_review_text(source['clauses'], title, len(prototypes),
                                                prd_images=list(prototypes))
    keys = [f'P1.{i}' for i, _ in enumerate(retry.coverage.source_units(rows[0]['text']), 1)]
    links = links or {}
    pending = [k for k in keys if k not in links]
    prior = dict(completed=not pending, checked=len(keys), links=links, added=[], pending=pending,
                 document_lines=lines, source_retries=[dict(calls=0, attempts=[], recovered=[], added=[])])
    return source, rules, prior


def run(monkeypatch, frozen, replies, *, targeted=True, replay=False, allowed=None, references=()):
    before = deepcopy(frozen)
    calls = []
    budget = dict(limit=len(replies)+7, used=7, continuation=True, targeted=targeted,
                  confirmations=['仅对已明确的规则复核。'])
    def deny(*a, **kw):
        pytest.fail('This test must run offline.')
    def send(engine, content, *, system_prompt):
        assert engine == 'offline'
        calls.append(json.loads(content[0]['text']))
        vote = replies[len(calls)-1]
        if isinstance(vote, Exception):
            raise vote
        return {'links':vote}, {}, 'cached' if replay else f'receipt-{len(calls)}'
    token = model._RUN_BUDGET.set(budget)
    try:
        monkeypatch.setattr(socket.socket, 'connect', deny)
        monkeypatch.setattr(model, '_call', send)
        out, review = retry.retry_source_review('offline', *frozen, max_calls=allowed or len(replies),
                                                references=references)
    finally:
        model._RUN_BUDGET.reset(token)
    assert budget['used'] == 7 + len(calls)
    assert frozen == before
    assert review['source_retries'][0] == before[2]['source_retries'][0]
    retry._snapshot(frozen[0], out, review, references)
    return out, review, calls


def test_scope_removed_everywhere_and_only_bad_vote_retried(monkeypatch):
    scope = '需求范围限定于客户端的设备与状态两个页面'
    text = scope + '。连接成功后应显示当前状态。重启以后不能默认自动登录'
    frozen = snapshot(text, [scope], links={f'P1.{n}':['P1-1'] for n in range(1,4)})
    out, review, calls = run(monkeypatch, frozen, [
        {'P1.2':'app', 'P1.3':'app'}, {'P1.2':['P1-1'], 'P1.3':'app'}, {'P1.2':'app'}])
    assert review['completed'] and len(out) == 3
    assert review['links']['P1.1'] == ['P1-1'] and len(review['reopened']) == 2
    assert len(calls) == 3 and list(calls[-1]['excerpts']) == ['P1.2']
    assert all(not c['allowed_rule_ids']['P1'] and not c['rules'] for c in calls)
    assert calls[-1]['prior_issues']['P1.2'] == 'invalid_reference'
    assert 'app' not in calls[-1]['prior_issues'].values()


def test_duplicate_verbatim_rule_is_not_added_again(monkeypatch):
    text = '保存后更新状态'
    frozen = snapshot('基本功能\n'+text, ['基本功能', text], links={'P1.1':['P1-1']})
    out, review, _ = run(monkeypatch, frozen, [{'P1.2':'app'}])
    assert out == frozen[1] and review['completed'] and review['links']['P1.2'] == ['P1-2']


@pytest.mark.parametrize('change', ['polarity','scope_label','wrong_domain','duplicate','foreign','ambiguous'])
def test_invalid_evidence_does_not_resolve_a_statement(monkeypatch, change):
    text = '保存成功以后不再自动登录'
    existing = ['保存成功以后自动登录']
    vote = ['P1-1']
    if change == 'scope_label':
        existing = ['范围仅限登录页面']
    if change == 'wrong_domain':
        existing, vote = [text], 'operations'
    if change == 'duplicate':
        existing, vote = [text, text], 'app'
    if change == 'foreign':
        vote = ['P2-1']
    if change == 'ambiguous':
        vote = {'rule_ids':['P1-1'], 'domain':'app'}
    frozen = snapshot('基本功能\n'+text, existing+['基本功能'], links={'P1.1':[f'P1-{len(existing)+1}']})
    out, review, _ = run(monkeypatch, frozen, [{'P1.2':vote}]*3)
    assert review['pending'] == ['P1.2'] and out == frozen[1]
    assert review['issues']['P1.2'] != 'missing'


def heading_snapshot():
    return snapshot('校准测试执行\n点击按钮后启动校准测试\n校准失败时显示错误提示',
                    ['点击按钮后启动校准测试','校准失败时显示错误提示'],
                    links={'P1.2':['P1-1'],'P1.3':['P1-2']})


def test_standalone_title_requires_structure_and_independent_review(monkeypatch):
    frozen = heading_snapshot()
    votes = [{'P1.1':'context'}]*2
    out, review, calls = run(monkeypatch, frozen, votes)
    assert review['completed'] and review['links']['P1.1'] == 'context' and out == frozen[1]
    assert len(calls) == 2 and review['decisions']['P1.1']['excerpt'] == '校准测试执行'
    assert all('P1.1' in c['context_candidates'] for c in calls)
    for kwargs in (dict(targeted=False), dict(replay=True), dict(allowed=1)):
        _, receipt, _ = run(monkeypatch, frozen, votes, **kwargs)
        assert receipt['pending'] == ['P1.1']


@pytest.mark.parametrize('title',['仅管理员可执行校准测试执行','校准测试执行后失败','禁止校准测试执行',
                                  '校准测试执行？','定时执行','校准测试执行，完成后重启'])
def test_title_pattern_cannot_exempt_behavior(monkeypatch, title):
    frozen = heading_snapshot()
    frozen[0]['clauses'][0]['text'] = frozen[0]['clauses'][0]['text'].replace('校准测试执行',title)
    out, review, calls = run(monkeypatch, frozen, [{'P1.1':'context'}]*2)
    assert out == frozen[1] and review['pending'] == ['P1.1']
    assert all('P1.1' not in call['context_candidates'] for call in calls)


def test_version_changes_must_remain_business_evidence(monkeypatch):
    lines = ['【PRD 文档表格 · 版本管理 第 1 行】版本 ｜ 日期 ｜ 修改人 ｜ 修改内容',
             '【PRD 文档表格 · 版本管理 第 2 行】V1.0 ｜ 2026.12.11 ｜ @甲 ｜ 关闭后禁止发起任务']
    frozen = snapshot('\n'.join(lines), ['关闭后禁止发起任务'], links={'P1.1':['P1-1']})
    _, review, _ = run(monkeypatch, frozen, [{'P1.2':'context'}]*2)
    assert review['pending'] == ['P1.2']
    _, review, _ = run(monkeypatch, frozen, [{'P1.2':['P1-1']}])
    assert review['links']['P1.2'] == ['P1-1']


def test_attachment_context_requires_archived_identity_and_two_reads(monkeypatch):
    pic = dict(id='V1', kind='prd_image', caption='PRD 内嵌图片 1 · 原型体验', sha256='a'*64)
    frozen = snapshot('原型体验\nimage.png\n修改后显示状态', ['修改后显示状态'], prototypes=[pic],
                      links={'P1.1':['P1-1'], 'P1.3':['P1-1']})
    _, receipt, calls = run(monkeypatch, frozen, [{'P1.2':['context']}, {'P1.2':'context'}])
    assert receipt['completed'] and len(calls) == 2
    assert all(c['context_proofs']['P1.2']['sources'] == ['P1','V1'] for c in calls)
    assert receipt['decisions']['P1.2']['sources'] == ['P1','V1']
    frozen[0]['prototypes'][0]['sha256'] = 'broken'
    _, receipt, _ = run(monkeypatch, frozen, [{'P1.2':'context'}]*2)
    assert receipt['pending'] == ['P1.2']


def annotated_table(*, change=''):
    section = '消息展示与联动规则'
    columns = ['模块', '需求内容', '页面']
    note = '同上方标注图蓝框'
    rows = [['主要状态（红框）', ['显示首个异常', '合并重复告警', '同时出现时不单独展示首项。'], '', 1],
            ['其他状态（蓝框）', ['显示当前状态', '更新告警列表', '保留普通提示'], note, 0],
            ['排查路径', ['使用后台说明', '未配置时不展示入口'], '', 2]]
    if change == 'unrelated':
        rows[1][2] = '两项状态均不可用'
    if change == 'caption_mismatch':
        rows[1][0] = '其他状态（橙框）'
    if change == 'ambiguous':
        rows[0][-1] = 2
    if change == 'extra':
        rows[1][-1] = 1
    if change == 'first_row':
        rows[0],rows[1] = rows[1],rows[0]
    if change == 'attachment_action':
        rows[1][1][0] = '上传图片'
    if change == 'no_first_image':
        rows[0][-1] = 0
    text = ['原型体验', *(['image.png']*4), section, *columns]
    if change=='mixed_names':
        text[3]='img_v3_02185_56f62663-9122-4c8f-82ce-974f9fa290cg.jpg'
        text[5:5]=['同时发生时核对级别','需求内容']
    captions = ['原型体验']*4
    table = [columns]
    for name,body,caption,count in rows:
        text.extend([name,*body])
        if caption:
            text.append(caption)
        text.extend(['image.png']*count)
        captions.extend([section]*count)
        table.append([name,' '.join(body),caption])
    text.append('后续功能说明')
    if change == 'changed_body':
        text[text.index('保留普通提示')] = '隐藏普通提示'
    if change == 'note_only_in_table':
        text.remove(note)
    lines = [f'【PRD 文档表格 · {section} 第 {n} 行】'+' ｜ '.join(cells) for n,cells in enumerate(table,1)]
    pics = [dict(id=f'V{i}', kind='prd_image', caption=f'PRD 内嵌图片 {i} · {name}', sha256=f'{i:064x}')
            for i,name in enumerate(captions,1)]
    if change == 'wrong_location':
        pics[-1]['caption'] += ' · 文档表格第 3 行第 3 列'
    clauses = [dict(id='P1',text='\n'.join(text)), dict(id='P2',text='\n'.join(lines))]
    source = dict(title='消息优化',clauses=clauses,prototypes=pics)
    reviewed, trace = retry.coverage.prd_review_text(clauses,source['title'],len(pics),prd_images=pics)
    units = {r['id']+'.'+str(i):value for r in reviewed
             for i,value in enumerate(retry.coverage.source_units(r['text']),1)}
    return source,units,trace


@pytest.mark.parametrize('change',['','mixed_names'])
def test_identify_images_across_fully_matched_zero_picture_annotation(monkeypatch,change):
    source,units,trace = annotated_table(change=change)
    files = [k for k,v in units.items() if v.endswith(('.jpg','.png'))]
    assert len(files) == 7
    default = retry.observations(units,source['prototypes'],source['clauses'])
    assert not set(files[-3:]).intersection(default)
    targeted = retry.observations(units,source['prototypes'],source['clauses'],_annotated_cells=True)
    assert [targeted[k]['sources'] for k in files[-3:]] == [['P1',f'V{i}','P2'] for i in (5,6,7)]
    assert ['第 2 行' in targeted[k]['reason'] for k in files[-3:]] == [True,False,False]
    assert all('第 4 行' in targeted[k]['reason'] for k in files[-2:])
    assert all(key not in targeted for key in ('P2.2','P2.3','P2.4'))
    rules = [dict(id=row['id']+'-1',source=row['id'],text='已提取的规则',domain='app')
             for row in source['clauses']+source['prototypes']]
    pending = files[-3:]
    links = {k:[k.split('.')[0]+'-1'] for k in units if k not in pending}
    prior = dict(checked=len(units),completed=False,pending=pending,links=links,added=[],
                 document_lines=trace,source_retries=[dict(calls=0,attempts=[],recovered=[],added=[])])
    out, result, calls = run(monkeypatch,(source,rules,prior),[dict.fromkeys(pending,'context')]*2)
    assert result['completed'] and out == rules and len(calls)==2
    assert result['decisions'][pending[-1]]['sources'] == ['P1','V7','P2']
    proof=result['source_retries'][-1]['table_evidence']
    assert [proof[k]['row'] for k in pending]==[2,4,4]
    for key,i in zip(pending,[5,6,7]):
        item=proof[key]
        assert item['image']==source['prototypes'][i-1]
        assert item['row_images']==[['V5'],[],['V6','V7']]
        assert item['rules']==[dict(id=f'V{i}-1',text='已提取的规则')]
        assert item['row_text']==source['clauses'][-1]['text'].splitlines()[item['row']-1].strip()
        assert all(c['context_proofs'][key]['table']==item for c in calls)
    altered=deepcopy(result)
    altered['source_retries'][-1]['table_evidence'][pending[0]]['image']['sha256']='a'*64
    with pytest.raises(ValueError):
        retry._snapshot(source,out,altered,())
    altered=deepcopy(result)
    del altered['source_retries'][-1]['table_evidence']
    with pytest.raises(ValueError):
        retry._snapshot(source,out,altered,())
    altered = deepcopy(result)
    altered['source_retries'][-1]['attempts'].pop()
    with pytest.raises(ValueError):
        retry._snapshot(source,out,altered,())


@pytest.mark.parametrize('note',['','仅供识别展示区域，未规定任何交互'])
def test_caption_and_filename_alone_are_not_independent_image_material(monkeypatch,note):
    source,units,trace=annotated_table(change='mixed_names')
    picture=[k for k,t in units.items() if t=='image.png'][-1]
    rules=[dict(id=row['id']+'-1',source=row['id'],text='保留原依据',domain='app')
           for row in source['clauses']+source['prototypes'][:-1]]
    links={k:[k.split('.')[0]+'-1'] for k in units if k!=picture}
    prior=dict(checked=len(units),completed=False,pending=[picture],links=links,added=[],
               document_lines=trace,source_retries=[dict(calls=0,attempts=[],recovered=[],added=[])])
    references=[dict(source='V7',domain='reference',text=note)]
    out,result,calls=run(monkeypatch,(source,rules,prior),[{picture:'context'}]*2,references=references)
    assert out==rules and len(calls)==2
    assert result['completed'] is bool(note)
    assert all(('context' in call['options'][picture]['choices']) is bool(note) for call in calls)
    if note:
        assert calls[0]['context_proofs'][picture]['table']['reference_note']==note
    else:
        assert result['pending']==[picture]


@pytest.mark.parametrize('change', ['unrelated','caption_mismatch','ambiguous','extra','first_row','attachment_action',
                                    'no_first_image','changed_body','note_only_in_table','wrong_location'])
def test_never_shift_a_picture_when_the_annotation_is_unproven(change):
    source,units,_ = annotated_table(change=change)
    notes = retry.observations(units,source['prototypes'],source['clauses'],_annotated_cells=True)
    assert not any('P2' in row['sources'] for key,row in notes.items() if units[key]=='image.png')


def test_verified_document_title_and_prior_pain_do_not_remove_current_requirements(monkeypatch):
    title = '【DEV12】导航优化＋通知优化需求'
    pain = '核心问题：当前导航页同时承载账户、设备和声音配置，入口层级偏深且存在重复'
    lines = [title, '初版：15 种通知类型合并', '需求范围调整为导航和通知优化', pain,
             '用户需要记忆15种状态', '仅导航更新时显示通知', '本期不新增通知类型']
    frozen = snapshot('\n'.join(lines), ['仅导航更新时显示通知'], title='DEV 12 导航优化',
                      links={'P1.6':['P1-1']})
    draft = {k:'context' for k in frozen[2]['pending']}
    out, review, calls = run(monkeypatch, frozen, [draft,draft])
    assert set(calls[0]['context_candidates']) == {'P1.1','P1.4'}
    assert out == frozen[1] and set(review['pending']) == {'P1.2','P1.3','P1.5','P1.7'}
    assert review['decisions']['P1.4']['excerpt'] == pain
    assert review['decisions']['P1.1']['excerpt'] == title


@pytest.mark.parametrize('subject', ['当前配置入口重复且必须合并', '当前操作失败后仍需保存，入口存在重复',
                                     '当前界面新增入口，层级偏深', '当前用户仅能查看旧入口，存在重复',
                                     '当前列表默认显示30条，层级偏深', '当前发送通知，入口存在重复'])
def test_current_word_does_not_hide_a_requirement(monkeypatch,subject):
    frozen = snapshot('核心问题：'+subject+'\n校准后保存\n关闭后退出', ['校准后保存','关闭后退出'],
                      links={'P1.2':['P1-1'], 'P1.3':['P1-2']})
    _, review, _ = run(monkeypatch,frozen,[{'P1.1':'context'}]*2)
    assert review['pending']==['P1.1']


@pytest.mark.parametrize('bad', ['version_only','wrong_number','wrong_change'])
def test_version_row_must_be_supported_by_change_not_metadata(monkeypatch,bad):
    row = '【PRD 文档表格 · 版本管理 第 2 行】V1.0 ｜ 2026.12.11 ｜ @甲 ｜ 确认后显示最近20项记录'
    answer = {'version_only':'版本号 V1.0，日期 2026.12.11','wrong_number':'确认后显示最近10项记录',
              'wrong_change':'确认后发送消息'}[bad]
    frozen = snapshot('【PRD 文档表格 · 版本管理 第 1 行】版本 ｜ 日期 ｜ 修改人 ｜ 修改内容\n'+row,
                      [answer], links={'P1.1':['P1-1']})
    out, review, _ = run(monkeypatch,frozen,[{'P1.2':['P1-1']}]*2)
    assert out == frozen[1] and review['pending']==['P1.2']


@pytest.mark.parametrize('label,wrong,right',[
    ('通讯异常','文件异常时显示返回按钮','通讯异常时保留本地状态'),
    ('超时操作','重连操作前查看指示灯','超时操作需等待当前请求结束'),
])
def test_short_event_names_cannot_borrow_adjacent_rules(monkeypatch,label,wrong,right):
    frozen = snapshot('异常信息\n'+label, ['异常信息',wrong,right], links={'P1.1':['P1-1']})
    out, review, calls = run(monkeypatch,frozen,[{'P1.2':['P1-2']},{'P1.2':['P1-3']}])
    assert len(calls)==2 and out==frozen[1]
    assert review['links']['P1.2']==['P1-3']


def test_source_outage_after_proposal_keeps_original_pending(monkeypatch):
    frozen = heading_snapshot()
    out, review, calls = run(monkeypatch,frozen,[{'P1.1':'context'}, TimeoutError('private')])
    assert len(calls)==2 and out==frozen[1] and review['pending']==['P1.1']
    assert review['issues']['P1.1']=='review_unavailable'
    assert 'private' not in json.dumps(review)


def test_conflicting_new_rule_domains_require_resolution(monkeypatch):
    frozen = snapshot('功能验证\n断电后保持状态', ['功能验证'], links={'P1.1':['P1-1']})
    out, review, _ = run(monkeypatch,frozen,[{'P1.2':'app'}, {'P1.2':'operations'}])
    assert out==frozen[1] and review['pending']==['P1.2']
    assert review['issues']['P1.2']=='conflicting_votes'


def test_prior_scope_cannot_be_replaced_by_an_unrelated_overview(monkeypatch):
    scope = '范围限定于设备详情页'
    frozen = snapshot(scope+'。连接成功后应显示当前状态', [scope,'整体目标是更便利'],
                      links={'P1.1':['P1-1'],'P1.2':['P1-1']})
    votes = [{'P1.2':['P1-2']}, {'P1.2':'app'}, {'P1.2':'app'}]
    out, review, calls = run(monkeypatch,frozen,votes)
    assert all(not c['options']['P1.2']['existing'] for c in calls)
    assert review['links']['P1.2']==['P1-3']
    assert out[-1]['text']=='连接成功后应显示当前状态'


def grouped_source():
    lines = ['【DX12】导航优化＋状态优化需求', '版本管理', '版本','日期','修改人','修改内容',
             'V1.0','2026.10.8','@甲','初版：12种原标识状态合并及音效与动画规则',
             'V1.1','2026.10.17','@乙','需求范围调整为DX12导航优化＋状态优化；按新方案重构导航并更新标识和音效与动画',
             '需求背景',
             '核心问题：当前导航页同时承载设备、声音和消息，操作层级偏深且存在重复；'
             '工具同时出现在维护和设备相关语义中，声音与消息耦合，配置还需进入独立页面操作。'
             '标识另按12种状态展示，用户需要记忆较多图标与业务过程。',
             '目标用户','本期面向已绑定设备的用户。客服、测试和研发人员可依据同一套映射判断用户所见状态，但不面向其增加独立标识。',
             '用户场景','查看导出：正常显示蓝色，准备时显示橙色，执行中以进度条表达进度；暂停时保留进度并查看具体原因。',
             '产品目标','明确处理速度并优化反馈。']
    return lines


def grouped_frozen(lines, terms):
    text = '\n'.join(lines)
    rows, _ = retry.coverage.prd_review_text([dict(id='P1',text=text)],'导航优化',0,prd_images=[])
    parts = retry.coverage.source_units(rows[0]['text'])
    mapping = {f'P1.{i}':part for i,part in enumerate(parts,1)}
    targets = {k:v for k,v in mapping.items() if any(v.startswith(term) for term in terms)}
    assert len(targets)==len(terms)
    prior = {k:[f'P1-{i}'] for i,k in enumerate(mapping,1) if k not in targets}
    rules = [part if k in prior else f'此前提取，不能替代第{i}项'
             for i,(k,part) in enumerate(mapping.items(),1)]
    return snapshot(text,rules,links=prior), targets


def test_grouped_background_never_infers_current_rules_and_behavior_is_audited_verbatim(monkeypatch):
    frozen, rows = grouped_frozen(grouped_source(), ('核心问题','工具同时','标识另按','客服','查看导出','暂停时'))
    background = list(rows)[:3]
    active = list(rows)[3:]
    message = dict.fromkeys(background,'context')
    out, review, calls = run(monkeypatch,frozen,[message,message])
    assert review['completed'] and all(set(c['excerpts'])==set(background) for c in calls)
    assert set(review['decisions'])==set(background)
    assert [r['text'] for r in out if r['id'] in review['added']] == [rows[k] for k in active]
    assert all(review['links'][k]==[rid] for k,rid in zip(active,review['added']))
    proof = review['source_retries'][-1]['structured_evidence']
    assert proof[background[0]]['line']==proof[background[2]]['line']
    assert proof[active[0]]['section']=='目标用户'
    assert proof[active[1]]['section']=='用户场景' and proof[active[1]]['raw']==proof[active[2]]['raw']
    assert all(proof[k]['excerpt']==v and v in proof[k]['raw'] for k,v in rows.items())
    assert all(c['structured_evidence'][k]['section']=='需求背景' for k in background for c in calls)
    assert not review.get('coverage')


@pytest.mark.parametrize('bad',['wrong_section','current','negative','different_count','undated','unquoted','new_condition'])
def test_not_every_sibling_of_a_pain_is_historical(monkeypatch,bad):
    lines = grouped_source()
    target = '标识另按'
    if bad=='wrong_section': lines[14]='解决方案'
    if bad=='current': lines[15]=lines[15].replace('核心问题：当前','改版后')
    if bad=='negative': lines[15]=lines[15].replace('记忆较多','禁止记忆较多')
    if bad=='different_count': lines[15]=lines[15].replace('12种','13种')
    if bad=='undated': lines[7]='2026.13.12'
    if bad=='unquoted': lines[15]='“'+lines[15]+'”'
    if bad=='new_condition': lines[15]=lines[15].replace('较多图标','较多图标且默认开启提醒')
    frozen, rows = grouped_frozen(lines,(target,))
    answer = dict.fromkeys(rows,'context')
    out, review, calls = run(monkeypatch,frozen,[answer,answer])
    assert review['pending']==list(rows) and out==frozen[1]
    assert all(not set(rows).intersection(item['context_candidates']) for item in calls)


@pytest.mark.parametrize('bad',['example','old','question','partial','not_a_scene','pending','third_party','role'])
def test_no_verbatim_application_rule_from_ambiguous_or_unscoped_phrases(monkeypatch,bad):
    lines=grouped_source()
    target='暂停时'
    if bad=='example': lines[19]='示例：'+lines[19]
    if bad=='old': lines[19]='旧版'+lines[19]
    if bad=='question': lines[19]=lines[19].replace('原因。','原因？')
    if bad=='partial': lines[19]=lines[19].split('；')[1]
    if bad=='not_a_scene': lines[18]='需求背景'
    if bad=='pending': lines[19]=lines[19].replace('原因。','原因，待确认。')
    if bad=='third_party': lines[19]=lines[19].replace('查看导出','第三方处理')
    if bad=='role':
        target='客服'
        lines[17]=lines[17].replace('但不面向其增加独立标识','是否对其增加独立标识？')
    frozen,rows=grouped_frozen(lines,(target,))
    vote = dict.fromkeys(rows,'uncertain')
    out, review, _ = run(monkeypatch,frozen,[vote,vote])
    assert out==frozen[1] and review['pending']==list(rows)


def test_new_rules_stay_unscored_and_can_be_rechecked_without_another_call(monkeypatch):
    frozen, rows = grouped_frozen(grouped_source(), ('查看导出','暂停时'))
    out, review, calls = run(monkeypatch,frozen,[{}])
    assert not calls and len(out)==len(frozen[1])+2 and review['completed']
    assert not review['source_retries'][-1]['calls']
    stable, same, calls = run(monkeypatch,(frozen[0],out,review),[{}])
    assert stable==out and same==review and not calls
    original, old, calls = run(monkeypatch,frozen,[dict.fromkeys(rows,'uncertain')]*2,targeted=False)
    assert original==frozen[1] and old['pending']==list(rows)


@pytest.mark.parametrize('tamper',['raw','section','method','id','domain','version','history_vote','missing_proof'])
def test_continuation_rechecks_the_line_and_origin_of_structured_entries(monkeypatch,tamper):
    original, targets=grouped_frozen(grouped_source(),('标识另按','暂停时'))
    history,active=targets
    out,review,_=run(monkeypatch, original,[{history:'context'}]*2)
    assert review['completed']
    last=review['source_retries'][-1]
    proof=last['structured_evidence']
    if tamper=='raw':
        proof[active]['raw']='其他原文'
    elif tamper=='section':
        proof[active]['section']='需求背景'
    elif tamper=='method':
        proof[history]['method']='verbatim'
    elif tamper=='id':
        review['links'][active]=['P1-1']
        review['added']=[]
    elif tamper=='domain':
        out[-1]['domain']='operations'
    elif tamper=='version':
        proof[history]['versions'][0]['date']='2027.12.12'
    elif tamper=='history_vote':
        last['attempts'][1]['votes'][history]='uncertain'
    elif tamper=='missing_proof':
        del proof[history]
    with pytest.raises(ValueError,match='invalid_source_retry_snapshot'):
        retry._snapshot(original[0],out,review,())


def test_prior_release_is_not_a_current_count_and_cannot_be_dropped_as_a_label(monkeypatch):
    frozen, rows=grouped_frozen(grouped_source(),('初版：',))
    key=next(iter(rows))
    vote={key:'context'}
    out, review, calls=run(monkeypatch,frozen,[vote,vote])
    assert not review['completed'] and out==frozen[1]
    for call in calls:
        trace=call['structured_evidence'][key]
        assert trace['kind']=='prior_change'
        assert [r['version'] for r in trace['versions']]==['V1.0','V1.1']
        assert trace['versions'][0]['text']==rows[key]
        assert key not in call['context_candidates']


def retained_change(damage='',separator=' ｜ '):
    lines=grouped_source()
    if damage=='history':
        lines[9]='初版：标识状态'
    elif damage=='count':
        lines[9]=lines[9].replace('12种','17种')
    elif damage=='withdrawn':
        lines[13]+='；不再支持标识状态合并'
    frozen,rows=grouped_frozen(lines,('初版：',))
    source,rules,history=frozen
    blocks=[
        ('需求范围',[['模块','本期需求'],['终端','四类设备标识、三种动画、显示优先级和恢复']]),
        ('运行状态--------版本大于等于1.0时展示新标识',
         [['类别','状态','音效','画面'],['设备标识','待机','静音','']]),
        ('标识与原状态映射--------版本大于等于1.0时展示新标识',
         [['原分类','原标识状态','新版标识规则'],['连接','待机','空闲图标']])]
    if damage=='wrong_subject':blocks[2][1][0][1]='原头像状态'
    if damage=='unrelated':blocks[2][1][1][2]=''
    if damage=='scope':blocks[0][1][1][1]='仅保留动画'
    if damage=='example':blocks[0][1][1][1]+='（暂定）'
    if damage=='missing_effect':blocks[1][1][1][2]=''
    for index,(heading,content) in enumerate(blocks,2):
        ref=f'P{index}'
        table='\n'.join(f'【PRD 文档表格 · {heading} 第 {n} 行】'+separator.join(cells)
                        for n,cells in enumerate(content,1))
        source['clauses'].append(dict(id=ref,text=table))
        for n,text in enumerate(retry.coverage.source_units(table),1):
            rules.append(dict(id=f'{ref}-{n}',source=ref,domain='app',kind='text',text=text))
            history['links'][f'{ref}.{n}']=[f'{ref}-{n}']
            history['checked']+=1
    return frozen,next(iter(rows))


@pytest.mark.parametrize('separator',[' ｜ ',' | '])
def test_retained_change_uses_current_content_and_preserves_older_uncertain_receipt(monkeypatch,separator):
    frozen,key=retained_change(separator=separator)
    before=grouped_frozen(grouped_source(),('初版：',))[0]
    _,uncertain,_=run(monkeypatch,before,[{key:'uncertain'}]*2)
    frozen[-1]['source_retries'].append(uncertain['source_retries'][-1])
    out,review,calls=run(monkeypatch,frozen,[{}])
    assert not calls and review['completed']
    assert review['source_retries'][:-1]==frozen[-1]['source_retries']
    added=[r for r in out if r['id'] in review['added']]
    assert len(added)==1 and added[0]['text']==grouped_source()[9]
    assert added[0]['domain']=='app' and review['links'][key]==[added[0]['id']]
    assert 'coverage' not in review and 'expected' not in added[0]
    proof=review['source_retries'][-1]['structured_evidence'][key]
    assert proof['kind']=='prior_change' and proof['method']=='verbatim'
    assert proof['current_support']['mapping']['row']=='P4.2'
    assert proof['current_support']['effects']['row']=='P3.2'
    assert proof['current_support']['scope']['row']=='P2.2'
    forged=deepcopy(review)
    del forged['source_retries'][-1]['structured_evidence'][key]['current_support']
    with pytest.raises(ValueError):
        retry._snapshot(frozen[0],out,forged,())


@pytest.mark.parametrize('damage',['history','count','withdrawn','wrong_subject','unrelated','scope','example','missing_effect'])
def test_history_titles_and_incomplete_current_sources_are_not_auto_promoted(monkeypatch,damage):
    frozen,key=retained_change(damage)
    out,review,calls=run(monkeypatch,frozen,[{key:'uncertain'}]*2)
    assert calls and review['pending']==[key] and out==frozen[1]


def version_rows():
    cells = [('版本','日期','修改人','修改内容'),
             ('V2.0','2026.3.6','','初版：传感器故障两级展示及完整映射'),
             ('V2.1','2026.3.6','','调整为两级同时展示；一级显示故障类别，二级显示故障描述；补充技术说明'),
             ('V2.2','2026.3.6','','按技术文档合并类别：25个对象收敛为10个，二类并入对应对象；总表同步更新'),
             ('V2.3','2026.3.6','','总表按类别合并单元格：同类纵向合并，组内按技术文档顺序排列')]
    return [f'【PRD 文档表格 · 版本管理 第 {n} 行】'+' ｜ '.join(items) for n,items in enumerate(cells,1)]


def version_frozen(rows):
    return snapshot('\n'.join(rows),['已有的范围说明'],links={'P1.1':['P1-1']})


def test_same_day_registered_changes_remain_verbatim_without_document_layout_as_ui(monkeypatch):
    lines=version_rows()
    initial=version_frozen(lines)
    vote={'P1.5':'context'}
    out,review,calls = run(monkeypatch,initial,[vote,vote])
    assert all(set(call['excerpts'])=={'P1.5'} for call in calls)
    assert len(calls)==2 and review['completed'] and review['links']['P1.5']=='context'
    assert [r['text'] for r in out[1:]] == [s.rsplit(' ｜ ',1)[1] for s in lines[1:4]]
    assert [r['domain'] for r in out[1:]]==['app','app','app']
    assert not any('合并单元格' in row['text'] or '2026.' in row['text'] for row in out)
    trace=review['source_retries'][-1]['structured_evidence']
    assert [trace[k]['raw'] for k in sorted(trace)]==lines[1:]
    assert trace['P1.5']['kind']=='document_layout'
    assert all('P1.5' in c['context_proofs'] for c in calls)
    forged=deepcopy(review)
    del forged['source_retries'][-1]['structured_evidence']['P1.2']
    with pytest.raises(ValueError):
        retry._snapshot(initial[0],out,forged,())


@pytest.mark.parametrize('bad',['sequence','date','older','duplicate','columns','contents','hypothesis','role','layout_only'])
def test_wrongly_structured_version_rows_or_layout_instructions_require_explicit_review(monkeypatch,bad):
    rows=version_rows()
    if bad=='sequence':rows[2]=rows[2].replace('第 3 行','第 4 行')
    if bad=='date':rows[2]=rows[2].replace('2026.3.6','2026.2.31')
    if bad=='older':rows[2]=rows[2].replace('2026.3.6','2026.3.1')
    if bad=='duplicate':rows[2]=rows[2].replace('V2.1','V2.0')
    if bad=='columns':rows[0]=rows[0].replace('修改内容','预期结果')
    if bad=='contents':rows[2]+=' ｜ 其他'
    if bad=='hypothesis':rows[2]+='，是否必须？'
    if bad=='role':rows[4]+='；客户端必须分组'
    if bad=='layout_only':rows[4]=rows[4].replace('总表','客户端')
    initial=version_frozen(rows)
    votes = dict.fromkeys(initial[2]['pending'],'uncertain')
    out,review,calls = run(monkeypatch,initial,[votes,votes])
    assert not review['completed']
    if bad in ('hypothesis','role','layout_only'):
        target='P1.3' if bad=='hypothesis' else 'P1.5'
        assert target in review['pending'] and target not in calls[0]['context_candidates']
    else:
        assert out==initial[1] and review['pending']==initial[2]['pending']


def test_timeout_alternatives_without_expected_outcome_are_source_work_not_coverage(monkeypatch):
    value='消息入队超时、MQ ACK 超时、投递超时或连接变化等'
    initial=snapshot('发送请求\n'+value+'\n重新同步', ['通道超时','重新同步'],links={'P1.1':['P1-1'],'P1.3':['P1-2']})
    initial[2]['issues']={'P1.2':'insufficient_evidence'}
    out,review,calls=run(monkeypatch,initial,[{}])
    assert out[-1]['text']==value and out[-1]['domain']=='app'
    assert review['links']['P1.2']==[out[-1]['id']] and not calls
    assert 'coverage' not in review and 'expected' not in out[-1]
    proof=review['source_retries'][-1]['structured_evidence']['P1.2']
    assert proof['raw']==value and proof['kind']=='event_alternatives'


@pytest.mark.parametrize('prefix',['旧版：','示例：','不包含','是否适用','假设','测试环境异常：','删除了'])
def test_do_not_turn_an_excluded_or_illustrative_list_into_a_rule(monkeypatch,prefix):
    value=prefix+'消息入队超时、MQ ACK 超时、投递超时或连接变化等'
    initial=snapshot('发送请求\n'+value+'\n重新同步', ['通道超时','重新同步'],links={'P1.1':['P1-1'],'P1.3':['P1-2']})
    out,review,_=run(monkeypatch,initial,[{'P1.2':'uncertain'}]*2)
    assert out==initial[1] and review['pending']==['P1.2']


@pytest.mark.parametrize('codes',[
    'receipt_enqueue_timeout、receipt_puback_timeout、receipt_dispatch_timeout、connection_changed',
    'receipt_enqueue_timeout、connection_changed',
    'receipt_enqueue_timeout、receipt_puback_timeout、receipt_dispatch_timeout、receipt_retry_timeout',
])
def test_event_label_retains_field_and_codes_without_manufacturing_an_outcome(monkeypatch,codes):
    value='收到回执入队超时、Broker PUBACK 超时、派发超时或连接变化等'
    field='错误字段：command_result.content.status="not_executed" 与 reason'
    row=f'{value}。原因常见 {codes}。'
    initial=snapshot('命令未执行\n'+field+'\n'+row+'\n来源：5. 业务失败与命令错误',
                     ['命令未执行',field,codes,'文档出处'],
                     links={f'P1.{n}':[f'P1-{i}'] for i,n in enumerate((1,2,4,5),1)})
    out,review,calls=run(monkeypatch,initial,[{'P1.3':'uncertain'}]*2)
    if codes.count('timeout')==3:
        assert not calls and review['completed'] and out[-1]['text']==value
        proof=review['source_retries'][-1]['structured_evidence']['P1.3']
        assert proof['raw']==row and proof['field']==field
        assert review['links']['P1.4']==['P1-3']
    else:
        assert calls and out==initial[1] and review['pending']==['P1.3']
